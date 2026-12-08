"""Control de acceso en garita: validación de QR y registro de visitas.

El guardia trabaja de pie, con una mano y con prisa. La API responde con un
veredicto claro (autorizado / denegado) y el motivo en una frase, para que
la pantalla se lea de un vistazo.
"""
from __future__ import annotations

import logging
import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, field_validator

from ..audit import ip_del_cliente, registrar
from ..cedula import es_cedula_valida, normalizar_cedula
from ..db import ejecutar, nuevo_id, obtener_todos, obtener_uno, para_json, transaccion
from ..deps import exigir_rol
from ..deps import turno_de as _turno
from ..reglas import codigo_salida
from ..errores import traducir

log = logging.getLogger("rrhh.garita")
router = APIRouter(prefix="/garita", tags=["Garita"])

Guardia = Annotated[dict, Depends(exigir_rol("guardia", "rrhh", "admin"))]


class LecturaQR(BaseModel):
    codigo: str = Field(..., max_length=200)

    @field_validator("codigo")
    @classmethod
    def limpiar(cls, v: str) -> str:
        return v.strip()


class NuevoVisitante(BaseModel):
    cedula: str
    nombre: str = Field(..., min_length=3, max_length=120)
    empresa: str | None = Field(None, max_length=120)
    telefono: str | None = Field(None, max_length=20)
    motivo_visita: str = Field(..., min_length=3, max_length=200)
    a_quien_visita: uuid.UUID | None = None
    a_quien_visita_texto: str | None = Field(None, max_length=120)
    # Para registrar rápido según quién llega: el courier que retira paquetes
    # (Tramaco, Servientrega…), un cliente, un proveedor, quien viene a
    # evaluar a la empresa, u otro.
    tipo_visita: Literal["courier", "cliente", "proveedor", "evaluacion", "otro"] | None = None
    placa: str | None = Field(None, max_length=12)

    @field_validator("placa")
    @classmethod
    def placa_limpia(cls, v: str | None) -> str | None:
        limpia = "".join(c for c in (v or "").upper() if c.isalnum())
        return limpia or None

    @field_validator("cedula")
    @classmethod
    def validar(cls, v: str) -> str:
        limpia = normalizar_cedula(v)
        if not es_cedula_valida(limpia):
            raise ValueError("La cédula del visitante no es válida.")
        return limpia


# --------------------------------------------------------------- validación
@router.post("/validar-qr")
async def validar_qr(lectura: LecturaQR, request: Request, guardia: Guardia) -> dict:
    """Valida el código y deja constancia del intento, salga como salga.

    Todo intento queda en la bitácora, incluidos los denegados: un código
    que no existe puede ser un error de lectura o alguien probando suerte.
    """
    hoy = date.today()

    # El código de 8 dígitos (para cuando la cámara no lee el QR) vale lo
    # mismo que el QR: se traduce al QR de su permiso y sigue igual.
    numerico = codigo_salida.normalizar(lectura.codigo)
    if numerico:
        if await codigo_salida.demasiados_intentos(guardia["id"]):
            return {"autorizado": False, "motivo": (
                f"Demasiados códigos equivocados seguidos. Espere {codigo_salida.VENTANA_MINUTOS} minutos "
                "o use el QR. Si alguien está probando códigos, avise a Talento Humano.")}
        qr_hash = await codigo_salida.qr_de(numerico)
        if qr_hash is None:
            await _registrar_acceso(request, guardia, autorizado=False,
                                    observacion=codigo_salida.OBSERVACION_FALLO, cedula=None)
            return {"autorizado": False,
                    "motivo": "Ese código de 8 dígitos no corresponde a ningún permiso. Revise los números."}
        await registrar(request, "garita_codigo_numerico", user_id=str(guardia["id"]),
                        cedula=guardia["cedula"], detalle={"codigo": numerico[:2] + "••••" + numerico[-2:]})
        lectura.codigo = qr_hash

    try:
        codigo = uuid.UUID(lectura.codigo)
    except ValueError:
        await registrar(request, "garita_qr_ilegible", user_id=str(guardia["id"]),
                        cedula=guardia["cedula"], detalle={"leido": lectura.codigo[:80]})
        await _registrar_acceso(request, guardia, autorizado=False,
                                observacion="Código ilegible", cedula=None)
        return {"autorizado": False, "motivo": "El código no es válido. Pida el QR del sistema."}

    solicitud = await obtener_uno(
        """
        select r.id, r.folio, r.estado, r.fecha_inicio, r.fecha_fin, r.hora_inicio, r.hora_fin,
               r.qr_expira_en, r.qr_usado_en, r.tipo, r.retorno_en,
               u.id as user_id, u.cedula, u.nombre, u.cargo, u.departamento, u.telefono,
               pt.nombre as categoria,
               j.nombre as autorizo_jefe, h.nombre as autorizo_rrhh
        from requests r
        join users u on u.id = r.user_id
        left join users j on j.id = r.jefe_aprobado_por
        left join users h on h.id = r.rrhh_aprobado_por
        left join permission_types pt on pt.id = r.permission_type_id
        where r.qr_hash = %s
        """,
        (codigo,),
    )

    if solicitud is None:
        await _registrar_acceso(request, guardia, autorizado=False,
                                observacion="Código no encontrado", cedula=None)
        return {"autorizado": False, "motivo": "Este código no corresponde a ninguna autorización."}

    base = {
        "folio": solicitud["folio"],
        "nombre": solicitud["nombre"],
        "cedula": solicitud["cedula"],
        "cargo": solicitud["cargo"],
        "departamento": solicitud["departamento"],
        "tipo": "Vacaciones" if solicitud["tipo"] == "vacacion" else (solicitud["categoria"] or "Permiso"),
        "desde": solicitud["fecha_inicio"],
        "hasta": solicitud["fecha_fin"],
        "hora_inicio": str(solicitud["hora_inicio"])[:5] if solicitud["hora_inicio"] else None,
        "hora_fin": str(solicitud["hora_fin"])[:5] if solicitud["hora_fin"] else None,
        "autorizo_jefe": solicitud["autorizo_jefe"],
        "autorizo_rrhh": solicitud["autorizo_rrhh"],
    }

    # Motivos de denegación, del más grave al más leve
    motivo = None
    if solicitud["estado"] == "cancelado":
        motivo = "Esta autorización fue anulada."
    elif solicitud["estado"] != "aprobado":
        motivo = "Esta solicitud aún no está aprobada."
    elif not (solicitud["fecha_inicio"] <= hoy <= solicitud["fecha_fin"]):
        motivo = (f"Fuera de fecha: la autorización rige del "
                  f"{solicitud['fecha_inicio']:%d/%m/%Y} al {solicitud['fecha_fin']:%d/%m/%Y}.")

    if motivo:
        await _registrar_acceso(request, guardia, autorizado=False, observacion=motivo,
                                cedula=solicitud["cedula"], user_id=str(solicitud["user_id"]),
                                request_id=str(solicitud["id"]))
        return {"autorizado": False, "motivo": motivo, **base}

    # El mismo código leído por segunda vez es el REGRESO, no otra salida.
    #
    # Antes, quien volvía y pasaba su código quedaba anotado como si saliera de
    # nuevo: de un permiso de 12:00 a 15:00 había dos salidas y ningún retorno,
    # y nadie podía saber si la persona volvió a las 15:00 o a las 18:00. El
    # guardia no tiene que aprender nada nuevo: pasa el código igual que antes.
    ya_salio = await obtener_uno(
        """select 1 as x from access_logs
            where request_id = %s and tipo_acceso = 'salida_empleado' and autorizado
            limit 1""",
        (solicitud["id"],),
    )
    if ya_salio and solicitud["retorno_en"] is None:
        from ..reglas import garita as reglas_garita
        r = para_json(await reglas_garita.registrar_retorno(
            solicitud["id"], guardia["id"], ip_del_cliente(request),
            (request.headers.get("user-agent") or "")[:500], miembro_id=_turno(guardia)))
        await registrar(request, "garita_retorno_registrado", user_id=str(guardia["id"]),
                        cedula=guardia["cedula"], entidad="requests",
                        entidad_id=str(solicitud["id"]),
                        detalle={"empleado": solicitud["nombre"], "folio": solicitud["folio"],
                                 "exceso_minutos": r.get("exceso_minutos"),
                                 "exceso_dias": r.get("exceso_dias")})
        return {
            "autorizado": True,
            "movimiento": "retorno",
            "motivo": _texto_retorno(r),
            "retorno": r,
            **base,
        }

    if ya_salio and solicitud["retorno_en"] is not None:
        return {
            "autorizado": True,
            "movimiento": "ya_completo",
            "motivo": "Esta autorización ya tiene su salida y su regreso registrados.",
            **base,
        }

    # Primera lectura: se registra la salida y se cuenta el uso del código
    async with transaccion():
        await ejecutar(
            """UPDATE requests
                  SET qr_usos = qr_usos + 1, qr_usado_en = COALESCE(qr_usado_en, NOW(6))
                WHERE id = %s""",
            (solicitud["id"],),
        )
        await ejecutar(
            """INSERT INTO access_logs
                 (user_id, cedula, request_id, tipo_acceso, autorizado, guardia_id, miembro_garita_id,
                  ip, user_agent)
               VALUES (%s, %s, %s, 'salida_empleado', TRUE, %s, %s, %s, %s)""",
            (solicitud["user_id"], solicitud["cedula"], solicitud["id"], guardia["id"], _turno(guardia),
             ip_del_cliente(request), (request.headers.get("user-agent") or "")[:500]),
        )

    await registrar(request, "garita_salida_autorizada", user_id=str(guardia["id"]),
                    cedula=guardia["cedula"], entidad="requests", entidad_id=str(solicitud["id"]),
                    detalle={"empleado": solicitud["nombre"], "folio": solicitud["folio"]})

    return {
        "autorizado": True,
        "movimiento": "salida",
        "motivo": "Salida autorizada.",
        "ya_usado_antes": solicitud["qr_usado_en"] is not None,
        **base,
    }


def _texto_retorno(r: dict) -> str:
    """Lo que el guardia necesita leer de un vistazo, sin hacer cuentas."""
    if r.get("a_tiempo"):
        return "Regreso registrado. Volvió dentro de lo autorizado."

    minutos = r.get("exceso_minutos")
    if minutos is not None and minutos > 0:
        horas, resto = divmod(int(minutos), 60)
        if horas and resto:
            atraso = f"{horas} h {resto} min"
        elif horas:
            atraso = f"{horas} h"
        else:
            atraso = f"{resto} min"
        return f"Regreso registrado. Volvió {atraso} después de la hora autorizada."

    dias = r.get("exceso_dias") or 0
    if dias > 0:
        return (f"Regreso registrado. Volvió {dias} día(s) después de lo autorizado.")
    return "Regreso registrado."


async def _registrar_acceso(request: Request, guardia: dict, *, autorizado: bool,
                            observacion: str, cedula: str | None,
                            user_id: str | None = None, request_id: str | None = None) -> None:
    await ejecutar(
        """
        insert into access_logs
            (user_id, cedula, request_id, tipo_acceso, autorizado, observacion,
             guardia_id, miembro_garita_id, ip, user_agent)
        values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (user_id, cedula, request_id,
         "salida_empleado" if autorizado else "acceso_denegado",
         autorizado, observacion, guardia["id"], _turno(guardia),
         ip_del_cliente(request), (request.headers.get("user-agent") or "")[:500]),
    )


# ------------------------------------------------------------ panel del día
@router.get("/hoy")
async def personal_de_hoy(guardia: Guardia) -> dict:
    """Quién tiene autorización vigente y quién la tiene en trámite."""
    filas = await obtener_todos(
        """
        select r.id, r.folio, r.estado, r.tipo, pt.nombre as categoria,
               r.fecha_inicio, r.fecha_fin, r.hora_inicio, r.hora_fin, r.qr_usado_en,
               u.cedula, u.nombre, u.departamento, u.cargo
        from requests r
        join users u on u.id = r.user_id
        left join permission_types pt on pt.id = r.permission_type_id
        where r.estado in ('aprobado', 'pendiente_jefe', 'pendiente_rrhh', 'pendiente_anulacion')
          and current_date() between r.fecha_inicio and r.fecha_fin
        order by r.estado, u.nombre
        """
    )
    normalizadas = [
        {**f, "id": str(f["id"]),
         "hora_inicio": str(f["hora_inicio"])[:5] if f["hora_inicio"] else None,
         "hora_fin": str(f["hora_fin"])[:5] if f["hora_fin"] else None}
        for f in filas
    ]
    # En qué punto va cada uno. La pregunta que se hace un guardia a las
    # cuatro de la tarde no es «¿quién tiene permiso?» sino «¿quién está
    # fuera y ya debería haber vuelto?», y eso no se puede responder mirando
    # una lista de autorizaciones.
    panel = await obtener_todos(
        """select request_id, folio, cedula, nombre, cargo, departamento,
                  tipo, categoria, hora_inicio, hora_fin,
                  salio_en, retorno_en, retorno_exceso_minutos,
                  debe_volver_hoy, se_espera_a_las, situacion, minutos_de_atraso
             from v_garita_hoy
            order by case situacion
                       when 'fuera_atrasado' then 0
                       when 'fuera'          then 1
                       when 'sin_salir'      then 2
                       when 'no_vuelve_hoy'  then 3
                       else 4 end,
                     minutos_de_atraso is null, minutos_de_atraso desc, nombre"""
    )
    movimientos = [
        {**f, "request_id": str(f["request_id"]),
         "hora_inicio": str(f["hora_inicio"])[:5] if f["hora_inicio"] else None,
         "hora_fin": str(f["hora_fin"])[:5] if f["hora_fin"] else None,
         "minutos_de_atraso": int(f["minutos_de_atraso"])
                              if f["minutos_de_atraso"] is not None else None}
        for f in panel
    ]
    cuenta: dict[str, int] = {}
    for m in movimientos:
        cuenta[m["situacion"]] = cuenta.get(m["situacion"], 0) + 1

    return {
        "aprobadas": [f for f in normalizadas if f["estado"] == "aprobado"],
        "en_tramite": [f for f in normalizadas if f["estado"] != "aprobado"],
        "movimientos": movimientos,
        "cuenta": cuenta,
        "atrasados": cuenta.get("fuera_atrasado", 0),
    }


@router.get("/accesos")
async def accesos_recientes(guardia: Guardia, limite: int = 40) -> list[dict]:
    return await obtener_todos(
        """
        select a.id, a.tipo_acceso, a.autorizado, a.observacion, a.created_at,
               coalesce(u.nombre, v.nombre) as persona,
               coalesce(a.cedula, u.cedula, v.cedula) as cedula,
               g.nombre as guardia
        from access_logs a
        left join users u on u.id = a.user_id
        left join visitors v on v.id = a.visitor_id
        left join users g on g.id = a.guardia_id
        order by a.created_at desc
        limit %s
        """,
        (min(limite, 200),),
    )


# ---------------------------------------------------------------- visitantes
@router.post("/visitantes", status_code=status.HTTP_201_CREATED)
async def registrar_visitante(datos: NuevoVisitante, request: Request, guardia: Guardia) -> dict:
    try:
        async with transaccion():
            nuevo = nuevo_id()
            await ejecutar(
                """INSERT INTO visitors
                     (id, cedula, nombre, empresa, telefono, motivo_visita,
                      a_quien_visita, a_quien_visita_texto, registrado_por, tipo_visita, placa)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                (nuevo, datos.cedula, datos.nombre.strip(), (datos.empresa or "").strip() or None, datos.telefono,
                 datos.motivo_visita.strip(), datos.a_quien_visita,
                 datos.a_quien_visita_texto, guardia["id"], datos.tipo_visita, datos.placa),
            )
            visitante = await obtener_uno("SELECT id, nombre, ingreso_en FROM visitors WHERE id = %s",
                                          (nuevo,))
            await ejecutar(
                """INSERT INTO access_logs
                     (visitor_id, cedula, tipo_acceso, autorizado, guardia_id, miembro_garita_id, ip, user_agent)
                   VALUES (%s, %s, 'ingreso_visita', TRUE, %s, %s, %s, %s)""",
                (visitante["id"], datos.cedula, guardia["id"], _turno(guardia),
                 ip_del_cliente(request), (request.headers.get("user-agent") or "")[:500]),
            )
    except Exception as exc:  # noqa: BLE001
        raise traducir(exc) from exc

    await registrar(request, "garita_ingreso_visita", user_id=str(guardia["id"]),
                    cedula=guardia["cedula"], entidad="visitors", entidad_id=str(visitante["id"]),
                    detalle={"visitante": datos.nombre, "cedula": datos.cedula, "empresa": datos.empresa,
                             "tipo": datos.tipo_visita, "placa": datos.placa})

    return {"id": str(visitante["id"]), "nombre": visitante["nombre"],
            "ingreso_en": visitante["ingreso_en"],
            "mensaje": f"Ingreso registrado: {visitante['nombre']}."}


@router.get("/visitantes/dentro")
async def visitantes_dentro(guardia: Guardia) -> list[dict]:
    return await obtener_todos(
        """
        select v.id, v.cedula, v.nombre, v.empresa, v.motivo_visita, v.telefono,
               coalesce(u.nombre, v.a_quien_visita_texto) as visita_a, v.ingreso_en,
               v.tipo_visita, v.placa
        from visitors v
        left join users u on u.id = v.a_quien_visita
        where v.salida_en is null
        order by v.ingreso_en desc
        """
    )


@router.get("/visitantes/conocido")
async def visitante_conocido(guardia: Guardia, cedula: str) -> dict:
    """Quien ya vino antes (el courier de todos los días): sus datos de la
    última visita, para no volver a escribirlos."""
    ced = normalizar_cedula(cedula)
    fila = await obtener_uno(
        """SELECT nombre, empresa, telefono, tipo_visita, placa, motivo_visita, ingreso_en
             FROM visitors WHERE cedula = %s ORDER BY ingreso_en DESC LIMIT 1""", (ced,))
    return {"conocido": bool(fila), **({k: fila[k] for k in fila} if fila else {})}


@router.get("/visitantes/empresas")
async def empresas_frecuentes(guardia: Guardia) -> list[str]:
    """Las empresas que más vienen (couriers, clientes, proveedores), para
    elegirlas en vez de escribirlas."""
    filas = await obtener_todos(
        """SELECT empresa FROM visitors
            WHERE empresa IS NOT NULL AND empresa <> '' AND ingreso_en > NOW(6) - INTERVAL 365 DAY
            GROUP BY empresa ORDER BY COUNT(*) DESC, empresa LIMIT 40""")
    return [f["empresa"] for f in filas]


@router.post("/visitantes/{visitante_id}/salida")
async def registrar_salida(visitante_id: uuid.UUID, request: Request, guardia: Guardia) -> dict:
    async with transaccion():
        salidos = await ejecutar(
            "UPDATE visitors SET salida_en = NOW(6) WHERE id = %s AND salida_en IS NULL",
            (visitante_id,),
        )
        visitante = (await obtener_uno(
            "SELECT id, nombre, cedula, ingreso_en, salida_en FROM visitors WHERE id = %s",
            (visitante_id,)) if salidos else None)
        if visitante is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"mensaje": "No hay un visitante con esa ficha todavía dentro."},
            )
        await ejecutar(
            """INSERT INTO access_logs
                 (visitor_id, cedula, tipo_acceso, autorizado, guardia_id, miembro_garita_id, ip, user_agent)
               VALUES (%s, %s, 'salida_visita', TRUE, %s, %s, %s, %s)""",
            (visitante["id"], visitante["cedula"], guardia["id"], _turno(guardia),
             ip_del_cliente(request), (request.headers.get("user-agent") or "")[:500]),
        )

    await registrar(request, "garita_salida_visita", user_id=str(guardia["id"]),
                    cedula=guardia["cedula"], entidad="visitors", entidad_id=str(visitante_id))

    minutos = int((visitante["salida_en"] - visitante["ingreso_en"]).total_seconds() // 60)
    return {"id": str(visitante["id"]),
            "mensaje": f"Salida registrada: {visitante['nombre']} ({minutos} min dentro)."}


@router.get("/buscar-anfitrion")
async def buscar_anfitrion(guardia: Guardia, q: str = "") -> list[dict]:
    """A quién visita: se busca por nombre o cédula mientras se escribe."""
    if len(q.strip()) < 2:
        return []
    return await obtener_todos(
        """select id, nombre, cargo, departamento
           from users
           where activo and rol <> 'guardia' and (nombre like %(q)s or cedula like %(c)s)
           order by nombre limit 15""",
        {"q": f"%{q.strip()}%", "c": f"{normalizar_cedula(q)}%"},
    )


# ------------------------------------------------------- guardia de turno
# Una cuenta de garita compartida la usan varios guardias que rotan. Cada uno,
# al empezar su turno, elige su nombre (o se registra una vez, la primera) y
# desde ahí todo lo que registra la garita queda también a su nombre. El
# turno vive en la sesión: al cerrar sesión, o al pulsar «Terminar mi turno»,
# hay que volver a elegir.

class EleccionTurno(BaseModel):
    miembro_id: uuid.UUID


class NuevoMiembro(BaseModel):
    nombre: str = Field(..., min_length=5, max_length=120)
    cedula: str | None = Field(None, max_length=13)


def _nombre_propio(texto: str) -> str:
    return " ".join(p.capitalize() for p in " ".join((texto or "").split()).split(" "))


async def _miembros(cuenta_id: str) -> list[dict]:
    filas = await obtener_todos(
        """SELECT id, nombre, ultimo_turno_en FROM miembros_garita
            WHERE cuenta_id = %s AND activo ORDER BY ultimo_turno_en IS NULL, ultimo_turno_en DESC, nombre""",
        (cuenta_id,))
    return [{**f, "id": str(f["id"])} for f in filas]


@router.get("/turno")
async def turno(guardia: Guardia) -> dict:
    if not guardia.get("cuenta_compartida"):
        return {"compartida": False, "miembro": None, "miembros": []}
    return {"compartida": True, "cuenta": guardia["nombre"], "miembro": guardia.get("miembro"),
            "miembros": await _miembros(str(guardia["id"]))}


async def _empezar_turno(request: Request, guardia: dict, miembro: dict) -> dict:
    await ejecutar("UPDATE sesiones SET miembro_garita_id = %s WHERE id = %s AND user_id = %s",
                   (miembro["id"], guardia.get("sid"), str(guardia["id"])))
    await ejecutar("UPDATE miembros_garita SET ultimo_turno_en = NOW(6) WHERE id = %s", (miembro["id"],))
    request.state.miembro_garita = {"id": str(miembro["id"]), "nombre": miembro["nombre"]}
    await registrar(request, "garita_turno_iniciado", user_id=str(guardia["id"]), cedula=guardia["cedula"],
                    entidad="miembros_garita", entidad_id=str(miembro["id"]),
                    detalle={"guardia_de_turno": miembro["nombre"]})
    return {"miembro": {"id": str(miembro["id"]), "nombre": miembro["nombre"]},
            "mensaje": f"Turno de {miembro['nombre']}. Lo que registre queda a su nombre."}


@router.post("/turno")
async def elegir_turno(datos: EleccionTurno, request: Request, guardia: Guardia) -> dict:
    if not guardia.get("cuenta_compartida"):
        raise HTTPException(status_code=409, detail={"mensaje": "Esta cuenta es personal: no hay turnos que elegir."})
    miembro = await obtener_uno(
        "SELECT id, nombre FROM miembros_garita WHERE id = %s AND cuenta_id = %s AND activo",
        (str(datos.miembro_id), str(guardia["id"])))
    if miembro is None:
        raise HTTPException(status_code=404, detail={"mensaje": "Ese guardia no está en la lista de esta garita."})
    return await _empezar_turno(request, guardia, miembro)


@router.post("/miembros", status_code=status.HTTP_201_CREATED)
async def nuevo_miembro(datos: NuevoMiembro, request: Request, guardia: Guardia) -> dict:
    """La primera vez: el guardia escribe su nombre (y, si quiere, su cédula).
    Las siguientes veces solo lo elige de la lista."""
    if not guardia.get("cuenta_compartida"):
        raise HTTPException(status_code=409, detail={"mensaje": "Esta cuenta es personal: no hay turnos que elegir."})
    nombre = _nombre_propio(datos.nombre)
    if len(nombre.split(" ")) < 2:
        raise HTTPException(status_code=422, detail={"mensaje": "Escriba nombre y apellido."})
    cedula = normalizar_cedula(datos.cedula) if datos.cedula else None
    if cedula and not es_cedula_valida(cedula):
        raise HTTPException(status_code=422, detail={"mensaje": "Esa cédula no es válida. Revísela o déjela vacía."})
    ya = await obtener_uno(
        "SELECT id, nombre, activo FROM miembros_garita WHERE cuenta_id = %s AND (nombre = %s OR cedula = %s)",
        (str(guardia["id"]), nombre, cedula))
    if ya:
        if not ya["activo"]:
            raise HTTPException(status_code=409, detail={
                "mensaje": f"{ya['nombre']} fue dado de baja en esta garita. Pida a Talento Humano que lo habilite."})
        raise HTTPException(status_code=409, detail={
            "mensaje": f"{ya['nombre']} ya está en la lista: elíjalo ahí."})
    nuevo = nuevo_id()
    await ejecutar(
        "INSERT INTO miembros_garita (id, cuenta_id, nombre, cedula, registrado_desde) VALUES (%s, %s, %s, %s, 'garita')",
        (nuevo, str(guardia["id"]), nombre, cedula))
    await registrar(request, "garita_miembro_registrado", user_id=str(guardia["id"]), cedula=guardia["cedula"],
                    entidad="miembros_garita", entidad_id=str(nuevo), detalle={"nombre": nombre, "cedula": cedula})
    return await _empezar_turno(request, guardia, {"id": nuevo, "nombre": nombre})


@router.delete("/turno")
async def terminar_turno(request: Request, guardia: Guardia) -> dict:
    """Al entregar la garita: el siguiente guardia elige su nombre."""
    if guardia.get("miembro"):
        await registrar(request, "garita_turno_terminado", user_id=str(guardia["id"]), cedula=guardia["cedula"],
                        entidad="miembros_garita", entidad_id=guardia["miembro"]["id"])
    await ejecutar("UPDATE sesiones SET miembro_garita_id = NULL WHERE id = %s AND user_id = %s",
                   (guardia.get("sid"), str(guardia["id"])))
    return {"mensaje": "Turno terminado. El siguiente guardia elige su nombre para empezar."}

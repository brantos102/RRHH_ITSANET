"""Flujo de aprobación: jefe inmediato, luego Talento Humano, luego QR.

Dos caminos hacia la misma decisión:
  * el panel, para quien ya inició sesión;
  * el enlace del correo, para decidir sin entrar al sistema.

El enlace lleva un UUID aleatorio y **no aprueba por sí solo**: abre una
página que muestra la solicitud y exige confirmar. Un GET nunca cambia
estado — un antivirus corporativo que siga los enlaces de un correo no
puede aprobar vacaciones.
"""
from __future__ import annotations

import logging
import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field

from .. import notificaciones, qr
from ..audit import registrar
from ..config import get_settings
from ..db import booleanos, ejecutar, obtener_todos, obtener_uno, transaccion
from ..deps import exigir_rol, usuario_actual
from ..errores import traducir
from ..reglas import codigo_salida
from ..reglas import papeles as reglas_papeles
from ..reglas import personal
from ..reglas import solicitudes as reglas_solicitudes

log = logging.getLogger("rrhh.aprobaciones")
router = APIRouter(tags=["Aprobaciones"])

SQL_SOLICITUD = """
    select r.id, r.folio, r.tipo, r.estado, r.fecha_inicio, r.fecha_fin, r.hora_inicio, r.hora_fin,
           r.dias_solicitados, r.horas_solicitadas, r.descripcion, r.justificacion,
           r.es_adelanto, r.saldo_al_solicitar, r.fines_semana, r.created_at,
           r.jefe_id, r.jefe_token, r.rrhh_token, r.qr_hash, r.motivo_rechazo,
           r.ruta_aprobacion, r.bloque_menor_justificado, r.reemplazo_id, r.region,
           rp.nombre as reemplazo, r.reemplazo_asignado_por, r.reemplazo_confirmado_en,
           r.user_id, u.nombre as empleado, u.cedula, u.email, u.departamento, u.cargo,
           u.dias_vacaciones as saldo_actual,
           pt.nombre as categoria, pt.requiere_adjunto,
           j.nombre as jefe_nombre,
           (select count(*) from request_attachments a where a.request_id = r.id) as adjuntos
    from requests r
    join users u on u.id = r.user_id
    left join users j on j.id = r.jefe_id
    left join permission_types pt on pt.id = r.permission_type_id
    left join users rp on rp.id = r.reemplazo_id
    where r.id = %s
"""


class Decision(BaseModel):
    accion: Literal["aprobar", "rechazar"]
    motivo: str | None = Field(None, max_length=300)
    # Quién cubre el puesto. Lo decide el jefe al aprobar, no el solicitante:
    # es quien conoce la carga del equipo y quién puede asumirla. Se ignora
    # si lo envía cualquier otro rol.
    reemplazo_id: uuid.UUID | None = None


# --------------------------------------------------------------- utilidades
def _estado_esperado(rol: str) -> str:
    return "pendiente_jefe" if rol == "jefe" else "pendiente_rrhh"


def _siguiente_estado(rol: str, ruta: str) -> str:
    """A dónde pasa la solicitud cuando este rol aprueba.

    La ruta estándar es jefe → Talento Humano. Una vacación por debajo del
    bloque mínimo invierte el orden: quien autoriza apartarse de la política
    es Talento Humano, y recién entonces el jefe evalúa la cobertura del
    puesto. En ambas rutas aprueba el segundo y queda aprobada.
    """
    if ruta == "rrhh_primero":
        return "pendiente_jefe" if rol != "jefe" else "aprobado"
    return "pendiente_rrhh" if rol == "jefe" else "aprobado"


def _publico(solicitud: dict) -> dict:
    """Lo que ve quien aprueba. Sin tokens ni identificadores internos."""
    return {
        "id": str(solicitud["id"]),
        "folio": solicitud["folio"],
        "empleado": solicitud["empleado"],
        "reemplazo": solicitud["reemplazo"],
        "reemplazo_asignado_por": solicitud["reemplazo_asignado_por"],
        "reemplazo_confirmado": solicitud["reemplazo_confirmado_en"] is not None,
        "cedula": solicitud["cedula"],
        "cargo": solicitud["cargo"],
        "departamento": solicitud["departamento"],
        "tipo": solicitud["tipo"],
        "categoria": solicitud["categoria"],
        "estado": solicitud["estado"],
        "fecha_inicio": solicitud["fecha_inicio"],
        "fecha_fin": solicitud["fecha_fin"],
        "hora_inicio": str(solicitud["hora_inicio"])[:5] if solicitud["hora_inicio"] else None,
        "hora_fin": str(solicitud["hora_fin"])[:5] if solicitud["hora_fin"] else None,
        "dias_solicitados": float(solicitud["dias_solicitados"]),
        "horas_solicitadas": float(solicitud["horas_solicitadas"]) if solicitud["horas_solicitadas"] else None,
        "descripcion": solicitud["descripcion"],
        "justificacion": solicitud["justificacion"],
        "es_adelanto": solicitud["es_adelanto"],
        "saldo_al_solicitar": float(solicitud["saldo_al_solicitar"]),
        "saldo_actual": float(solicitud["saldo_actual"]),
        "fines_semana": solicitud["fines_semana"],
        "adjuntos": solicitud["adjuntos"],
        "jefe_nombre": solicitud["jefe_nombre"],
        "created_at": solicitud["created_at"],
        "motivo_rechazo": solicitud["motivo_rechazo"],
    }


def _reemplazo_al_aprobar(solicitud: dict, decision: Decision,
                          decidido_por: str | None) -> tuple[str, dict, bool]:
    """Qué hacer con el reemplazo al aprobar: (SQL extra, parámetros, avisar al jefe).

    El reemplazo lo elige el jefe inmediato: sabe si esa persona ya tiene
    otras tareas. Talento Humano lo confirma para el registro, no lo cambia.
    Si nadie eligió, Talento Humano puede asignar a alguien, y entonces se le
    pide al jefe que lo confirme o lo cambie.
    """
    if decision.accion != "aprobar":
        return "", {}, False
    actual = solicitud.get("reemplazo_id")
    asignado = solicitud.get("reemplazo_asignado_por")
    nuevo = decision.reemplazo_id
    tiene_jefe = solicitud.get("jefe_id") is not None
    es_el_jefe = tiene_jefe and decidido_por is not None and str(solicitud["jefe_id"]) == str(decidido_por)

    fijar = """, reemplazo_id = %(r_id)s, reemplazo_asignado_por = %(r_por)s,
               reemplazo_confirmado_en = IF(%(r_confirmado)s, NOW(6), NULL),
               reemplazo_confirmado_por = IF(%(r_confirmado)s, %(r_quien)s, NULL)"""
    confirmar = ", reemplazo_confirmado_en = NOW(6), reemplazo_confirmado_por = %(r_quien)s"

    if es_el_jefe:
        if nuevo is not None:
            return fijar, {"r_id": nuevo, "r_por": "jefe", "r_confirmado": True,
                           "r_quien": decidido_por}, False
        if actual is not None and asignado == "rrhh" and solicitud.get("reemplazo_confirmado_en") is None:
            # Aprobar viendo el reemplazo que puso Talento Humano es confirmarlo.
            return confirmar, {"r_quien": decidido_por}, False
        return "", {}, False

    # Talento Humano (o administración), o quien decide por un jefe que no hay.
    if nuevo is None or (actual is not None and str(actual) == str(nuevo)):
        return "", {}, False
    if actual is not None and asignado == "jefe":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"mensaje": f"El reemplazo lo eligió el jefe inmediato ({solicitud.get('reemplazo')}). "
                               "Talento Humano lo confirma para el registro, no lo cambia: si hace "
                               "falta otra persona, coordínelo con el jefe."},
        )
    # Sin jefe no hay a quién pedir confirmación: queda confirmado por quien decide.
    return fijar, {"r_id": nuevo, "r_por": "rrhh", "r_confirmado": not tiene_jefe,
                   "r_quien": decidido_por}, tiene_jefe


async def _aplicar(solicitud: dict, rol: str, decision: Decision,
                   decidido_por: str | None, tareas: BackgroundTasks) -> dict:
    """Cambia el estado y encola los correos del paso siguiente."""
    if decision.accion == "rechazar" and not (decision.motivo or "").strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"mensaje": "Indique el motivo del rechazo: el empleado debe saber por qué."},
        )

    if decision.reemplazo_id and str(decision.reemplazo_id) == str(solicitud["user_id"]):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"mensaje": "Nadie puede cubrirse a sí mismo."},
        )

    ruta = solicitud.get("ruta_aprobacion") or "estandar"
    nuevo = _siguiente_estado(rol, ruta) if decision.accion == "aprobar" else "rechazado"
    columna_quien = "jefe_aprobado_por" if rol == "jefe" else "rrhh_aprobado_por"
    reemplazo_sql, reemplazo_params, avisar_al_jefe = _reemplazo_al_aprobar(solicitud, decision, decidido_por)

    try:
        if decision.accion == "aprobar":
            cambiadas = await ejecutar(
                f"""
                update requests
                   set estado = %(estado)s, {columna_quien} = %(quien)s {reemplazo_sql}
                 where id = %(id)s and estado = %(esperado)s
                """,
                {"estado": nuevo, "quien": decidido_por, "id": solicitud["id"],
                 "esperado": _estado_esperado(rol), **reemplazo_params},
            )
        else:
            cambiadas = await ejecutar(
                """
                update requests
                   set estado = 'rechazado', rechazado_por = %(quien)s, motivo_rechazo = %(motivo)s
                 where id = %(id)s and estado = %(esperado)s
                """,
                {"quien": decidido_por, "motivo": decision.motivo.strip(),
                 "id": solicitud["id"], "esperado": _estado_esperado(rol)},
            )
    except Exception as exc:  # noqa: BLE001
        raise traducir(exc) from exc

    # Sin RETURNING en MySQL: ninguna fila tocada = el estado ya no era el
    # esperado. Si se tocó, se lee cómo quedó (el disparador emite el QR).
    actualizada = None
    if cambiadas:
        actualizada = await obtener_uno("SELECT id, estado, qr_hash FROM requests WHERE id = %s",
                                        (solicitud["id"],))
    if actualizada is None:
        # Otra persona decidió entre que se cargó la página y se pulsó el botón
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"mensaje": "Esta solicitud ya fue resuelta por otra persona."},
        )

    completa = await obtener_uno(SQL_SOLICITUD, (solicitud["id"],))
    empleado = {"email": completa["email"], "nombre": completa["empleado"]}
    quien = (await obtener_uno("select nombre from users where id = %s", (decidido_por,)) or {}).get(
        "nombre", "Talento Humano"
    )

    if avisar_al_jefe:
        jefe = await obtener_uno("select email, nombre from users where id = %s and activo and email is not null",
                                 (completa["jefe_id"],))
        if jefe:
            tareas.add_task(notificaciones.avisar_reemplazo_por_confirmar, jefe, completa, quien)

    if actualizada["estado"] == "pendiente_rrhh":
        # Al grupo de la región, no a un buzón concreto: si alguien está de
        # vacaciones, la solicitud igual se resuelve.
        personal_rrhh = [{"email": d["email"], "nombre": d["nombre"]}
                         for d in await personal.rrhh_de_region(completa.get("region") or "sierra")]
        adjuntos = await _documentos_para_rrhh(completa) if completa["tipo"] == "vacacion" else []
        tareas.add_task(notificaciones.avisar_a_rrhh, personal_rrhh, completa, quien, adjuntos)

    elif actualizada["estado"] == "pendiente_jefe":
        # Solo ocurre en la ruta invertida: Talento Humano ya autorizó la
        # excepción y ahora el jefe decide si puede cubrir el puesto.
        jefe = await obtener_uno(
            "select email, nombre from users where id = %s and activo",
            (completa["jefe_id"],),
        )
        if jefe:
            tareas.add_task(notificaciones.avisar_al_jefe, jefe, completa)

    elif actualizada["estado"] == "aprobado":
        sede = None
        if completa["tipo"] == "vacacion":
            sede = await _avisar_que_firme(completa)
        tareas.add_task(notificaciones.avisar_aprobacion, empleado, completa, sede)

    elif actualizada["estado"] == "rechazado":
        tareas.add_task(notificaciones.avisar_rechazo, empleado, completa, quien, decision.motivo.strip())

    return {
        "id": str(actualizada["id"]),
        "estado": actualizada["estado"],
        "qr_emitido": actualizada["qr_hash"] is not None,
        "mensaje": {
            "pendiente_rrhh": "Aprobada. Pasó a Talento Humano.",
            "pendiente_jefe": "Excepción autorizada. Pasó al jefe inmediato para que confirme la cobertura.",
            "aprobado": "Aprobada. Se emitió el código QR y se avisó al empleado.",
            "rechazado": "Solicitud rechazada. Se avisó al empleado.",
        }[actualizada["estado"]],
    }


async def _documentos_para_rrhh(solicitud: dict) -> list[tuple[str, bytes, str]]:
    """La solicitud y la constancia de goce, en PDF, para el correo a Talento
    Humano cuando el jefe ya aprobó: las imprime, las firma, y el colaborador
    solo tiene que acercarse a firmar.

    Un fallo aquí no detiene la aprobación: el aviso sale igual, sin adjuntos,
    y los documentos siguen disponibles en el sistema.
    """
    from ..documentos import armar, nombre_archivo
    try:
        sol = await reglas_papeles.informe_solicitud_asegurar(str(solicitud["id"]))
        traz = await reglas_papeles.informe_trazabilidad_asegurar(str(solicitud["user_id"]))
        firmante = await reglas_papeles.firmante_por_defecto(solicitud["user_id"])
        return [(nombre_archivo(i), armar(i, firmante), "application/pdf") for i in (sol, traz)]
    except Exception:  # noqa: BLE001
        log.exception("No se pudieron preparar los documentos de la solicitud %s",
                      solicitud.get("folio"))
        return []


async def _avisar_que_firme(solicitud: dict) -> str | None:
    """Aprobada por Talento Humano: el colaborador tiene que acercarse a firmar
    para concluir. Queda como aviso dentro del sistema; el correo lo dice también."""
    fila = await obtener_uno("SELECT sede FROM regiones WHERE codigo = %s",
                             (solicitud.get("region") or "sierra",))
    sede = (fila or {}).get("sede")
    try:
        await reglas_papeles.informe_solicitud_asegurar(str(solicitud["id"]))
        await ejecutar(
            """INSERT INTO notifications (user_id, tipo, severidad, titulo, mensaje,
                                          entidad, entidad_id, clave_dedupe, accion_url)
               VALUES (%s, 'documento_faltante', 'advertencia', %s, %s, 'requests', %s, %s,
                       'dashboard.html#papeles')
               ON DUPLICATE KEY UPDATE clave_dedupe = clave_dedupe""",
            (str(solicitud["user_id"]), "Acérquese a firmar sus vacaciones",
             f"Su solicitud N.º {solicitud['folio']} fue aprobada. Acérquese a Talento Humano"
             + (f" de {sede}" if sede else "") + " a firmar la solicitud y la constancia para "
             "concluir el proceso.", str(solicitud["id"]), f"firmar-{solicitud['id']}"))
    except Exception:  # noqa: BLE001
        log.exception("No se pudo dejar el aviso de firma de la solicitud %s", solicitud.get("folio"))
    return sede


# ------------------------------------------------- camino 1: con sesión
@router.get("/aprobaciones/pendientes")
async def pendientes(usuario: Annotated[dict, Depends(usuario_actual)]) -> list[dict]:
    """Lo que le toca decidir a quien consulta, según su rol."""
    if usuario["rol"] == "jefe":
        filtro, parametros = "r.jefe_id = %s and r.estado = 'pendiente_jefe'", (usuario["id"],)
    elif usuario["rol"] == "rrhh":
        # Talento Humano resuelve lo de SU región: quien atiende a la gente de
        # Quito tiene sus papeles a mano y la conoce. Cualquier miembro de esa
        # región puede decidir, así que nadie espera a una persona concreta.
        # Y también hace de jefe de su propio equipo: sin esto, una excepción
        # devuelta por la ruta invertida a un jefe con rol rrhh se quedaba sin
        # nadie que la viera.
        #
        # Y LO HUÉRFANO. Quien no tiene jefe asignado —quince de las 351
        # personas de la planilla— generaba una solicitud en `pendiente_jefe`
        # con `jefe_id` nulo. La bandeja del jefe filtra por `jefe_id = <el
        # mío>` y nulo no es nadie; esta filtraba por `pendiente_rrhh`, que es
        # un paso después. La solicitud existía, el colaborador la veía
        # «pendiente» y no había una sola pantalla desde la que decidirla.
        # Decidirla sí se podía: lo que faltaba era poder encontrarla.
        filtro = """(
            (r.estado = 'pendiente_rrhh' and coalesce(r.region, 'sierra') = %s)
            or (r.estado = 'pendiente_jefe' and r.jefe_id is null
                and coalesce(r.region, 'sierra') = %s)
            or (r.jefe_id = %s and r.estado = 'pendiente_jefe')
        )"""
        region = usuario.get("region") or "sierra"
        parametros = (region, region, usuario["id"])
    elif usuario["rol"] == "admin":
        # Administración ve todas las regiones: es quien cubre los huecos, y
        # el hueco de quien no tiene jefe es justo uno de ellos.
        filtro = """(
            r.estado = 'pendiente_rrhh'
            or (r.estado = 'pendiente_jefe' and r.jefe_id is null)
            or (r.jefe_id = %s and r.estado = 'pendiente_jefe')
        )"""
        parametros = (usuario["id"],)
    else:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"mensaje": "Su perfil no aprueba solicitudes."},
        )

    filas = await obtener_todos(
        f"""
        select r.id, r.folio, r.tipo, r.estado, r.fecha_inicio, r.fecha_fin, r.hora_inicio, r.hora_fin,
               r.dias_solicitados, r.horas_solicitadas, r.descripcion, r.justificacion,
               r.es_adelanto, r.saldo_al_solicitar, r.fines_semana, r.created_at, r.motivo_rechazo,
               r.ruta_aprobacion, r.bloque_menor_justificado, r.reemplazo_id, r.user_id, r.jefe_id,
               r.reemplazo_asignado_por, r.reemplazo_confirmado_en is not null as reemplazo_confirmado,
               r.region,
               (select q.nombre from atenciones a join users q on q.id = a.user_id
                 where a.tipo = 'solicitud' and a.entidad_id = r.id and a.user_id <> %s
                   and a.tomado_en > NOW(6) - INTERVAL 4 HOUR) as en_revision_por,
               u.nombre as empleado, u.cedula, u.departamento, u.cargo, rp.nombre as reemplazo,
               u.dias_vacaciones as saldo_actual,
               pt.nombre as categoria, j.nombre as jefe_nombre,
               -- Decidir por un jefe que NO EXISTE no es lo mismo que decidir
               -- por uno que no contesta, y quien resuelve tiene que poder
               -- distinguirlo antes de firmar.
               r.jefe_id is null as sin_jefe,
               r.respaldo_pedido_en, r.respaldo_pedido_mensaje, r.respaldo_entregado_en,
               jo.nombre as jefe_original, r.jefe_alterno_motivo,
               (select count(*) from request_attachments a where a.request_id = r.id) as adjuntos
        from requests r
        join users u on u.id = r.user_id
        left join users j on j.id = r.jefe_id
        left join permission_types pt on pt.id = r.permission_type_id
        left join users rp on rp.id = r.reemplazo_id
        left join users jo on jo.id = r.jefe_original_id and r.jefe_original_id <> r.jefe_id
        where {filtro} and r.eliminada_en is null
        order by r.created_at
        """,
        (usuario["id"], *parametros),
    )
    return [
        {**f, "id": str(f["id"]), "dias_solicitados": float(f["dias_solicitados"]),
         "saldo_al_solicitar": float(f["saldo_al_solicitar"]),
         "saldo_actual": float(f["saldo_actual"]),
         "hora_inicio": str(f["hora_inicio"])[:5] if f["hora_inicio"] else None,
         "hora_fin": str(f["hora_fin"])[:5] if f["hora_fin"] else None}
        for f in booleanos(filas, "sin_jefe", "reemplazo_confirmado")
    ]


@router.post("/aprobaciones/{solicitud_id}/decidir")
async def decidir(
    solicitud_id: uuid.UUID,
    decision: Decision,
    request: Request,
    tareas: BackgroundTasks,
    usuario: Annotated[dict, Depends(usuario_actual)],
) -> dict:
    solicitud = await obtener_uno(SQL_SOLICITUD, (solicitud_id,))
    if solicitud is None:
        raise HTTPException(status_code=404, detail={"mensaje": "Solicitud no encontrada."})

    # Nadie aprueba su propia solicitud, ni siquiera Talento Humano.
    # Va antes que el resto: es la razón más precisa para negar, y así el
    # mensaje explica lo que realmente ocurre.
    if str(solicitud["user_id"]) == str(usuario["id"]):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"mensaje": "No puede aprobar su propia solicitud."},
        )

    # Quién puede decidir, y en qué estado
    if solicitud["estado"] == "pendiente_jefe":
        rol = "jefe"
        autorizado = str(solicitud["jefe_id"]) == str(usuario["id"]) or usuario["rol"] in ("rrhh", "admin")
    elif solicitud["estado"] == "pendiente_rrhh":
        rol = "rrhh"
        autorizado = usuario["rol"] in ("rrhh", "admin")
    else:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"mensaje": f"Esta solicitud ya está en estado «{solicitud['estado']}»."},
        )

    if not autorizado:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"mensaje": "No le corresponde decidir sobre esta solicitud."},
        )

    resultado = await _aplicar(solicitud, rol, decision, str(usuario["id"]), tareas)

    await registrar(request, f"solicitud_{decision.accion}da_por_{rol}",
                    user_id=str(usuario["id"]), cedula=usuario["cedula"],
                    entidad="requests", entidad_id=str(solicitud_id),
                    detalle={"via": "panel", "motivo": decision.motivo})
    return resultado


# ------------------------------------------- corregir un rechazo por error
DIAS_PARA_CORREGIR = 30


class Correccion(BaseModel):
    motivo: str = Field(..., min_length=10, max_length=300)
    reemplazo_id: uuid.UUID | None = None


def _puede_corregir(r: dict, usuario: dict) -> bool:
    """Quien rechazó, el jefe de la etapa en que se rechazó, o Talento Humano."""
    if usuario["rol"] in ("rrhh", "admin"):
        return True
    if r["rechazado_por"] and str(r["rechazado_por"]) == str(usuario["id"]):
        return True
    return r["rechazado_en_etapa"] == "jefe" and str(r["jefe_id"]) == str(usuario["id"])


@router.get("/aprobaciones/rechazadas")
async def rechazadas_recientes(usuario: Annotated[dict, Depends(usuario_actual)]) -> list[dict]:
    """Lo que esta persona rechazó (o, si es Talento Humano, lo rechazado) en
    los últimos 30 días: para corregir una decisión tomada por error."""
    if usuario["rol"] not in ("jefe", "rrhh", "admin"):
        return []
    filas = await obtener_todos(
        f"""select r.id, r.rechazado_por, r.rechazado_en, r.rechazado_en_etapa, r.jefe_id,
                   q.nombre as rechazado_por_nombre
              from requests r left join users q on q.id = r.rechazado_por
             where r.estado = 'rechazado' and r.eliminada_en is null
               and r.rechazado_en >= now(6) - interval {DIAS_PARA_CORREGIR} day
               and r.user_id <> %s
             order by r.rechazado_en desc limit 100""", (str(usuario["id"]),))
    salida = []
    for f in filas:
        if not _puede_corregir(f, usuario):
            continue
        completa = await obtener_uno(SQL_SOLICITUD, (f["id"],))
        salida.append({**_publico(completa), "rechazado_en": f["rechazado_en"],
                       "rechazado_en_etapa": f["rechazado_en_etapa"],
                       "rechazado_por": f["rechazado_por_nombre"]})
    return salida


@router.post("/aprobaciones/{solicitud_id}/corregir-rechazo")
async def corregir_rechazo(
    solicitud_id: uuid.UUID,
    datos: Correccion,
    request: Request,
    tareas: BackgroundTasks,
    usuario: Annotated[dict, Depends(usuario_actual)],
) -> dict:
    """Corrige un rechazo hecho por error: la solicitud vuelve a la etapa en
    que se rechazó y se aprueba en el mismo paso, con el motivo de la
    corrección en la bitácora. Sigue la ruta normal: si la corrigió el jefe,
    pasa a Talento Humano; si la corrigió Talento Humano, queda aprobada (o
    pasa al jefe, en la ruta invertida)."""
    r = await obtener_uno(
        """select id, user_id, estado, jefe_id, rechazado_por, rechazado_en, rechazado_en_etapa,
                  motivo_rechazo, fecha_inicio, fecha_fin, hora_inicio, hora_fin, folio
             from requests where id = %s""", (str(solicitud_id),))
    if r is None:
        raise HTTPException(status_code=404, detail={"mensaje": "Solicitud no encontrada."})
    if str(r["user_id"]) == str(usuario["id"]):
        raise HTTPException(status_code=403, detail={"mensaje": "No puede decidir sobre su propia solicitud."})
    if r["estado"] != "rechazado":
        raise HTTPException(status_code=409, detail={
            "mensaje": f"Esta solicitud está en estado «{r['estado']}»: solo se corrige un rechazo."})
    if not _puede_corregir(r, usuario):
        raise HTTPException(status_code=403, detail={
            "mensaje": "La corrige quien la rechazó, su jefe inmediato o Talento Humano."})
    if r["rechazado_en"] and (date.today() - r["rechazado_en"].date()).days > DIAS_PARA_CORREGIR:
        raise HTTPException(status_code=409, detail={
            "mensaje": f"El rechazo tiene más de {DIAS_PARA_CORREGIR} días. Pida a la persona que la "
                       "vuelva a solicitar."})
    choque = await reglas_solicitudes.ausencia_solapada(
        r["user_id"], r["fecha_inicio"], r["fecha_fin"], r["hora_inicio"], r["hora_fin"], r["id"])
    if choque is not None:
        raise HTTPException(status_code=409, detail={
            "mensaje": f"Después del rechazo, la persona pidió otra ausencia en esas fechas (solicitud "
                       f"Nº {choque['folio']}). Resuelva primero esa solicitud."})

    etapa = r["rechazado_en_etapa"] or "jefe"
    pendiente = "pendiente_jefe" if etapa == "jefe" else "pendiente_rrhh"
    async with transaccion():
        try:
            await ejecutar("SET @reconsideracion_en_curso = 1")
            await ejecutar(
                """update requests
                      set estado = %s, rechazado_por = null, rechazado_en = null,
                          rechazado_en_etapa = null, motivo_rechazo = null
                    where id = %s and estado = 'rechazado'""", (pendiente, str(solicitud_id)))
        finally:
            await ejecutar("SET @reconsideracion_en_curso = NULL")
        solicitud = await obtener_uno(SQL_SOLICITUD, (str(solicitud_id),))
        resultado = await _aplicar(solicitud, "jefe" if etapa == "jefe" else "rrhh",
                                   Decision(accion="aprobar", reemplazo_id=datos.reemplazo_id),
                                   str(usuario["id"]), tareas)
        if resultado["estado"] != "aprobado":
            await ejecutar(
                """insert into notifications (user_id, tipo, severidad, titulo, mensaje, entidad, entidad_id,
                                              accion_url)
                   values (%s, 'informativo', 'info', %s, %s, 'requests', %s, '/dashboard.html')""",
                (str(r["user_id"]), f"Se corrigió la decisión sobre su solicitud Nº {r['folio']}",
                 "Su solicitud ya no está rechazada: sigue su trámite.", str(solicitud_id)))

    await registrar(request, "rechazo_corregido", user_id=str(usuario["id"]), cedula=usuario["cedula"],
                    entidad="requests", entidad_id=str(solicitud_id),
                    detalle={"motivo": datos.motivo.strip(), "rechazo_anterior": r["motivo_rechazo"],
                             "etapa": etapa, "queda": resultado["estado"]})
    return {**resultado, "mensaje": "Decisión corregida. " + resultado["mensaje"]}


# ------------------------------------- seguimiento de TODAS las solicitudes
TH = Annotated[dict, Depends(exigir_rol("rrhh", "admin"))]


@router.get("/aprobaciones/seguimiento")
async def seguimiento(usuario: TH, sede: str = "todas", dias: int = 30) -> dict:
    """Todas las solicitudes en trámite —esperen al jefe, a Talento Humano o
    una anulación— y las decididas en los últimos `dias`, de vacaciones y de
    permisos. Talento Humano ve la gestión completa, no solo lo que le toca
    decidir: quién la tiene, desde cuándo, si el jefe abrió el aviso."""
    from ..reglas import sedes as reglas_sedes
    sedes = await reglas_sedes.nombres()
    dias = max(1, min(int(dias), 180))
    if sede == "todas":
        filtro, params = "TRUE", ()
    elif sede in sedes:
        filtro, params = "COALESCE(r.region, 'sierra') = %s", (sede,)
    else:
        filtro, params = "COALESCE(r.region, 'sierra') = %s", (usuario.get("region") or "sierra",)
    filas = await obtener_todos(
        f"""SELECT r.id, r.folio, r.tipo, r.estado, r.fecha_inicio, r.fecha_fin, r.hora_inicio, r.hora_fin,
                   r.dias_solicitados, r.horas_solicitadas, r.created_at, r.user_id, r.jefe_id,
                   r.bloque_menor_justificado, r.es_adelanto, r.ruta_aprobacion, r.motivo_rechazo,
                   r.rechazado_en_etapa, COALESCE(r.region, 'sierra') AS region,
                   r.respaldo_pedido_en, r.respaldo_entregado_en, r.jefe_alterno_motivo,
                   jo.nombre AS jefe_original,
                   (SELECT 1 FROM requests ra WHERE ra.user_id = r.jefe_id
                      AND ra.estado IN ('aprobado', 'pendiente_anulacion') AND ra.eliminada_en IS NULL
                      AND ra.hora_inicio IS NULL AND CURRENT_DATE() BETWEEN ra.fecha_inicio AND ra.fecha_fin
                    LIMIT 1) AS jefe_ausente,
                   (SELECT COUNT(*) FROM request_attachments a WHERE a.request_id = r.id) AS adjuntos,
                   u.nombre AS empleado, u.cedula, u.departamento,
                   pt.nombre AS categoria,
                   j.nombre AS jefe, (j.email IS NOT NULL AND NOT j.correo_pendiente) AS jefe_con_correo,
                   j.activo AS jefe_activo,
                   q.nombre AS rechazado_por, ra.nombre AS aprobado_por_rrhh, ja.nombre AS aprobado_por_jefe,
                   COALESCE(r.rechazado_en, r.rrhh_aprobado_en, r.anulacion_resuelta_en, r.updated_at) AS decidido_en,
                   TIMESTAMPDIFF(HOUR, CASE
                       WHEN r.estado = 'pendiente_jefe' AND r.ruta_aprobacion = 'rrhh_primero'
                            THEN COALESCE(r.rrhh_aprobado_en, r.created_at)
                       WHEN r.estado = 'pendiente_rrhh' THEN COALESCE(r.jefe_aprobado_en, r.created_at)
                       WHEN r.estado = 'pendiente_anulacion' THEN COALESCE(r.anulacion_solicitada_en, r.updated_at)
                       ELSE r.created_at END, NOW(6)) AS horas_esperando,
                   (SELECT MAX(n.leida_en) FROM notifications n WHERE n.entidad_id = r.id
                       AND n.user_id = r.jefe_id AND n.tipo = 'solicitud_pendiente') AS jefe_abrio_aviso,
                   (SELECT MAX(a.created_at) FROM audit_logs a WHERE a.entidad_id = r.id
                       AND a.accion IN ('recordatorio_al_jefe', 'recordatorio_solicitud')) AS recordado_en
              FROM requests r
              JOIN users u ON u.id = r.user_id
              LEFT JOIN permission_types pt ON pt.id = r.permission_type_id
              LEFT JOIN users j ON j.id = r.jefe_id
              LEFT JOIN users q ON q.id = r.rechazado_por
              LEFT JOIN users ra ON ra.id = r.rrhh_aprobado_por
              LEFT JOIN users ja ON ja.id = r.jefe_aprobado_por
              LEFT JOIN users jo ON jo.id = r.jefe_original_id AND r.jefe_original_id <> r.jefe_id
             WHERE {filtro} AND r.eliminada_en IS NULL
               AND (r.estado IN ('pendiente_jefe', 'pendiente_rrhh', 'pendiente_anulacion')
                    OR r.updated_at >= NOW(6) - INTERVAL {dias} DAY)
             ORDER BY r.created_at
             LIMIT 1000""", params)
    salida = []
    for f in filas:
        if f["estado"] == "pendiente_jefe":
            quien = f["jefe"] or "Talento Humano (sin jefe asignado)"
        elif f["estado"] in ("pendiente_rrhh", "pendiente_anulacion"):
            quien = "Talento Humano"
        elif f["estado"] == "rechazado":
            quien = f["rechazado_por"]
        elif f["estado"] == "aprobado":
            quien = f["aprobado_por_rrhh"] or f["aprobado_por_jefe"]
        else:
            quien = None
        salida.append({
            "id": str(f["id"]), "folio": f["folio"], "tipo": f["tipo"], "estado": f["estado"],
            "categoria": f["categoria"], "empleado": f["empleado"], "cedula": f["cedula"],
            "user_id": str(f["user_id"]), "departamento": f["departamento"],
            "sede": sedes.get(f["region"], f["region"]),
            "fecha_inicio": f["fecha_inicio"], "fecha_fin": f["fecha_fin"],
            "hora_inicio": str(f["hora_inicio"])[:5] if f["hora_inicio"] else None,
            "hora_fin": str(f["hora_fin"])[:5] if f["hora_fin"] else None,
            "dias": float(f["dias_solicitados"]),
            "horas": float(f["horas_solicitadas"]) if f["horas_solicitadas"] else None,
            "creada_en": f["created_at"], "decidido_en": f["decidido_en"],
            "quien": quien, "jefe": f["jefe"], "tiene_jefe": f["jefe_id"] is not None,
            "jefe_con_correo": bool(f["jefe_con_correo"]), "jefe_activo": bool(f["jefe_activo"]),
            "horas_esperando": int(f["horas_esperando"] or 0),
            "jefe_abrio_aviso": f["jefe_abrio_aviso"], "recordado_en": f["recordado_en"],
            "emergente": bool(f["bloque_menor_justificado"]), "adelanto": bool(f["es_adelanto"]),
            "motivo_rechazo": f["motivo_rechazo"],
            "adjuntos": int(f["adjuntos"] or 0),
            "respaldo_pedido_en": f["respaldo_pedido_en"], "respaldo_entregado_en": f["respaldo_entregado_en"],
            "jefe_original": f["jefe_original"], "jefe_alterno_motivo": f["jefe_alterno_motivo"],
            "jefe_ausente": bool(f["jefe_ausente"]),
        })
    return {"sede": sede, "dias": dias, "sedes": sedes, "solicitudes": salida}


@router.get("/aprobaciones/aprobadores")
async def aprobadores(usuario: TH) -> list[dict]:
    """A quién se puede reasignar la decisión de una solicitud: jefes,
    Talento Humano y administración activos."""
    filas = await obtener_todos(
        """SELECT id, nombre, cargo, departamento, rol, (email IS NOT NULL AND NOT correo_pendiente) AS con_correo
             FROM users WHERE activo AND rol IN ('jefe', 'rrhh', 'admin') ORDER BY nombre""")
    return [{**f, "id": str(f["id"]), "con_correo": bool(f["con_correo"])} for f in filas]


async def _ya_recordada(solicitud_id) -> bool:
    return bool(await obtener_uno(
        """SELECT 1 AS x FROM audit_logs WHERE accion IN ('recordatorio_al_jefe', 'recordatorio_solicitud')
              AND entidad_id = %s AND created_at > NOW(6) - INTERVAL 1 HOUR""", (str(solicitud_id),)))


async def _avisar_aprobador(solicitud: dict, aprobador: dict, titulo: str, mensaje: str,
                            tareas: BackgroundTasks) -> None:
    await ejecutar(
        """INSERT INTO notifications (user_id, tipo, severidad, titulo, mensaje, entidad, entidad_id, accion_url)
           VALUES (%s, 'solicitud_pendiente', 'advertencia', %s, %s, 'requests', %s, '/dashboard.html#aprobaciones')""",
        (str(aprobador["id"]), titulo, mensaje, str(solicitud["id"])))
    if aprobador.get("email"):
        tareas.add_task(notificaciones.avisar_al_jefe,
                        {"email": aprobador["email"], "nombre": aprobador["nombre"]}, solicitud)


@router.post("/aprobaciones/{solicitud_id}/recordar")
async def recordar(solicitud_id: uuid.UUID, request: Request, tareas: BackgroundTasks, usuario: TH) -> dict:
    """Recuerda una solicitud a quien la tiene: al jefe, o a Talento Humano de
    la sede si espera a Talento Humano. Una vez por hora; queda en la bitácora."""
    solicitud = await obtener_uno(SQL_SOLICITUD, (str(solicitud_id),))
    if solicitud is None:
        raise HTTPException(status_code=404, detail={"mensaje": "Solicitud no encontrada."})
    if solicitud["estado"] not in ("pendiente_jefe", "pendiente_rrhh", "pendiente_anulacion"):
        raise HTTPException(status_code=409, detail={"mensaje": "Esta solicitud ya está decidida."})
    if await _ya_recordada(solicitud_id):
        raise HTTPException(status_code=429, detail={
            "mensaje": "Ya se recordó en la última hora. Espere un poco antes de insistir."})

    titulo = f"Recordatorio: la solicitud Nº {solicitud['folio']} espera su decisión"
    mensaje = f"{solicitud['empleado']} espera su respuesta. Talento Humano le recuerda revisarla."
    correo_enviado = None
    if solicitud["estado"] == "pendiente_jefe" and solicitud["jefe_id"]:
        jefe = await obtener_uno("SELECT id, email, nombre FROM users WHERE id = %s AND activo",
                                 (solicitud["jefe_id"],))
        if jefe is None:
            raise HTTPException(status_code=409, detail={
                "mensaje": "El jefe asignado ya no está activo: reasigne la solicitud a otra persona."})
        await ejecutar(
            """INSERT INTO notifications (user_id, tipo, severidad, titulo, mensaje, entidad, entidad_id, accion_url)
               VALUES (%s, 'solicitud_pendiente', 'advertencia', %s, %s, 'requests', %s,
                       '/dashboard.html#aprobaciones')""",
            (str(jefe["id"]), titulo, mensaje, str(solicitud_id)))
        accion = "recordatorio_al_jefe"
        if not jefe["email"]:
            destino = f"{jefe['nombre']} (no tiene correo registrado: solo verá el aviso en el sistema)"
        else:
            # Se envía AHORA y no en segundo plano: quien pulsa «Recordar»
            # tiene que saber si el correo salió. Antes decía «Se le
            # recordó» aunque el servidor de correo hubiera fallado.
            correo_enviado = await _enviar_recordatorio(solicitud, jefe, usuario["nombre"], request)
            destino = (f"{jefe['nombre']} por correo ({_enmascarar(jefe['email'])}) y en el sistema"
                       if correo_enviado else jefe["nombre"])
    else:
        equipo = await personal.rrhh_de_region(solicitud.get("region"))
        for p in equipo:
            await ejecutar(
                """INSERT INTO notifications (user_id, tipo, severidad, titulo, mensaje, entidad, entidad_id,
                                              accion_url)
                   VALUES (%s, 'solicitud_pendiente', 'advertencia', %s, %s, 'requests', %s,
                           '/dashboard.html#aprobaciones')""",
                (str(p["id"]), titulo, mensaje, str(solicitud_id)))
        if solicitud["estado"] == "pendiente_rrhh":
            tareas.add_task(notificaciones.avisar_a_rrhh,
                            [{"email": p["email"], "nombre": p["nombre"]} for p in equipo],
                            solicitud, solicitud.get("jefe_nombre") or "el jefe", [])
        destino, accion = f"Talento Humano de la sede ({len(equipo)} persona(s))", "recordatorio_solicitud"
    await registrar(request, accion, user_id=str(usuario["id"]), cedula=usuario["cedula"],
                    entidad="requests", entidad_id=str(solicitud_id),
                    detalle={"a": destino, "correo_enviado": correo_enviado})
    if correo_enviado is False:
        return {"mensaje": f"Se dejó el aviso en el sistema de {destino}, pero el correo NO salió: el servidor "
                           "de correo falló. Avísele por otro medio y pida a TI revisar el registro "
                           f"(solicitud Nº {solicitud['folio']}).",
                "correo_enviado": False}
    return {"mensaje": f"Se le recordó a {destino}.", "correo_enviado": correo_enviado}


def _enmascarar(email: str) -> str:
    usuario, _, dominio = (email or "").partition("@")
    return f"{usuario[:2]}***@{dominio}" if dominio else "***"


async def _enviar_recordatorio(solicitud: dict, jefe: dict, quien: str, request: Request) -> bool:
    """Envía el recordatorio y dice si salió. Si falla, deja en el registro
    por qué (servidor, puerto, clave…), igual que el código de acceso."""
    dias = get_settings().aprobacion_link_dias
    vigente = await obtener_uno(
        "SELECT created_at > NOW(6) - INTERVAL %s DAY AS v FROM requests WHERE id = %s",
        (dias, str(solicitud["id"])))
    try:
        await notificaciones.recordar_al_jefe(jefe, solicitud, quien,
                                              enlace_vigente=bool(vigente and vigente["v"]))
    except Exception as exc:  # noqa: BLE001 - el detalle va al registro, no a la pantalla
        log.exception("No salió el recordatorio de la solicitud Nº %s al jefe (%s)",
                      solicitud.get("folio"), _enmascarar(jefe["email"]))
        from .. import correo
        for linea in correo.por_que_no_sale(exc, get_settings()):
            if linea:
                log.error("   %s", linea)
        await registrar(request, "recordatorio_correo_fallido", entidad="requests",
                        entidad_id=str(solicitud["id"]), detalle={"folio": solicitud.get("folio")})
        return False
    await ejecutar(
        """UPDATE notifications SET email_enviado_en = NOW(6)
            WHERE entidad_id = %s AND user_id = %s AND tipo = 'solicitud_pendiente' AND email_enviado_en IS NULL""",
        (str(solicitud["id"]), str(jefe["id"])))
    return True


# Se conserva la ruta anterior (la usa el asistente).
@router.post("/aprobaciones/{solicitud_id}/recordar-al-jefe")
async def recordar_al_jefe(solicitud_id: uuid.UUID, request: Request, tareas: BackgroundTasks,
                           usuario: TH) -> dict:
    solicitud = await obtener_uno("SELECT estado FROM requests WHERE id = %s", (str(solicitud_id),))
    if solicitud and solicitud["estado"] != "pendiente_jefe":
        raise HTTPException(status_code=409, detail={"mensaje": "Esta solicitud no está esperando al jefe."})
    return await recordar(solicitud_id, request, tareas, usuario)


class PedidoRespaldo(BaseModel):
    mensaje: str = Field(..., min_length=10, max_length=300)


@router.post("/aprobaciones/{solicitud_id}/pedir-respaldo")
async def pedir_respaldo(solicitud_id: uuid.UUID, datos: PedidoRespaldo, request: Request,
                         tareas: BackgroundTasks, usuario: TH) -> dict:
    """Talento Humano pide a la persona el respaldo (certificado, turno,
    convocatoria…) de una solicitud. La persona lo recibe por correo y en el
    sistema, y lo adjunta desde «Mis solicitudes». No cambia el estado: se
    puede pedir mientras espera o después de aprobada."""
    solicitud = await obtener_uno(SQL_SOLICITUD, (str(solicitud_id),))
    if solicitud is None:
        raise HTTPException(status_code=404, detail={"mensaje": "Solicitud no encontrada."})
    if solicitud["estado"] in ("rechazado", "cancelado"):
        raise HTTPException(status_code=409, detail={
            "mensaje": "La solicitud está rechazada o cancelada: no hace falta respaldo."})
    mensaje = datos.mensaje.strip()
    await ejecutar(
        """UPDATE requests SET respaldo_pedido_en = NOW(6), respaldo_pedido_por = %s,
                  respaldo_pedido_mensaje = %s, respaldo_entregado_en = NULL
            WHERE id = %s""", (str(usuario["id"]), mensaje, str(solicitud_id)))
    await ejecutar(
        """INSERT INTO notifications (user_id, tipo, severidad, titulo, mensaje, entidad, entidad_id,
                                      accion_url)
           VALUES (%s, 'documento_faltante', 'advertencia', %s, %s, 'requests', %s,
                   '/dashboard.html')""",
        (str(solicitud["user_id"]), f"Talento Humano pide el respaldo de la solicitud Nº {solicitud['folio']}",
         mensaje, str(solicitud_id)))
    if solicitud["email"]:
        tareas.add_task(notificaciones.avisar_respaldo_pedido, solicitud["email"], solicitud["empleado"],
                        solicitud, mensaje, usuario["nombre"])
    await registrar(request, "respaldo_pedido", user_id=str(usuario["id"]), cedula=usuario["cedula"],
                    entidad="requests", entidad_id=str(solicitud_id),
                    detalle={"folio": solicitud["folio"], "mensaje": mensaje})
    return {"mensaje": f"Se pidió el respaldo a {solicitud['empleado']}"
                       + ("." if solicitud["email"] else " (sin correo registrado: solo aviso en el sistema).")}


class Reasignacion(BaseModel):
    aprobador_id: uuid.UUID
    motivo: str = Field(..., min_length=10, max_length=300)


@router.post("/aprobaciones/{solicitud_id}/reasignar")
async def reasignar(solicitud_id: uuid.UUID, datos: Reasignacion, request: Request,
                    tareas: BackgroundTasks, usuario: TH) -> dict:
    """Pasa la decisión del jefe a otra persona (el jefe está de vacaciones,
    salió de la empresa, no corresponde). Solo esta solicitud: el jefe de la
    persona no cambia. El enlace del correo anterior deja de servir."""
    solicitud = await obtener_uno(SQL_SOLICITUD, (str(solicitud_id),))
    if solicitud is None:
        raise HTTPException(status_code=404, detail={"mensaje": "Solicitud no encontrada."})
    if solicitud["estado"] != "pendiente_jefe":
        raise HTTPException(status_code=409, detail={
            "mensaje": "Solo se reasigna una solicitud que espera la decisión del jefe."})
    nuevo = await obtener_uno(
        "SELECT id, nombre, email, rol FROM users WHERE id = %s AND activo AND rol IN ('jefe', 'rrhh', 'admin')",
        (str(datos.aprobador_id),))
    if nuevo is None:
        raise HTTPException(status_code=422, detail={
            "mensaje": "Elija a un jefe, a alguien de Talento Humano o a un administrador activo."})
    if str(nuevo["id"]) == str(solicitud["user_id"]):
        raise HTTPException(status_code=422, detail={"mensaje": "Nadie decide su propia solicitud."})
    if solicitud["jefe_id"] and str(nuevo["id"]) == str(solicitud["jefe_id"]):
        raise HTTPException(status_code=422, detail={"mensaje": "Ya la tiene esa persona."})
    anterior = solicitud["jefe_nombre"]
    await ejecutar(
        """UPDATE requests SET jefe_original_id = COALESCE(jefe_original_id, jefe_id), jefe_id = %s,
                  jefe_token = UUID(), jefe_alterno_motivo = %s
            WHERE id = %s AND estado = 'pendiente_jefe'""",
        (str(nuevo["id"]), f"Reasignada por Talento Humano: {datos.motivo.strip()}"[:300], str(solicitud_id)))
    actual = await obtener_uno(SQL_SOLICITUD, (str(solicitud_id),))
    await _avisar_aprobador(actual, nuevo, f"Solicitud Nº {actual['folio']} reasignada a usted",
                            f"Talento Humano le pidió decidir la solicitud de {actual['empleado']}. "
                            f"Motivo: {datos.motivo.strip()}", tareas)
    await registrar(request, "aprobador_reasignado", user_id=str(usuario["id"]), cedula=usuario["cedula"],
                    entidad="requests", entidad_id=str(solicitud_id),
                    detalle={"de": anterior, "a": nuevo["nombre"], "motivo": datos.motivo.strip()})
    return {"mensaje": f"Ahora la decide {nuevo['nombre']}"
            + ("." if nuevo["email"] else " (no tiene correo: solo verá el aviso en el sistema).")}


# ------------------------------------------- camino 2: enlace del correo
async def _por_token(token: uuid.UUID, rol: str) -> dict:
    if rol not in ("jefe", "rrhh"):
        raise HTTPException(status_code=404, detail={"mensaje": "Enlace no válido."})

    columna = "jefe_token" if rol == "jefe" else "rrhh_token"
    solicitud = await obtener_uno(
        f"""
        select r.id from requests r
        where r.{columna} = %s
          and r.created_at > now(6) - interval %s day
        """,
        (token, get_settings().aprobacion_link_dias),
    )
    if solicitud is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"mensaje": "Este enlace no es válido o ya venció. Ingrese al sistema para revisar la solicitud."},
        )
    return await obtener_uno(SQL_SOLICITUD, (solicitud["id"],))


@router.get("/aprobaciones/enlace/{token}")
async def ver_por_enlace(token: uuid.UUID, rol: str, request: Request) -> dict:
    """Muestra la solicitud. No cambia nada: decidir exige un POST."""
    solicitud = await _por_token(token, rol)

    await registrar(request, "aprobacion_enlace_abierto", entidad="requests",
                    entidad_id=str(solicitud["id"]), detalle={"rol": rol})

    return {
        "solicitud": _publico(solicitud),
        "rol": rol,
        "puede_decidir": solicitud["estado"] == _estado_esperado(rol),
        "aviso": None if solicitud["estado"] == _estado_esperado(rol)
                 else f"Esta solicitud ya está en estado «{solicitud['estado']}».",
    }


@router.post("/aprobaciones/enlace/{token}/decidir")
async def decidir_por_enlace(
    token: uuid.UUID, rol: str, decision: Decision, request: Request, tareas: BackgroundTasks
) -> dict:
    solicitud = await _por_token(token, rol)

    if solicitud["estado"] != _estado_esperado(rol):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"mensaje": f"Esta solicitud ya está en estado «{solicitud['estado']}»."},
        )

    # Se registra a nombre de quien corresponde por el flujo, no de quien abrió el enlace
    decidido_por = str(solicitud["jefe_id"]) if rol == "jefe" else None
    if rol == "rrhh":
        encargado = await obtener_uno(
            "select id from users where rol in ('rrhh','admin') and activo order by rol limit 1"
        )
        decidido_por = str(encargado["id"]) if encargado else None

    resultado = await _aplicar(solicitud, rol, decision, decidido_por, tareas)

    await registrar(request, f"solicitud_{decision.accion}da_por_{rol}",
                    user_id=decidido_por, entidad="requests", entidad_id=str(solicitud["id"]),
                    detalle={"via": "enlace_correo", "motivo": decision.motivo})
    return resultado


# ------------------------------------------------------------- anulaciones
@router.get("/aprobaciones/anulaciones")
async def anulaciones_pendientes(
    usuario: Annotated[dict, Depends(usuario_actual)]
) -> list[dict]:
    """Pedidos de anulación de solicitudes ya aprobadas."""
    if usuario["rol"] not in ("rrhh", "admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail={"mensaje": "Solo Talento Humano resuelve anulaciones."})

    filas = await obtener_todos(
        """
        select r.id, r.folio, r.tipo, pt.nombre as categoria,
               r.fecha_inicio, r.fecha_fin, r.dias_solicitados, r.descripcion,
               r.anulacion_motivo, r.anulacion_solicitada_en, r.qr_usado_en,
               u.nombre as empleado, u.cedula, u.departamento
        from requests r
        join users u on u.id = r.user_id
        left join permission_types pt on pt.id = r.permission_type_id
        where r.estado = 'pendiente_anulacion' and r.eliminada_en is null
        order by r.anulacion_solicitada_en
        """
    )
    return [{**f, "id": str(f["id"]), "dias_solicitados": float(f["dias_solicitados"])}
            for f in filas]


@router.post("/aprobaciones/{solicitud_id}/anulacion")
async def resolver_anulacion(
    solicitud_id: uuid.UUID,
    decision: Decision,
    request: Request,
    usuario: Annotated[dict, Depends(usuario_actual)],
) -> dict:
    """Autorizar la anulación devuelve los días y deja el QR sin efecto."""
    if usuario["rol"] not in ("rrhh", "admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN,
                            detail={"mensaje": "Solo Talento Humano resuelve anulaciones."})

    if decision.accion == "rechazar" and not (decision.motivo or "").strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"mensaje": "Indique por qué no se autoriza la anulación."},
        )

    nuevo = "cancelado" if decision.accion == "aprobar" else "aprobado"
    try:
        cambiadas = await ejecutar(
            """
            update requests
               set estado = %(estado)s,
                   anulacion_resuelta_por = %(quien)s,
                   anulacion_rechazada_motivo = %(motivo)s
             where id = %(id)s and estado = 'pendiente_anulacion'
            """,
            {"estado": nuevo, "quien": usuario["id"], "id": solicitud_id,
             "motivo": (decision.motivo or "").strip() or None},
        )
        fila = (await obtener_uno("SELECT id, folio, estado, dias_solicitados FROM requests WHERE id = %s",
                                  (solicitud_id,)) if cambiadas else None)
    except Exception as exc:  # noqa: BLE001
        raise traducir(exc) from exc

    if fila is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail={"mensaje": "Esa solicitud ya no tiene una anulación pendiente."})

    await registrar(request, f"anulacion_{decision.accion}da", user_id=str(usuario["id"]),
                    cedula=usuario["cedula"], entidad="requests", entidad_id=str(solicitud_id),
                    detalle={"folio": fila["folio"], "motivo": decision.motivo})

    return {
        "id": str(fila["id"]), "estado": fila["estado"],
        "mensaje": (f"Anulación autorizada: se devolvieron {float(fila['dias_solicitados']):g} día(s) "
                    "y el código QR quedó sin efecto.")
                   if nuevo == "cancelado"
                   else "Anulación no autorizada: la solicitud sigue vigente.",
    }


# ------------------------------------------------------------------- QR
@router.get("/solicitudes/{solicitud_id}/qr.png")
async def qr_png(solicitud_id: uuid.UUID, usuario: Annotated[dict, Depends(usuario_actual)]) -> Response:
    """Imagen del QR. Solo el dueño de la solicitud, Talento Humano o garita."""
    solicitud = await obtener_uno(
        "select user_id, estado, qr_hash from requests where id = %s", (solicitud_id,)
    )
    if solicitud is None or solicitud["qr_hash"] is None:
        raise HTTPException(status_code=404, detail={"mensaje": "Esta solicitud no tiene código QR."})

    if str(solicitud["user_id"]) != str(usuario["id"]) and usuario["rol"] not in ("rrhh", "admin", "guardia"):
        raise HTTPException(status_code=403, detail={"mensaje": "No puede ver este código."})

    if solicitud["estado"] != "aprobado":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"mensaje": "El código solo es válido mientras la solicitud esté aprobada."},
        )

    return Response(
        content=qr.png(str(solicitud["qr_hash"])),
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=300"},
    )


@router.get("/solicitudes/{solicitud_id}/codigo-salida")
async def codigo_de_salida(solicitud_id: uuid.UUID, usuario: Annotated[dict, Depends(usuario_actual)]) -> dict:
    """El código de 8 dígitos equivalente al QR, para escribirlo en garita
    cuando la cámara no lee. Lo ven el dueño y Talento Humano."""
    solicitud = await obtener_uno("select user_id, estado, qr_hash from requests where id = %s", (solicitud_id,))
    if solicitud is None or solicitud["qr_hash"] is None:
        raise HTTPException(status_code=404, detail={"mensaje": "Esta solicitud no tiene código de salida."})
    if str(solicitud["user_id"]) != str(usuario["id"]) and usuario["rol"] not in ("rrhh", "admin"):
        raise HTTPException(status_code=403, detail={"mensaje": "No puede ver este código."})
    if solicitud["estado"] != "aprobado":
        raise HTTPException(status_code=409, detail={
            "mensaje": "El código solo es válido mientras la solicitud esté aprobada."})
    codigo = await codigo_salida.asegurar(solicitud_id)
    return {"codigo": codigo, "para_mostrar": codigo_salida.mostrar(codigo)}


# --------------------------------------- el jefe confirma el reemplazo de TH
class ConfirmacionReemplazo(BaseModel):
    accion: Literal["confirmar", "cambiar"]
    # Con «cambiar»: a quién elige el jefe. Vacío = nadie cubre el puesto.
    reemplazo_id: uuid.UUID | None = None


@router.get("/aprobaciones/reemplazos-por-confirmar")
async def reemplazos_por_confirmar(usuario: Annotated[dict, Depends(usuario_actual)]) -> list[dict]:
    """Reemplazos que Talento Humano asignó a gente de este jefe y que él aún no confirmó."""
    filas = await obtener_todos(
        """select r.id, r.folio, r.tipo, r.estado, r.fecha_inicio, r.fecha_fin,
                  u.nombre as empleado, rp.nombre as reemplazo, q.nombre as asignado_por
             from requests r
             join users u on u.id = r.user_id
             left join users rp on rp.id = r.reemplazo_id
             left join users q on q.id = r.rrhh_aprobado_por
            where r.jefe_id = %s and r.reemplazo_asignado_por = 'rrhh'
              and r.reemplazo_confirmado_en is null
              and r.estado not in ('rechazado', 'cancelado')
            order by r.fecha_inicio""",
        (usuario["id"],))
    return [{**f, "id": str(f["id"])} for f in filas]


@router.post("/aprobaciones/{solicitud_id}/reemplazo")
async def confirmar_reemplazo(
    solicitud_id: uuid.UUID, datos: ConfirmacionReemplazo, request: Request,
    tareas: BackgroundTasks, usuario: Annotated[dict, Depends(usuario_actual)],
) -> dict:
    """El jefe confirma el reemplazo que asignó Talento Humano, o elige otro."""
    solicitud = await obtener_uno(SQL_SOLICITUD, (str(solicitud_id),))
    if solicitud is None:
        raise HTTPException(status_code=404, detail={"mensaje": "Solicitud no encontrada."})
    if str(solicitud["jefe_id"]) != str(usuario["id"]) and usuario["rol"] != "admin":
        raise HTTPException(status_code=403, detail={
            "mensaje": "Solo el jefe inmediato confirma el reemplazo de su equipo."})
    if (solicitud["reemplazo_asignado_por"] != "rrhh" or solicitud["reemplazo_confirmado_en"] is not None
            or solicitud["estado"] in ("rechazado", "cancelado")):
        raise HTTPException(status_code=409, detail={
            "mensaje": "Este reemplazo no está pendiente de confirmación."})

    if datos.accion == "confirmar":
        await ejecutar("""update requests set reemplazo_confirmado_en = NOW(6), reemplazo_confirmado_por = %s
                           where id = %s""", (usuario["id"], str(solicitud_id)))
        mensaje = f"Reemplazo confirmado: {solicitud['reemplazo']} cubre a {solicitud['empleado']}."
    else:
        if datos.reemplazo_id is not None:
            if str(datos.reemplazo_id) == str(solicitud["user_id"]):
                raise HTTPException(status_code=422, detail={"mensaje": "Nadie puede cubrirse a sí mismo."})
            if await obtener_uno("select 1 as x from users where id = %s and activo",
                                 (str(datos.reemplazo_id),)) is None:
                raise HTTPException(status_code=422, detail={"mensaje": "Esa persona no está activa."})
        await ejecutar(
            """update requests set reemplazo_id = %s, reemplazo_asignado_por = 'jefe',
                      reemplazo_confirmado_en = NOW(6), reemplazo_confirmado_por = %s
                where id = %s""", (datos.reemplazo_id, usuario["id"], str(solicitud_id)))
        completa = await obtener_uno(SQL_SOLICITUD, (str(solicitud_id),))
        destinatarios = [{"email": d["email"]} for d in
                         await personal.rrhh_de_region(completa.get("region") or "sierra")]
        tareas.add_task(notificaciones.avisar_reemplazo_cambiado, destinatarios, completa,
                        usuario["nombre"], solicitud["reemplazo"])
        mensaje = (f"Reemplazo cambiado: ahora cubre {completa['reemplazo']}." if completa["reemplazo"]
                   else "Quedó sin reemplazo.") + " Se avisó a Talento Humano."

    await registrar(request, f"reemplazo_{datos.accion}", user_id=str(usuario["id"]),
                    cedula=usuario["cedula"], entidad="requests", entidad_id=str(solicitud_id),
                    detalle={"reemplazo_id": str(datos.reemplazo_id) if datos.reemplazo_id else None})
    return {"mensaje": mensaje}


# --------------------------------------------- quién puede cubrir el puesto
@router.get("/aprobaciones/{solicitud_id}/candidatos")
async def candidatos_reemplazo(
    solicitud_id: uuid.UUID, usuario: Annotated[dict, Depends(usuario_actual)]
) -> list[dict]:
    """Compañeros que podrían cubrir la ausencia, para que el jefe elija.

    Se calcula sobre el equipo del solicitante, no sobre el de quien consulta:
    Talento Humano puede estar revisando la solicitud de otra área.
    """
    solicitud = await obtener_uno(
        """select r.user_id, r.jefe_id, r.fecha_inicio, r.fecha_fin, u.departamento
             from requests r join users u on u.id = r.user_id
            where r.id = %s""",
        (solicitud_id,),
    )
    if solicitud is None:
        raise HTTPException(status_code=404, detail={"mensaje": "La solicitud no existe."})

    if str(solicitud["jefe_id"]) != str(usuario["id"]) and usuario["rol"] not in ("rrhh", "admin"):
        raise HTTPException(status_code=403, detail={"mensaje": "No le corresponde esta solicitud."})

    # Se marca quién estará ausente en esas mismas fechas: proponer a alguien
    # que también está de vacaciones es el error más fácil de cometer.
    return await obtener_todos(
        """
        select u.id, u.nombre, u.cargo,
               exists (
                 select 1 from requests o
                  where o.user_id = u.id
                    and o.estado in ('pendiente_jefe', 'pendiente_rrhh', 'aprobado')
                    and o.fecha_inicio <= %(fin)s and o.fecha_fin >= %(inicio)s
               ) as tambien_ausente
        from users u
        where u.activo and u.id <> %(solicitante)s
          and (u.jefe_id = %(jefe)s or u.departamento = %(depto)s)
        order by tambien_ausente, u.nombre
        limit 100
        """,
        {"solicitante": solicitud["user_id"], "jefe": solicitud["jefe_id"],
         "depto": solicitud["departamento"], "inicio": solicitud["fecha_inicio"],
         "fin": solicitud["fecha_fin"]},
    )


# ------------------------------------- ajuste de una ausencia ya autorizada
class AjusteAusencia(BaseModel):
    """Extensión o corrección de una ausencia aprobada.

    El caso que la motiva: un permiso de dos horas por cita médica del que
    sale un reposo de tres días. Sin esto, garita seguía esperando a la
    persona y el jefe la daba por presente.
    """
    fecha_inicio: date
    fecha_fin: date
    motivo: str = Field(..., min_length=15, max_length=600,
                        description="Qué ocurrió, en palabras de quien ajusta")
    resolucion: str = Field(..., min_length=15, max_length=600,
                            description="Qué se resolvió y con qué respaldo")


@router.post("/aprobaciones/{solicitud_id}/ajustar")
async def ajustar_ausencia(
    solicitud_id: uuid.UUID, datos: AjusteAusencia, request: Request,
    tareas: BackgroundTasks,
    usuario: Annotated[dict, Depends(exigir_rol("rrhh", "admin"))],
) -> dict:
    """Talento Humano extiende o corrige una ausencia ya aprobada.

    Fechas, días, saldo y constancia se mueven en una sola transacción
    (reglas.solicitudes.ajustar_ausencia): un reposo que se alarga no puede
    dejar el saldo a medias. El ajuste nunca borra el original: queda en `request_adjustments`
    con autor, momento y la explicación de por qué se hizo.
    """
    try:
        fila = await reglas_solicitudes.ajustar_ausencia(
            solicitud_id, datos.fecha_inicio, datos.fecha_fin,
            datos.motivo, datos.resolucion, usuario["id"])
    except Exception as exc:  # noqa: BLE001
        raise traducir(exc) from exc

    completa = await obtener_uno(SQL_SOLICITUD, (solicitud_id,))
    await registrar(
        request, "ausencia_ajustada", user_id=str(usuario["id"]), cedula=usuario["cedula"],
        entidad="requests", entidad_id=str(solicitud_id),
        detalle={"folio": completa["folio"], "hasta": str(datos.fecha_fin),
                 "dias": float(fila["dias_solicitados"])},
    )

    # El interesado y su jefe deben enterarse: uno para saber hasta cuándo
    # está cubierto, el otro para no contar con alguien que no vendrá.
    destinos = [{"email": completa["email"], "nombre": completa["empleado"]}]
    jefe = await obtener_uno(
        "select email, nombre from users where id = %s and activo",
        (completa["jefe_id"],),
    )
    if jefe:
        destinos.append(jefe)
    tareas.add_task(notificaciones.avisar_ajuste, destinos, completa,
                    usuario["nombre"], datos.motivo, datos.resolucion)

    return {
        "id": str(solicitud_id),
        "folio": completa["folio"],
        "fecha_inicio": str(fila["fecha_inicio"]),
        "fecha_fin": str(fila["fecha_fin"]),
        "dias_solicitados": float(fila["dias_solicitados"]),
        "mensaje": "Ausencia ajustada. Se avisó al colaborador y a su jefe, "
                   "y garita ya reconoce las nuevas fechas.",
    }


@router.get("/solicitudes/{solicitud_id}/ajustes")
async def ajustes_de(
    solicitud_id: uuid.UUID, usuario: Annotated[dict, Depends(usuario_actual)]
) -> list[dict]:
    """Historial de ajustes. Lo ve el interesado, su jefe y Talento Humano."""
    solicitud = await obtener_uno(
        "select user_id, jefe_id from requests where id = %s", (solicitud_id,)
    )
    if solicitud is None:
        raise HTTPException(status_code=404, detail={"mensaje": "La solicitud no existe."})

    propio = str(solicitud["user_id"]) == str(usuario["id"])
    es_jefe = str(solicitud["jefe_id"]) == str(usuario["id"])
    if not (propio or es_jefe or usuario["rol"] in ("rrhh", "admin")):
        raise HTTPException(status_code=403, detail={"mensaje": "No puede ver este historial."})

    return await obtener_todos(
        """
        select a.id, a.fecha_inicio_ant, a.fecha_fin_ant,
               a.fecha_inicio_nueva, a.fecha_fin_nueva,
               a.dias_ant, a.dias_nuevos, a.motivo, a.resolucion,
               a.created_at, u.nombre as ajustado_por
        from request_adjustments a
        join users u on u.id = a.ajustado_por
        where a.request_id = %s
        order by a.created_at desc
        """,
        (solicitud_id,),
    )

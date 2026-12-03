"""Personal de seguridad (garita): guardias de una empresa contratada.

Los guardias del área Seguridad Corporativa no son personal de la empresa:
sus vacaciones, permisos y datos laborales los lleva su empleador. En este
sistema solo hacen dos cosas —habilitar la salida de quien tiene un permiso
aprobado y registrar la entrada y salida del personal temporal— y todo lo
que hacen queda a su nombre para que lo auditen Talento Humano y Finanzas.

Por eso aquí se les pide lo mínimo (LOPDP: minimización): cédula, nombre,
correo para recibir su código de acceso, sede y empresa. No se les pide
fecha de nacimiento, jefe, contacto de emergencia ni saldo, y no se les
devengan vacaciones.

La restricción de lo que pueden hacer no está aquí sino en deps.py: con el
rol «guardia», el servidor solo atiende la garita, el personal temporal y su
propia sesión. Así vale también para quien pase a guardia por cualquier otra
pantalla.
"""
from __future__ import annotations

import datetime as dt
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, EmailStr, Field, field_validator

from ..audit import registrar
from ..cedula import es_cedula_valida, normalizar_cedula
from ..db import ejecutar, nuevo_id, obtener_todos, obtener_uno, transaccion
from ..deps import exigir_rol
from ..exportar import Informe, entregar
from ..reglas import sedes as reglas_sedes
from ..reglas import sesiones

router = APIRouter(tags=["Personal de seguridad"])
TH = Annotated[dict, Depends(exigir_rol("rrhh", "admin"))]

AREA = "Seguridad Corporativa"
CARGO = "Guardia de seguridad"
# Cómo se reconoce en la planilla a quien es del área de seguridad.
_ES_DE_SEGURIDAD = """(LOWER(COALESCE(u.departamento, '')) LIKE '%%segurid%%'
                       OR LOWER(COALESCE(u.cargo, '')) LIKE '%%guardia%%'
                       OR LOWER(COALESCE(u.cargo, '')) LIKE '%%vigilan%%'
                       OR LOWER(COALESCE(u.cargo, '')) LIKE '%%segurid%%')"""


def _limpio(texto: str | None) -> str:
    return " ".join((texto or "").split())


# ------------------------------------------------------------------ listado
@router.get("/admin/seguridad")
async def resumen(usuario: TH) -> dict:
    guardias = await obtener_todos(
        """SELECT u.id, u.cedula, u.nombre, u.email, u.empresa_externa AS empresa, u.activo,
                  COALESCE(u.region, 'sierra') AS region, g.sede,
                  (SELECT MAX(s.creada_en) FROM sesiones s WHERE s.user_id = u.id) AS ultimo_ingreso,
                  (SELECT COUNT(*) FROM access_logs a WHERE a.guardia_id = u.id
                     AND a.created_at > NOW(6) - INTERVAL 30 DAY) +
                  (SELECT COUNT(*) FROM jornadas_temporales j
                     WHERE (j.registro_entrada = u.id AND j.entrada_en > NOW(6) - INTERVAL 30 DAY)
                        OR (j.registro_salida = u.id AND j.salida_en > NOW(6) - INTERVAL 30 DAY)) AS registros_30d
             FROM users u LEFT JOIN regiones g ON g.codigo = COALESCE(u.region, 'sierra')
            WHERE u.rol = 'guardia'
            ORDER BY u.activo DESC, u.nombre""")
    # Quien está cargado como personal de la empresa pero parece del área de
    # seguridad: ve permisos y vacaciones, y tiene saldo, que no le tocan.
    candidatos = await obtener_todos(
        f"""SELECT u.id, u.cedula, u.nombre, u.cargo, u.departamento, u.rol, u.dias_vacaciones AS saldo,
                   (SELECT COUNT(*) FROM requests r WHERE r.user_id = u.id AND r.eliminada_en IS NULL
                      AND r.estado IN ('pendiente_jefe', 'pendiente_rrhh', 'pendiente_anulacion')) AS en_tramite,
                   (SELECT COUNT(*) FROM users s WHERE s.jefe_id = u.id AND s.activo) AS a_cargo
              FROM users u
             WHERE u.activo AND u.rol IN ('empleado', 'jefe') AND {_ES_DE_SEGURIDAD}
             ORDER BY u.departamento, u.nombre""")
    empresas = [f["e"] for f in await obtener_todos(
        """SELECT DISTINCT empresa_externa AS e FROM users
            WHERE empresa_externa IS NOT NULL AND empresa_externa <> '' ORDER BY 1""")]
    return {
        "guardias": [{**g, "id": str(g["id"]), "activo": bool(g["activo"]),
                      "registros_30d": int(g["registros_30d"] or 0)} for g in guardias],
        "candidatos": [{**c, "id": str(c["id"]), "en_tramite": int(c["en_tramite"]),
                        "a_cargo": int(c["a_cargo"])} for c in candidatos],
        "empresas": empresas,
    }


# --------------------------------------------------------------------- alta
class NuevoGuardia(BaseModel):
    cedula: str
    nombre: str = Field(..., min_length=3, max_length=120)
    email: EmailStr
    empresa: str = Field(..., min_length=2, max_length=120)
    region: str = Field("sierra", max_length=20)

    @field_validator("cedula")
    @classmethod
    def validar(cls, v: str) -> str:
        limpia = normalizar_cedula(v)
        if not es_cedula_valida(limpia):
            raise ValueError("La cédula ingresada no es válida.")
        return limpia


@router.post("/admin/seguridad/guardias", status_code=201)
async def alta(datos: NuevoGuardia, request: Request, usuario: TH) -> dict:
    """Un guardia nuevo: solo lo necesario para que entre y quede identificado."""
    await reglas_sedes.validar(datos.region)
    ya = await obtener_uno("SELECT nombre, rol FROM users WHERE cedula = %s", (datos.cedula,))
    if ya:
        raise HTTPException(status_code=409, detail={"mensaje": (
            f"Esa cédula ya está registrada ({ya['nombre']}). " + (
                "Ya es personal de seguridad." if ya["rol"] == "guardia" else
                "Si es del área de seguridad, use «Pasar a personal de seguridad»."))})
    if await obtener_uno("SELECT 1 AS x FROM users WHERE email = %s", (str(datos.email),)):
        raise HTTPException(status_code=409, detail={"mensaje": "Ese correo ya lo usa otra persona."})
    nuevo = nuevo_id()
    # La fecha de ingreso es obligatoria en la base; para un guardia es la
    # fecha en que se le habilita la garita, no un dato laboral.
    await ejecutar(
        """INSERT INTO users (id, cedula, nombre, email, rol, cargo, departamento, fecha_ingreso,
                              region, ciudad, empresa_externa, dias_vacaciones)
           VALUES (%s, %s, %s, %s, 'guardia', %s, %s, CURRENT_DATE(), %s,
                   (SELECT sede FROM regiones WHERE codigo = %s), %s, 0)""",
        (nuevo, datos.cedula, _limpio(datos.nombre), str(datos.email), CARGO, AREA,
         datos.region, datos.region, _limpio(datos.empresa)))
    await registrar(request, "guardia_creado", user_id=str(usuario["id"]), cedula=usuario["cedula"],
                    entidad="users", entidad_id=str(nuevo),
                    detalle={"cedula": datos.cedula, "empresa": _limpio(datos.empresa), "region": datos.region})
    return {"id": str(nuevo), "mensaje": f"{_limpio(datos.nombre)} quedó habilitado para la garita. "
                                         "Entra con su cédula y el código que le llega al correo."}


# ---------------------------------------------------------------- convertir
class Conversion(BaseModel):
    ids: list[uuid.UUID] = Field(..., min_length=1, max_length=300)
    empresa: str = Field(..., min_length=2, max_length=120)
    motivo: str = Field(..., max_length=300)


@router.post("/admin/seguridad/convertir")
async def convertir(datos: Conversion, request: Request, usuario: TH) -> dict:
    """Pasa a personal de seguridad a quien está cargado como empleado.

    No borra nada: sus solicitudes y períodos anteriores se conservan como
    constancia. Deja de ver permisos y vacaciones, deja de devengar días y
    sale de la planilla, los informes y los tableros. Se niega si tiene
    solicitudes en trámite o personas a cargo: eso se resuelve antes, por las
    pantallas de siempre."""
    motivo = _limpio(datos.motivo)
    if len(motivo) < 10:
        raise HTTPException(status_code=422, detail={
            "mensaje": "Explique por qué (mínimo 10 caracteres): queda en la bitácora."})
    ids = [str(i) for i in dict.fromkeys(datos.ids)]
    personas = await obtener_todos(
        f"""SELECT u.id, u.nombre, u.rol, u.activo,
                   (SELECT COUNT(*) FROM requests r WHERE r.user_id = u.id AND r.eliminada_en IS NULL
                      AND r.estado IN ('pendiente_jefe', 'pendiente_rrhh', 'pendiente_anulacion')) AS en_tramite,
                   (SELECT COUNT(*) FROM users s WHERE s.jefe_id = u.id AND s.activo) AS a_cargo
              FROM users u WHERE u.id IN ({', '.join(['%s'] * len(ids))})""", tuple(ids))
    if len(personas) != len(ids):
        raise HTTPException(status_code=404, detail={"mensaje": "Alguna de las personas ya no existe."})
    problemas = []
    for p in personas:
        if p["rol"] in ("rrhh", "admin"):
            problemas.append(f"{p['nombre']}: es de Talento Humano o administración.")
        elif str(p["id"]) == str(usuario["id"]):
            problemas.append(f"{p['nombre']}: no puede cambiarse a sí mismo.")
        elif p["en_tramite"]:
            problemas.append(f"{p['nombre']}: tiene {p['en_tramite']} solicitud(es) en trámite; resuélvalas primero.")
        elif p["a_cargo"]:
            problemas.append(f"{p['nombre']}: tiene {p['a_cargo']} persona(s) a cargo; asígneles otro jefe primero.")
    if problemas:
        raise HTTPException(status_code=409, detail={"mensaje": "No se cambió a nadie. " + " ".join(problemas)})
    empresa = _limpio(datos.empresa)
    cambiados = []
    async with transaccion():
        for p in personas:
            if p["rol"] == "guardia":
                continue
            await ejecutar(
                """UPDATE users SET rol = 'guardia', empresa_externa = %s, jefe_id = NULL,
                          departamento = COALESCE(NULLIF(TRIM(departamento), ''), %s)
                    WHERE id = %s""", (empresa, AREA, str(p["id"])))
            cambiados.append(p)
    for p in cambiados:
        # Que la próxima pantalla ya sea la de garita.
        cerradas = await sesiones.cerrar_todas(str(p["id"]), "talento_humano", str(usuario["id"]))
        await registrar(request, "convertido_a_seguridad", user_id=str(usuario["id"]), cedula=usuario["cedula"],
                        entidad="users", entidad_id=str(p["id"]),
                        detalle={"rol_anterior": p["rol"], "empresa": empresa, "motivo": motivo,
                                 "sesiones_cerradas": cerradas})
    return {"cambiados": len(cambiados),
            "mensaje": (f"{len(cambiados)} persona(s) pasaron a personal de seguridad de {empresa}. "
                        "Desde su próximo ingreso solo ven la garita y el personal temporal."
                        if cambiados else "Ya eran personal de seguridad: no se cambió nada.")}


# --------------------------------------------------------- editar / de baja
class CambioGuardia(BaseModel):
    empresa: str | None = Field(None, min_length=2, max_length=120)
    activo: bool | None = None
    motivo: str = Field(..., max_length=300)


@router.patch("/admin/seguridad/guardias/{user_id}")
async def cambiar(user_id: uuid.UUID, datos: CambioGuardia, request: Request, usuario: TH) -> dict:
    """Cambiar de empresa, o dar de baja / volver a habilitar (rotación de
    guardias). La baja corta sus sesiones al instante."""
    motivo = _limpio(datos.motivo)
    if len(motivo) < 5:
        raise HTTPException(status_code=422, detail={"mensaje": "Indique el motivo: queda en la bitácora."})
    g = await obtener_uno("SELECT id, nombre, rol, activo, empresa_externa FROM users WHERE id = %s",
                          (str(user_id),))
    if g is None or g["rol"] != "guardia":
        raise HTTPException(status_code=404, detail={"mensaje": "No es personal de seguridad."})
    cambios, valores = [], []
    if datos.empresa is not None:
        cambios.append("empresa_externa = %s")
        valores.append(_limpio(datos.empresa))
    if datos.activo is not None:
        cambios.append("activo = %s")
        valores.append(datos.activo)
    if not cambios:
        raise HTTPException(status_code=422, detail={"mensaje": "No indicó ningún cambio."})
    await ejecutar(f"UPDATE users SET {', '.join(cambios)} WHERE id = %s", (*valores, str(user_id)))
    if datos.activo is False:
        await sesiones.cerrar_todas(str(user_id), "talento_humano", str(usuario["id"]))
    await registrar(request, "guardia_modificado", user_id=str(usuario["id"]), cedula=usuario["cedula"],
                    entidad="users", entidad_id=str(user_id),
                    detalle={"empresa": datos.empresa, "activo": datos.activo, "motivo": motivo})
    que = ("dado de baja: ya no puede entrar" if datos.activo is False else
           "habilitado otra vez" if datos.activo else "actualizado")
    return {"mensaje": f"{g['nombre']} {que}."}


# ---------------------------------------------------------------- auditoría
_EVENTOS = """
SELECT a.created_at AS cuando, a.guardia_id AS responsable_id,
       CASE a.tipo_acceso
         WHEN 'salida_empleado' THEN 'Salida autorizada por permiso'
         WHEN 'retorno_empleado' THEN 'Retorno registrado'
         WHEN 'acceso_denegado' THEN 'Salida negada'
         WHEN 'ingreso_visita' THEN 'Ingreso de visita'
         WHEN 'salida_visita' THEN 'Salida de visita' END AS accion,
       CASE WHEN a.tipo_acceso IN ('ingreso_visita', 'salida_visita') THEN 'visita' ELSE 'colaborador' END AS de_quien,
       COALESCE(e.nombre, v.nombre) AS persona,
       r.folio AS folio, a.observacion
  FROM access_logs a
  LEFT JOIN users e ON e.id = a.user_id
  LEFT JOIN visitors v ON v.id = a.visitor_id
  LEFT JOIN requests r ON r.id = a.request_id
 WHERE a.guardia_id IS NOT NULL AND DATE(a.created_at) BETWEEN %(desde)s AND %(hasta)s
UNION ALL
SELECT j.entrada_en, j.registro_entrada, 'Entrada de personal temporal', 'temporal',
       t.nombre, NULL, t.proveedor
  FROM jornadas_temporales j JOIN personal_temporal t ON t.id = j.temporal_id
 WHERE j.registro_entrada IS NOT NULL AND DATE(j.entrada_en) BETWEEN %(desde)s AND %(hasta)s
UNION ALL
SELECT j.salida_en, j.registro_salida, 'Salida de personal temporal', 'temporal',
       t.nombre, NULL, t.proveedor
  FROM jornadas_temporales j JOIN personal_temporal t ON t.id = j.temporal_id
 WHERE j.registro_salida IS NOT NULL AND j.salida_en IS NOT NULL
   AND DATE(j.salida_en) BETWEEN %(desde)s AND %(hasta)s
"""


async def _auditoria(desde: dt.date, hasta: dt.date, guardia: str | None) -> dict:
    if hasta < desde:
        raise HTTPException(status_code=422, detail={"mensaje": "La fecha final es anterior a la inicial."})
    if (hasta - desde).days > 370:
        raise HTTPException(status_code=422, detail={"mensaje": "Máximo un año por consulta."})
    filas = await obtener_todos(
        f"""SELECT x.cuando, x.accion, x.de_quien, x.persona, x.folio, x.observacion,
                   q.id AS responsable_id, q.nombre AS responsable, q.rol AS responsable_rol,
                   q.empresa_externa AS empresa
              FROM ({_EVENTOS}) x JOIN users q ON q.id = x.responsable_id
             WHERE (%(guardia)s IS NULL OR q.id = %(guardia)s)
             ORDER BY x.cuando DESC LIMIT 5000""",
        {"desde": desde, "hasta": hasta, "guardia": guardia})
    resumen: dict[str, dict] = {}
    for f in filas:
        r = resumen.setdefault(str(f["responsable_id"]), {
            "responsable": f["responsable"], "empresa": f["empresa"] or "",
            "rol": "Guardia" if f["responsable_rol"] == "guardia" else "Talento Humano / administración",
            "salidas": 0, "negadas": 0, "retornos": 0, "visitas": 0, "temporal_entradas": 0, "temporal_salidas": 0})
        clave = {"Salida autorizada por permiso": "salidas", "Salida negada": "negadas",
                 "Retorno registrado": "retornos", "Ingreso de visita": "visitas",
                 "Entrada de personal temporal": "temporal_entradas",
                 "Salida de personal temporal": "temporal_salidas"}.get(f["accion"])
        if clave:
            r[clave] += 1
    sin_cerrar = await obtener_uno(
        """SELECT COUNT(*) AS n FROM jornadas_temporales
            WHERE salida_en IS NULL AND fecha BETWEEN %s AND %s AND fecha < CURRENT_DATE()""", (desde, hasta))
    return {"desde": desde, "hasta": hasta, "eventos": filas, "total": len(filas),
            "resumen": sorted(resumen.values(), key=lambda r: r["responsable"]),
            "jornadas_sin_cerrar": int(sin_cerrar["n"] or 0)}


def _fechas(desde: dt.date | None, hasta: dt.date | None) -> tuple[dt.date, dt.date]:
    hoy = dt.date.today()
    return desde or hoy.replace(day=1), hasta or hoy


@router.get("/admin/seguridad/auditoria")
async def auditoria(usuario: TH, desde: dt.date | None = None, hasta: dt.date | None = None,
                    guardia: uuid.UUID | None = None) -> dict:
    """Qué hizo cada quien en la garita: para la revisión de Talento Humano y
    para que Finanzas cuadre los pagos del personal temporal."""
    d, h = _fechas(desde, hasta)
    datos = await _auditoria(d, h, str(guardia) if guardia else None)
    datos["eventos"] = [{**e, "responsable_id": str(e["responsable_id"])} for e in datos["eventos"][:500]]
    return datos


@router.get("/admin/seguridad/auditoria.{formato}")
async def auditoria_archivo(formato: Literal["xlsx", "pdf", "csv"], request: Request, usuario: TH,
                            desde: dt.date | None = None, hasta: dt.date | None = None,
                            guardia: uuid.UUID | None = None) -> Response:
    d, h = _fechas(desde, hasta)
    datos = await _auditoria(d, h, str(guardia) if guardia else None)
    await registrar(request, "auditoria_garita_descargada", user_id=str(usuario["id"]), cedula=usuario["cedula"],
                    entidad="access_logs", detalle={"desde": str(d), "hasta": str(h), "formato": formato,
                                                    "registros": datos["total"]})
    filtros = [("Desde", f"{d:%d/%m/%Y}"), ("Hasta", f"{h:%d/%m/%Y}")]
    if guardia and datos["eventos"]:
        filtros.append(("Responsable", datos["eventos"][0]["responsable"]))
    return entregar(Informe(
        titulo="Registro de garita",
        columnas=[("cuando", "Fecha y hora"), ("responsable", "Registró"), ("empresa", "Empresa"),
                  ("accion", "Acción"), ("persona", "Persona"), ("folio", "Permiso Nº"),
                  ("observacion", "Observación / proveedor")],
        filas=datos["eventos"],
        filtros=filtros,
        generado_por=usuario["nombre"],
        nota=(f"{datos['total']} registro(s). Cada línea queda a nombre de quien la registró en la garita."
              + (f" ATENCIÓN: {datos['jornadas_sin_cerrar']} jornada(s) de personal temporal sin salida "
                 "registrada en el período." if datos["jornadas_sin_cerrar"] else "")),
    ), formato)

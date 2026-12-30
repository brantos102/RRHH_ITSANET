"""Informe semanal de calidad de los datos (nivel 2 del agente de mantenimiento).

Cada lunes, con la tarea diaria, cada persona de Talento Humano recibe lo de
su sede que conviene corregir antes de que alguien lo sufra: un año de
servicio registrado sin sus días adicionales, un saldo que no cuadra con sus
períodos, un jefe sin correo (no le llegan las solicitudes), una solicitud
atascada, una revisión del historial sin responder…

Cada indicador es un CONTEO con su comparación contra la semana anterior y
dónde corregirlo. El correo no lleva nombres, cédulas ni correos: el
detalle se ve en el sistema, con sesión iniciada y según el rol de cada uno.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
from html import escape
from typing import Any

from .. import correo
from ..cedula import es_cedula_valida
from ..config import get_settings
from ..db import ejecutar, insertar, obtener_todos, obtener_uno

log = logging.getLogger("rrhh.calidad")

# El personal de seguridad es de otra empresa: no entra en la calidad de los
# datos de la planilla (no tiene jefe, ficha ni vacaciones aquí).
_REGION = "(%(region)s IS NULL OR COALESCE(u.region, 'sierra') = %(region)s) AND u.rol <> 'guardia'"

# clave, título, qué hacer, sección de Administración donde se corrige, SQL que cuenta
INDICADORES: list[tuple[str, str, str, str, str]] = [
    ("adicionales", "Años de servicio sin todos sus días",
     "Años cumplidos registrados con menos días de los que manda la tabla (base + adicionales por antigüedad).",
     "antiguedades",
     f"""SELECT COUNT(DISTINCT p.user_id) AS n FROM vacation_periods p JOIN users u ON u.id = p.user_id
          WHERE u.activo AND {_REGION} AND p.devengado AND NOT p.caducado
            AND p.dias_asignados < dias_por_antiguedad(p.periodo) - 0.009"""),
    ("saldos", "Saldos que no cuadran",
     "El saldo que muestra la ficha no es la suma de sus períodos.", "cotejo",
     f"""SELECT COUNT(*) AS n FROM (
            SELECT u.id FROM users u LEFT JOIN vacation_periods p ON p.user_id = u.id
             WHERE u.activo AND {_REGION}
             GROUP BY u.id, u.dias_vacaciones
            HAVING NOT (u.dias_vacaciones <=> COALESCE(SUM(CASE WHEN NOT p.caducado THEN p.dias_saldo END), 0))) x"""),
    ("jefes_sin_correo", "Jefes sin correo",
     "Tienen personas a cargo pero no reciben por correo las solicitudes que esperan su decisión.", "jefaturas",
     f"""SELECT COUNT(*) AS n FROM users u
          WHERE u.activo AND {_REGION} AND (u.email IS NULL OR u.correo_pendiente)
            AND (u.rol = 'jefe' OR EXISTS (SELECT 1 FROM users s WHERE s.jefe_id = u.id AND s.activo))"""),
    ("sin_jefe", "Colaboradores sin jefe",
     "Sus solicitudes no tienen quién las apruebe primero.", "depuracion",
     f"""SELECT COUNT(*) AS n FROM users u
          WHERE u.activo AND {_REGION} AND u.rol = 'empleado' AND u.jefe_id IS NULL"""),
    ("sin_correo", "Personas sin correo",
     "Sin correo, o con un marcador de la carga inicial: entran por «primer ingreso» y no reciben avisos.", "usuarios",
     f"SELECT COUNT(*) AS n FROM users u WHERE u.activo AND {_REGION} AND (u.email IS NULL OR u.correo_pendiente)"),
    ("atascadas", "Solicitudes atascadas",
     "Llevan más de 2 días esperando al jefe o a Talento Humano.", "pendientes",
     """SELECT COUNT(*) AS n FROM requests r
         WHERE r.estado IN ('pendiente_jefe', 'pendiente_rrhh') AND r.eliminada_en IS NULL
           AND (%(region)s IS NULL OR COALESCE(r.region, 'sierra') = %(region)s)
           AND COALESCE(CASE WHEN r.estado = 'pendiente_rrhh' THEN r.jefe_aprobado_en END, r.created_at)
               < NOW(6) - INTERVAL 48 HOUR"""),
    ("revisiones", "Revisiones del historial sin responder",
     "Colaboradores que objetaron un registro de su historial y esperan respuesta.", "pendientes",
     f"""SELECT COUNT(*) AS n FROM refutaciones_historial h JOIN users u ON u.id = h.user_id
          WHERE h.estado = 'pendiente' AND {_REGION}"""),
    ("fichas_incompletas", "Fichas incompletas",
     "Les falta correo, cargo, área, fecha de nacimiento, teléfono o jefe.", "depuracion",
     f"""SELECT COUNT(*) AS n FROM v_fichas_incompletas f JOIN users u ON u.id = f.user_id WHERE {_REGION}"""),
    ("cuentas_prueba", "Cuentas de prueba",
     "Cuentas que parecen de prueba mezcladas con personas reales.", "depuracion",
     f"""SELECT COUNT(*) AS n FROM v_cuentas_de_prueba c JOIN users u ON u.id = c.user_id WHERE {_REGION}"""),
]
# Lo que impide trabajar hoy pesa más que una ficha a medio llenar.
IMPORTANTES = {"adicionales", "saldos", "jefes_sin_correo", "sin_jefe", "atascadas", "revisiones", "cedulas"}


async def _cedulas_invalidas(region: str | None) -> int:
    """Personas activas sin cédula válida: no pueden entrar al sistema.
    Se validan aquí y solo se cuentan."""
    filas = await obtener_todos(f"SELECT u.cedula FROM users u WHERE u.activo AND {_REGION}", {"region": region})
    return sum(1 for f in filas if not es_cedula_valida(f["cedula"] or ""))


async def indicadores(region: str | None = None) -> list[dict[str, Any]]:
    salida = []
    for clave, titulo, que, donde, sql in INDICADORES:
        try:
            n = int((await obtener_uno(sql, {"region": region}))["n"] or 0)
        except Exception:  # noqa: BLE001 - un indicador que falla no tapa a los demás
            log.exception("Indicador %s", clave)
            n = None
        salida.append({"clave": clave, "titulo": titulo, "cantidad": n, "que": que, "donde": donde,
                       "importante": clave in IMPORTANTES})
    salida.insert(3, {"clave": "cedulas", "titulo": "Personas sin cédula válida",
                      "cantidad": await _cedulas_invalidas(region),
                      "que": "No pueden entrar: el acceso es con la cédula. Corríjala con «Cambiar cédula» en su ficha.",
                      "donde": "usuarios", "importante": True})
    return salida


async def anterior(region: str | None) -> dict[str, int]:
    """Los conteos del último informe guardado de esa sede (para «↑ 2»)."""
    fila = await obtener_uno(
        """SELECT resultados FROM vigilancia
            WHERE tipo = 'calidad' AND JSON_UNQUOTE(JSON_EXTRACT(resultados, '$.region')) <=> %s
              AND creado_en < NOW(6) - INTERVAL 1 DAY
            ORDER BY id DESC LIMIT 1""", (region,))
    if not fila:
        return {}
    datos = fila["resultados"] if isinstance(fila["resultados"], dict) else json.loads(fila["resultados"])
    return {i["clave"]: i["cantidad"] for i in datos.get("indicadores", []) if i.get("cantidad") is not None}


async def con_comparacion(region: str | None) -> list[dict[str, Any]]:
    antes = await anterior(region)
    lista = await indicadores(region)
    for i in lista:
        i["antes"] = antes.get(i["clave"])
        i["cambio"] = None if i["antes"] is None or i["cantidad"] is None else i["cantidad"] - i["antes"]
    return lista


def estado_de(lista: list[dict]) -> str:
    return "advertencia" if any(i["importante"] and i["cantidad"] for i in lista) else "ok"


async def guardar(region: str | None, lista: list[dict], origen: str = "programada", avisados: int = 0) -> None:
    await insertar(
        "INSERT INTO vigilancia (tipo, estado, resultados, origen, avisados) VALUES ('calidad', %s, %s, %s, %s)",
        (estado_de(lista), json.dumps({"region": region, "indicadores": lista}, ensure_ascii=False, default=str),
         origen, avisados))


def _flecha(cambio) -> str:
    if not cambio:
        return ""
    return f" (↑ {cambio} más que la semana pasada)" if cambio > 0 else f" (↓ {-cambio} menos que la semana pasada)"


async def enviar_informe_semanal(hoy: dt.date | None = None) -> dict[str, int]:
    """Los lunes: a cada persona de Talento Humano, lo de su sede."""
    hoy = hoy or dt.date.today()
    if hoy.weekday() != 0:
        return {"enviados": 0, "omitido": 1}
    from ..notificaciones import _marco
    semana = f"{hoy:%G-W%V}"
    url = f"{get_settings().app_url.rstrip('/')}/administracion.html#salud"
    equipo = await obtener_todos("SELECT id, nombre, email, region FROM v_rrhh_por_region")
    por_region: dict[str, list[dict]] = {}
    enviados = 0
    for persona in equipo:
        region = persona["region"] or "sierra"
        if region not in por_region:
            por_region[region] = await con_comparacion(region)
            await guardar(region, por_region[region])
        lista = por_region[region]
        hay = [i for i in lista if i["cantidad"]]
        titulo = (f"Calidad de los datos: {sum(1 for i in hay if i['importante'])} punto(s) por corregir"
                  if hay else "Calidad de los datos: todo en orden")
        intro = ("Esto es lo que conviene corregir esta semana en su sede. El detalle, con nombres, está en el "
                 "sistema." if hay else "Esta semana no hay nada que corregir en los datos de su sede.")
        clave = f"calidad:{persona['id']}:{semana}"
        nuevo = await ejecutar(
            """INSERT INTO notifications (user_id, tipo, severidad, titulo, mensaje, entidad, clave_dedupe, accion_url)
               VALUES (%s, 'informativo', %s, %s, %s, 'calidad', %s, '/administracion.html#salud')
               ON DUPLICATE KEY UPDATE clave_dedupe = clave_dedupe""",
            (str(persona["id"]), "advertencia" if estado_de(lista) != "ok" else "info", titulo, intro, clave))
        if nuevo != 1 or not persona.get("email"):
            continue
        filas = "".join(
            f'<tr><td style="padding:6px 12px 6px 0;font-size:20px;font-weight:700;text-align:right;'
            f'color:{"#be123c" if i["importante"] else "#b45309"}">{i["cantidad"]}</td>'
            f'<td style="padding:6px 0;font-size:14px"><b>{escape(i["titulo"])}</b>'
            f'<span style="color:#64748b">{escape(_flecha(i["cambio"]))}</span><br>'
            f'<span style="font-size:12px;color:#64748b">{escape(i["que"])}</span></td></tr>' for i in hay)
        texto = "\n".join(f"{i['cantidad']:>4}  {i['titulo']}{_flecha(i['cambio'])}" for i in hay)
        cuerpo = (f'<p style="margin:0 0 12px;color:#475569">Hola {escape(persona["nombre"])}: {escape(intro)}</p>'
                  + (f'<table role="presentation" style="width:100%;border-collapse:collapse">{filas}</table>'
                     if hay else ""))
        try:
            await correo.enviar(persona["email"], titulo, f"{titulo}\n\n{intro}\n\n{texto}\n\n{url}\n",
                                _marco(titulo, cuerpo, ("Ver y corregir", url)))
            enviados += 1
        except Exception:  # noqa: BLE001
            log.exception("No salió el informe de calidad")
    return {"enviados": enviados, "sedes": len(por_region)}

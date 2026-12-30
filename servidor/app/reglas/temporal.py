"""Personal temporal: entrada, salida y cierre a mano de una jornada.

Reemplaza a temporal_registrar_entrada, temporal_registrar_salida,
temporal_cerrar_jornada y temporal_semana. Una jornada por operario y día;
sin salida no se puede pagar, y el sistema la señala en vez de inventarla.

Las horas se calculan en la base, con su propio reloj: la entrada la anotó
la base, y restarle la hora del servidor de aplicaciones mezclaría dos relojes.
"""
from __future__ import annotations

import datetime as dt
from typing import Any

from ..db import ejecutar, nuevo_id, obtener_todos, obtener_uno, transaccion
from ..errores import ReglaDeNegocio

_HORAS = "ROUND(TIMESTAMPDIFF(MICROSECOND, entrada_en, {hasta}) / 3600000000, 2)"


def _hhmm(momento) -> str:
    return momento.strftime("%H:%M") if momento else ""


def _limpio(texto) -> str:
    return str(texto if texto is not None else "").strip(" ")


HORAS_ATRAS = 16
DESHACER_MIN = 10


async def momento_indicado(hhmm: str | None) -> dt.datetime | None:
    """La hora que indica el guardia («llegó a las 07:40»), hoy. None = ahora.

    Se acepta solo una hora de hoy, no posterior a ahora y de las últimas
    16 horas: alcanza para anotar a quien entró mientras había fila, y no
    sirve para inventar jornadas de otros días (eso es de Talento Humano)."""
    if not hhmm:
        return None
    import re
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", hhmm.strip()):
        raise ReglaDeNegocio("Indique la hora como HH:MM, por ejemplo 07:40.")
    f = await obtener_uno(
        f"""SELECT TIMESTAMP(CURRENT_DATE(), %s) AS m,
                  TIMESTAMP(CURRENT_DATE(), %s) > NOW(6) + INTERVAL 2 MINUTE AS futura,
                  TIMESTAMP(CURRENT_DATE(), %s) < NOW(6) - INTERVAL {HORAS_ATRAS} HOUR AS vieja""",
        (hhmm.strip() + ":00",) * 3)
    if f["futura"]:
        raise ReglaDeNegocio("La hora no puede ser posterior a la hora actual.")
    if f["vieja"]:
        raise ReglaDeNegocio(f"Solo se puede indicar una hora de las últimas {HORAS_ATRAS} horas. "
                             "Para otros días, Talento Humano corrige la jornada.")
    return f["m"]


async def _operario(temporal_id) -> dict[str, Any]:
    persona = await obtener_uno("SELECT * FROM personal_temporal WHERE id = %s", (str(temporal_id),))
    if persona is None:
        raise ReglaDeNegocio("Ese operario no está registrado")
    return persona


async def registrar_entrada(temporal_id, por, observacion: str | None = None,
                            miembro: str | None = None, momento: dt.datetime | None = None) -> dict[str, Any]:
    async with transaccion():
        persona = await _operario(temporal_id)
        if not persona["activo"]:
            raise ReglaDeNegocio(f"{persona['nombre']} ya no está activo. Reactívelo antes de "
                                 "registrar su jornada.")
        hoy = await obtener_uno(
            "SELECT * FROM jornadas_temporales WHERE temporal_id = %s AND fecha = CURRENT_DATE() FOR UPDATE",
            (str(temporal_id),))
        if hoy is not None:
            if hoy["salida_en"] is None:
                raise ReglaDeNegocio(f"{persona['nombre']} ya tiene su entrada registrada hoy a las "
                                     f"{_hhmm(hoy['entrada_en'])}. Lo que falta es su salida.")
            raise ReglaDeNegocio(f"{persona['nombre']} ya cumplió su jornada de hoy "
                                 f"({_hhmm(hoy['entrada_en'])} a {_hhmm(hoy['salida_en'])}).")
        jornada_id = nuevo_id()
        await ejecutar(
            """INSERT INTO jornadas_temporales (id, temporal_id, registro_entrada, miembro_entrada, observacion,
                                                 entrada_en)
               VALUES (%s, %s, %s, %s, %s, COALESCE(%s, NOW(6)))""",
            (jornada_id, str(temporal_id), por, miembro, _limpio(observacion) or None, momento))
        jornada = await obtener_uno("SELECT * FROM jornadas_temporales WHERE id = %s", (jornada_id,))
    return {"jornada_id": str(jornada_id), "nombre": persona["nombre"], "labor": persona["labor"],
            "entrada": jornada["entrada_en"], "movimiento": "entrada"}


async def registrar_salida(temporal_id, por, observacion: str | None = None,
                           miembro: str | None = None, momento: dt.datetime | None = None) -> dict[str, Any]:
    async with transaccion():
        persona = await _operario(temporal_id)
        jornada = await obtener_uno(
            "SELECT * FROM jornadas_temporales WHERE temporal_id = %s AND fecha = CURRENT_DATE() FOR UPDATE",
            (str(temporal_id),))
        if jornada is None:
            raise ReglaDeNegocio(f"No hay entrada registrada hoy para {persona['nombre']}. "
                                 "No puede salir quien no entró.")
        if jornada["salida_en"] is not None:
            raise ReglaDeNegocio(f"{persona['nombre']} ya registró su salida hoy a las "
                                 f"{_hhmm(jornada['salida_en'])}.")
        if momento is not None and momento < jornada["entrada_en"]:
            raise ReglaDeNegocio(f"La salida no puede ser antes de la entrada ({_hhmm(jornada['entrada_en'])}).")
        await ejecutar(
            f"""UPDATE jornadas_temporales
                   SET salida_en = COALESCE(%s, NOW(6)), horas = {_HORAS.format(hasta='COALESCE(%s, NOW(6))')},
                       registro_salida = %s, miembro_salida = %s,
                       observacion = COALESCE(NULLIF(%s, ''), observacion)
                 WHERE id = %s""",
            (momento, momento, por, miembro, _limpio(observacion), str(jornada["id"])))
        jornada = await obtener_uno("SELECT * FROM jornadas_temporales WHERE id = %s", (str(jornada["id"]),))
    return {"jornada_id": str(jornada["id"]), "nombre": persona["nombre"],
            "entrada": jornada["entrada_en"], "salida": jornada["salida_en"],
            "horas": jornada["horas"], "movimiento": "salida"}


async def deshacer(jornada_id, movimiento: str, por, es_th: bool) -> dict[str, Any]:
    """Deshacer una entrada o una salida marcada por error (el botón de al
    lado, la persona equivocada). Solo quien la registró y solo durante
    unos minutos; después, Talento Humano."""
    async with transaccion():
        j = await obtener_uno(
            f"""SELECT j.*, t.nombre,
                      j.created_at > NOW(6) - INTERVAL {DESHACER_MIN} MINUTE AS entrada_reciente,
                      j.updated_at > NOW(6) - INTERVAL {DESHACER_MIN} MINUTE AS salida_reciente
                 FROM jornadas_temporales j JOIN personal_temporal t ON t.id = j.temporal_id
                WHERE j.id = %s FOR UPDATE""", (str(jornada_id),))
        if j is None:
            raise ReglaDeNegocio("Esa jornada ya no existe.")
        if movimiento == "entrada":
            if j["salida_en"] is not None:
                raise ReglaDeNegocio("Ya tiene salida: deshaga primero la salida.")
            if not es_th and (str(j["registro_entrada"]) != str(por) or not j["entrada_reciente"]):
                raise ReglaDeNegocio(f"Solo quien la registró puede deshacerla, y en los primeros {DESHACER_MIN} "
                                     "minutos. Después, Talento Humano.")
            await ejecutar("DELETE FROM jornadas_temporales WHERE id = %s", (str(jornada_id),))
        else:
            if j["salida_en"] is None:
                raise ReglaDeNegocio("Esa jornada no tiene salida que deshacer.")
            if not es_th and (str(j["registro_salida"]) != str(por) or not j["salida_reciente"]):
                raise ReglaDeNegocio(f"Solo quien la registró puede deshacerla, y en los primeros {DESHACER_MIN} "
                                     "minutos. Después, Talento Humano.")
            await ejecutar("""UPDATE jornadas_temporales SET salida_en = NULL, horas = NULL,
                                     registro_salida = NULL, miembro_salida = NULL WHERE id = %s""",
                           (str(jornada_id),))
    return {"nombre": j["nombre"], "entrada": j["entrada_en"], "salida": j["salida_en"]}


async def cerrar_jornada(jornada_id, salida: dt.datetime, por, motivo: str | None) -> dict[str, Any]:
    """Talento Humano cierra a mano una jornada que quedó sin salida."""
    quien = await obtener_uno("SELECT rol FROM users WHERE id = %s", (str(por),))
    if quien is None or quien["rol"] not in ("rrhh", "admin"):
        raise ReglaDeNegocio("Solo Talento Humano cierra a mano una jornada")
    if len(_limpio(motivo)) < 10:
        raise ReglaDeNegocio("Explique por qué se cierra a mano: queda en la bitácora")
    async with transaccion():
        jornada = await obtener_uno("SELECT * FROM jornadas_temporales WHERE id = %s FOR UPDATE",
                                    (str(jornada_id),))
        if jornada is None:
            raise ReglaDeNegocio("Esa jornada no existe")
        if jornada["salida_en"] is not None:
            raise ReglaDeNegocio("Esa jornada ya está cerrada")
        if (await obtener_uno("SELECT %s < entrada_en AS antes FROM jornadas_temporales WHERE id = %s",
                              (salida, str(jornada_id))))["antes"]:
            raise ReglaDeNegocio("La salida no puede ser anterior a la entrada")
        await ejecutar(
            f"""UPDATE jornadas_temporales
                   SET salida_en = %s, horas = {_HORAS.format(hasta='%s')},
                       registro_salida = %s,
                       observacion = CONCAT(TRIM(COALESCE(CONCAT(observacion, ' · '), '')),
                                            'Cerrada a mano: ', %s)
                 WHERE id = %s""",
            (salida, salida, str(por), _limpio(motivo), str(jornada_id)))
        jornada = await obtener_uno("SELECT * FROM jornadas_temporales WHERE id = %s", (str(jornada_id),))
    return {"jornada_id": str(jornada_id), "horas": jornada["horas"], "salida": jornada["salida_en"]}


async def semana(desde: dt.date | None = None, hasta: dt.date | None = None) -> list[dict[str, Any]]:
    """Jornadas y horas por operario. De lunes a domingo de la semana en
    curso si no se dice otra cosa: es como se liquida."""
    return await obtener_todos(
        """SELECT t.id AS temporal_id, t.cedula, t.nombre, t.labor, t.proveedor,
                  COUNT(j.id) AS jornadas,
                  COALESCE(SUM(j.horas), 0) AS horas,
                  COALESCE(SUM(j.salida_en IS NULL), 0) AS sin_cerrar,
                  MIN(j.fecha) AS primera,
                  MAX(j.fecha) AS ultima
             FROM personal_temporal t
             JOIN jornadas_temporales j ON j.temporal_id = t.id
             CROSS JOIN (SELECT COALESCE(%s, CURRENT_DATE() - INTERVAL WEEKDAY(CURRENT_DATE()) DAY) AS desde,
                                COALESCE(%s, CURRENT_DATE() - INTERVAL WEEKDAY(CURRENT_DATE()) DAY
                                             + INTERVAL 6 DAY) AS hasta) r
            WHERE j.fecha BETWEEN r.desde AND r.hasta
            GROUP BY t.id, t.cedula, t.nombre, t.labor, t.proveedor
            ORDER BY t.nombre""", (desde, hasta))

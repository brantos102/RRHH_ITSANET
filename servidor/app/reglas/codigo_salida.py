"""Código numérico de salida: 8 dígitos que valen lo mismo que el QR.

Existe porque algunas tabletas de garita no logran leer con su cámara el QR
que el colaborador muestra en su teléfono. El guardia escribe el código y
la validación es exactamente la del QR: mismas fechas, mismas horas, mismo
«ya usado» y misma bitácora.

Seguridad: 8 dígitos son 90 millones de combinaciones y solo valen los de
permisos aprobados y vigentes HOY. Además, una garita que escribe muchos
códigos equivocados seguidos queda en pausa unos minutos, y cada intento
queda registrado a su nombre (y al del guardia de turno).
"""
from __future__ import annotations

import re
import secrets

from ..db import ejecutar, obtener_uno

INTENTOS_MAXIMOS = 10          # códigos equivocados por garita...
VENTANA_MINUTOS = 15           # ...en este tiempo
OBSERVACION_FALLO = "Código numérico no encontrado"


def normalizar(texto: str | None) -> str | None:
    """«1234 5678», «1234-5678» o «12345678» → «12345678». None si no es eso."""
    if not texto or not re.fullmatch(r"[\d\s.-]+", texto.strip()):
        return None
    cifras = re.sub(r"\D", "", texto)
    return cifras if len(cifras) == 8 else None


def mostrar(codigo: str | None) -> str | None:
    """Como se lee en voz alta y se escribe sin equivocarse: «1234 5678»."""
    return f"{codigo[:4]} {codigo[4:]}" if codigo else None


async def asegurar(request_id) -> str | None:
    """El código de un permiso aprobado (con QR); lo crea la primera vez."""
    solicitud = await obtener_uno("SELECT qr_hash FROM requests WHERE id = %s", (str(request_id),))
    if not solicitud or not solicitud["qr_hash"]:
        return None
    fila = await obtener_uno("SELECT codigo FROM codigos_salida WHERE request_id = %s", (str(request_id),))
    if fila:
        return fila["codigo"]
    for _ in range(8):
        codigo = str(secrets.randbelow(90_000_000) + 10_000_000)
        try:
            await ejecutar("INSERT INTO codigos_salida (request_id, codigo) VALUES (%s, %s)",
                           (str(request_id), codigo))
            return codigo
        except Exception:  # noqa: BLE001 - código repetido, o lo creó otra petición a la vez
            fila = await obtener_uno("SELECT codigo FROM codigos_salida WHERE request_id = %s",
                                     (str(request_id),))
            if fila:
                return fila["codigo"]
    raise RuntimeError("No se pudo generar el código de salida.")


async def qr_de(codigo: str) -> str | None:
    """El QR (qr_hash) del permiso al que corresponde el código, o None."""
    fila = await obtener_uno(
        """SELECT r.qr_hash FROM codigos_salida c JOIN requests r ON r.id = c.request_id
            WHERE c.codigo = %s""", (codigo,))
    return str(fila["qr_hash"]) if fila and fila["qr_hash"] else None


async def demasiados_intentos(guardia_id) -> bool:
    fila = await obtener_uno(
        f"""SELECT COUNT(*) AS n FROM access_logs
             WHERE guardia_id = %s AND NOT autorizado AND observacion = %s
               AND created_at > NOW(6) - INTERVAL {VENTANA_MINUTOS} MINUTE""",
        (str(guardia_id), OBSERVACION_FALLO))
    return int(fila["n"] or 0) >= INTENTOS_MAXIMOS

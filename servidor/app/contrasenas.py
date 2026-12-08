"""Contraseñas de los guardias: se guardan con scrypt, nunca en claro.

scrypt viene con Python (hashlib) y está pensado para que adivinar por
fuerza bruta sea caro. Cada contraseña lleva su propia sal aleatoria; el
texto guardado dice los parámetros, así se pueden endurecer en el futuro sin
invalidar las ya guardadas.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets

N, R, P, LARGO = 2 ** 14, 8, 1, 32


def cifrar(contrasena: str) -> str:
    sal = secrets.token_bytes(16)
    h = hashlib.scrypt(contrasena.encode(), salt=sal, n=N, r=R, p=P, dklen=LARGO)
    return f"scrypt${N}${R}${P}${sal.hex()}${h.hex()}"


def verificar(contrasena: str, guardado: str | None) -> bool:
    try:
        tipo, n, r, p, sal, h = (guardado or "").split("$")
        if tipo != "scrypt":
            return False
        calculado = hashlib.scrypt(contrasena.encode(), salt=bytes.fromhex(sal),
                                   n=int(n), r=int(r), p=int(p), dklen=len(bytes.fromhex(h)))
        return hmac.compare_digest(calculado, bytes.fromhex(h))
    except Exception:  # noqa: BLE001 - un texto guardado dañado nunca deja entrar
        return False


def problema(contrasena: str, *, usuario: str = "", cedula: str = "") -> str | None:
    """Por qué una contraseña nueva no sirve, o None si sirve."""
    if len(contrasena) < 8:
        return "La contraseña debe tener al menos 8 caracteres."
    if not re.search(r"[A-Za-zÁÉÍÓÚÑáéíóúñ]", contrasena) or not re.search(r"\d", contrasena):
        return "La contraseña debe tener letras y números."
    bajo = contrasena.lower()
    if usuario and usuario.lower() in bajo or cedula and cedula in contrasena:
        return "La contraseña no puede contener su usuario ni su cédula."
    if bajo in {"12345678", "password1", "contrasena1", "garita123", "seguridad1", "qwerty123"}:
        return "Esa contraseña es demasiado fácil de adivinar."
    return None


def normalizar_usuario(texto: str) -> str:
    return (texto or "").strip().lower()


USUARIO_VALIDO = re.compile(r"^[a-z0-9][a-z0-9._-]{3,39}$")

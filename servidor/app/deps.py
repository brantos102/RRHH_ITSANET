"""Dependencias de FastAPI: usuario autenticado y control de rol."""
from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from . import registro
from .db import obtener_uno
from .security import leer_token

esquema = HTTPBearer(auto_error=False)

SQL_PERFIL = """
    select u.id, u.cedula, u.nombre, u.email, u.rol, u.telefono, u.cargo,
           u.departamento, u.fecha_ingreso, u.dias_vacaciones, u.logros,
           u.jefe_id, u.activo, u.region, u.ciudad, u.correo_pendiente, u.foto_url,
           u.cuenta_compartida, u.empresa_externa,
           anios_cumplidos(u.fecha_ingreso) as anios_servicio,
           j.nombre as jefe_nombre
    from users u
    left join users j on j.id = u.jefe_id
    where u.id = %s and u.activo
"""


async def usuario_actual(
    request: Request,
    credenciales: Annotated[HTTPAuthorizationCredentials | None, Depends(esquema)],
) -> dict:
    if credenciales is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Debe iniciar sesión.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    datos = leer_token(credenciales.credentials)
    perfil = await obtener_uno(SQL_PERFIL, (datos["sub"],))
    if perfil is not None:
        # La sesión tiene que seguir abierta: se cierra al salir, al entrar
        # desde otro dispositivo o cuando Talento Humano la corta.
        from .reglas import sesiones
        await sesiones.verificar(datos.get("sid"), datos["sub"])
        perfil["sid"] = datos.get("sid")

    if perfil is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Usuario no encontrado o inactivo.",
        )

    # A partir de aquí cada línea del registro lleva la cédula. Sin esto, un
    # error solo dice qué ruta falló, y «a alguien le falla aprobar» no se
    # puede reproducir; con la cédula se sabe qué rol, qué región y qué
    # solicitudes tenía delante quien lo sufrió.
    registro.usuario_actual_log.set(perfil["cedula"])
    # También en el scope: la línea final de cada petición la escribe un
    # middleware que corre en otro contexto y no vería la variable.
    request.state.quien = perfil["cedula"]
    if perfil["rol"] == "guardia":
        ruta = request.scope.get("path", "")
        if not permitido_a_garita(ruta):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={
                "mensaje": "Su usuario es de garita: solo puede habilitar salidas y registrar al personal temporal.",
                "codigo": "solo_garita"})
        perfil["miembro"] = None
        if perfil.get("cuenta_compartida"):
            # Cuenta de garita compartida: quién está de turno lo guarda la sesión.
            turno = await obtener_uno(
                """SELECT m.id, m.nombre FROM sesiones s
                     JOIN miembros_garita m ON m.id = s.miembro_garita_id AND m.activo
                    WHERE s.id = %s""", (perfil.get("sid"),))
            perfil["miembro"] = turno and {"id": str(turno["id"]), "nombre": turno["nombre"]}
            request.state.miembro_garita = perfil["miembro"]
            ruta_sin_api = ruta[4:] if ruta.startswith("/api/") else ruta
            if (turno is None and request.method not in ("GET", "HEAD")
                    and not ruta_sin_api.startswith(("/garita/turno", "/garita/miembros", "/auth/"))):
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
                    "mensaje": "Antes de registrar, elija quién está de turno en la garita.",
                    "codigo": "elegir_turno"})
    return perfil


# El personal de seguridad es de una empresa contratada: no pide permisos ni
# vacaciones aquí, no tiene ficha laboral ni ve datos de los colaboradores.
# Lo que puede hacer es una lista cerrada; todo lo demás se le niega en el
# servidor, aunque escriba la dirección a mano. Lo que hace queda a su nombre
# y lo auditan Talento Humano y Finanzas.
RUTAS_GARITA = (
    "/garita/",                   # validar salidas por permiso, retornos y visitas
    "/temporal",                  # entradas y salidas del personal temporal (lo de TH lo filtra su rol)
    "/auth/me",                   # su sesión
    "/auth/cerrar-sesion",
    "/auth/mis-sesiones",
    "/auth/mis-notificaciones",
    "/auth/garita/contrasena",    # cambiar su contraseña
)


def permitido_a_garita(ruta: str) -> bool:
    ruta = ruta[4:] if ruta.startswith("/api/") else ruta
    return any(ruta == p.rstrip("/") or ruta.startswith(p if p.endswith("/") else p + "/") or ruta == p
               for p in RUTAS_GARITA)


def turno_de(usuario: dict) -> str | None:
    """El guardia de turno (id) de una cuenta de garita compartida, o None."""
    return (usuario.get("miembro") or {}).get("id")


def exigir_rol(*roles: str):
    """Restringe un endpoint a ciertos roles."""

    async def verificar(usuario: Annotated[dict, Depends(usuario_actual)]) -> dict:
        if usuario["rol"] not in roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="No tiene permisos para esta operación.",
            )
        return usuario

    return verificar

"""Ingreso de los guardias con usuario y contraseña.

Los guardias son de una empresa contratada, rotan, y muchos no tienen un
correo al que llegue el código de acceso. Entran con un usuario y una
contraseña propios, asociados a su nombre completo y a su cédula: así lo que
registran en la garita queda a nombre de una persona identificada.

- La contraseña se guarda cifrada (scrypt). La que pone Talento Humano es
  temporal: se cambia en el primer ingreso.
- Cinco intentos fallidos con un usuario en 15 minutos lo bloquean ese rato.
- Un guardia nuevo puede pedir su acceso desde la pantalla de ingreso: queda
  inactivo hasta que Talento Humano lo aprueba (Administración › Personal de
  seguridad).
- El mensaje de error es siempre el mismo: no revela si el usuario existe.
"""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field, field_validator

from .. import contrasenas
from ..audit import ip_del_cliente, registrar
from ..cedula import es_cedula_valida, normalizar_cedula
from ..db import ejecutar, nuevo_id, obtener_uno
from ..deps import exigir_rol
from ..reglas import ingreso, sesiones
from ..reglas import sedes as reglas_sedes
from ..schemas import Perfil, Sesion
from ..security import emitir_token, expiracion_nueva

router = APIRouter(prefix="/auth/garita", tags=["Ingreso de garita"])
Guardia = Annotated[dict, Depends(exigir_rol("guardia"))]

INTENTOS = 5
VENTANA_MIN = 15
ERROR = "Usuario o contraseña incorrectos."


class Credenciales(BaseModel):
    usuario: str = Field(..., max_length=60)
    contrasena: str = Field(..., max_length=200)


async def _bloqueado(usuario: str) -> bool:
    """Cinco intentos fallidos en 15 minutos bloquean el usuario. Cuentan
    solo los posteriores a su último ingreso correcto o a que Talento Humano
    le restableciera la contraseña: restablecerla lo desbloquea al momento."""
    fila = await obtener_uno(
        f"""SELECT COUNT(*) AS n FROM audit_logs f
             WHERE f.accion = 'garita_ingreso_fallido'
               AND JSON_UNQUOTE(JSON_EXTRACT(f.detalle, '$.usuario')) = %s
               AND f.created_at > NOW(6) - INTERVAL {VENTANA_MIN} MINUTE
               AND f.created_at > COALESCE((
                     SELECT MAX(r.created_at) FROM audit_logs r JOIN users u ON u.usuario = %s
                      WHERE r.created_at > NOW(6) - INTERVAL {VENTANA_MIN} MINUTE
                        AND ((r.accion = 'sesion_iniciada' AND r.user_id = u.id)
                          OR (r.accion = 'guardia_modificado' AND r.entidad_id = u.id
                              AND JSON_EXTRACT(r.detalle, '$.contrasena_restablecida') = TRUE))),
                   '1970-01-01')""", (usuario, usuario))
    return int(fila["n"] or 0) >= INTENTOS


@router.post("/ingresar", response_model=Sesion)
async def ingresar(datos: Credenciales, request: Request) -> Sesion:
    usuario = contrasenas.normalizar_usuario(datos.usuario)
    if await _bloqueado(usuario):
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail={
            "mensaje": f"Demasiados intentos fallidos. Espere {VENTANA_MIN} minutos o pida a Talento Humano "
                       "que le restablezca la contraseña."})
    u = await obtener_uno(
        """SELECT id, cedula, nombre, email, rol, cargo, departamento, telefono, fecha_ingreso,
                  contrasena_hash, contrasena_temporal, activo, acceso_solicitado_en
             FROM users WHERE usuario = %s""", (usuario,))
    if (u is None or u["rol"] != "guardia" or not u["activo"]
            or not contrasenas.verificar(datos.contrasena, u["contrasena_hash"])):
        motivo = ("sin_usuario" if u is None else "pendiente" if u["acceso_solicitado_en"] and not u["activo"]
                  else "inactivo" if not u["activo"] else "no_es_garita" if u["rol"] != "guardia"
                  else "contrasena")
        await registrar(request, "garita_ingreso_fallido", user_id=str(u["id"]) if u else None,
                        detalle={"usuario": usuario, "motivo": motivo})
        if u is not None and motivo == "pendiente":
            raise HTTPException(status_code=403, detail={
                "mensaje": "Su acceso todavía no fue aprobado por Talento Humano."})
        raise HTTPException(status_code=401, detail={"mensaje": ERROR})

    expira = expiracion_nueva()
    sid, cerradas = await sesiones.abrir(str(u["id"]), request, expira, request.headers.get("x-dispositivo"))
    token, expira = emitir_token(str(u["id"]), u["cedula"], u["rol"], sid=sid, expira=expira)
    await registrar(request, "sesion_iniciada", user_id=str(u["id"]), cedula=u["cedula"],
                    detalle={"rol": u["rol"], "sesion": sid, "metodo": "usuario_y_contrasena",
                             "dispositivo": sesiones.describir_dispositivo(request.headers.get("user-agent")),
                             "cerradas_en_otros": len(cerradas)})
    return Sesion(
        access_token=token, expira_en=expira,
        sesiones_cerradas=[c["dispositivo"] or "otro dispositivo" for c in cerradas],
        cambiar_contrasena=bool(u["contrasena_temporal"]),
        perfil=Perfil(
            id=str(u["id"]), cedula=u["cedula"], nombre=u["nombre"], email=u["email"], rol=u["rol"],
            cargo=u["cargo"], departamento=u["departamento"], telefono=u["telefono"],
            fecha_ingreso=u["fecha_ingreso"], anios_servicio=0, dias_vacaciones=0.0, jefe_nombre=None,
            logros=[], pendientes=await ingreso.pendientes(u["id"]), tiene_foto=False),
    )


class CambioContrasena(BaseModel):
    actual: str = Field(..., max_length=200)
    nueva: str = Field(..., max_length=200)


@router.post("/contrasena")
async def cambiar_contrasena(datos: CambioContrasena, request: Request, guardia: Guardia) -> dict:
    u = await obtener_uno("SELECT usuario, cedula, contrasena_hash FROM users WHERE id = %s", (str(guardia["id"]),))
    if not u or not u["contrasena_hash"] or not contrasenas.verificar(datos.actual, u["contrasena_hash"]):
        raise HTTPException(status_code=422, detail={"mensaje": "La contraseña actual no es correcta."})
    if datos.nueva == datos.actual:
        raise HTTPException(status_code=422, detail={"mensaje": "La nueva contraseña debe ser distinta."})
    falla = contrasenas.problema(datos.nueva, usuario=u["usuario"] or "", cedula=u["cedula"])
    if falla:
        raise HTTPException(status_code=422, detail={"mensaje": falla})
    await ejecutar("UPDATE users SET contrasena_hash = %s, contrasena_temporal = FALSE WHERE id = %s",
                   (contrasenas.cifrar(datos.nueva), str(guardia["id"])))
    await registrar(request, "garita_contrasena_cambiada", user_id=str(guardia["id"]), cedula=guardia["cedula"])
    return {"mensaje": "Contraseña cambiada. Desde ahora entre con la nueva."}


class SolicitudAcceso(BaseModel):
    cedula: str
    nombre: str = Field(..., min_length=5, max_length=120)
    empresa: str = Field(..., min_length=2, max_length=120)
    usuario: str = Field(..., max_length=40)
    contrasena: str = Field(..., max_length=200)
    region: str = Field("sierra", max_length=20)

    @field_validator("cedula")
    @classmethod
    def validar(cls, v: str) -> str:
        limpia = normalizar_cedula(v)
        if not es_cedula_valida(limpia):
            raise ValueError("La cédula no es válida.")
        return limpia


@router.post("/solicitar-acceso", status_code=202)
async def solicitar_acceso(datos: SolicitudAcceso, request: Request) -> dict:
    """Un guardia nuevo pide su acceso. Queda INACTIVO hasta que Talento
    Humano lo apruebe: nadie entra a la garita solo por haberse registrado."""
    ip = ip_del_cliente(request)
    recientes = await obtener_uno(
        """SELECT COUNT(*) AS n FROM audit_logs WHERE accion = 'garita_acceso_solicitado'
             AND ip = %s AND created_at > NOW(6) - INTERVAL 1 HOUR""", (ip,))
    if int(recientes["n"] or 0) >= 5:
        raise HTTPException(status_code=429, detail={"mensaje": "Demasiadas solicitudes desde este equipo. Intente más tarde."})
    # Tope general: la IP se puede disfrazar, el total de solicitudes pendientes no.
    pendientes = await obtener_uno(
        """SELECT COUNT(*) AS n FROM users
            WHERE acceso_solicitado_en IS NOT NULL AND acceso_solicitado_en > NOW(6) - INTERVAL 1 HOUR""")
    if int(pendientes["n"] or 0) >= 20:
        raise HTTPException(status_code=429, detail={"mensaje": "Hay demasiadas solicitudes pendientes. Pida a Talento Humano que revise las actuales."})
    usuario = contrasenas.normalizar_usuario(datos.usuario)
    if not contrasenas.USUARIO_VALIDO.match(usuario):
        raise HTTPException(status_code=422, detail={
            "mensaje": "El usuario debe tener de 4 a 40 letras, números, punto, guion o guion bajo, sin espacios."})
    falla = contrasenas.problema(datos.contrasena, usuario=usuario, cedula=datos.cedula)
    if falla:
        raise HTTPException(status_code=422, detail={"mensaje": falla})
    await reglas_sedes.validar(datos.region)
    if await obtener_uno("SELECT 1 AS x FROM users WHERE usuario = %s", (usuario,)):
        raise HTTPException(status_code=409, detail={"mensaje": "Ese usuario ya está en uso. Elija otro."})
    ya = await obtener_uno("SELECT activo, rol, acceso_solicitado_en FROM users WHERE cedula = %s", (datos.cedula,))
    if ya:
        # No se dice a quién pertenece: solo qué hacer.
        raise HTTPException(status_code=409, detail={"mensaje": (
            "Ya hay una solicitud con esa cédula esperando a Talento Humano." if ya["acceso_solicitado_en"]
            else "Esa cédula ya está registrada. Pida a Talento Humano que le asigne usuario y contraseña.")})
    nuevo = nuevo_id()
    nombre = " ".join(p.capitalize() for p in " ".join(datos.nombre.split()).split(" "))
    await ejecutar(
        """INSERT INTO users (id, cedula, nombre, rol, cargo, departamento, fecha_ingreso, region, ciudad,
                              empresa_externa, dias_vacaciones, activo, usuario, contrasena_hash,
                              contrasena_temporal, acceso_solicitado_en)
           VALUES (%s, %s, %s, 'guardia', 'Guardia de seguridad', 'Seguridad Corporativa', CURRENT_DATE(), %s,
                   (SELECT sede FROM regiones WHERE codigo = %s), %s, 0, FALSE, %s, %s, FALSE, NOW(6))""",
        (nuevo, datos.cedula, nombre, datos.region, datos.region, " ".join(datos.empresa.split()),
         usuario, contrasenas.cifrar(datos.contrasena)))
    await registrar(request, "garita_acceso_solicitado", entidad="users", entidad_id=str(nuevo),
                    detalle={"cedula": datos.cedula, "nombre": nombre, "empresa": datos.empresa, "usuario": usuario})
    # Aviso en la campana de Talento Humano de esa sede.
    await ejecutar(
        """INSERT INTO notifications (user_id, tipo, severidad, titulo, mensaje, entidad, entidad_id, accion_url)
           SELECT t.id, 'informativo', 'advertencia', 'Un guardia pide acceso a la garita', %s, 'users', %s,
                  '/administracion.html#seguridad'
             FROM v_rrhh_por_region t WHERE t.region = %s""",
        (f"{nombre} ({datos.empresa}) pidió acceso con el usuario «{usuario}». Apruébela o rechácela en "
         "Administración › Personal de seguridad.", str(nuevo), datos.region))
    return {"mensaje": "Solicitud enviada. Podrá entrar cuando Talento Humano la apruebe."}

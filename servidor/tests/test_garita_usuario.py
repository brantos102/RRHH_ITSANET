"""Guardias que entran con usuario y contraseña (sin correo)."""
from __future__ import annotations

import uuid

from app.db import ejecutar, obtener_uno
from tests.test_reglas_nuevas import auth, rrhh_auth  # noqa: F401

CEDULA = "0955500046"
CEDULA_2 = "0955500053"
# Los intentos fallidos quedan en la bitácora (que no se borra) y bloquean el
# usuario 15 minutos: cada ejecución usa usuarios propios.
SUF = uuid.uuid4().hex[:6]
PEDRO, MARIA, EMPLEADO = f"pedro.{SUF}", f"maria.{SUF}", f"empleado.{SUF}"


async def _limpiar():
    await ejecutar("DELETE FROM users WHERE cedula IN (%s, %s)", (CEDULA, CEDULA_2))


async def test_alta_con_usuario_y_primer_ingreso(cliente, auth, rrhh_auth):
    await _limpiar()
    try:
        base = {"cedula": CEDULA, "nombre": "Pedro Guardia Clave", "empresa": "Seguridad Andina S.A."}
        # Sin correo ni usuario, no.
        assert (await cliente.post("/admin/seguridad/guardias", headers=rrhh_auth, json=base)).status_code == 422
        # Contraseña débil, no.
        r = await cliente.post("/admin/seguridad/guardias", headers=rrhh_auth,
                               json={**base, "usuario": PEDRO, "contrasena": "12345678"})
        assert r.status_code == 422
        r = await cliente.post("/admin/seguridad/guardias", headers=rrhh_auth,
                               json={**base, "usuario": PEDRO.title(), "contrasena": "Inicio2026"})
        assert r.status_code == 201, r.text
        fila = await obtener_uno("SELECT usuario, contrasena_hash, email FROM users WHERE cedula = %s", (CEDULA,))
        assert fila["usuario"] == PEDRO and fila["email"] is None
        assert "Inicio2026" not in fila["contrasena_hash"]           # nunca en claro

        # Entra; debe cambiar la contraseña temporal.
        r = await cliente.post("/auth/garita/ingresar", json={"usuario": PEDRO.upper(), "contrasena": "Inicio2026"})
        assert r.status_code == 200, r.text
        assert r.json()["cambiar_contrasena"] is True and r.json()["perfil"]["rol"] == "guardia"
        g = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert (await cliente.get("/garita/hoy", headers=g)).status_code == 200
        assert (await cliente.get("/auth/me", headers=g)).status_code == 200
        r = await cliente.post("/auth/garita/contrasena", headers=g,
                               json={"actual": "Inicio2026", "nueva": "Garita2026nueva"})
        assert r.status_code == 200
        assert (await cliente.post("/auth/garita/ingresar",
                                   json={"usuario": PEDRO, "contrasena": "Inicio2026"})).status_code == 401
        r = await cliente.post("/auth/garita/ingresar", json={"usuario": PEDRO, "contrasena": "Garita2026nueva"})
        assert r.status_code == 200 and r.json()["cambiar_contrasena"] is False

        # Talento Humano la restablece: se cierran sus sesiones y vuelve a ser temporal.
        gid = (await obtener_uno("SELECT id FROM users WHERE cedula = %s", (CEDULA,)))["id"]
        g = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = await cliente.patch(f"/admin/seguridad/guardias/{gid}", headers=rrhh_auth,
                                json={"nueva_contrasena": "Olvido2026x", "motivo": "La olvidó"})
        assert r.status_code == 200, r.text
        assert (await cliente.get("/garita/hoy", headers=g)).status_code == 401
        r = await cliente.post("/auth/garita/ingresar", json={"usuario": PEDRO, "contrasena": "Olvido2026x"})
        assert r.json()["cambiar_contrasena"] is True

        # Bloqueado por intentos fallidos: Talento Humano le restablece la contraseña y entra al momento.
        for _ in range(5):
            await cliente.post("/auth/garita/ingresar", json={"usuario": PEDRO, "contrasena": "Equivocada1"})
        r = await cliente.post("/auth/garita/ingresar", json={"usuario": PEDRO, "contrasena": "Olvido2026x"})
        assert r.status_code == 429
        r = await cliente.patch(f"/admin/seguridad/guardias/{gid}", headers=rrhh_auth,
                                json={"nueva_contrasena": "Desbloqueo2026", "motivo": "Se bloqueó"})
        assert r.status_code == 200, r.text
        r = await cliente.post("/auth/garita/ingresar", json={"usuario": PEDRO, "contrasena": "Desbloqueo2026"})
        assert r.status_code == 200, r.text
    finally:
        await _limpiar()


async def test_intentos_fallidos_bloquean_y_no_revelan_nada(cliente):
    usuario = f"nadie.{uuid.uuid4().hex[:8]}"      # la bitácora no se borra: uno nuevo cada vez
    for _ in range(5):
        r = await cliente.post("/auth/garita/ingresar", json={"usuario": usuario, "contrasena": "Equivocada1"})
        assert r.status_code == 401 and r.json()["detail"]["mensaje"] == "Usuario o contraseña incorrectos."
    r = await cliente.post("/auth/garita/ingresar", json={"usuario": usuario, "contrasena": "Equivocada1"})
    assert r.status_code == 429


async def test_un_empleado_no_entra_por_la_garita_con_contrasena(cliente, empleado):
    await ejecutar("UPDATE users SET usuario = %s, contrasena_hash = %s WHERE id = %s",
                   (EMPLEADO, __import__("app.contrasenas", fromlist=["cifrar"]).cifrar("Clave2026x"), empleado["id"]))
    r = await cliente.post("/auth/garita/ingresar", json={"usuario": EMPLEADO, "contrasena": "Clave2026x"})
    assert r.status_code == 401


async def test_solicitud_de_acceso_espera_aprobacion(cliente, auth, rrhh_auth):
    await _limpiar()
    try:
        datos = {"cedula": CEDULA_2, "nombre": "maria  guardia nueva", "empresa": "Seguridad Andina S.A.",
                 "usuario": MARIA, "contrasena": "Turno2026x", "region": "sierra"}
        # La bitácora no se borra y limita 5 solicitudes por hora y equipo: un equipo nuevo cada vez.
        equipo = {"x-forwarded-for": f"10.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250}.{uuid.uuid4().int % 250}"}
        r = await cliente.post("/auth/garita/solicitar-acceso", json=datos, headers=equipo)
        assert r.status_code == 202, r.text
        assert (await cliente.post("/auth/garita/solicitar-acceso", json=datos, headers=equipo)).status_code == 409
        # Hasta que Talento Humano apruebe, no entra.
        r = await cliente.post("/auth/garita/ingresar", json={"usuario": MARIA, "contrasena": "Turno2026x"})
        assert r.status_code == 403
        s = (await cliente.get("/admin/seguridad", headers=rrhh_auth)).json()
        pendiente = next(x for x in s["solicitudes"] if x["cedula"] == CEDULA_2)
        assert pendiente["nombre"] == "Maria Guardia Nueva"
        assert not any(x["id"] == pendiente["id"] for x in s["guardias"])
        r = await cliente.post(f"/admin/seguridad/solicitudes/{pendiente['id']}", headers=rrhh_auth,
                               json={"aprobar": True})
        assert r.status_code == 200
        r = await cliente.post("/auth/garita/ingresar", json={"usuario": MARIA, "contrasena": "Turno2026x"})
        assert r.status_code == 200 and r.json()["cambiar_contrasena"] is False
        # Rechazar borra la solicitud.
        await _limpiar()
        await cliente.post("/auth/garita/solicitar-acceso", json=datos, headers=equipo)
        uid = (await obtener_uno("SELECT id FROM users WHERE cedula = %s", (CEDULA_2,)))["id"]
        r = await cliente.post(f"/admin/seguridad/solicitudes/{uid}", headers=rrhh_auth, json={"aprobar": False})
        assert r.status_code == 200
        assert await obtener_uno("SELECT 1 AS x FROM users WHERE cedula = %s", (CEDULA_2,)) is None
    finally:
        await _limpiar()

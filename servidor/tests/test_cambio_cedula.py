"""Corregir la cédula desde el sistema y diagnosticar por qué no llega el código.

Cambiarla a mano en la base dejaba a la persona sin poder entrar sin que
nadie supiera por qué: la pantalla de ingreso responde lo mismo exista o no
la cédula (para no revelar quién está registrado)."""
from __future__ import annotations

from app import correo
from app.db import ejecutar, obtener_uno
from tests.conftest import CEDULA_PRUEBA
from tests.test_reglas_nuevas import auth, rrhh_auth  # noqa: F401

NUEVA = "1710000009"


async def test_talento_humano_corrige_la_cedula_y_la_persona_entra_con_la_nueva(
        cliente, auth, rrhh_auth, empleado, codigos, monkeypatch):
    await ejecutar("DELETE FROM users WHERE cedula = %s", (NUEVA,))
    enviados = []
    original = correo.enviar

    async def espia(destino, asunto, texto, html=None, **k):
        enviados.append(asunto)
        await original(destino, asunto, texto, html, **k)
    monkeypatch.setattr(correo, "enviar", espia)
    uid = empleado["id"]
    # Validaciones: cédula inválida, sin motivo, la del colaborador no puede.
    assert (await cliente.post(f"/auth/admin/usuarios/{uid}/cedula", headers=rrhh_auth,
                               json={"cedula": "1234567890", "motivo": "Error de digitación"})).status_code == 422
    assert (await cliente.post(f"/auth/admin/usuarios/{uid}/cedula", headers=rrhh_auth,
                               json={"cedula": NUEVA, "motivo": "corto"})).status_code == 422
    assert (await cliente.post(f"/auth/admin/usuarios/{uid}/cedula", headers=auth,
                               json={"cedula": NUEVA, "motivo": "Error de digitación"})).status_code == 403

    r = await cliente.post(f"/auth/admin/usuarios/{uid}/cedula", headers=rrhh_auth,
                           json={"cedula": NUEVA, "motivo": "Se cargó con un dígito equivocado"})
    assert r.status_code == 200, r.text
    assert (await obtener_uno("SELECT cedula FROM users WHERE id = %s", (uid,)))["cedula"] == NUEVA
    # Su sesión con la cédula anterior se cerró.
    assert (await cliente.get("/auth/me", headers=auth)).status_code == 401
    # Queda en la bitácora con la anterior y la nueva, y se le avisa.
    fila = await obtener_uno("SELECT detalle FROM audit_logs WHERE accion = 'cedula_corregida' AND entidad_id = %s",
                             (uid,))
    assert CEDULA_PRUEBA in str(fila["detalle"]) and NUEVA in str(fila["detalle"])
    assert any("Se corrigió su cédula" in a for a in enviados)
    # Entra con la nueva: el código se envía a su correo (se ve enmascarado).
    r = await cliente.post("/auth/solicitar-token", json={"cedula": NUEVA})
    assert r.status_code == 200 and r.json()["correo"]
    r = await cliente.post("/auth/validar-token", json={"cedula": NUEVA, "codigo": codigos[-1]})
    assert r.status_code == 200, r.text
    # Con la anterior ya no: no hay a dónde enviar.
    r = await cliente.post("/auth/solicitar-token", json={"cedula": CEDULA_PRUEBA})
    assert r.json()["correo"] is None
    await ejecutar("UPDATE users SET cedula = %s WHERE id = %s", (CEDULA_PRUEBA, uid))


async def test_no_se_repite_una_cedula(cliente, rrhh_auth, empleado):
    otra = await obtener_uno("SELECT cedula FROM users WHERE id <> %s AND cedula IS NOT NULL LIMIT 1",
                             (empleado["id"],))
    r = await cliente.post(f"/auth/admin/usuarios/{empleado['id']}/cedula", headers=rrhh_auth,
                           json={"cedula": otra["cedula"], "motivo": "Prueba de cédula repetida"})
    assert r.status_code == 409 and "ya es de" in r.json()["detail"]["mensaje"]


async def test_diagnostico_dice_por_que_no_llega(cliente, rrhh_auth, empleado):
    # Cédula que no existe (como cuando el cambio en la base no se guardó).
    d = (await cliente.get(f"/auth/admin/diagnostico-ingreso?cedula={NUEVA}", headers=rrhh_auth)).json()
    assert d["persona"] is None and not d["llega"]
    assert any("No hay ninguna persona" in p["texto"] for p in d["pasos"])
    # La persona existe, pero sin correo.
    await ejecutar("UPDATE users SET email = NULL WHERE id = %s", (empleado["id"],))
    d = (await cliente.get(f"/auth/admin/diagnostico-ingreso?cedula={CEDULA_PRUEBA}", headers=rrhh_auth)).json()
    assert not d["llega"] and any("No tiene correo" in p["texto"] for p in d["pasos"])
    # Con correo y un código enviado: llega.
    await ejecutar("UPDATE users SET email = %s WHERE id = %s", (empleado["email"], empleado["id"]))
    await cliente.post("/auth/solicitar-token", json={"cedula": CEDULA_PRUEBA})
    d = (await cliente.get(f"/auth/admin/diagnostico-ingreso?cedula={CEDULA_PRUEBA}", headers=rrhh_auth)).json()
    textos = " ".join(p["texto"] for p in d["pasos"])
    assert "Está registrada" in textos and "Correo registrado" in textos

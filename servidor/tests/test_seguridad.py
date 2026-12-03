"""Personal de seguridad (garita) de una empresa contratada.

Lo que se prueba es lo que auditan Talento Humano y Finanzas: que un guardia
SOLO pueda habilitar salidas y registrar al personal temporal, que no tenga
vacaciones ni ficha laboral aquí, y que cada registro quede a su nombre."""
from __future__ import annotations

from app.db import ejecutar, obtener_uno
from app.deps import permitido_a_garita
from app.reglas import calidad_datos, periodos
from tests.conftest import CEDULA_PRUEBA
from tests.test_reglas_nuevas import auth, rrhh_auth  # noqa: F401

GUARDIA = "0955500004"
TEMPORAL = "0955500012"


async def _alta_y_sesion(cliente, rrhh_auth, codigos, cedula=GUARDIA, correo="guardia.uno@empresa-prueba.com"):
    r = await cliente.post("/admin/seguridad/guardias", headers=rrhh_auth, json={
        "cedula": cedula, "nombre": "Guardia de Prueba", "email": correo,
        "empresa": "Seguridad Andina S.A.", "region": "sierra"})
    assert r.status_code == 201, r.text
    await cliente.post("/auth/solicitar-token", json={"cedula": cedula})
    r2 = await cliente.post("/auth/validar-token", json={"cedula": cedula, "codigo": codigos[-1]})
    assert r2.status_code == 200, r2.text
    return r.json()["id"], {"Authorization": f"Bearer {r2.json()['access_token']}"}, r2.json()


def test_la_lista_blanca_de_garita():
    for ruta in ("/garita/validar-qr", "/garita/hoy", "/temporal", "/temporal/entrada", "/auth/me",
                 "/auth/cerrar-sesion", "/auth/mis-notificaciones/nuevas", "/api/garita/hoy"):
        assert permitido_a_garita(ruta), ruta
    for ruta in ("/solicitudes", "/mi-historial/anual", "/chat/mis-conversaciones", "/personas/buscar",
                 "/mi-ficha", "/auth/admin/usuarios/x/cedula", "/auth/mensajes", "/garitas", "/temporales",
                 "/panel", "/admin/seguridad"):
        assert not permitido_a_garita(ruta), ruta


async def test_el_guardia_solo_usa_garita_y_personal_temporal(cliente, auth, rrhh_auth, codigos):
    gid, g, sesion = await _alta_y_sesion(cliente, rrhh_auth, codigos)
    # Entra sin ficha inicial: no se le pide nacimiento, jefe ni emergencia.
    assert sesion["perfil"]["pendientes"] == []
    assert (await cliente.get("/auth/me", headers=g)).status_code == 200
    # Lo suyo responde.
    assert (await cliente.get("/garita/hoy", headers=g)).status_code == 200
    assert (await cliente.get("/temporal", headers=g)).status_code == 200
    assert (await cliente.get("/temporal/sin-cerrar", headers=g)).status_code == 200
    # Lo demás no, aunque escriba la dirección a mano.
    for metodo, ruta in (("post", "/solicitudes"), ("get", "/mi-historial/anual"),
                         ("get", "/personas/buscar?q=api"), ("get", "/chat/mis-conversaciones"),
                         ("get", "/mi-ficha")):
        r = await getattr(cliente, metodo)(ruta, headers=g, **({"json": {}} if metodo == "post" else {}))
        assert r.status_code == 403, (ruta, r.status_code)
        assert r.json()["detail"]["codigo"] == "solo_garita"
    # Lo de Talento Humano dentro de personal temporal sigue cerrado por su rol.
    assert (await cliente.get("/temporal/semana", headers=g)).status_code == 403
    # Sin vacaciones: no se le generan períodos ni saldo.
    assert await periodos.generar_periodos_vacaciones(gid) == 0
    n = await obtener_uno("SELECT COUNT(*) AS n FROM vacation_periods WHERE user_id = %s", (gid,))
    assert n["n"] == 0


async def test_alta_pide_lo_minimo_y_no_repite_cedula(cliente, auth, rrhh_auth):
    base = {"nombre": "Otro Guardia", "email": "guardia.dos@empresa-prueba.com", "empresa": "Seguridad Andina S.A."}
    assert (await cliente.post("/admin/seguridad/guardias", headers=auth,
                               json={"cedula": GUARDIA, **base})).status_code == 403
    r = await cliente.post("/admin/seguridad/guardias", headers=rrhh_auth, json={"cedula": CEDULA_PRUEBA, **base})
    assert r.status_code == 409 and "Pasar a personal de seguridad" in r.json()["detail"]["mensaje"]
    r = await cliente.post("/admin/seguridad/guardias", headers=rrhh_auth, json={"cedula": "1234567890", **base})
    assert r.status_code == 422
    r = await cliente.post("/admin/seguridad/guardias", headers=rrhh_auth, json={"cedula": GUARDIA, **base})
    assert r.status_code == 201
    g = await obtener_uno("SELECT rol, empresa_externa, fecha_nacimiento, jefe_id, departamento FROM users "
                          "WHERE cedula = %s", (GUARDIA,))
    assert g["rol"] == "guardia" and g["empresa_externa"] == "Seguridad Andina S.A."
    assert g["fecha_nacimiento"] is None and g["jefe_id"] is None and g["departamento"] == "Seguridad Corporativa"


async def test_pasar_a_seguridad_a_quien_estaba_como_empleado(cliente, auth, rrhh_auth, empleado):
    await ejecutar("UPDATE users SET departamento = 'SEGURIDAD CORPORATIVA', cargo = 'GUARDIA' WHERE id = %s",
                   (empleado["id"],))
    d = (await cliente.get("/admin/seguridad", headers=rrhh_auth)).json()
    assert any(c["id"] == empleado["id"] for c in d["candidatos"])
    pedido = {"ids": [empleado["id"]], "empresa": "Seguridad Andina S.A.", "motivo": "Es guardia de la contratista"}
    # Con una solicitud en trámite, no: se resuelve primero.
    await ejecutar(
        """INSERT INTO requests (id, user_id, tipo, estado, fecha_inicio, fecha_fin, dias_solicitados, saldo_al_solicitar, descripcion)
           VALUES (UUID(), %s, 'vacacion', 'pendiente_jefe', CURRENT_DATE() + INTERVAL 30 DAY,
                   CURRENT_DATE() + INTERVAL 30 DAY, 1, 10, 'Solicitud de prueba')""", (empleado["id"],))
    r = await cliente.post("/admin/seguridad/convertir", headers=rrhh_auth, json=pedido)
    assert r.status_code == 409 and "en trámite" in r.json()["detail"]["mensaje"]
    await ejecutar("DELETE FROM requests WHERE user_id = %s", (empleado["id"],))
    assert (await cliente.post("/admin/seguridad/convertir", headers=rrhh_auth,
                               json={**pedido, "motivo": "corto"})).status_code == 422
    antes = await calidad_datos.indicadores()
    r = await cliente.post("/admin/seguridad/convertir", headers=rrhh_auth, json=pedido)
    assert r.status_code == 200 and r.json()["cambiados"] == 1
    u = await obtener_uno("SELECT rol, empresa_externa, jefe_id FROM users WHERE id = %s", (empleado["id"],))
    assert u["rol"] == "guardia" and u["jefe_id"] is None
    # Su sesión de empleado se cerró; al volver, solo garita.
    assert (await cliente.get("/auth/me", headers=auth)).status_code == 401
    # Sale de la planilla: ya no cuenta en la calidad de los datos.
    despues = await calidad_datos.indicadores()
    assert sum(i["cantidad"] or 0 for i in despues) <= sum(i["cantidad"] or 0 for i in antes)
    fila = await obtener_uno("SELECT detalle FROM audit_logs WHERE accion = 'convertido_a_seguridad' "
                             "AND entidad_id = %s", (empleado["id"],))
    assert "Es guardia de la contratista" in str(fila["detalle"])
    # Talento Humano y administración no se convierten.
    rr = await obtener_uno("SELECT id FROM users WHERE rol = 'rrhh' AND activo LIMIT 1")
    r = await cliente.post("/admin/seguridad/convertir", headers=rrhh_auth,
                           json={**pedido, "ids": [str(rr["id"])]})
    assert r.status_code == 409


async def test_lo_que_registra_el_guardia_queda_a_su_nombre(cliente, auth, rrhh_auth, codigos):
    gid, g, _ = await _alta_y_sesion(cliente, rrhh_auth, codigos)
    await ejecutar("DELETE FROM personal_temporal WHERE cedula = %s", (TEMPORAL,))
    try:
        r = await cliente.post("/temporal", headers=g, json={"cedula": TEMPORAL, "nombre": "Temporal De Prueba",
                                                             "proveedor": "Agencia de prueba"})
        assert r.status_code == 201, r.text
        tid = r.json()["id"]
        assert (await cliente.post("/temporal/entrada", headers=g, json={"temporal_id": tid})).status_code == 200
        d = (await cliente.get("/admin/seguridad/auditoria", headers=rrhh_auth)).json()
        mio = [e for e in d["eventos"] if e["responsable_id"] == gid]
        assert mio and mio[0]["accion"] == "Entrada de personal temporal"
        assert mio[0]["empresa"] == "Seguridad Andina S.A." and mio[0]["persona"] == "Temporal De Prueba"
        assert any(x["responsable"] == "Guardia de Prueba" and x["temporal_entradas"] == 1 for x in d["resumen"])
        # Para Finanzas: el archivo.
        r = await cliente.get("/admin/seguridad/auditoria.xlsx", headers=rrhh_auth)
        assert r.status_code == 200 and r.content[:2] == b"PK"
        assert (await cliente.get("/admin/seguridad/auditoria", headers=g)).status_code == 403
    finally:
        await ejecutar("DELETE FROM personal_temporal WHERE cedula = %s", (TEMPORAL,))


async def test_dar_de_baja_a_un_guardia_le_corta_el_acceso(cliente, auth, rrhh_auth, codigos):
    gid, g, _ = await _alta_y_sesion(cliente, rrhh_auth, codigos)
    r = await cliente.patch(f"/admin/seguridad/guardias/{gid}", headers=rrhh_auth,
                            json={"activo": False, "motivo": "Rotación de la contratista"})
    assert r.status_code == 200
    assert (await cliente.get("/garita/hoy", headers=g)).status_code == 401
    r = await cliente.post("/auth/solicitar-token", json={"cedula": GUARDIA})
    assert r.json()["correo"] is None
    lista = (await cliente.get("/admin/seguridad", headers=rrhh_auth)).json()["guardias"]
    assert any(x["id"] == gid and not x["activo"] for x in lista)

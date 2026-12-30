"""Cuenta de garita compartida y borrado de personal temporal por error.

Los guardias rotan: una sola cuenta queda abierta en la tableta y cada
guardia elige su nombre al empezar el turno. Lo que se prueba es que nada se
registre sin saber quién estaba de turno, y que borrar a un temporal mal
ingresado no sirva para tocar horas que ya se trabajaron."""
from __future__ import annotations

from app.db import ejecutar, obtener_uno
from tests.test_reglas_nuevas import auth, rrhh_auth  # noqa: F401

CUENTA = "0955500020"          # cédula del responsable de la contratista
TEMPORAL = "0955500038"


async def _cuenta_compartida(cliente, rrhh_auth, codigos):
    r = await cliente.post("/admin/seguridad/guardias", headers=rrhh_auth, json={
        "cedula": CUENTA, "nombre": "Garita Matriz", "email": "garita.matriz@empresa-prueba.com",
        "empresa": "Seguridad Andina S.A.", "region": "sierra", "compartida": True})
    assert r.status_code == 201, r.text
    await cliente.post("/auth/solicitar-token", json={"cedula": CUENTA})
    r2 = await cliente.post("/auth/validar-token", json={"cedula": CUENTA, "codigo": codigos[-1]})
    assert r2.status_code == 200, r2.text
    return r.json()["id"], {"Authorization": f"Bearer {r2.json()['access_token']}"}


async def _limpiar_temporal():
    await ejecutar("DELETE FROM personal_temporal WHERE cedula = %s", (TEMPORAL,))


async def test_sin_guardia_de_turno_no_se_registra_nada(cliente, auth, rrhh_auth, codigos):
    cuenta_id, g = await _cuenta_compartida(cliente, rrhh_auth, codigos)
    await _limpiar_temporal()
    try:
        t = await cliente.get("/garita/turno", headers=g)
        assert t.json()["compartida"] and t.json()["miembro"] is None and t.json()["miembros"] == []
        # Mirar sí; registrar no.
        assert (await cliente.get("/garita/hoy", headers=g)).status_code == 200
        r = await cliente.post("/temporal", headers=g, json={"cedula": TEMPORAL, "nombre": "Temporal De Prueba"})
        assert r.status_code == 409 and r.json()["detail"]["codigo"] == "elegir_turno"

        # La primera vez se registra; queda de turno.
        assert (await cliente.post("/garita/miembros", headers=g, json={"nombre": "juan"})).status_code == 422
        r = await cliente.post("/garita/miembros", headers=g, json={"nombre": "juan  pérez", "cedula": ""})
        assert r.status_code == 201, r.text
        assert r.json()["miembro"]["nombre"] == "Juan Pérez"
        juan = r.json()["miembro"]["id"]
        assert (await cliente.post("/garita/miembros", headers=g, json={"nombre": "Juan Pérez"})).status_code == 409

        # Lo que registra queda con la cuenta Y con su nombre.
        r = await cliente.post("/temporal", headers=g, json={"cedula": TEMPORAL, "nombre": "Temporal De Prueba"})
        assert r.status_code == 201, r.text
        tid = r.json()["id"]
        assert (await cliente.post("/temporal/entrada", headers=g, json={"temporal_id": tid})).status_code == 200
        j = await obtener_uno("SELECT registro_entrada, miembro_entrada FROM jornadas_temporales WHERE temporal_id = %s",
                              (tid,))
        assert str(j["registro_entrada"]) == cuenta_id and str(j["miembro_entrada"]) == juan
        bit = await obtener_uno("SELECT detalle FROM audit_logs WHERE accion = 'temporal_entrada' "
                                "AND user_id = %s ORDER BY id DESC LIMIT 1", (cuenta_id,))
        assert "Juan Pérez" in str(bit["detalle"])

        # Entrega de turno: otro guardia, elegido de la lista.
        assert (await cliente.delete("/garita/turno", headers=g)).status_code == 200
        r = await cliente.post("/temporal/salida", headers=g, json={"temporal_id": tid})
        assert r.status_code == 409
        r = await cliente.post("/garita/miembros", headers=g, json={"nombre": "María Torres"})
        maria = r.json()["miembro"]["id"]
        assert (await cliente.post("/temporal/salida", headers=g, json={"temporal_id": tid})).status_code == 200
        j = await obtener_uno("SELECT miembro_salida FROM jornadas_temporales WHERE temporal_id = %s", (tid,))
        assert str(j["miembro_salida"]) == maria
        # Al día siguiente, Juan solo se elige.
        lista = (await cliente.get("/garita/turno", headers=g)).json()["miembros"]
        assert {m["nombre"] for m in lista} == {"Juan Pérez", "María Torres"}
        assert (await cliente.post("/garita/turno", headers=g, json={"miembro_id": juan})).status_code == 200

        # Auditoría: cuenta y guardia de turno.
        d = (await cliente.get("/admin/seguridad/auditoria", headers=rrhh_auth)).json()
        mios = [e for e in d["eventos"] if e["responsable_id"] == cuenta_id]
        assert {e["de_turno"] for e in mios} == {"Juan Pérez", "María Torres"}
        assert {(r["responsable"], r["de_turno"]) for r in d["resumen"]} >= {
            ("Garita Matriz", "Juan Pérez"), ("Garita Matriz", "María Torres")}

        # Talento Humano ve a los guardias de la cuenta y puede darlos de baja.
        s = (await cliente.get("/admin/seguridad", headers=rrhh_auth)).json()
        cuenta = next(x for x in s["guardias"] if x["id"] == cuenta_id)
        assert cuenta["compartida"] and len(cuenta["miembros"]) == 2
        r = await cliente.patch(f"/admin/seguridad/miembros/{juan}", headers=rrhh_auth,
                                json={"activo": False, "motivo": "Ya no trabaja en la garita"})
        assert r.status_code == 200
        # Juan estaba de turno: la tableta vuelve a pedir quién está.
        assert (await cliente.get("/garita/turno", headers=g)).json()["miembro"] is None
        assert (await cliente.post("/garita/turno", headers=g, json={"miembro_id": juan})).status_code == 404
    finally:
        await _limpiar_temporal()


async def test_borrar_un_temporal_ingresado_por_error(cliente, auth, rrhh_auth, codigos):
    _, g = await _cuenta_compartida(cliente, rrhh_auth, codigos)
    await cliente.post("/garita/miembros", headers=g, json={"nombre": "Pedro Gómez"})
    await _limpiar_temporal()
    try:
        r = await cliente.post("/temporal", headers=g, json={"cedula": TEMPORAL, "nombre": "Nombre Mal Escrito"})
        tid = r.json()["id"]
        await cliente.post("/temporal/entrada", headers=g, json={"temporal_id": tid})
        assert (await cliente.post(f"/temporal/{tid}/eliminar", headers=g, json={"motivo": "x"})).status_code == 422
        # Lo de hoy, registrado por la misma garita: se puede borrar.
        r = await cliente.post(f"/temporal/{tid}/eliminar", headers=g, json={"motivo": "Cédula equivocada"})
        assert r.status_code == 200, r.text
        assert await obtener_uno("SELECT 1 AS x FROM personal_temporal WHERE id = %s", (tid,)) is None
        bit = await obtener_uno("SELECT detalle FROM audit_logs WHERE accion = 'temporal_eliminado' "
                                "AND entidad_id = %s", (tid,))
        assert "Nombre Mal Escrito" in str(bit["detalle"]) and "Pedro Gómez" in str(bit["detalle"])

        # Con horas de otro día, la garita no puede; Talento Humano, confirmando.
        r = await cliente.post("/temporal", headers=g, json={"cedula": TEMPORAL, "nombre": "Temporal Con Horas"})
        tid = r.json()["id"]
        await ejecutar("""INSERT INTO jornadas_temporales (temporal_id, fecha, entrada_en, salida_en, horas)
                          VALUES (%s, CURRENT_DATE() - INTERVAL 2 DAY, NOW(6) - INTERVAL 2 DAY,
                                  NOW(6) - INTERVAL 2 DAY + INTERVAL 8 HOUR, 8)""", (tid,))
        r = await cliente.post(f"/temporal/{tid}/eliminar", headers=g, json={"motivo": "Lo registré mal"})
        assert r.status_code == 403
        r = await cliente.post(f"/temporal/{tid}/eliminar", headers=rrhh_auth, json={"motivo": "Duplicado"})
        assert r.status_code == 409 and r.json()["detail"]["codigo"] == "tiene_jornadas"
        r = await cliente.post(f"/temporal/{tid}/eliminar", headers=rrhh_auth,
                               json={"motivo": "Duplicado", "confirmar_jornadas": True})
        assert r.status_code == 200
    finally:
        await _limpiar_temporal()

"""Registro rápido en la hora pico: temporales y visitas."""
from __future__ import annotations

from app.db import ejecutar, obtener_uno
from tests.test_garita_admin import CEDULA_GUARDIA, _entrar, equipo  # noqa: F401

TEMPORAL = "0955500038"
VISITA = "0955500061"


async def _limpiar():
    await ejecutar("DELETE FROM personal_temporal WHERE cedula = %s", (TEMPORAL,))
    await ejecutar("UPDATE visitors SET salida_en = NOW(6) WHERE cedula = %s AND salida_en IS NULL", (VISITA,))


async def test_alta_con_entrada_y_hora_indicada(cliente, codigos, equipo):
    g = await _entrar(cliente, codigos, CEDULA_GUARDIA)
    await _limpiar()
    try:
        hace_un_rato = (await obtener_uno(
            "SELECT DATE_FORMAT(NOW() - INTERVAL 20 MINUTE, '%%H:%%i') AS h, "
            "DATE(NOW() - INTERVAL 20 MINUTE) = CURRENT_DATE() AS hoy"))
        hora = hace_un_rato["h"] if hace_un_rato["hoy"] else None
        r = await cliente.post("/temporal", headers=g, json={
            "cedula": TEMPORAL, "nombre": "Temporal Rápido", "proveedor": "Agencia Uno", "labor": "Bodega",
            "registrar_entrada": True, "hora": hora})
        assert r.status_code == 201, r.text
        assert "entró a las" in r.json()["mensaje"] and r.json()["jornada_id"]
        j = await obtener_uno("SELECT entrada_en, created_at FROM jornadas_temporales WHERE id = %s",
                              (r.json()["jornada_id"],))
        if hora:
            # La hora es la que indicó el guardia; la constancia de cuándo se anotó queda aparte.
            assert j["entrada_en"].strftime("%H:%M") == hora and j["created_at"] > j["entrada_en"]
        tid = r.json()["id"]
        # Hora futura o de días atrás: no.
        r = await cliente.post("/temporal/salida", headers=g, json={"temporal_id": tid, "hora": "23:59"})
        futura = (await obtener_uno("SELECT CURRENT_TIME() < '23:57:00' AS si"))["si"]
        if futura:
            assert r.status_code in (409, 422) and "posterior" in r.text
        assert (await cliente.post("/temporal/salida", headers=g,
                                   json={"temporal_id": tid, "hora": "7:5"})).status_code in (409, 422)
        # Salida ahora y deshacer (botón equivocado).
        r = await cliente.post("/temporal/salida", headers=g, json={"temporal_id": tid})
        assert r.status_code == 200, r.text
        jornada = r.json()["jornada_id"]
        r = await cliente.post(f"/temporal/jornadas/{jornada}/deshacer", headers=g, json={"movimiento": "salida"})
        assert r.status_code == 200, r.text
        assert (await obtener_uno("SELECT salida_en FROM jornadas_temporales WHERE id = %s", (jornada,)))["salida_en"] is None
        # Deshacer la entrada: la jornada desaparece.
        r = await cliente.post(f"/temporal/jornadas/{jornada}/deshacer", headers=g, json={"movimiento": "entrada"})
        assert r.status_code == 200
        assert await obtener_uno("SELECT 1 AS x FROM jornadas_temporales WHERE id = %s", (jornada,)) is None
        # Sugerencias para escribir menos.
        s = (await cliente.get("/temporal/sugerencias", headers=g)).json()
        assert "Agencia Uno" in s["proveedores"] and "Bodega" in s["labores"]
    finally:
        await _limpiar()


async def test_deshacer_solo_quien_registro_y_enseguida(cliente, codigos, equipo):
    g = await _entrar(cliente, codigos, CEDULA_GUARDIA)
    await _limpiar()
    try:
        r = await cliente.post("/temporal", headers=g, json={"cedula": TEMPORAL, "nombre": "Temporal Rápido",
                                                             "registrar_entrada": True})
        jornada = r.json()["jornada_id"]
        await ejecutar("UPDATE jornadas_temporales SET created_at = NOW(6) - INTERVAL 30 MINUTE WHERE id = %s",
                       (jornada,))
        r = await cliente.post(f"/temporal/jornadas/{jornada}/deshacer", headers=g, json={"movimiento": "entrada"})
        assert r.status_code in (409, 422) and "Talento Humano" in r.text
    finally:
        await _limpiar()


async def test_visita_rapida_con_tipo_placa_y_visitante_conocido(cliente, codigos, equipo):
    g = await _entrar(cliente, codigos, CEDULA_GUARDIA)
    await _limpiar()
    try:
        r = await cliente.post("/garita/visitantes", headers=g, json={
            "cedula": VISITA, "nombre": "Courier De Prueba", "empresa": "Tramaco", "tipo_visita": "courier",
            "placa": "pbc-1234", "motivo_visita": "Retiro de paquetes de prueba"})
        assert r.status_code == 201, r.text
        v = await obtener_uno("SELECT tipo_visita, placa FROM visitors WHERE id = %s", (r.json()["id"],))
        assert v["tipo_visita"] == "courier" and v["placa"] == "PBC1234"
        dentro = (await cliente.get("/garita/visitantes/dentro", headers=g)).json()
        assert any(x["cedula"] == VISITA and x["placa"] == "PBC1234" for x in dentro)
        await cliente.post(f"/garita/visitantes/{r.json()['id']}/salida", headers=g)
        # La próxima vez basta la cédula: se completan sus datos.
        c = (await cliente.get(f"/garita/visitantes/conocido?cedula={VISITA}", headers=g)).json()
        assert c["conocido"] and c["nombre"] == "Courier De Prueba" and c["empresa"] == "Tramaco"
        assert "Tramaco" in (await cliente.get("/garita/visitantes/empresas", headers=g)).json()
        assert (await cliente.get("/garita/visitantes/conocido?cedula=0955500079", headers=g)).json()["conocido"] is False
    finally:
        await _limpiar()

"""Fase 1: vigilancia diaria del servidor e informe semanal de calidad de datos."""
from __future__ import annotations

import datetime as dt
import json
import os
import time

import pytest

from app import correo
from app.config import get_settings
from app.db import ejecutar, obtener_uno
from app.reglas import calidad_datos, vigilancia
from tests.conftest import CEDULA_PRUEBA
from tests.test_panel_configurable import admin_auth  # noqa: F401
from tests.test_reglas_nuevas import auth, rrhh_auth  # noqa: F401

LUNES = dt.date(2026, 11, 23)
MARTES = dt.date(2026, 11, 24)


@pytest.fixture
def servidor_sano(monkeypatch, tmp_path):
    """Un servidor donde todo responde, con el respaldo de anoche."""
    (tmp_path / "rrhh_diario_2026-11-23.sql.gz").write_bytes(b"x" * 2048)
    monkeypatch.setattr(get_settings(), "respaldos_dir", str(tmp_path))
    monkeypatch.setattr(vigilancia, "_http", lambda url, plazo=6: (True, "HTTP 200"))
    monkeypatch.setattr(vigilancia, "_certificado",
                        lambda d, plazo=6: (True, dt.datetime.utcnow() + dt.timedelta(days=200), ""))
    monkeypatch.setattr(vigilancia, "_systemctl",
                        lambda u: {"LoadState": "loaded", "ActiveState": "active", "Result": "success"})
    monkeypatch.setattr(vigilancia, "_registro_api", lambda: {"excepciones": 0, "respuestas_500": 0})
    return tmp_path


@pytest.fixture
def enviados(monkeypatch):
    lista = []

    async def espia(destino, asunto, texto, html=None, **k):
        lista.append({"destino": destino, "asunto": asunto, "texto": texto})
    monkeypatch.setattr(correo, "enviar", espia)
    return lista


@pytest.fixture
async def ti():
    await ejecutar("UPDATE app_config SET valor = 'ti@empresa.test' WHERE clave = 'ti_correos'")
    yield
    await ejecutar("UPDATE app_config SET valor = '' WHERE clave = 'ti_correos'")


async def test_servidor_sano_queda_en_orden_y_guarda_solo_conteos(servidor_sano):
    r = await vigilancia.ejecutar_vigilancia(avisar=False, hoy=MARTES)
    estados = {x["clave"]: x["estado"] for x in r["resultados"]}
    assert r["estado"] == "ok", r["resultados"]
    assert estados["respaldo"] == "ok" and estados["api"] == "ok" and estados["web"] == "ok"
    fila = await obtener_uno("SELECT estado, resultados FROM vigilancia WHERE tipo = 'servidor' ORDER BY id DESC LIMIT 1")
    assert fila["estado"] == "ok"
    assert CEDULA_PRUEBA not in json.dumps(fila["resultados"], default=str)


async def test_sin_respaldo_reciente_o_certificado_por_vencer_se_marca(servidor_sano, monkeypatch):
    viejo = servidor_sano / "rrhh_diario_2026-11-23.sql.gz"
    hace_3_dias = time.time() - 72 * 3600
    os.utime(viejo, (hace_3_dias, hace_3_dias))
    monkeypatch.setattr(vigilancia, "_certificado",
                        lambda d, plazo=6: (True, dt.datetime.utcnow() + dt.timedelta(days=20), ""))
    r = await vigilancia.ejecutar_vigilancia(avisar=False, hoy=MARTES)
    estados = {x["clave"]: x for x in r["resultados"]}
    assert estados["respaldo"]["estado"] == "critico" and estados["respaldo"]["que_hacer"]
    assert estados["web"]["estado"] == "advertencia"
    assert r["estado"] == "critico"


async def test_la_api_caida_es_critica(servidor_sano, monkeypatch):
    monkeypatch.setattr(vigilancia, "_http", lambda url, plazo=6: (False, "Connection refused"))
    r = await vigilancia.ejecutar_vigilancia(avisar=False, hoy=MARTES)
    assert {x["clave"]: x["estado"] for x in r["resultados"]}["api"] == "critico"


async def test_a_ti_le_llega_cuando_hay_problema_y_los_lunes(servidor_sano, enviados, ti, monkeypatch):
    # Martes, todo bien: no molesta.
    r = await vigilancia.ejecutar_vigilancia(hoy=MARTES)
    assert r["avisados"] == 0 and not enviados
    # Lunes, todo bien: «todo en orden» (si no llega, la vigilancia se cayó).
    r = await vigilancia.ejecutar_vigilancia(hoy=LUNES)
    assert r["avisados"] == 1 and "todo en orden" in enviados[-1]["asunto"]
    # Martes con la API caída: alerta.
    monkeypatch.setattr(vigilancia, "_http", lambda url, plazo=6: (False, "Connection refused"))
    r = await vigilancia.ejecutar_vigilancia(hoy=MARTES)
    assert r["avisados"] == 1 and "CRÍTICO" in enviados[-1]["asunto"]
    assert enviados[-1]["destino"] == "ti@empresa.test"
    assert "systemctl restart rrhh-itsanet-api" in enviados[-1]["texto"]


async def test_pantalla_de_salud_y_permisos(cliente, auth, rrhh_auth, admin_auth, servidor_sano, enviados):
    assert (await cliente.get("/admin/salud", headers=auth)).status_code == 403
    r = await cliente.post("/admin/salud/revisar", headers=rrhh_auth)
    assert r.status_code == 200 and r.json()["estado"] == "ok"
    d = (await cliente.get("/admin/salud", headers=rrhh_auth)).json()
    assert d["ultima"]["estado"] == "ok" and not d["puede_editar"]
    # Los correos de TI solo los cambia administración, y se validan.
    assert (await cliente.patch("/admin/salud/ti", headers=rrhh_auth, json={"correos": ["a@b.ec"]})).status_code == 403
    assert (await cliente.patch("/admin/salud/ti", headers=admin_auth,
                                json={"correos": ["no-es-correo"]})).status_code == 422
    r = await cliente.patch("/admin/salud/ti", headers=admin_auth, json={"correos": ["TI@Empresa.test "]})
    assert r.status_code == 200 and r.json()["ti_correos"] == ["ti@empresa.test"]
    # Enviar ahora a TI: solo administración.
    assert (await cliente.post("/admin/salud/revisar?avisar_ti=true", headers=rrhh_auth)).status_code == 403
    r = await cliente.post("/admin/salud/revisar?avisar_ti=true", headers=admin_auth)
    assert r.json()["avisados"] == 1 and enviados[-1]["destino"] == "ti@empresa.test"
    await ejecutar("UPDATE app_config SET valor = '' WHERE clave = 'ti_correos'")


# ------------------------------------------------------------ calidad de datos

def _de(lista, clave):
    return next(i for i in lista if i["clave"] == clave)["cantidad"]


async def test_los_indicadores_cuentan_lo_que_hay_que_corregir(empleado):
    antes = await calidad_datos.indicadores()
    try:
        await ejecutar("UPDATE users SET email = NULL WHERE id = %s", (empleado["id"],))
        despues = await calidad_datos.indicadores()
        assert _de(despues, "sin_correo") == _de(antes, "sin_correo") + 1
        # La base ya rechaza cédulas inválidas; el indicador cuenta las que faltan.
        assert _de(despues, "cedulas") == _de(antes, "cedulas") == 0
        assert all(i["que"] and i["donde"] for i in despues)
    finally:
        await ejecutar("UPDATE users SET email = %s WHERE id = %s", (empleado["email"], empleado["id"]))


async def test_compara_con_la_semana_pasada():
    lista = await calidad_datos.indicadores("sierra")
    lista[0]["cantidad"] = (lista[0]["cantidad"] or 0) + 3   # la semana pasada había 3 más
    await calidad_datos.guardar("sierra", lista)
    await ejecutar("UPDATE vigilancia SET creado_en = NOW(6) - INTERVAL 7 DAY ORDER BY id DESC LIMIT 1")
    ahora = await calidad_datos.con_comparacion("sierra")
    assert ahora[0]["cambio"] == -3


async def test_informe_semanal_a_talento_humano_sin_datos_personales(rrhh_auth, enviados, empleado):
    await ejecutar("DELETE FROM notifications WHERE clave_dedupe LIKE 'calidad:%%'")
    nombre = (await obtener_uno("SELECT nombre FROM users WHERE id = %s", (empleado["id"],)))["nombre"]
    try:
        await ejecutar("UPDATE users SET email = NULL WHERE id = %s", (empleado["id"],))
        assert (await calidad_datos.enviar_informe_semanal(MARTES)).get("omitido") == 1
        r = await calidad_datos.enviar_informe_semanal(LUNES)
        assert r["enviados"] >= 1
        mio = [e for e in enviados if e["destino"] == "talento@api.test"]
        assert mio and "Calidad de los datos" in mio[0]["asunto"]
        assert "Personas sin correo" in mio[0]["texto"]
        # Solo conteos: ni la cédula ni el nombre de quien está mal.
        assert CEDULA_PRUEBA not in mio[0]["texto"] and nombre not in mio[0]["texto"]
        # Una vez por semana: correrlo otra vez el mismo lunes no repite.
        antes = len(enviados)
        await calidad_datos.enviar_informe_semanal(LUNES)
        assert not [e for e in enviados[antes:] if e["destino"] == "talento@api.test"]
    finally:
        await ejecutar("UPDATE users SET email = %s WHERE id = %s", (empleado["email"], empleado["id"]))


async def test_pantalla_de_calidad(cliente, auth, rrhh_auth):
    assert (await cliente.get("/admin/calidad-datos", headers=auth)).status_code == 403
    d = (await cliente.get("/admin/calidad-datos?region=sierra", headers=rrhh_auth)).json()
    assert d["region"] == "sierra" and len(d["indicadores"]) == len(calidad_datos.INDICADORES) + 1
    assert (await cliente.get("/admin/calidad-datos?region=marte", headers=rrhh_auth)).status_code == 404

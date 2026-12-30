"""Vigilancia diaria del servidor (nivel 1 del agente de mantenimiento).

Cada mañana, antes de que llegue la gente, el servidor se revisa solo y avisa
a TI si algo no está bien. Sin inteligencia artificial: son comprobaciones
fijas, las mismas que haría una persona con la terminal.

  · que el sistema responda (la API interna y la web con su certificado);
  · que la base conteste y no tenga migraciones sin aplicar;
  · el espacio en disco;
  · que exista el respaldo de anoche;
  · los correos que fallaron en las últimas 24 horas;
  · que las tareas programadas hayan terminado bien;
  · los errores del sistema en su registro de las últimas 24 horas.

Protección de datos: guarda y envía solo resultados y conteos. No lee el
contenido de la base, no copia líneas del registro (pueden traer datos de
personas) y el correo a TI no lleva nombres, cédulas ni correos.

El correo sale cuando algo no está bien y, aunque todo esté bien, los lunes
(«todo en orden»): si un lunes no llega, la vigilancia misma dejó de correr.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import os
import re
import shutil
import socket
import ssl
import subprocess
import tempfile
import time
import urllib.request
from html import escape
from pathlib import Path
from typing import Any

from .. import correo
from ..config import get_settings
from ..db import ejecutar, insertar, obtener_todos, obtener_uno

log = logging.getLogger("rrhh.vigilancia")

RAIZ = Path(__file__).resolve().parents[3]
MIGRACIONES = RAIZ / "mysql" / "migraciones"
UNIDADES = ("rrhh-itsanet-api", "rrhh-itsanet-tareas", "rrhh-itsanet-respaldo")
ORDEN = {"ok": 0, "sin_dato": 0, "advertencia": 1, "critico": 2}


def _r(clave: str, titulo: str, estado: str, detalle: str, que_hacer: str | None = None) -> dict[str, Any]:
    return {"clave": clave, "titulo": titulo, "estado": estado, "detalle": detalle, "que_hacer": que_hacer}


def peor(estados) -> str:
    estados = [e for e in estados if e != "sin_dato"]
    return max(estados, key=ORDEN.get, default="ok")


# ------------------------------------------------------------ comprobaciones
# Las que miran el sistema operativo están en funciones pequeñas para que las
# pruebas puedan reemplazarlas: en una máquina de desarrollo no hay systemd
# ni Apache.

def _http(url: str, plazo: float = 6) -> tuple[bool, str]:
    try:
        with urllib.request.urlopen(url, timeout=plazo) as r:  # noqa: S310 - URL fija de la configuración
            return 200 <= r.status < 300, f"HTTP {r.status}"
    except Exception as exc:  # noqa: BLE001
        return False, str(getattr(exc, "reason", exc))[:150]


def _certificado(destino: str, plazo: float = 6) -> tuple[bool, dt.datetime | None, str]:
    """¿La web responde por HTTPS? Y hasta cuándo vale su certificado.

    No valida la cadena (el certificado puede ser interno): solo lee la fecha
    del que de verdad está sirviendo Apache."""
    host, _, puerto = destino.rpartition(":")
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    try:
        with socket.create_connection((host or "127.0.0.1", int(puerto)), timeout=plazo) as s, \
                ctx.wrap_socket(s, server_hostname=host or None) as t:
            der = t.getpeercert(binary_form=True)
    except Exception as exc:  # noqa: BLE001
        return False, None, str(exc)[:150]
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False) as f:
            f.write(ssl.DER_cert_to_PEM_cert(der))
        datos = ssl._ssl._test_decode_cert(f.name)  # noqa: SLF001 - sin dependencias extra
        vence = dt.datetime.utcfromtimestamp(ssl.cert_time_to_seconds(datos["notAfter"]))
        return True, vence, ""
    except Exception as exc:  # noqa: BLE001
        return True, None, f"no se pudo leer la fecha: {exc}"[:150]
    finally:
        try:
            os.unlink(f.name)
        except Exception:  # noqa: BLE001
            pass


def _systemctl(unidad: str) -> dict[str, str] | None:
    """Estado de una unidad de systemd, o None si no hay systemd."""
    if not shutil.which("systemctl"):
        return None
    try:
        p = subprocess.run(
            ["systemctl", "show", unidad, "--no-pager",
             "-p", "LoadState", "-p", "ActiveState", "-p", "Result", "-p", "ExecMainExitTimestamp"],
            capture_output=True, text=True, timeout=10, check=False)
    except Exception:  # noqa: BLE001
        return None
    datos = dict(linea.split("=", 1) for linea in p.stdout.splitlines() if "=" in linea)
    # systemctl instalado pero sin systemd en marcha (un contenedor): sin dato.
    return datos if p.returncode == 0 and datos.get("LoadState") else None


def _registro_api() -> dict[str, int] | None:
    """Cuántos errores dejó el backend en su registro en 24 horas.

    Solo CUENTA: las líneas pueden traer datos de personas y no se copian a
    ningún lado. None si no se puede leer (el usuario no está en el grupo
    que puede leer el registro del sistema)."""
    if not shutil.which("journalctl"):
        return None
    try:
        p = subprocess.run(
            ["journalctl", "-u", "rrhh-itsanet-api", "--since", "-24h", "--no-pager", "-q", "-o", "cat"],
            capture_output=True, text=True, timeout=30, check=False)
    except Exception:  # noqa: BLE001
        return None
    if p.returncode != 0 or "insufficient permissions" in (p.stderr or "") or "No journal files" in (p.stderr or ""):
        return None
    return {
        "excepciones": p.stdout.count("Traceback (most recent call last)"),
        "respuestas_500": len(re.findall(r'" 5\d\d ', p.stdout)),
    }


def carpeta_respaldos() -> Path:
    s = get_settings()
    return Path(s.respaldos_dir) if s.respaldos_dir else Path(s.adjuntos_dir).resolve().parent / "respaldos"


# --------------------------------------------------------------- revisiones

async def _revisar_api() -> dict:
    url = get_settings().vigilancia_api_url
    ok, que = await asyncio.to_thread(_http, url)
    if ok:
        return _r("api", "El sistema responde", "ok", "La API interna contesta y está conectada a la base.")
    return _r("api", "El sistema responde", "critico", f"La API interna no contesta ({que}).",
              "En la terminal del servidor: sudo systemctl restart rrhh-itsanet-api y, si sigue, "
              "journalctl -u rrhh-itsanet-api -n 50")


async def _revisar_web() -> dict:
    destino = get_settings().vigilancia_web
    ok, vence, que = await asyncio.to_thread(_certificado, destino)
    if not ok:
        return _r("web", "La web y su certificado", "critico", f"La web (puerto {destino.rpartition(':')[2]}) no "
                  f"responde por HTTPS ({que}).", "Revise Apache: sudo systemctl status apache2")
    if vence is None:
        return _r("web", "La web y su certificado", "sin_dato", f"La web responde; {que}.")
    dias = (vence - dt.datetime.utcnow()).days
    texto = f"La web responde. El certificado vence el {vence:%d/%m/%Y} (en {dias} días)."
    if dias < 7:
        return _r("web", "La web y su certificado", "critico", texto,
                  "Renueve el certificado ya: cuando venza, los navegadores bloquearán el sistema.")
    if dias < 30:
        return _r("web", "La web y su certificado", "advertencia", texto, "Programe la renovación del certificado.")
    return _r("web", "La web y su certificado", "ok", texto)


async def _revisar_base() -> dict:
    try:
        fila = await obtener_uno(
            """SELECT ROUND(SUM(data_length + index_length) / 1048576) AS mb
                 FROM information_schema.tables WHERE table_schema = DATABASE()""")
    except Exception as exc:  # noqa: BLE001
        return _r("base", "Base de datos", "critico", f"La base no contesta: {str(exc)[:120]}",
                  "sudo systemctl status mysql")
    tamano = f"Contesta; ocupa {int(fila['mb'] or 0)} MB."
    try:
        aplicadas = {f["archivo"] for f in await obtener_todos("SELECT archivo FROM schema_migraciones")}
        faltan = [p.name for p in sorted(MIGRACIONES.glob("*.sql")) if p.name not in aplicadas]
    except Exception:  # noqa: BLE001 - la base de pruebas puede no tener el registro
        faltan = []
    if faltan:
        return _r("base", "Base de datos", "advertencia",
                  f"{tamano} Tiene {len(faltan)} migración(es) sin aplicar ({', '.join(faltan[:3])}).",
                  "Corra bash despliegue/actualizar.sh")
    return _r("base", "Base de datos", "ok", tamano)


async def _revisar_disco() -> dict:
    lugares = {"/": Path("/")}
    respaldos = carpeta_respaldos()
    destino = respaldos if respaldos.exists() else respaldos.parent
    if destino.exists():
        lugares["datos"] = destino
    peor_estado, textos = "ok", []
    for nombre, ruta in lugares.items():
        u = shutil.disk_usage(ruta)
        libre_gb, pct = u.free / 1024 ** 3, u.free / u.total * 100
        estado = ("critico" if pct < 5 or libre_gb < 2 else "advertencia" if pct < 15 or libre_gb < 5 else "ok")
        peor_estado = peor([peor_estado, estado])
        textos.append(f"{'Sistema' if nombre == '/' else 'Datos y respaldos'}: {libre_gb:.1f} GB libres ({pct:.0f} %)")
    if len(lugares) == 2 and os.stat("/").st_dev == os.stat(lugares["datos"]).st_dev:
        textos = textos[:1]   # el mismo disco: una sola línea
    return _r("disco", "Espacio en disco", peor_estado, "; ".join(textos) + ".",
              None if peor_estado == "ok" else
              "Libere espacio: respaldos viejos en rrhh_datos/respaldos y registros antiguos.")


async def _revisar_respaldo() -> dict:
    carpeta = carpeta_respaldos()
    archivos = [p for p in carpeta.glob("rrhh_*.sql*") if p.is_file()] if carpeta.exists() else []
    if not archivos:
        return _r("respaldo", "Respaldo de anoche", "critico", "No hay ningún respaldo de la base en el servidor.",
                  "Revise el respaldo diario: systemctl status rrhh-itsanet-respaldo.timer")
    ultimo = max(archivos, key=lambda p: p.stat().st_mtime)
    horas = (time.time() - ultimo.stat().st_mtime) / 3600
    tam = ultimo.stat().st_size
    texto = (f"El último es de hace {horas:.0f} h ({dt.datetime.fromtimestamp(ultimo.stat().st_mtime):%d/%m %H:%M}, "
             f"{tam / 1048576:.1f} MB). Hay {len(archivos)} respaldo(s) de la base guardados.")
    if tam == 0:
        return _r("respaldo", "Respaldo de anoche", "critico", texto + " ¡Está vacío!",
                  "journalctl -u rrhh-itsanet-respaldo -n 30")
    if horas > 48:
        return _r("respaldo", "Respaldo de anoche", "critico", texto,
                  "El respaldo diario no está corriendo: journalctl -u rrhh-itsanet-respaldo -n 30")
    if horas > 26:
        return _r("respaldo", "Respaldo de anoche", "advertencia", texto, "Anoche no se respaldó: revise el registro "
                  "con journalctl -u rrhh-itsanet-respaldo -n 30")
    return _r("respaldo", "Respaldo de anoche", "ok", texto)


async def _revisar_correo() -> dict:
    s = get_settings()
    if s.email_backend == "console":
        return _r("correo", "Correos del sistema",
                  "advertencia" if s.entorno == "produccion" else "sin_dato",
                  "El correo está en modo de prueba: no sale ninguno.",
                  "Configure el envío real: bash despliegue/configurar_correo.sh")
    f = await obtener_uno(
        """SELECT SUM(resultado = 'enviado') AS ok, SUM(resultado = 'fallido') AS mal
             FROM correos_enviados WHERE creado_en > NOW(6) - INTERVAL 24 HOUR""")
    ok, mal = int(f["ok"] or 0), int(f["mal"] or 0)
    texto = f"Últimas 24 h: {ok} enviado(s), {mal} fallido(s)."
    if mal and not ok:
        return _r("correo", "Correos del sistema", "critico", texto + " No salió ninguno.",
                  "Administración › Correo del sistema › Enviarme un correo de prueba.")
    if mal:
        return _r("correo", "Correos del sistema", "advertencia", texto,
                  "Mire cuáles en Administración › Correo del sistema › Solo los que fallaron.")
    return _r("correo", "Correos del sistema", "ok", texto)


async def _revisar_tareas() -> dict:
    estados = {u: await asyncio.to_thread(_systemctl, u) for u in UNIDADES}
    if all(v is None for v in estados.values()):
        return _r("tareas", "Servicio y tareas programadas", "sin_dato", "No se puede consultar systemd aquí.")
    problemas = []
    api = estados["rrhh-itsanet-api"] or {}
    if api.get("ActiveState") != "active":
        problemas.append(("critico", f"el servicio del sistema está «{api.get('ActiveState', '?')}»"))
    for unidad, nombre in (("rrhh-itsanet-tareas", "la tarea diaria"), ("rrhh-itsanet-respaldo", "el respaldo")):
        e = estados[unidad] or {}
        if e.get("LoadState") == "not-found":
            problemas.append(("advertencia", f"{nombre} no está instalado (corra actualizar.sh)"))
        elif e.get("Result") not in (None, "", "success"):
            problemas.append(("critico", f"{nombre} terminó con error ({e.get('Result')})"))
    if not problemas:
        return _r("tareas", "Servicio y tareas programadas", "ok",
                  "El servicio está activo y la tarea diaria y el respaldo terminaron bien la última vez.")
    return _r("tareas", "Servicio y tareas programadas", peor(p[0] for p in problemas),
              "; ".join(p[1] for p in problemas).capitalize() + ".",
              "journalctl -u rrhh-itsanet-tareas -n 30 (o -respaldo) para ver qué pasó.")


async def _revisar_registro() -> dict:
    datos = await asyncio.to_thread(_registro_api)
    if datos is None:
        return _r("registro", "Errores del sistema", "sin_dato",
                  "No se pudo leer el registro del sistema con este usuario.",
                  "Para incluirlo: sudo usermod -aG systemd-journal $USER (una vez).")
    exc, e500 = datos["excepciones"], datos["respuestas_500"]
    texto = f"Últimas 24 h: {exc} error(es) internos, {e500} respuesta(s) con error 500."
    if exc >= 20 or e500 >= 20:
        return _r("registro", "Errores del sistema", "critico", texto, "journalctl -u rrhh-itsanet-api --since -24h")
    if exc or e500:
        return _r("registro", "Errores del sistema", "advertencia", texto,
                  "Revise con journalctl -u rrhh-itsanet-api --since -24h y repórtelo a TI.")
    return _r("registro", "Errores del sistema", "ok", texto)


REVISIONES = (_revisar_api, _revisar_web, _revisar_base, _revisar_disco, _revisar_respaldo,
              _revisar_correo, _revisar_tareas, _revisar_registro)


async def revisar() -> list[dict[str, Any]]:
    resultados = []
    for revision in REVISIONES:
        try:
            resultados.append(await revision())
        except Exception as exc:  # noqa: BLE001 - una revisión que falla no tapa a las demás
            log.exception("La revisión %s falló", revision.__name__)
            resultados.append(_r(revision.__name__.removeprefix("_revisar_"), revision.__name__, "advertencia",
                                 f"La revisión misma falló: {str(exc)[:150]}"))
    return resultados


# ------------------------------------------------------------------- avisos

async def destinatarios_ti() -> list[str]:
    fila = await obtener_uno("SELECT cfg_texto('ti_correos') AS v")
    return [c.strip() for c in re.split(r"[,;\s]+", (fila and fila["v"]) or "") if "@" in c]


def _correo_html(resultados: list[dict], estado: str) -> tuple[str, str, str]:
    malos = [r for r in resultados if r["estado"] in ("advertencia", "critico")]
    titulo = ("Servidor RRHH: todo en orden" if not malos else
              f"Servidor RRHH: {len(malos)} {'alerta' if len(malos) == 1 else 'alertas'}"
              + (" (CRÍTICO)" if estado == "critico" else ""))
    color = {"ok": "#047857", "advertencia": "#b45309", "critico": "#be123c", "sin_dato": "#64748b"}
    marca = {"ok": "✓", "advertencia": "!", "critico": "✗", "sin_dato": "–"}
    filas = "".join(
        f'<tr><td style="padding:6px 10px 6px 0;vertical-align:top;font-weight:700;color:{color[r["estado"]]}">'
        f'{marca[r["estado"]]}</td><td style="padding:6px 0;font-size:14px"><b>{escape(r["titulo"])}</b><br>'
        f'<span style="color:#475569">{escape(r["detalle"])}</span>'
        + (f'<br><span style="font-size:12px;color:#64748b">Qué hacer: {escape(r["que_hacer"])}</span>'
           if r["que_hacer"] and r["estado"] != "ok" else "") + "</td></tr>"
        for r in sorted(resultados, key=lambda r: -ORDEN[r["estado"]]))
    html = f'<table role="presentation" style="width:100%;border-collapse:collapse">{filas}</table>'
    texto = "\n".join(f"[{marca[r['estado']]}] {r['titulo']}: {r['detalle']}"
                      + (f"\n    Qué hacer: {r['que_hacer']}" if r["que_hacer"] and r["estado"] != "ok" else "")
                      for r in resultados)
    return titulo, html, texto


async def ejecutar_vigilancia(origen: str = "programada", avisar: bool = True,
                              hoy: dt.date | None = None, forzar_aviso: bool = False) -> dict[str, Any]:
    """Revisa, guarda el resultado y, si corresponde, avisa a TI."""
    hoy = hoy or dt.date.today()
    resultados = await revisar()
    estado = peor(r["estado"] for r in resultados)
    avisados = 0
    destinos = await destinatarios_ti() if avisar else []
    if destinos and (forzar_aviso or estado != "ok" or hoy.weekday() == 0):
        from ..notificaciones import _marco
        titulo, html, texto = _correo_html(resultados, estado)
        url = f"{get_settings().app_url.rstrip('/')}/administracion.html#salud"
        intro = ("Revisión automática de esta mañana." if estado != "ok" else
                 "Revisión automática: todo en orden. Este aviso llega cada lunes; si un lunes no llega, "
                 "la vigilancia misma dejó de correr.")
        for destino in destinos:
            try:
                await correo.enviar(destino, titulo, f"{titulo}\n\n{intro}\n\n{texto}\n\n{url}\n",
                                    _marco(titulo, f'<p style="margin:0 0 12px;color:#475569">{intro}</p>{html}',
                                           ("Ver la salud del sistema", url)))
                avisados += 1
            except Exception:  # noqa: BLE001
                log.exception("No salió el aviso de vigilancia")
    # En la campana de administración, solo cuando algo no está bien.
    if estado != "ok" and origen == "programada":
        malos = [r["titulo"] for r in resultados if r["estado"] in ("advertencia", "critico")]
        await ejecutar(
            """INSERT INTO notifications (user_id, tipo, severidad, titulo, mensaje, entidad, clave_dedupe, accion_url)
               SELECT u.id, 'informativo', %s, %s, %s, 'vigilancia', CONCAT('vigilancia:', u.id, ':', %s),
                      '/administracion.html#salud'
                 FROM users u WHERE u.activo AND u.rol = 'admin'
               ON DUPLICATE KEY UPDATE clave_dedupe = clave_dedupe""",
            ("critica" if estado == "critico" else "advertencia", "El servidor necesita atención",
             "Revisión de esta mañana: " + ", ".join(malos).lower() + ".", f"{hoy:%Y-%m-%d}"))
    await insertar(
        "INSERT INTO vigilancia (tipo, estado, resultados, origen, avisados) VALUES ('servidor', %s, %s, %s, %s)",
        (estado, json.dumps(resultados, ensure_ascii=False, default=str), origen, avisados))
    return {"estado": estado, "avisados": avisados, "resultados": resultados}

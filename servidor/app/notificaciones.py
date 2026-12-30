"""Correos del flujo de aprobación.

Un mismo diseño para todos: encabezado sobrio, los datos de la solicitud en
una tabla y una sola acción clara. Sin imágenes remotas — los clientes de
correo las bloquean y delatarían la apertura del mensaje.
"""
from __future__ import annotations

import logging
from datetime import date

from . import correo, qr
from .config import get_settings

log = logging.getLogger("rrhh.notificaciones")


async def _buzon_del_departamento(region: str | None) -> str | None:
    """El correo del departamento de Talento Humano en esa región.

    Existe porque los buzones personales fallan de una forma silenciosa:
    quien tiene el rol sale de vacaciones, cambia de puesto o deja la
    empresa, y las solicitudes siguen llegando a una dirección que nadie
    abre. No da error, no avisa nadie, y la solicitud se queda esperando.

    Esto suma un destinatario; no reemplaza a ninguno. En blanco —que es
    como viene— todo sigue exactamente igual que antes.
    """
    from .db import obtener_uno
    try:
        fila = await obtener_uno(
            "SELECT rrhh_correo_de_region(%s) AS buzon", (region or "sierra",))
    except Exception:  # noqa: BLE001
        log.exception("No se pudo leer el buzón del departamento")
        return None
    return (fila or {}).get("buzon")

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
         "agosto", "septiembre", "octubre", "noviembre", "diciembre"]


def _fecha(valor: date | str | None) -> str:
    if valor is None:
        return "—"
    if isinstance(valor, str):
        valor = date.fromisoformat(valor[:10])
    return f"{valor.day} de {MESES[valor.month - 1]} de {valor.year}"


def _rango(inicio, fin) -> str:
    return _fecha(inicio) if inicio == fin else f"{_fecha(inicio)} al {_fecha(fin)}"


def _marco(titulo: str, cuerpo: str, accion: tuple[str, str] | None = None) -> str:
    settings = get_settings()
    boton = (
        f"""<tr><td style="padding-top:8px">
              <a href="{accion[1]}" style="display:inline-block;background:#06122B;color:#fff;
                 text-decoration:none;padding:12px 22px;border-radius:10px;font-weight:600">
                 {accion[0]}</a>
            </td></tr>"""
        if accion else ""
    )
    return f"""<!doctype html>
<html lang="es"><body style="margin:0;padding:24px;background:#eef1f4;
      font-family:'Schibsted Grotesk',system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;color:#06122B">
  <table role="presentation" style="max-width:560px;margin:0 auto;background:#fff;
         border-radius:14px;padding:32px;border:1px solid #dde3ea">
    <tr><td>
      <p style="margin:0 0 4px;color:#64748b;font-size:12px">{settings.app_nombre}</p>
      <h1 style="margin:0 0 18px;font-size:19px">{titulo}</h1>
      {cuerpo}
    </td></tr>
    {boton}
  </table>
  <p style="max-width:560px;margin:14px auto 0;color:#7c8a9a;font-size:11.5px;text-align:center">
    Mensaje automático. Sus datos se tratan conforme a la Ley Orgánica de Protección de Datos Personales.
  </p>
</body></html>"""


def _tabla(filas: list[tuple[str, str]]) -> str:
    celdas = "".join(
        f"""<tr>
              <td style="padding:7px 0;color:#64748b;font-size:13px;width:38%">{etiqueta}</td>
              <td style="padding:7px 0;font-size:14px">{valor}</td>
            </tr>"""
        for etiqueta, valor in filas
    )
    return f'<table role="presentation" style="width:100%;border-collapse:collapse">{celdas}</table>'


def _detalle(solicitud: dict) -> list[tuple[str, str]]:
    filas = [
        ("Nº de solicitud", str(solicitud.get("folio") or "—")),
        ("Solicitante", solicitud["empleado"]),
        ("Tipo", solicitud.get("categoria") or ("Vacaciones" if solicitud["tipo"] == "vacacion" else "Permiso")),
        ("Fechas", _rango(solicitud["fecha_inicio"], solicitud["fecha_fin"])),
        ("Días", f"{float(solicitud['dias_solicitados']):g}"),
    ]
    if solicitud.get("hora_inicio"):
        filas.append(("Horario", f"{str(solicitud['hora_inicio'])[:5]} a {str(solicitud['hora_fin'])[:5]}"))
    if solicitud.get("reemplazo"):
        filas.append(("Lo cubre", solicitud["reemplazo"]))
    filas.append(("Descripción", solicitud["descripcion"]))
    if solicitud.get("justificacion"):
        filas.append(("Justificación", solicitud["justificacion"]))
    if solicitud.get("es_adelanto"):
        filas.append(("Atención", "Incluye días adelantados: supera el saldo disponible."))
    return filas


def _enlace(token: str, rol: str) -> str:
    return f"{get_settings().app_url.rstrip('/')}/aprobar.html?t={token}&r={rol}"


# --------------------------------------------------------------------------
async def avisar_al_jefe(jefe: dict, solicitud: dict) -> None:
    url = _enlace(str(solicitud["jefe_token"]), "jefe")
    titulo = f"{solicitud['empleado']} solicita {'vacaciones' if solicitud['tipo'] == 'vacacion' else 'un permiso'}"
    cuerpo = (
        f'<p style="margin:0 0 16px;font-size:14px;color:#475569">'
        f"Requiere su aprobación como jefe inmediato.</p>"
        + _tabla(_detalle(solicitud))
        + '<p style="margin:18px 0 0;font-size:13px;color:#64748b">'
          "Abra el enlace para revisarla y decidir.</p>"
    )
    texto = (
        f"{titulo}\n\n"
        + "\n".join(f"{e}: {v}" for e, v in _detalle(solicitud))
        + f"\n\nRevise y decida aquí:\n{url}\n"
    )
    await correo.enviar(jefe["email"], titulo, texto, _marco(titulo, cuerpo, ("Revisar solicitud", url)))
    # Constancia de que el correo salió: Talento Humano la ve al hacer el
    # seguimiento («¿al jefe le llegó el aviso?»). No puede tumbar el envío.
    try:
        from .db import ejecutar
        await ejecutar(
            """UPDATE notifications n JOIN users u ON u.id = n.user_id
                  SET n.email_enviado_en = NOW(6)
                WHERE n.entidad_id = %s AND u.email = %s AND n.tipo = 'solicitud_pendiente'
                  AND n.email_enviado_en IS NULL""", (str(solicitud["id"]), jefe["email"]))
    except Exception:  # noqa: BLE001
        log.exception("No se pudo anotar el envío del correo al jefe")


async def recordar_al_jefe(jefe: dict, solicitud: dict, quien: str, *, enlace_vigente: bool = True,
                          intentos: int = 2) -> None:
    """Recordatorio de Talento Humano a quien debe decidir. Es un correo
    PROPIO, con su asunto: si repitiera el del aviso original, el buzón lo
    juntaría en la misma conversación y el jefe no vería nada nuevo.

    No atrapa los errores: quien lo llama dice en pantalla si salió o no.
    """
    from html import escape
    base = get_settings().app_url.rstrip("/")
    url = _enlace(str(solicitud["jefe_token"]), "jefe") if enlace_vigente else f"{base}/dashboard.html#aprobaciones"
    que = "vacaciones" if solicitud["tipo"] == "vacacion" else "un permiso"
    titulo = f"Recordatorio: {solicitud['empleado']} espera su decisión (solicitud Nº {solicitud.get('folio')})"
    cuerpo = (
        f'<p style="margin:0 0 16px;font-size:14px;color:#475569">Hola {escape(jefe.get("nombre") or "")}: '
        f"{escape(quien)}, de Talento Humano, le recuerda que {escape(solicitud['empleado'])} pidió {que} y "
        "la solicitud sigue esperando su decisión como jefe inmediato.</p>"
        + _tabla(_detalle(solicitud))
        + '<p style="margin:18px 0 0;font-size:13px;color:#64748b">'
        + ("Abra el enlace para revisarla y decidir." if enlace_vigente else
           "Entre al sistema: la encontrará en «Por autorizar».")
        + "</p>"
    )
    texto = (f"{titulo}\n\n{quien}, de Talento Humano, le recuerda que {solicitud['empleado']} pidió {que} "
             "y la solicitud sigue esperando su decisión.\n\n"
             + "\n".join(f"{e}: {v}" for e, v in _detalle(solicitud))
             + f"\n\nRevise y decida aquí:\n{url}\n")
    await correo.enviar(jefe["email"], titulo, texto,
                        _marco(titulo, cuerpo, ("Revisar y decidir" if enlace_vigente else "Entrar al sistema", url)),
                        intentos=intentos)


async def avisar_a_rrhh(destinatarios: list[dict], solicitud: dict, jefe: str,
                       adjuntos: list[tuple[str, bytes, str]] | None = None) -> None:
    """A Talento Humano cuando el jefe aprobó. En vacaciones van adjuntas la
    solicitud y la constancia de goce en PDF, para imprimirlas y firmarlas:
    el colaborador solo tendrá que acercarse a firmar. Solo a los buzones de
    Talento Humano (LOPDP: el documento lleva datos personales)."""
    url = _enlace(str(solicitud["rrhh_token"]), "rrhh")
    titulo = f"Aprobación de Talento Humano: {solicitud['empleado']}"
    filas = _detalle(solicitud) + [("Aprobada por", jefe)]
    nota_adjuntos = (
        "Se adjuntan la solicitud y la constancia de goce para imprimir y firmar. "
        "Para elegir quién firma por Talento Humano, imprímalas desde el sistema."
        if adjuntos else "")
    cuerpo = (
        '<p style="margin:0 0 16px;font-size:14px;color:#475569">'
        "El jefe inmediato ya aprobó esta solicitud. Falta la aprobación de Talento Humano.</p>"
        + _tabla(filas)
        + (f'<p style="margin:16px 0 0;font-size:13px;color:#475569">{nota_adjuntos}</p>'
           if nota_adjuntos else "")
    )
    texto = (f"{titulo}\n\n" + "\n".join(f"{e}: {v}" for e, v in filas)
             + (f"\n\n{nota_adjuntos}" if nota_adjuntos else "") + f"\n\nDecida aquí:\n{url}\n")
    html = _marco(titulo, cuerpo, ("Revisar solicitud", url))

    # El buzón del departamento recibe el aviso aunque no haya nadie
    # registrado en la región, que es justo cuando más falta hace.
    buzon = await _buzon_del_departamento(solicitud.get("region"))
    if buzon:
        try:
            await correo.enviar(buzon, titulo, texto, html, adjuntos=adjuntos)
        except Exception:  # noqa: BLE001
            log.exception("No se pudo avisar al buzón del departamento %s", buzon)

    for persona in destinatarios:
        if buzon and persona["email"] == buzon:
            continue              # ya lo recibió como departamento
        try:
            await correo.enviar(persona["email"], titulo, texto, html, adjuntos=adjuntos)
        except Exception:  # noqa: BLE001
            log.exception("No se pudo avisar a %s", persona["email"])

    if not destinatarios and not buzon:
        log.warning(
            "La solicitud %s espera a Talento Humano y nadie recibió el aviso: no hay "
            "personal registrado en su región ni buzón del departamento configurado "
            "(Configuración › Talento Humano)", solicitud.get("folio"))


async def avisar_excepcion_a_rrhh(
    destinatarios: list[dict], solicitud: dict, empleado_email: str | None
) -> None:
    """Vacaciones fuera de la política: lo decide Talento Humano, no el jefe.

    Un bloque por debajo del mínimo, o días que todavía no se han ganado, se
    apartan de lo pactado, y eso no lo autoriza la jefatura inmediata. Antes
    la solicitud quedaba correctamente en `pendiente_rrhh` pero el correo se
    enviaba al jefe —que no podía hacer nada con ella— y a Talento Humano no
    le llegaba ninguno: la solicitud se quedaba esperando a que alguien
    entrara a mirar la bandeja.

    El empleado va en copia y como dirección de respuesta: así tiene la
    constancia formal en su propio buzón y Talento Humano puede contestarle
    directamente, que es como se resuelven estos casos.
    """
    url = _enlace(str(solicitud["rrhh_token"]), "rrhh")
    emergente = bool(solicitud.get("bloque_menor_justificado"))
    titulo = (
        f"Vacaciones emergentes por autorizar: {solicitud['empleado']}"
        if emergente else
        f"Adelanto de vacaciones por autorizar: {solicitud['empleado']}"
    )

    motivo = (
        "Pide menos días seguidos de los que fija la política, así que no son "
        "vacaciones ordinarias: requieren la autorización de Talento Humano."
        if emergente else
        "Solicita días que todavía no ha ganado. El adelanto lo autoriza "
        "Talento Humano antes que la jefatura."
    )
    filas = _detalle(solicitud)
    if solicitud.get("jefe_nombre"):
        filas.append(("Jefe inmediato", solicitud["jefe_nombre"]))
    if empleado_email:
        filas.append(("Responder a", empleado_email))

    cuerpo = (
        f'<p style="margin:0 0 16px;font-size:14px;color:#475569">{motivo}</p>'
        + _tabla(filas)
        + '<p style="margin:16px 0 0;font-size:13px;color:#64748b">'
        "Si la autoriza, pasa al jefe inmediato para que confirme la cobertura "
        "del puesto y queda registrada como vacaciones emergentes, con su "
        "descuento de días.</p>"
    )
    texto = (
        f"{titulo}\n\n{motivo}\n\n"
        + "\n".join(f"{e}: {v}" for e, v in filas)
        + f"\n\nDecida aquí:\n{url}\n"
    )
    html = _marco(titulo, cuerpo, ("Revisar solicitud", url))

    buzon = await _buzon_del_departamento(solicitud.get("region"))
    # El colaborador ya no va en copia de este aviso: «vacaciones emergentes»
    # es una marca para Talento Humano. Recibe su propia constancia, neutra.
    copia = None
    if empleado_email:
        await avisar_recibida(empleado_email, solicitud)
    if buzon:
        try:
            await correo.enviar(buzon, titulo, texto, html,
                                responder_a=empleado_email, copia=copia)
            copia = None
        except Exception:  # noqa: BLE001
            log.exception("No se pudo avisar al buzón del departamento %s", buzon)

    for persona in destinatarios:
        if buzon and persona["email"] == buzon:
            continue
        try:
            await correo.enviar(persona["email"], titulo, texto, html,
                                responder_a=empleado_email, copia=copia)
            # La copia al empleado va una sola vez, con el primer destinatario:
            # recibir el mismo aviso tantas veces como gente haya en Talento
            # Humano no es constancia, es ruido.
            copia = None
        except Exception:  # noqa: BLE001
            log.exception("No se pudo avisar a %s", persona["email"])

    if not destinatarios and not buzon:
        log.warning(
            "La solicitud %s necesita a Talento Humano y nadie recibió el aviso: no hay "
            "nadie registrado en su región ni buzón del departamento configurado "
            "(Configuración › Talento Humano)", solicitud.get("folio"))


async def avisar_recibida(destino: str, solicitud: dict) -> None:
    """Constancia al colaborador de que su solicitud quedó registrada y la
    revisa Talento Humano. Sin calificativos internos («emergente»,
    «excepción»): eso es para quien decide."""
    titulo = f"Su solicitud Nº {solicitud.get('folio')} quedó registrada"
    filas = _detalle(solicitud)
    cuerpo = (
        '<p style="margin:0 0 16px;font-size:14px;color:#333434">La revisa Talento Humano y '
        "después su jefe confirma quién cubre el puesto. Le avisaremos por correo en cada paso.</p>"
        + _tabla(filas)
        + '<p style="margin:16px 0 0;font-size:13px;color:#707171">Si necesita agregar algo, '
        "responda por el chat del sistema.</p>"
    )
    texto = (f"{titulo}\n\nLa revisa Talento Humano y después su jefe confirma quién cubre el puesto.\n\n"
             + "\n".join(f"{e}: {v}" for e, v in filas))
    try:
        await correo.enviar(destino, titulo, texto, _marco(titulo, cuerpo))
    except Exception:  # noqa: BLE001
        log.exception("No se pudo enviar la constancia a %s", destino)


async def avisar_aprobacion(empleado: dict, solicitud: dict, sede_firma: str | None = None) -> None:
    """Al empleado, con su código QR incrustado y adjunto. En vacaciones, le
    pide además acercarse a Talento Humano a firmar para concluir."""
    imagen = qr.png(str(solicitud["qr_hash"]))
    # El código de 8 dígitos, por si la cámara de la garita no lee el QR.
    from .reglas import codigo_salida
    try:
        numero = codigo_salida.mostrar(await codigo_salida.asegurar(solicitud["id"])) if solicitud.get("id") else None
    except Exception:  # noqa: BLE001 - sin código, el QR sigue sirviendo
        log.exception("No se generó el código de salida")
        numero = None
    titulo = "Su solicitud fue aprobada"
    filas = _detalle(solicitud) + [("Válido hasta", _fecha(solicitud["fecha_fin"]))]
    firmar = ""
    if solicitud.get("tipo") == "vacacion":
        firmar = ("Para concluir el proceso, acérquese a Talento Humano"
                  + (f" de {sede_firma}" if sede_firma else "")
                  + " a firmar la solicitud y la constancia de sus vacaciones.")

    cuerpo = (
        '<p style="margin:0 0 16px;font-size:14px;color:#475569">'
        "Su solicitud completó las dos aprobaciones. Presente este código en garita al salir.</p>"
        + (f'<p style="margin:0 0 16px;padding:10px 12px;border-radius:10px;background:#fff7ed;'
           f'color:#9a3412;font-size:14px;font-weight:600">{firmar}</p>' if firmar else "")
        + _tabla(filas)
        + """<div style="margin-top:22px;text-align:center">
               <img src="cid:qr" alt="Código QR de salida" width="220" height="220"
                    style="border:1px solid #dde3ea;border-radius:12px;padding:10px;background:#fff">
               <p style="margin:10px 0 0;color:#64748b;font-size:12px">
                 También puede mostrarlo desde el sistema, en «Mis solicitudes».</p>
             </div>"""
        + (f'<p style="margin:14px 0 0;text-align:center;font-size:13px;color:#475569">Si la cámara de garita '
           f'no lee el código, dé este número al guardia:<br><span style="display:inline-block;margin-top:6px;'
           f'font-size:26px;font-weight:700;letter-spacing:4px;color:#06122B">{numero}</span></p>' if numero else "")
    )
    texto = (
        f"{titulo}\n\n"
        + "\n".join(f"{e}: {v}" for e, v in filas)
        + (f"\n\n{firmar}" if firmar else "")
        + "\n\nSu código QR de salida va adjunto a este correo.\n"
        + (f"Si la cámara de garita no lo lee, dé este número al guardia: {numero}\n" if numero else "")
    )
    await correo.enviar(
        empleado["email"], titulo, texto, _marco(titulo, cuerpo),
        imagenes={"qr": imagen},
        adjuntos=[("codigo-qr-salida.png", imagen, "image/png")],
    )


async def avisar_rechazo(empleado: dict, solicitud: dict, quien: str, motivo: str) -> None:
    titulo = "Su solicitud fue rechazada"
    filas = _detalle(solicitud) + [("Rechazada por", quien), ("Motivo", motivo or "No especificado")]
    cuerpo = (
        '<p style="margin:0 0 16px;font-size:14px;color:#475569">'
        "Puede conversarlo con quien la rechazó o enviar una nueva solicitud con otras fechas.</p>"
        + _tabla(filas)
    )
    texto = f"{titulo}\n\n" + "\n".join(f"{e}: {v}" for e, v in filas) + "\n"
    await correo.enviar(empleado["email"], titulo, texto, _marco(titulo, cuerpo))


async def avisar_ajuste(destinatarios: list[dict], solicitud: dict, quien: str,
                        motivo: str, resolucion: str) -> None:
    """Al colaborador y a su jefe cuando Talento Humano cambia una ausencia.

    Los dos necesitan enterarse por motivos distintos: el colaborador, para
    saber hasta cuándo está cubierto; el jefe, para no contar con alguien
    que no va a venir.
    """
    titulo = "Se ajustó una ausencia autorizada"
    filas = _detalle(solicitud) + [
        ("Nuevas fechas", f"{_fecha(solicitud['fecha_inicio'])} a {_fecha(solicitud['fecha_fin'])}"),
        ("Ajustada por", quien),
        ("Caso", motivo),
        ("Resolución", resolucion),
    ]
    cuerpo = (
        '<p style="margin:0 0 16px;font-size:14px;color:#475569">'
        "Talento Humano modificó las fechas de una ausencia ya autorizada. "
        "El registro anterior se conserva en el historial de la solicitud.</p>"
        + _tabla(filas)
    )
    texto = f"{titulo}\n\n" + "\n".join(f"{e}: {v}" for e, v in filas) + "\n"

    for destino in destinatarios:
        if destino.get("email"):
            await correo.enviar(destino["email"], titulo, texto, _marco(titulo, cuerpo))


async def avisar_alta_completada(destinatarios: list[dict], nombre: str,
                                 cedula: str, email: str) -> None:
    """A Talento Humano cuando alguien registra su correo por primera vez.

    El sistema ya verifica la dirección de vuelta —sin recibir el código no
    se entra—, pero un correo que alguien declara de sí mismo merece que
    quien lleva el expediente lo mire. Sobre todo si no es el institucional.
    """
    titulo = "Un colaborador completó su ficha"
    filas = [("Colaborador", nombre), ("Cédula", cedula),
             ("Correo registrado", email)]
    cuerpo = (
        '<p style="margin:0 0 16px;font-size:14px;color:#475569">'
        "Esta persona no tenía correo registrado y acaba de completar sus datos "
        "para poder acceder. Verifique que la dirección corresponda.</p>"
        + _tabla(filas)
    )
    texto = f"{titulo}\n\n" + "\n".join(f"{e}: {v}" for e, v in filas) + "\n"
    for destino in destinatarios:
        if destino.get("email"):
            await correo.enviar(destino["email"], titulo, texto, _marco(titulo, cuerpo))


async def confirmar_direccion(destino: str, nombre: str, token: str) -> None:
    """A la dirección nueva, para comprobar que existe y es de quien la declara.

    Es la única barrera que hace falta para un correo: cambiar el propio no
    es una decisión que Talento Humano deba aprobar —nadie conoce mejor su
    buzón—, pero sí hay que comprobar que el buzón es suyo. Hasta que se abra
    este enlace, el correo anterior sigue rigiendo: un dedazo no deja a nadie
    sin poder entrar.
    """
    url = f"{get_settings().app_url.rstrip('/')}/confirmar.html?t={token}"
    titulo = "Confirme su dirección de correo"
    cuerpo = (
        f'<p style="margin:0 0 16px;font-size:14px;color:#475569">'
        f"{nombre}, alguien —quizá usted— registró esta dirección para recibir "
        "los códigos de acceso y los avisos de sus solicitudes. Confírmelo para "
        "que empiece a regir.</p>"
        '<p style="margin:0 0 16px;font-size:13px;color:#64748b">'
        "El enlace vence en 24 horas. Si no fue usted, ignore este mensaje: "
        "no se cambió nada y su correo anterior sigue vigente.</p>"
    )
    texto = (f"{titulo}\n\n{nombre}, confirme esta dirección abriendo:\n{url}\n\n"
             "El enlace vence en 24 horas. Si no fue usted, ignore este mensaje.\n")
    await correo.enviar(destino, titulo, texto, _marco(titulo, cuerpo, ("Confirmar mi correo", url)))


async def avisar_correo_confirmado(destino: str, nombre: str, email: str) -> None:
    """Al correo anterior: si el cambio no fue suyo, tiene que enterarse."""
    if not destino or destino == email:
        return
    titulo = "Su correo de acceso cambió"
    filas = [("Colaborador", nombre), ("Nueva dirección", email)]
    cuerpo = (
        '<p style="margin:0 0 16px;font-size:14px;color:#475569">'
        "A partir de ahora los códigos de acceso y los avisos van a la dirección "
        "nueva. Si usted no hizo este cambio, escriba a Talento Humano de "
        "inmediato.</p>" + _tabla(filas)
    )
    texto = f"{titulo}\n\n" + "\n".join(f"{e}: {v}" for e, v in filas) + "\n"
    await correo.enviar(destino, titulo, texto, _marco(titulo, cuerpo))


async def avisar_correccion_de_ficha(destinatarios: list[dict], nombre: str,
                                     cedula: str, pedidos: list[tuple[str, str]]) -> None:
    """A Talento Humano cuando alguien dice que su cargo o su jefe están mal.

    No es un trámite menor: de quién es jefe de quién depende a dónde va cada
    solicitud a autorizarse. Por eso lo confirma Talento Humano y no se aplica
    solo, y por eso el aviso sale en el momento, no en un informe mensual.
    """
    if not pedidos:
        return
    titulo = f"{nombre} corrige su cargo o su jefe"
    filas = [("Colaborador", nombre), ("Cédula", cedula), *pedidos]
    cuerpo = (
        '<p style="margin:0 0 16px;font-size:14px;color:#475569">'
        "Al entrar por primera vez, esta persona indicó que el dato registrado "
        "no corresponde. Nada cambió todavía: revíselo en «Cambios de ficha» y "
        "confírmelo o recházelo.</p>" + _tabla(filas)
    )
    texto = f"{titulo}\n\n" + "\n".join(f"{e}: {v}" for e, v in filas) + "\n"
    for destino in destinatarios:
        if destino.get("email"):
            await correo.enviar(destino["email"], titulo, texto, _marco(titulo, cuerpo))


# ------------------------------------------------------------------- chat
# El aviso NO lleva el texto del mensaje. Una consulta a Talento Humano puede
# hablar de una enfermedad o de un problema familiar; el correo se reenvía,
# se queda en bandejas compartidas y en el teléfono de cualquiera. El aviso
# dice que hay algo que leer y dónde: la conversación se queda en el sistema
# (LOPDP, Art. 10: minimización).

async def avisar_chat_a_rrhh(destinatarios: list[dict], region: str | None,
                             nombre: str, sede: str, nueva: bool) -> None:
    """A Talento Humano de la sede: hay una consulta que espera respuesta."""
    url = f"{get_settings().app_url.rstrip('/')}/mensajes.html"
    titulo = (f"Consulta nueva de {nombre}" if nueva
              else f"{nombre} escribió de nuevo en el chat")
    cuerpo = (
        '<p style="margin:0 0 16px;font-size:14px;color:#475569">'
        f"Hay un mensaje para Talento Humano de {sede} esperando respuesta. "
        "Por confidencialidad, el texto no viaja en este correo: se lee y se "
        "responde dentro del sistema.</p>"
    )
    texto = (f"{titulo}\n\nHay un mensaje para Talento Humano de {sede} esperando "
             f"respuesta. Léalo y respóndalo aquí:\n{url}\n")
    html = _marco(titulo, cuerpo, ("Abrir la bandeja", url))

    buzon = await _buzon_del_departamento(region)
    enviados: set[str] = set()
    for destino in ([buzon] if buzon else []) + [p.get("email") for p in destinatarios]:
        if not destino or destino.lower() in enviados:
            continue
        enviados.add(destino.lower())
        try:
            await correo.enviar(destino, titulo, texto, html)
        except Exception:  # noqa: BLE001
            log.exception("No se pudo avisar del chat a %s", destino)
    if not enviados:
        log.warning("Consulta de chat sin nadie a quien avisar en la región %s", region)


async def avisar_respuesta_de_chat(destino: str, nombre: str, quien: str) -> None:
    """Al colaborador: Talento Humano le respondió."""
    url = f"{get_settings().app_url.rstrip('/')}/dashboard.html"
    titulo = "Talento Humano respondió su consulta"
    cuerpo = (
        f'<p style="margin:0 0 16px;font-size:14px;color:#475569">Hola {nombre}: '
        f"{quien} le respondió en el chat del sistema. Entre para leer la respuesta "
        "(el botón del globo, abajo a la derecha).</p>"
    )
    texto = (f"{titulo}\n\nHola {nombre}: {quien} le respondió en el chat del sistema. "
             f"Entre para leerla:\n{url}\n")
    await correo.enviar(destino, titulo, texto, _marco(titulo, cuerpo, ("Ver la respuesta", url)))


# ---------------------------------------------------------------- reemplazo
async def avisar_reemplazo_por_confirmar(jefe: dict, solicitud: dict, quien: str) -> None:
    """Al jefe: Talento Humano asignó un reemplazo a alguien de su equipo.

    El jefe es quien sabe si esa persona ya tiene otras tareas: se le pide que
    lo confirme o elija a otro, en vez de enterarse cuando ya está asumido.
    """
    url = f"{get_settings().app_url.rstrip('/')}/dashboard.html#aprobaciones"
    titulo = f"Confirme el reemplazo de {solicitud['empleado']}"
    filas = [("Ausencia de", solicitud["empleado"]),
             ("Fechas", _rango(solicitud["fecha_inicio"], solicitud["fecha_fin"])),
             ("Reemplazo asignado", solicitud.get("reemplazo") or "—"),
             ("Asignado por", f"{quien} (Talento Humano)")]
    cuerpo = (
        '<p style="margin:0 0 16px;font-size:14px;color:#475569">'
        "Usted no había elegido reemplazo y Talento Humano asignó a esta persona. Como jefe "
        "inmediato, confirme que puede asumirlo o elija a otra: puede tener otras tareas "
        "asignadas que solo usted conoce.</p>" + _tabla(filas))
    texto = (f"{titulo}\n\n" + "\n".join(f"{e}: {v}" for e, v in filas)
             + f"\n\nConfírmelo o cámbielo aquí:\n{url}\n")
    await correo.enviar(jefe["email"], titulo, texto, _marco(titulo, cuerpo, ("Confirmar o cambiar", url)))


async def avisar_reemplazo_cambiado(destinatarios: list[dict], solicitud: dict,
                                    jefe: str, anterior: str | None) -> None:
    """A Talento Humano: el jefe cambió el reemplazo que se había asignado."""
    titulo = f"El jefe cambió el reemplazo de {solicitud['empleado']}"
    filas = [("Ausencia de", solicitud["empleado"]),
             ("Fechas", _rango(solicitud["fecha_inicio"], solicitud["fecha_fin"])),
             ("Reemplazo anterior", anterior or "—"),
             ("Reemplazo elegido por el jefe", solicitud.get("reemplazo") or "Nadie"),
             ("Jefe inmediato", jefe)]
    cuerpo = (
        '<p style="margin:0 0 16px;font-size:14px;color:#475569">'
        "El jefe inmediato revisó el reemplazo que asignó Talento Humano y eligió otro. "
        "Queda registrado así.</p>" + _tabla(filas))
    texto = f"{titulo}\n\n" + "\n".join(f"{e}: {v}" for e, v in filas) + "\n"
    html = _marco(titulo, cuerpo)
    buzon = await _buzon_del_departamento(solicitud.get("region"))
    enviados: set[str] = set()
    for destino in ([buzon] if buzon else []) + [d.get("email") for d in destinatarios]:
        if destino and destino.lower() not in enviados:
            enviados.add(destino.lower())
            try:
                await correo.enviar(destino, titulo, texto, html)
            except Exception:  # noqa: BLE001
                log.exception("No se pudo avisar del cambio de reemplazo a %s", destino)


async def avisar_sesion_en_otro_dispositivo(destino: str, nombre: str, nuevo: str, ip: str | None,
                                            cerradas: list[str]) -> None:
    """Al colaborador: su cédula entró desde otro dispositivo y se cerró la
    sesión anterior. Si no fue él, tiene que saberlo ya."""
    titulo = "Ingreso desde otro dispositivo"
    filas = [("Nuevo ingreso", f"{nuevo}" + (f" · IP {ip}" if ip else "")),
             ("Sesión cerrada en", ", ".join(c or "otro dispositivo" for c in cerradas))]
    cuerpo = (
        '<p style="margin:0 0 16px;font-size:14px;color:#475569">'
        f"{nombre}, se ingresó al sistema con su cédula desde otro dispositivo y, por "
        "seguridad, se cerró la sesión que tenía abierta. Si fue usted, no tiene que hacer nada.</p>"
        + _tabla(filas)
        + '<p style="margin:16px 0 0;font-size:14px;color:#9a3412;font-weight:600">'
          "Si no fue usted, avise de inmediato a Talento Humano para que cierre el acceso.</p>"
    )
    texto = (f"{titulo}\n\n" + "\n".join(f"{e}: {v}" for e, v in filas)
             + "\n\nSi no fue usted, avise de inmediato a Talento Humano.\n")
    await correo.enviar(destino, titulo, texto, _marco(titulo, cuerpo))


# ----------------------------------------------------------- respaldo pedido
async def avisar_respaldo_pedido(destino: str, nombre: str, solicitud: dict, mensaje: str,
                                 quien: str) -> None:
    """Al colaborador: Talento Humano necesita el respaldo de su permiso.
    Se adjunta desde «Mis solicitudes», sin volver a pedir el permiso."""
    from html import escape
    url = f"{get_settings().app_url.rstrip('/')}/dashboard.html"
    titulo = f"Talento Humano le pide el respaldo de la solicitud Nº {solicitud.get('folio')}"
    filas = [("Nº de solicitud", str(solicitud.get("folio") or "—")),
             ("Tipo", solicitud.get("categoria") or "Permiso"),
             ("Fechas", _rango(solicitud["fecha_inicio"], solicitud["fecha_fin"])),
             ("Lo pide", quien)]
    cuerpo = (
        f'<p style="margin:0 0 12px;font-size:14px;color:#475569">Hola {escape(nombre)}:</p>'
        '<p style="margin:0 0 16px;padding:10px 12px;border-radius:10px;background:#fff7ed;'
        f'color:#9a3412;font-size:14px">{escape(mensaje)}</p>'
        + _tabla([(e, escape(v)) for e, v in filas])
        + '<p style="margin:16px 0 0;font-size:14px;color:#475569">Entre al sistema, abra '
          "«Mis solicitudes» y pulse <strong>«Adjuntar respaldo»</strong> en esta solicitud. "
          "Se aceptan fotos o PDF de hasta 10 MB.</p>"
    )
    texto = (f"{titulo}\n\nHola {nombre}:\n{mensaje}\n\n"
             + "\n".join(f"{e}: {v}" for e, v in filas)
             + f"\n\nAdjúntelo desde «Mis solicitudes» en el sistema:\n{url}\n")
    await correo.enviar(destino, titulo, texto, _marco(titulo, cuerpo, ("Adjuntar respaldo", url)))


async def avisar_solicitud_eliminada(destino: str, nombre: str, folio, motivo: str, quien: str) -> None:
    """A la persona: Talento Humano eliminó su solicitud, y por qué."""
    from html import escape
    titulo = f"Su solicitud Nº {folio} fue eliminada"
    cuerpo = (
        f'<p style="margin:0 0 16px;font-size:14px;color:#475569">Hola {escape(nombre)}: '
        f"{escape(quien)}, de Talento Humano, eliminó su solicitud Nº {escape(str(folio))}.</p>"
        + _tabla([("Motivo", escape(motivo))])
        + '<p style="margin:16px 0 0;font-size:13px;color:#707171">Si no corresponde, responda por el chat '
          "del sistema. Si la solicitud estaba aprobada, los días se devolvieron a su saldo.</p>"
    )
    texto = (f"{titulo}\n\n{quien}, de Talento Humano, eliminó su solicitud Nº {folio}.\nMotivo: {motivo}\n\n"
             "Si no corresponde, responda por el chat del sistema.\n")
    try:
        await correo.enviar(destino, titulo, texto, _marco(titulo, cuerpo))
    except Exception:  # noqa: BLE001
        log.exception("No se pudo avisar la eliminación de la solicitud Nº %s", folio)


# ------------------------------------------------- revisión del historial
async def avisar_revision_historial(destinatarios: list[dict], region: str | None, persona: dict,
                                    registro: dict, motivo: str, folio_revision: int,
                                    adjuntos: list[tuple[str, bytes, str]], responder_a: str | None) -> None:
    """A Talento Humano (buzón del departamento y su equipo de la sede): una
    persona refuta un registro de su historial, con la evidencia adjunta.
    Reply-To es la persona: la respuesta le llega directo."""
    from html import escape
    url = f"{get_settings().app_url.rstrip('/')}/administracion.html#pendientes"
    titulo = f"Revisión del historial de vacaciones: {persona['nombre']} (Nº R-{folio_revision})"
    filas = [("Colaborador", f"{persona['nombre']} · C.I. {persona['cedula']}"),
             ("Registro refutado", f"{_rango(registro['fecha_inicio'], registro['fecha_fin'])} · "
                                   f"{float(registro['dias']):g} día(s)"),
             ("Origen", registro["origen_texto"]),
             ("Evidencia", f"{len(adjuntos)} archivo(s) adjunto(s)" if adjuntos else "En el sistema")]
    cuerpo = (
        '<p style="margin:0 0 12px;font-size:14px;color:#475569">La persona indica que este registro de su '
        "historial no es correcto y adjunta evidencia. Revísela y responda desde el sistema.</p>"
        + _tabla([(e, escape(v)) for e, v in filas])
        + '<p style="margin:14px 0 4px;font-size:13px;color:#64748b">Lo que dice:</p>'
        + f'<p style="margin:0;padding:10px 12px;border-radius:10px;background:#f1f5f9;font-size:14px">{escape(motivo)}</p>'
    )
    texto = (f"{titulo}\n\n" + "\n".join(f"{e}: {v}" for e, v in filas) + f"\n\nLo que dice:\n{motivo}\n\n"
             f"Responda desde el sistema:\n{url}\n")
    html = _marco(titulo, cuerpo, ("Revisar en el sistema", url))
    enviados: set[str] = set()
    buzon = await _buzon_del_departamento(region)
    for destino in ([buzon] if buzon else []) + [p["email"] for p in destinatarios if p.get("email")]:
        if destino in enviados:
            continue
        enviados.add(destino)
        try:
            await correo.enviar(destino, titulo, texto, html, adjuntos=adjuntos or None, responder_a=responder_a)
        except Exception:  # noqa: BLE001
            log.exception("No se pudo enviar la revisión del historial a %s", destino)


async def avisar_revision_resuelta(destino: str, nombre: str, registro: dict, aceptada: bool,
                                   respuesta: str, quien: str) -> None:
    from html import escape
    titulo = ("Talento Humano aceptó la revisión de su historial" if aceptada
              else "Talento Humano respondió la revisión de su historial")
    filas = [("Registro", f"{_rango(registro['fecha_inicio'], registro['fecha_fin'])} · "
                          f"{float(registro['dias']):g} día(s)"),
             ("Resultado", "Aceptada" if aceptada else "No aceptada"), ("Respondió", quien)]
    cuerpo = (f'<p style="margin:0 0 12px;font-size:14px;color:#475569">Hola {escape(nombre)}:</p>'
              + _tabla([(e, escape(v)) for e, v in filas])
              + f'<p style="margin:14px 0 0;padding:10px 12px;border-radius:10px;background:#f1f5f9;font-size:14px">'
                f"{escape(respuesta)}</p>")
    texto = f"{titulo}\n\n" + "\n".join(f"{e}: {v}" for e, v in filas) + f"\n\n{respuesta}\n"
    try:
        await correo.enviar(destino, titulo, texto, _marco(titulo, cuerpo))
    except Exception:  # noqa: BLE001
        log.exception("No se pudo avisar la respuesta de la revisión del historial")


async def avisar_cedula_corregida(destino: str, nombre: str, ultimos4: str, quien: str) -> None:
    """A la persona: Talento Humano corrigió su cédula; desde ahora entra con
    la nueva. Solo los últimos 4 dígitos: el correo puede reenviarse."""
    from html import escape
    titulo = "Se corrigió su cédula en el sistema de Permisos y Vacaciones"
    cuerpo = (f'<p style="margin:0 0 12px;font-size:14px;color:#475569">Hola {escape(nombre)}:</p>'
              f'<p style="margin:0;font-size:14px;color:#475569">{escape(quien)}, de Talento Humano, corrigió la '
              f"cédula con la que usted ingresa. Desde ahora entre con la cédula que termina en "
              f"<b>{escape(ultimos4)}</b>. Por seguridad se cerraron sus sesiones abiertas.</p>"
              '<p style="margin:14px 0 0;font-size:13px;color:#9a3412">Si usted no pidió este cambio, avise de '
              "inmediato a Talento Humano.</p>")
    texto = (f"{titulo}\n\nHola {nombre}: {quien}, de Talento Humano, corrigió la cédula con la que usted ingresa. "
             f"Desde ahora entre con la cédula que termina en {ultimos4}.\n\n"
             "Si usted no pidió este cambio, avise de inmediato a Talento Humano.\n")
    try:
        await correo.enviar(destino, titulo, texto, _marco(titulo, cuerpo))
    except Exception:  # noqa: BLE001
        log.exception("No se pudo avisar la corrección de cédula")

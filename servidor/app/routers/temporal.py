"""Personal temporal: quién vino, cuánto estuvo y cuánto se le paga.

Es un sistema pequeño dentro del grande, y con otra lógica. El personal de
planta tiene expediente, vacaciones y jefe; el temporal viene por jornadas y
se le paga por lo que trabajó esa semana. Por eso no vive en `users`:
mezclarlos habría dado una persona con saldo de vacaciones que nadie le debe,
un jefe que no tiene y un acceso al sistema que no necesita.

De todo esto la empresa necesita una sola cosa, dicha por Talento Humano:
cuántas horas hizo cada operario esta semana. De ahí sale la regla que manda:
nadie puede quedar sin salida registrada. Una jornada sin cerrar no es un
hueco en la bitácora, es una jornada que se paga a ojo.

El sistema las señala y no las inventa. No hay salida automática a las seis
de la tarde: eso convertiría un dato que falta en un dato falso, que es peor
que no tenerlo.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, field_validator

from ..audit import registrar
from ..cedula import normalizar_cedula
from ..db import booleanos, ejecutar, lista, nuevo_id, obtener_todos, obtener_uno, para_json
from ..exportar import Informe, entregar
from ..deps import exigir_rol
from ..deps import turno_de as _turno
from ..errores import traducir
from ..reglas import temporal as reglas_temporal

router = APIRouter(prefix="/temporal", tags=["Personal temporal"])

# La garita registra las jornadas; Talento Humano administra a la gente y
# liquida la semana.
GARITA = Annotated[dict, Depends(exigir_rol("guardia", "rrhh", "admin"))]
RRHH = Annotated[dict, Depends(exigir_rol("rrhh", "admin"))]


class NuevoTemporal(BaseModel):
    cedula: str
    nombre: str = Field(..., min_length=3, max_length=120)
    labor: str | None = Field(None, max_length=120)
    proveedor: str | None = Field(None, max_length=120)
    telefono: str | None = Field(None, max_length=20)
    observacion: str | None = Field(None, max_length=300)
    # Cómo se tomaron cédula y nombre: escritos a mano o leídos del documento
    # (zona MRZ del reverso, anverso o QR). Va a la bitácora, no a la ficha.
    origen: Literal["manual", "mrz", "anverso", "qr"] = "manual"
    verificada: bool = False
    # Registrar también su entrada al darlo de alta (lo normal en la garita),
    # a la hora actual o a la que indique el guardia (HH:MM).
    registrar_entrada: bool = False
    hora: str | None = Field(None, max_length=5)

    @field_validator("cedula")
    @classmethod
    def validar(cls, v: str) -> str:
        return normalizar_cedula(v)


class CambioTemporal(BaseModel):
    nombre: str | None = Field(None, min_length=3, max_length=120)
    labor: str | None = Field(None, max_length=120)
    proveedor: str | None = Field(None, max_length=120)
    telefono: str | None = Field(None, max_length=20)
    activo: bool | None = None
    observacion: str | None = Field(None, max_length=300)


class Movimiento(BaseModel):
    temporal_id: str
    observacion: str | None = Field(None, max_length=300)
    # Vacío: ahora. «07:40»: la hora que indica el guardia (hoy, no futura).
    hora: str | None = Field(None, max_length=5)


class CierreManual(BaseModel):
    salida: datetime
    motivo: str = Field(..., min_length=10, max_length=300)


# --------------------------------------------------------------- la gente
@router.get("")
async def listar(usuario: GARITA, buscar: str | None = None,
                 incluir_inactivos: bool = False) -> list[dict]:
    """Quiénes están registrados, con su jornada de hoy si la tienen."""
    filas = await obtener_todos(
        """
        select t.id, t.cedula, t.nombre, t.labor, t.proveedor, t.telefono,
               t.activo, t.observacion,
               j.id as jornada_hoy, j.entrada_en, j.salida_en, j.horas
          from personal_temporal t
          left join jornadas_temporales j
                 on j.temporal_id = t.id and j.fecha = current_date()
         where (%(inactivos)s or t.activo)
           and (%(buscar)s is null
                or t.nombre like concat('%%', %(buscar)s, '%%')
                or t.cedula like concat(%(buscar)s, '%%')
                or coalesce(t.labor, '') like concat('%%', %(buscar)s, '%%')
                or coalesce(t.proveedor, '') like concat('%%', %(buscar)s, '%%'))
         order by t.activo desc, t.nombre
        """,
        {"buscar": (buscar or "").strip() or None, "inactivos": incluir_inactivos},
    )
    return [
        {**f, "id": str(f["id"]),
         "jornada_hoy": str(f["jornada_hoy"]) if f["jornada_hoy"] else None,
         "horas": float(f["horas"]) if f["horas"] is not None else None,
         # El estado de hoy, resuelto aquí: la pantalla no tiene por qué
         # deducirlo de tres campos que pueden estar nulos.
         "estado_hoy": ("dentro" if f["jornada_hoy"] and not f["salida_en"]
                        else "completo" if f["jornada_hoy"] else "sin_registrar")}
        for f in filas
    ]


@router.post("", status_code=status.HTTP_201_CREATED)
async def registrar_persona(datos: NuevoTemporal, request: Request, usuario: GARITA) -> dict:
    """Dar de alta a un operario.

    Lo hace la garita, que es donde llega la persona y donde se escanea la
    cédula, o Talento Humano. Editar, desactivar, cerrar jornadas a mano y los
    informes siguen siendo solo de Talento Humano. Queda en la bitácora quién
    lo registró y si los datos se leyeron del documento o se escribieron.
    """
    nuevo = nuevo_id()
    try:
        await ejecutar(
            """insert into personal_temporal
                 (id, cedula, nombre, labor, proveedor, telefono, observacion)
               values (%(id)s, %(cedula)s, %(nombre)s, %(labor)s, %(proveedor)s,
                       %(telefono)s, %(observacion)s)""",
            {**datos.model_dump(exclude={"origen", "verificada", "registrar_entrada", "hora"}), "id": nuevo},
        )
        fila = await obtener_uno("select id, nombre from personal_temporal where id = %s", (nuevo,))
    except Exception as exc:  # noqa: BLE001
        raise traducir(exc) from exc

    await registrar(request, "temporal_registrado", user_id=str(usuario["id"]),
                    cedula=usuario["cedula"], entidad="personal_temporal",
                    entidad_id=str(fila["id"]),
                    detalle={"cedula": datos.cedula, "origen": datos.origen,
                             "verificada": datos.verificada})
    if datos.registrar_entrada:
        try:
            momento = await reglas_temporal.momento_indicado(datos.hora)
            r = await reglas_temporal.registrar_entrada(str(fila["id"]), usuario["id"], None, _turno(usuario), momento)
        except Exception as exc:  # noqa: BLE001
            # El alta quedó; la entrada se marca después con su botón.
            detalle = getattr(traducir(exc), "detail", None)
            motivo = detalle.get("mensaje") if isinstance(detalle, dict) else str(detalle or exc)
            return {"id": str(fila["id"]), "mensaje": f"{fila['nombre']} quedó registrado, pero su entrada no: {motivo}"}
        await registrar(request, "temporal_entrada", user_id=str(usuario["id"]), cedula=usuario["cedula"],
                        entidad="jornadas_temporales", entidad_id=r["jornada_id"],
                        detalle={"nombre": r["nombre"], "hora_indicada": datos.hora})
        return {"id": str(fila["id"]), "jornada_id": r["jornada_id"],
                "mensaje": f"{fila['nombre']} quedó registrado y entró a las {r['entrada']:%H:%M}."}
    return {"id": str(fila["id"]), "mensaje": f"{fila['nombre']} quedó registrado."}


@router.patch("/{temporal_id}")
async def editar_persona(temporal_id: str, cambios: CambioTemporal,
                         request: Request, usuario: RRHH) -> dict:
    campos = cambios.model_dump(exclude_unset=True)
    if not campos:
        raise HTTPException(status_code=422, detail={"mensaje": "No indicó ningún cambio."})

    asignaciones = ", ".join(f"{k} = %({k})s" for k in campos)
    try:
        await ejecutar(f"update personal_temporal set {asignaciones} where id = %(id)s",
                       {**campos, "id": temporal_id})
        fila = await obtener_uno("select nombre from personal_temporal where id = %s", (temporal_id,))
    except Exception as exc:  # noqa: BLE001
        raise traducir(exc) from exc
    if fila is None:
        raise HTTPException(status_code=404, detail={"mensaje": "Ese operario no existe."})

    await registrar(request, "temporal_modificado", user_id=str(usuario["id"]),
                    cedula=usuario["cedula"], entidad="personal_temporal",
                    entidad_id=temporal_id, detalle={"cambios": list(campos)})
    return {"mensaje": f"Datos de {fila['nombre']} actualizados."}


# ------------------------------------------------------------- la jornada
@router.post("/entrada")
async def entrada(datos: Movimiento, request: Request, usuario: GARITA) -> dict:
    try:
        r = await reglas_temporal.registrar_entrada(datos.temporal_id, usuario["id"],
                                                    datos.observacion, _turno(usuario),
                                                    await reglas_temporal.momento_indicado(datos.hora))
    except Exception as exc:  # noqa: BLE001
        raise traducir(exc) from exc

    await registrar(request, "temporal_entrada", user_id=str(usuario["id"]),
                    cedula=usuario["cedula"], entidad="jornadas_temporales",
                    entidad_id=str(r["jornada_id"]))
    return {**r, "mensaje": f"{r['nombre']} entró. Falta registrar su salida."}


@router.post("/salida")
async def salida(datos: Movimiento, request: Request, usuario: GARITA) -> dict:
    try:
        r = await reglas_temporal.registrar_salida(datos.temporal_id, usuario["id"],
                                                   datos.observacion, _turno(usuario),
                                                   await reglas_temporal.momento_indicado(datos.hora))
    except Exception as exc:  # noqa: BLE001
        raise traducir(exc) from exc

    await registrar(request, "temporal_salida", user_id=str(usuario["id"]),
                    cedula=usuario["cedula"], entidad="jornadas_temporales",
                    entidad_id=str(r["jornada_id"]))
    return {**para_json(r), "mensaje": f"{r['nombre']} salió. Jornada de {r['horas']} horas."}


@router.get("/dentro")
async def dentro(usuario: GARITA) -> list[dict]:
    filas = await obtener_todos("select * from v_temporales_dentro")
    return [{**f, "jornada_id": str(f["jornada_id"]), "temporal_id": str(f["temporal_id"]),
             "horas_hasta_ahora": float(f["horas_hasta_ahora"])} for f in filas]


@router.get("/sin-cerrar")
async def sin_cerrar(usuario: GARITA) -> list[dict]:
    """Las jornadas de días pasados que nadie cerró.

    Es la lista que no puede tener nada antes de pagar la semana. Se muestra
    tanto a la garita como a Talento Humano: el guardia es quien puede
    recordar qué pasó ese día.
    """
    filas = await obtener_todos("select * from v_jornadas_sin_cerrar")
    return [{**f, "jornada_id": str(f["jornada_id"]),
             "temporal_id": str(f["temporal_id"])} for f in filas]


class Deshacer(BaseModel):
    movimiento: Literal["entrada", "salida"]


@router.post("/jornadas/{jornada_id}/deshacer")
async def deshacer(jornada_id: str, datos: Deshacer, request: Request, usuario: GARITA) -> dict:
    """«Deshacer» de la garita: la entrada o salida recién marcada por error."""
    try:
        r = await reglas_temporal.deshacer(jornada_id, datos.movimiento, usuario["id"],
                                           usuario["rol"] in ("rrhh", "admin"))
    except Exception as exc:  # noqa: BLE001
        raise traducir(exc) from exc
    await registrar(request, f"temporal_{datos.movimiento}_deshecha", user_id=str(usuario["id"]),
                    cedula=usuario["cedula"], entidad="jornadas_temporales", entidad_id=jornada_id,
                    detalle={"nombre": r["nombre"], "entrada": r["entrada"], "salida": r["salida"]})
    return {"mensaje": f"Se deshizo la {datos.movimiento} de {r['nombre']}."}


@router.get("/sugerencias")
async def sugerencias(usuario: GARITA) -> dict:
    """Para escribir menos: las empresas que envían gente y para quién trabajan,
    de las más usadas a las menos."""
    proveedores = await obtener_todos(
        """SELECT proveedor AS v FROM personal_temporal WHERE proveedor IS NOT NULL AND proveedor <> ''
            GROUP BY proveedor ORDER BY COUNT(*) DESC, proveedor LIMIT 40""")
    labores = await obtener_todos(
        """SELECT labor AS v FROM personal_temporal WHERE labor IS NOT NULL AND labor <> ''
            GROUP BY labor ORDER BY COUNT(*) DESC, labor LIMIT 40""")
    return {"proveedores": [f["v"] for f in proveedores], "labores": [f["v"] for f in labores]}


@router.post("/jornadas/{jornada_id}/cerrar")
async def cerrar(jornada_id: str, datos: CierreManual,
                 request: Request, usuario: RRHH) -> dict:
    try:
        fila = {"r": para_json(await reglas_temporal.cerrar_jornada(
            jornada_id, datos.salida, usuario["id"], datos.motivo))}
    except Exception as exc:  # noqa: BLE001
        raise traducir(exc) from exc

    await registrar(request, "temporal_jornada_cerrada", user_id=str(usuario["id"]),
                    cedula=usuario["cedula"], entidad="jornadas_temporales",
                    entidad_id=jornada_id, detalle={"motivo": datos.motivo})
    return {**fila["r"], "mensaje": "Jornada cerrada. Queda constancia de quién y por qué."}


# --------------------------------------------------------------- la semana
@router.get("/semana")
async def semana(usuario: RRHH, desde: date | None = None,
                 hasta: date | None = None) -> dict:
    """Lo trabajado por cada operario, para pagarle.

    Mientras `sin_cerrar` no sea cero el total está incompleto, y eso se dice
    en la respuesta en vez de dejar que alguien sume una columna que no
    cuadra.
    """
    filas = await reglas_temporal.semana(desde, hasta)

    def numero(v):
        return float(v) if v is not None else None

    gente = [
        {**f, "temporal_id": str(f["temporal_id"]), "jornadas": int(f["jornadas"]),
         "horas": numero(f["horas"]), "sin_cerrar": int(f["sin_cerrar"])}
        for f in filas
    ]
    abiertas = sum(p["sin_cerrar"] for p in gente)
    return {
        "desde": desde, "hasta": hasta,
        "personas": gente,
        "total_horas": round(sum(p["horas"] or 0 for p in gente), 2),
        "total_jornadas": sum(p["jornadas"] for p in gente),
        "jornadas_sin_cerrar": abiertas,
        "aviso": ("Hay jornadas sin salida registrada: las horas están incompletas "
                  "hasta que se cierren." if abiertas else None),
    }


# ------------------------------------------------------------------ informes
# Lo que Finanzas necesita para autorizar un pago: quién vino, qué días y
# cuántas horas, con el filtro escrito dentro del propio archivo.
#
# No lleva importes. El sistema sabe cuánto estuvo cada operario porque la
# garita lo presenció; cuánto se le paga sale del contrato del proveedor, y
# esa cuenta la hace Finanzas. Un total en dólares impreso aquí se tomaría
# por la cifra buena, y el día que cambie la tarifa seguiría saliendo igual
# de convincente y ya equivocado.


class FiltroInforme(BaseModel):
    desde: date | None = None
    hasta: date | None = None
    # Una persona, varias, o todas. Es lo que separa «el informe del mes» de
    # «lo que trabajó Fulano», que es la pregunta que llega cuando alguien
    # reclama.
    temporales: list[str] | None = None
    proveedor: str | None = None
    labor: str | None = None
    incluir_inactivos: bool = False
    solo_sin_cerrar: bool = False
    # Por jornada, o una línea por persona con sus totales.
    detalle: bool = True


def _condiciones(f: FiltroInforme) -> tuple[str, dict]:
    partes = ["TRUE"]
    p: dict = {}
    if f.desde:
        partes.append("fecha >= %(desde)s"); p["desde"] = f.desde
    if f.hasta:
        partes.append("fecha <= %(hasta)s"); p["hasta"] = f.hasta
    if f.temporales:
        partes.append("temporal_id in %(temporales)s")
        p["temporales"] = lista(f.temporales)
    if f.proveedor:
        partes.append("coalesce(proveedor, '') = %(proveedor)s"); p["proveedor"] = f.proveedor
    if f.labor:
        partes.append("coalesce(labor, '') = %(labor)s"); p["labor"] = f.labor
    if not f.incluir_inactivos:
        partes.append("activo")
    if f.solo_sin_cerrar:
        partes.append("sin_cerrar")
    return " and ".join(partes), p


@router.get("/opciones-informe", summary="Con qué se puede filtrar")
async def opciones_informe(_: RRHH) -> dict:
    """Los valores que existen de verdad, no una lista escrita a mano."""
    proveedores = await obtener_todos(
        """select distinct proveedor from personal_temporal
            where proveedor is not null and trim(proveedor) <> '' order by 1""")
    labores = await obtener_todos(
        """select distinct labor from personal_temporal
            where labor is not null and trim(labor) <> '' order by 1""")
    gente = await obtener_todos(
        """select id, cedula, nombre, labor, proveedor, activo
             from personal_temporal order by activo desc, nombre""")
    return {
        "proveedores": [p["proveedor"] for p in proveedores],
        "labores": [l["labor"] for l in labores],
        "personas": [{**g, "id": str(g["id"])} for g in gente],
    }


@router.post("/informe", summary="Ver el informe antes de bajarlo")
async def informe(filtro: FiltroInforme, _: RRHH) -> dict:
    donde, parametros = _condiciones(filtro)
    filas = await obtener_todos(
        f"""select cedula, nombre, labor, proveedor, fecha, entrada_en, salida_en,
                   horas, sin_cerrar, registro_entrada, registro_salida, observacion
              from v_jornadas_detalle
             where {donde}
             order by nombre, fecha""",
        parametros,
    )
    resumen = await obtener_todos(
        f"""select cedula, nombre, labor, proveedor,
                   count(*) as jornadas,
                   coalesce(sum(horas), 0) as horas,
                   coalesce(sum(sin_cerrar), 0) as sin_cerrar,
                   min(fecha) as primera, max(fecha) as ultima
              from v_jornadas_detalle
             where {donde}
             group by cedula, nombre, labor, proveedor
             order by nombre""",
        parametros,
    )

    def n(v):
        return float(v) if v is not None else None

    abiertas = sum(int(r["sin_cerrar"]) for r in resumen)
    return {
        "jornadas": [{**f, "horas": n(f["horas"])} for f in booleanos(filas, "sin_cerrar")],
        "resumen": [{**r, "jornadas": int(r["jornadas"]), "horas": n(r["horas"]),
                     "sin_cerrar": int(r["sin_cerrar"])} for r in resumen],
        "total_horas": round(sum(n(r["horas"]) or 0 for r in resumen), 2),
        "total_jornadas": sum(int(r["jornadas"]) for r in resumen),
        "personas": len(resumen),
        "jornadas_sin_cerrar": abiertas,
        "aviso": ("Hay jornadas sin salida registrada: esas horas no están contadas. "
                  "Ciérrelas antes de presentar el informe." if abiertas else None),
    }


@router.post("/informe.{formato}", summary="Bajar el informe")
async def descargar_informe(
    formato: Literal["csv", "xlsx", "pdf"], filtro: FiltroInforme,
    request: Request, usuario: RRHH,
) -> Response:
    datos = await informe(filtro, usuario)
    detalle = filtro.detalle

    columnas = ([("cedula", "Cédula"), ("nombre", "Operario"), ("labor", "Labor"),
                 ("proveedor", "Proveedor"), ("fecha", "Fecha"),
                 ("entrada", "Entrada"), ("salida", "Salida"), ("horas", "Horas"),
                 ("registro_entrada", "Registró entrada"),
                 ("registro_salida", "Registró salida"), ("observacion", "Observación")]
                if detalle else
                [("cedula", "Cédula"), ("nombre", "Operario"), ("labor", "Labor"),
                 ("proveedor", "Proveedor"), ("jornadas", "Jornadas"),
                 ("horas", "Horas"), ("primera", "Desde"), ("ultima", "Hasta"),
                 ("sin_cerrar", "Sin cerrar")])

    def hora(v):
        return v.strftime("%H:%M") if v else "—"

    filas = ([{**j,
               "entrada": hora(j["entrada_en"]),
               "salida": hora(j["salida_en"]) if not j["sin_cerrar"] else "sin registrar",
               "horas": "—" if j["sin_cerrar"] else f"{j['horas']:.2f}"}
              for j in datos["jornadas"]]
             if detalle else
             [{**r, "horas": f"{r['horas']:.2f}"} for r in datos["resumen"]])

    filtros = [("Período", f"{filtro.desde or 'desde el inicio'} a {filtro.hasta or 'hoy'}")]
    if filtro.temporales:
        filtros.append(("Operarios", f"{len(filtro.temporales)} seleccionado(s)"))
    if filtro.proveedor:
        filtros.append(("Proveedor", filtro.proveedor))
    if filtro.labor:
        filtros.append(("Labor", filtro.labor))
    if filtro.solo_sin_cerrar:
        filtros.append(("Solo", "jornadas sin salida registrada"))
    filtros.append(("Alcance", "detalle por jornada" if detalle else "total por operario"))
    filtros.append(("Totales", f"{datos['personas']} operario(s) · "
                               f"{datos['total_jornadas']} jornada(s) · "
                               f"{datos['total_horas']:.2f} horas"))

    await registrar(request, "temporal.informe", user_id=str(usuario["id"]),
                    cedula=usuario["cedula"], entidad="jornadas_temporales",
                    detalle={"formato": formato, **filtro.model_dump(mode="json")})

    return entregar(Informe(
        titulo="Jornadas de personal temporal",
        columnas=columnas,
        filas=filas,
        filtros=filtros,
        generado_por=usuario["nombre"],
        # La nota va dentro del archivo, no en el correo que lo acompaña: el
        # archivo se reenvía y el correo se queda atrás.
        nota=("Horas presenciadas por la garita. Este informe no incluye importes: "
              "la tarifa y el cálculo del pago corresponden a Finanzas."
              + (f" ATENCIÓN: {datos['jornadas_sin_cerrar']} jornada(s) sin salida "
                 "registrada no están contadas." if datos["jornadas_sin_cerrar"] else "")),
    ), formato)


# ------------------------------------------------------ borrar por error
class Borrado(BaseModel):
    motivo: str = Field(..., max_length=300)
    # Para Talento Humano: borrar aunque tenga jornadas de días anteriores.
    confirmar_jornadas: bool = False


@router.post("/{temporal_id}/eliminar")
async def eliminar_persona(temporal_id: str, datos: Borrado, request: Request, usuario: GARITA) -> dict:
    """Borrar a alguien ingresado por error: una cédula mal escrita, un nombre
    equivocado, una persona registrada dos veces.

    La garita solo puede borrar lo que ella misma registró HOY y que no tiene
    jornadas de días anteriores: así se corrige un error al momento sin poder
    tocar horas ya trabajadas, que son las que se pagan. Talento Humano puede
    borrar siempre, pero si hay jornadas de otros días tiene que confirmarlo.
    Lo borrado queda copiado en la bitácora: quién, cuándo, por qué y qué
    jornadas tenía."""
    motivo = " ".join((datos.motivo or "").split())
    if len(motivo) < 5:
        raise HTTPException(status_code=422, detail={"mensaje": "Indique el motivo (queda en la bitácora)."})
    persona = await obtener_uno("SELECT * FROM personal_temporal WHERE id = %s", (temporal_id,))
    if persona is None:
        raise HTTPException(status_code=404, detail={"mensaje": "Esa persona ya no está registrada."})
    jornadas = await obtener_todos(
        """SELECT fecha, entrada_en, salida_en, horas FROM jornadas_temporales
            WHERE temporal_id = %s ORDER BY fecha""", (temporal_id,))
    hoy = (await obtener_uno("SELECT CURRENT_DATE() AS d"))["d"]
    anteriores = [j for j in jornadas if j["fecha"] < hoy]
    es_th = usuario["rol"] in ("rrhh", "admin")
    if not es_th:
        suyo = await obtener_uno(
            """SELECT 1 AS x FROM audit_logs WHERE accion = 'temporal_registrado' AND entidad_id = %s
                  AND user_id = %s AND DATE(created_at) = CURRENT_DATE() LIMIT 1""",
            (temporal_id, str(usuario["id"])))
        if not suyo or anteriores:
            raise HTTPException(status_code=403, detail={"mensaje": (
                "La garita solo puede borrar a quien registró hoy por error. Para corregir registros "
                "de otros días, pídaselo a Talento Humano.")})
    elif anteriores and not datos.confirmar_jornadas:
        raise HTTPException(status_code=409, detail={
            "mensaje": f"{persona['nombre']} tiene {len(anteriores)} jornada(s) de otros días. Si la borra, "
                       "esas horas desaparecen del informe para Finanzas. Confirme para borrarla igual.",
            "codigo": "tiene_jornadas", "jornadas": len(anteriores)})
    await ejecutar("DELETE FROM personal_temporal WHERE id = %s", (temporal_id,))   # sus jornadas, en cascada
    await registrar(request, "temporal_eliminado", user_id=str(usuario["id"]), cedula=usuario["cedula"],
                    entidad="personal_temporal", entidad_id=temporal_id,
                    detalle={"motivo": motivo,
                             "persona": {k: persona[k] for k in ("cedula", "nombre", "labor", "proveedor",
                                                                 "telefono", "created_at")},
                             "jornadas": jornadas})
    return {"mensaje": f"{persona['nombre']} fue borrado. Queda constancia en la bitácora."}

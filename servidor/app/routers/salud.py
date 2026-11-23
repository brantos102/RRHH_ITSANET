"""Salud del sistema: la vigilancia diaria del servidor y la calidad de los
datos, para verlas sin entrar al servidor (Administración › Salud del sistema).

Lo ven Talento Humano y administración. Los correos de TI que reciben la
vigilancia solo los cambia administración.
"""
from __future__ import annotations

import json
import re
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from ..audit import registrar
from ..db import ejecutar, obtener_todos, obtener_uno
from ..deps import exigir_rol
from ..reglas import calidad_datos, vigilancia

router = APIRouter(tags=["Salud del sistema"])
TH = Annotated[dict, Depends(exigir_rol("rrhh", "admin"))]
Admin = Annotated[dict, Depends(exigir_rol("admin"))]
_CORREO = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _json(v):
    return v if isinstance(v, (dict, list)) else json.loads(v or "null")


@router.get("/admin/salud")
async def estado(usuario: TH) -> dict:
    ultima = await obtener_uno(
        """SELECT creado_en, estado, resultados, origen, avisados FROM vigilancia
            WHERE tipo = 'servidor' ORDER BY id DESC LIMIT 1""")
    historial = await obtener_todos(
        """SELECT creado_en, estado, origen FROM vigilancia
            WHERE tipo = 'servidor' ORDER BY id DESC LIMIT 30""")
    return {
        "ultima": ultima and {**ultima, "resultados": _json(ultima["resultados"])},
        "historial": historial,
        "ti_correos": await vigilancia.destinatarios_ti(),
        "puede_editar": usuario["rol"] == "admin",
    }


@router.post("/admin/salud/revisar")
async def revisar_ahora(request: Request, usuario: TH, avisar_ti: bool = False) -> dict:
    """Corre la vigilancia ahora mismo. Con avisar_ti, también manda el
    resultado a TI (para probar que el aviso llega)."""
    if avisar_ti and usuario["rol"] != "admin":
        raise HTTPException(status_code=403, detail={"mensaje": "Solo administración envía el aviso a TI."})
    r = await vigilancia.ejecutar_vigilancia(origen="manual", avisar=avisar_ti, forzar_aviso=avisar_ti)
    await registrar(request, "vigilancia_manual", user_id=str(usuario["id"]), cedula=usuario["cedula"],
                    entidad="vigilancia", detalle={"estado": r["estado"], "avisados": r["avisados"]})
    return r


class CorreosTI(BaseModel):
    correos: list[str] = Field(default_factory=list, max_length=10)


@router.patch("/admin/salud/ti")
async def cambiar_correos_ti(datos: CorreosTI, request: Request, usuario: Admin) -> dict:
    correos = sorted({c.strip().lower() for c in datos.correos if c.strip()})
    malos = [c for c in correos if not _CORREO.match(c)]
    if malos:
        raise HTTPException(status_code=422, detail={"mensaje": f"No es un correo válido: {', '.join(malos)}"})
    await ejecutar(
        """INSERT INTO app_config (clave, valor, descripcion) VALUES ('ti_correos', %s,
             'Correos de TI (separados por coma) que reciben la vigilancia diaria del servidor')
           ON DUPLICATE KEY UPDATE valor = %s""", (", ".join(correos), ", ".join(correos)))
    await registrar(request, "vigilancia_destinos", user_id=str(usuario["id"]), cedula=usuario["cedula"],
                    entidad="app_config", entidad_id="ti_correos", detalle={"cantidad": len(correos)})
    return {"ti_correos": correos,
            "mensaje": (f"La vigilancia diaria llegará a {len(correos)} correo(s)." if correos
                        else "Nadie recibirá la vigilancia por correo: solo se verá aquí.")}


@router.get("/admin/calidad-datos")
async def calidad(usuario: TH, region: str = "todas") -> dict:
    """Los indicadores de hoy, comparados con el último informe semanal."""
    reg = None if region == "todas" else region
    if reg and not await obtener_uno("SELECT 1 AS ok FROM regiones WHERE codigo = %s", (reg,)):
        raise HTTPException(status_code=404, detail={"mensaje": "Esa sede no existe."})
    lista = await calidad_datos.con_comparacion(reg)
    ultimo = await obtener_uno(
        """SELECT creado_en FROM vigilancia WHERE tipo = 'calidad'
            AND JSON_UNQUOTE(JSON_EXTRACT(resultados, '$.region')) <=> %s ORDER BY id DESC LIMIT 1""", (reg,))
    return {"region": region, "estado": calidad_datos.estado_de(lista), "indicadores": lista,
            "ultimo_informe": ultimo and ultimo["creado_en"]}

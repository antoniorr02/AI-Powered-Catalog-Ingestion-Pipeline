"""Lectura y escritura de `catalogo.csv`, tolerante a lo que hace Excel al guardar."""

from __future__ import annotations

import csv
import logging
import os
import shutil
from dataclasses import fields
from io import StringIO
from pathlib import Path

from models import FilaCatalogo

log = logging.getLogger(__name__)

COLUMNAS = [f.name for f in fields(FilaCatalogo)]
BOOLEANAS = {"visual_ok", "needs_review", "aprobado_subida"}
SEPARADOR_IMAGENES = "|"

_VERDADERO = {"true", "verdadero", "si", "sí", "1", "x"}
_FALSO = {"false", "falso", "no", "0", ""}
# Excel interpreta como fórmula las celdas que empiezan así.
_PREFIJOS_FORMULA = ("=", "+", "-", "@", "\t", "\r")


class CatalogoError(ValueError):
    """El CSV no se puede interpretar."""


def _proteger(texto: str) -> str:
    """El texto viene de fotos vía LLM: se neutraliza la inyección de fórmulas."""
    return f"'{texto}" if texto.startswith(_PREFIJOS_FORMULA) else texto


def _desproteger(texto: str) -> str:
    if texto.startswith("'") and texto[1:].startswith(_PREFIJOS_FORMULA):
        return texto[1:]
    return texto


def _booleano(valor: str, columna: str, linea: int) -> bool:
    normalizado = valor.strip().lower()
    if normalizado in _VERDADERO:
        return True
    if normalizado in _FALSO:
        return False
    raise CatalogoError(f"Línea {linea}: valor no válido en '{columna}': {valor!r}")


def escribir(filas: list[FilaCatalogo], ruta: Path, delimitador: str = ";") -> None:
    """Escribe en UTF-8 con BOM (para Excel), de forma atómica y con copia `.bak`."""
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_suffix(".tmp")
    with temporal.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLUMNAS, delimiter=delimitador)
        writer.writeheader()
        for fila in filas:
            registro: dict[str, str] = {}
            for columna in COLUMNAS:
                valor = getattr(fila, columna)
                if columna == "imagenes":
                    valor = SEPARADOR_IMAGENES.join(valor)
                registro[columna] = _proteger(str(valor))
            writer.writerow(registro)
    if ruta.exists():
        shutil.copy2(ruta, ruta.with_suffix(".csv.bak"))
    os.replace(temporal, ruta)


def leer(ruta: Path) -> list[FilaCatalogo]:
    if not ruta.is_file():
        raise CatalogoError(f"No existe el catálogo: {ruta}")
    crudo = ruta.read_bytes()
    try:
        texto = crudo.decode("utf-8-sig")
    except UnicodeDecodeError:
        log.warning("%s no está en UTF-8; se lee como Windows-1252. Revisa las tildes.", ruta.name)
        texto = crudo.decode("cp1252")

    cabecera = texto.split("\n", 1)[0]
    delimitador = max(";,\t", key=cabecera.count)  # Excel puede cambiarlo al guardar
    reader = csv.DictReader(StringIO(texto, newline=""), delimiter=delimitador)
    faltan = set(COLUMNAS) - set(reader.fieldnames or [])
    if faltan:
        raise CatalogoError(f"Faltan columnas en el CSV: {', '.join(sorted(faltan))}")

    filas: list[FilaCatalogo] = []
    for linea, registro in enumerate(reader, start=2):
        if not any((v or "").strip() for k, v in registro.items() if k in COLUMNAS):
            continue  # filas vacías que añade la hoja de cálculo
        datos: dict[str, object] = {}
        for columna in COLUMNAS:
            valor = _desproteger((registro[columna] or "").strip())
            if columna in BOOLEANAS:
                datos[columna] = _booleano(valor, columna, linea)
            elif columna == "imagenes":
                datos[columna] = [
                    p.strip() for p in valor.split(SEPARADOR_IMAGENES) if p.strip()
                ]
            else:
                datos[columna] = valor
        filas.append(FilaCatalogo(**datos))  # type: ignore[arg-type]
    return filas

"""Fase 3: validación del CSV revisado, confirmación humana y sello del lote."""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import catalogo
from config import Settings
from models import CATEGORIAS, FilaCatalogo

OBLIGATORIOS = ("id_producto", "sku", "nombre", "marca", "descripcion", "categoria")
MANIFIESTO = "lote_listo.json"
_NOTACION_CIENTIFICA = re.compile(r"^\d+([.,]\d+)?E\+\d+$", re.IGNORECASE)


class LoteError(RuntimeError):
    """El lote no está confirmado o ha cambiado desde la confirmación."""


@dataclass
class Informe:
    listos: list[FilaCatalogo] = field(default_factory=list)
    en_revision: list[FilaCatalogo] = field(default_factory=list)
    sin_aprobar: list[FilaCatalogo] = field(default_factory=list)
    errores: list[str] = field(default_factory=list)

    @property
    def valido(self) -> bool:
        return not self.errores


def _errores_fila(fila: FilaCatalogo, s: Settings) -> list[str]:
    errores: list[str] = []
    ident = fila.id_producto or "(sin id)"
    if fila.categoria and fila.categoria not in CATEGORIAS:
        errores.append(f"{ident}: categoría no permitida: {fila.categoria!r}")
    if _NOTACION_CIENTIFICA.match(fila.sku):
        errores.append(f"{ident}: la hoja de cálculo ha convertido el SKU a {fila.sku!r}")

    raiz = s.output_dir.resolve()
    for ruta in fila.imagenes:
        completa = (s.csv_path.parent / ruta).resolve()
        if not completa.is_relative_to(raiz):
            errores.append(f"{ident}: imagen fuera de la carpeta de salida: {ruta}")
        elif not completa.is_file():
            errores.append(f"{ident}: imagen inexistente: {ruta}")

    if fila.aprobado_subida:
        vacios = [c for c in OBLIGATORIOS if not str(getattr(fila, c)).strip()]
        if not fila.imagenes:
            vacios.append("imagenes")
        if vacios:
            errores.append(f"{ident}: aprobado pero con campos vacíos: {', '.join(vacios)}")
    return errores


def validar(filas: list[FilaCatalogo], s: Settings) -> Informe:
    """Listo = `aprobado_subida=True` y `needs_review=False`."""
    informe = Informe()
    for columna in ("id_producto", "sku"):
        conteo = Counter(v for f in filas if (v := getattr(f, columna)))
        informe.errores += [f"{columna} duplicado: {v}" for v, n in conteo.items() if n > 1]
    for fila in filas:
        informe.errores += _errores_fila(fila, s)
        if fila.needs_review:
            informe.en_revision.append(fila)
        elif fila.aprobado_subida:
            informe.listos.append(fila)
        else:
            informe.sin_aprobar.append(fila)
    return informe


def resumen(informe: Informe) -> str:
    lineas: list[str] = []
    for titulo, filas in (
        ("LISTOS PARA SUBIR", informe.listos),
        ("REQUIEREN REVISIÓN (needs_review=True)", informe.en_revision),
        ("SIN APROBAR (aprobado_subida=False)", informe.sin_aprobar),
    ):
        lineas.append(f"\n{titulo}: {len(filas)}")
        for f in filas:
            extra = " [aprobado, pero falta quitar needs_review]" if (
                f.needs_review and f.aprobado_subida
            ) else ""
            lineas.append(f"  - {f.id_producto}: {f.nombre or '(sin nombre)'}{extra}")
            if f.needs_review and f.motivos_revision:
                lineas.append(f"      motivo: {f.motivos_revision}")
    if informe.errores:
        lineas.append(f"\nERRORES: {len(informe.errores)}")
        lineas += [f"  x {e}" for e in informe.errores]
    return "\n".join(lineas)


def _sha256(ruta: Path) -> str:
    return hashlib.sha256(ruta.read_bytes()).hexdigest()


def confirmar(s: Settings, preguntar: Callable[[str], str] = input) -> bool:
    """Valida, muestra el resumen y sella el lote solo si la persona escribe SI."""
    informe = validar(catalogo.leer(s.csv_path), s)
    print(resumen(informe))
    if not informe.valido:
        print("\nCorrige los errores y vuelve a ejecutar la confirmación.")
        return False
    if not informe.listos:
        print("\nNo hay ningún producto listo para subir.")
        return False

    csv_antes = _sha256(s.csv_path)
    try:
        respuesta = preguntar(
            f"\nEscribe SI para marcar {len(informe.listos)} producto(s) como listos: "
        )
    except (EOFError, KeyboardInterrupt):
        respuesta = ""
    if respuesta.strip().upper() not in {"SI", "SÍ"}:
        print("Cancelado. No se ha marcado nada.")
        return False
    if _sha256(s.csv_path) != csv_antes:
        print("El CSV ha cambiado mientras confirmabas. Vuelve a ejecutar el comando.")
        return False

    manifiesto = {
        "confirmado_en": datetime.now().astimezone().isoformat(timespec="seconds"),
        "csv_sha256": csv_antes,
        "productos": {
            f.id_producto: {r: _sha256(s.csv_path.parent / r) for r in f.imagenes}
            for f in informe.listos
        },
    }
    s.output_dir.mkdir(parents=True, exist_ok=True)
    (s.output_dir / MANIFIESTO).write_text(
        json.dumps(manifiesto, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"Lote confirmado: {s.output_dir / MANIFIESTO}")
    return True


def cargar_lote_confirmado(s: Settings) -> list[FilaCatalogo]:
    """Puerta de subida: solo devuelve filas idénticas a las que se confirmaron."""
    ruta = s.output_dir / MANIFIESTO
    if not ruta.is_file():
        raise LoteError("No hay lote confirmado. Ejecuta 'confirmar'.")
    manifiesto = json.loads(ruta.read_text(encoding="utf-8"))
    if not s.csv_path.is_file() or _sha256(s.csv_path) != manifiesto["csv_sha256"]:
        raise LoteError("El CSV ha cambiado desde la confirmación. Vuelve a confirmar.")
    for id_producto, imagenes in manifiesto["productos"].items():
        for relativa, huella in imagenes.items():
            imagen = s.csv_path.parent / relativa
            if not imagen.is_file() or _sha256(imagen) != huella:
                raise LoteError(f"{id_producto}: la imagen {relativa} ha cambiado. Reconfirma.")
    return [f for f in catalogo.leer(s.csv_path) if f.id_producto in manifiesto["productos"]]

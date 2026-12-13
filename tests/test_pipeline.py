"""Pruebas sin Azure ni rembg: segmentador y extractor sustituidos."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

import catalogo
import extractor
import hitl
import imagen
import uploader
from config import Settings, load_settings
from models import FilaCatalogo


@pytest.fixture
def s(tmp_path: Path) -> Settings:
    return replace(
        load_settings(),
        input_dir=tmp_path / "input",
        output_dir=tmp_path / "output",
        csv_path=tmp_path / "catalogo.csv",
    )


def por_color(rgb: Image.Image) -> Image.Image:
    """Segmentador de prueba: es objeto todo lo que no es gris claro."""
    gris = np.array(rgb.convert("L"))
    return Image.fromarray(((gris < 180) * 255).astype(np.uint8))


def foto(ruta: Path, angulo: float = 0.0, caja: tuple[int, int] = (500, 300)) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    lienzo = Image.new("RGB", (900, 900), (220, 220, 220))
    ancho, alto = caja
    ImageDraw.Draw(lienzo).rectangle(
        [450 - ancho // 2, 450 - alto // 2, 450 + ancho // 2, 450 + alto // 2], fill=(30, 80, 160)
    )
    lienzo.rotate(angulo, fillcolor=(220, 220, 220), resample=Image.Resampling.BICUBIC).save(ruta)


@pytest.mark.parametrize("angulo", [-12, -5, 0, 5, 12])
def test_endereza(s: Settings, angulo: int) -> None:
    foto(s.input_dir / "p1" / "a.png", angulo)
    producto = imagen.procesar_lote(s, por_color)[0]
    assert producto.visual_ok, producto.motivos
    salida = Image.open(s.output_dir / "p1" / "p1_01.webp").convert("RGB")
    assert salida.size == (1200, 1200)
    mascara = np.array(por_color(salida))
    residual, _ = imagen.angulo_inclinacion(mascara)
    assert abs(residual) < 0.6
    columnas = np.where((mascara > 127).any(axis=0))[0]
    assert (columnas[-1] - columnas[0]) / 1200 == pytest.approx(0.83, abs=0.02)


def test_inclinacion_grande_no_se_corrige(s: Settings) -> None:
    foto(s.input_dir / "p1" / "a.png", 30)
    resultado = imagen.procesar_lote(s, por_color)[0]
    assert resultado.imagenes[0].angulo_corregido == 0
    assert not resultado.visual_ok


@pytest.mark.parametrize("caja", [(60, 40), (0, 0)])
def test_fallo_de_segmentacion(s: Settings, caja: tuple[int, int]) -> None:
    foto(s.input_dir / "p1" / "a.png", caja=caja)
    resultado = imagen.procesar_lote(s, por_color)[0]
    assert not resultado.visual_ok
    assert resultado.rutas_salida  # se exporta igualmente para revisarlo


def test_csv_ida_y_vuelta(s: Settings) -> None:
    fila = FilaCatalogo(
        "p1", nombre='=HYPERLINK("x")', descripcion='Algodón; 100 % "suave", ñ',
        imagenes=["a.webp", "b.webp"], needs_review=False,
    )
    catalogo.escribir([fila], s.csv_path)
    assert "'=HYPERLINK" in s.csv_path.read_text("utf-8-sig").replace('"', "")
    assert catalogo.leer(s.csv_path) == [fila]
    # Excel en español: VERDADERO/FALSO y Windows-1252.
    texto = s.csv_path.read_text("utf-8-sig").replace("False", "VERDADERO")
    s.csv_path.write_bytes(texto.encode("cp1252"))
    assert catalogo.leer(s.csv_path)[0].aprobado_subida


def test_flujo_completo_y_puerta_de_subida(s: Settings) -> None:
    foto(s.input_dir / "p1" / "a.png")
    imagen.procesar_lote(s, por_color)
    filas = extractor.generar_catalogo(s, extractor.extractor_simulado)
    assert filas[0].needs_review and not filas[0].aprobado_subida
    with pytest.raises(hitl.LoteError):
        hitl.cargar_lote_confirmado(s)

    fila = filas[0]
    fila.nombre, fila.marca = "Toalla azul", "Acme"
    fila.needs_review, fila.aprobado_subida = False, True
    catalogo.escribir(filas, s.csv_path)

    assert not hitl.confirmar(s, lambda _: "no")
    assert hitl.confirmar(s, lambda _: "si")
    assert uploader.subir_lote(s, uploader.SimulacroUploader(), registrar=False)

    # Volver a extraer no pisa la edición manual.
    assert extractor.generar_catalogo(s, extractor.extractor_simulado)[0].nombre == "Toalla azul"

    fila.descripcion = "cambiada después de confirmar"
    catalogo.escribir(filas, s.csv_path)
    with pytest.raises(hitl.LoteError):
        hitl.cargar_lote_confirmado(s)


def test_fotos_nuevas_retiran_la_aprobacion(s: Settings) -> None:
    foto(s.input_dir / "p1" / "a.png")
    imagen.procesar_lote(s, por_color)
    filas = extractor.generar_catalogo(s, extractor.extractor_simulado)
    filas[0].nombre, filas[0].aprobado_subida = "Toalla", True
    catalogo.escribir(filas, s.csv_path)
    foto(s.input_dir / "p1" / "b.png")
    imagen.procesar_lote(s, por_color)
    nueva = extractor.generar_catalogo(s, extractor.extractor_simulado)[0]
    assert len(nueva.imagenes) == 2 and nueva.needs_review and not nueva.aprobado_subida


def test_validacion_detecta_errores(s: Settings) -> None:
    mala = FilaCatalogo("p1", sku="8,4E+12", categoria="Zapatos",
                        imagenes=["output/no.webp"], aprobado_subida=True)
    errores = " ".join(hitl.validar([mala], s).errores)
    for esperado in ("categoría", "SKU", "inexistente", "campos vacíos"):
        assert esperado in errores

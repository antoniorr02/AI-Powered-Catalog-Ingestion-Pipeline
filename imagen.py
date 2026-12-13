"""Fase 1: quitar fondo, enderezar, recortar, componer sobre lienzo y exportar a WebP.

No se usa ningún modelo generativo: `rembg` solo estima una máscara y los píxeles
del producto salen de la foto original.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageEnhance, ImageOps, UnidentifiedImageError

from config import Settings

log = logging.getLogger(__name__)

EXTENSIONES = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
META_FILENAME = "_proceso.json"

# Recibe una foto RGB y devuelve su máscara (modo "L", mismo tamaño).
Segmentador = Callable[[Image.Image], Image.Image]


@dataclass
class ResultadoImagen:
    origen: str
    salida: str | None
    visual_ok: bool
    angulo_corregido: float = 0.0
    motivos: list[str] = field(default_factory=list)


@dataclass
class ResultadoProducto:
    id_producto: str
    huella: str
    imagenes: list[ResultadoImagen]

    @property
    def visual_ok(self) -> bool:
        return bool(self.imagenes) and all(i.visual_ok for i in self.imagenes)

    @property
    def rutas_salida(self) -> list[str]:
        return [i.salida for i in self.imagenes if i.salida]

    @property
    def motivos(self) -> list[str]:
        return [f"{i.origen}: {m}" for i in self.imagenes for m in i.motivos]


def crear_segmentador(modelo: str) -> Segmentador:
    """Crea una única sesión de rembg (la primera vez descarga el modelo)."""
    from rembg import new_session, remove  # import diferido: es lento

    session = new_session(modelo)

    def segmentar(rgb: Image.Image) -> Image.Image:
        mascara = remove(rgb, session=session, only_mask=True)
        assert isinstance(mascara, Image.Image)  # entra PIL, sale PIL
        return mascara

    return segmentar


def limpiar_mascara(mascara: np.ndarray, min_relativo: float = 0.05) -> tuple[np.ndarray, int]:
    """Elimina motas sueltas y conserva las piezas relevantes (p. ej. un juego de toallas).

    Devuelve la máscara filtrada (con su alfa suave) y el número de piezas conservadas.
    """
    binaria = (mascara > 127).astype(np.uint8)
    n, etiquetas, stats, _ = cv2.connectedComponentsWithStats(binaria, connectivity=8)
    if n <= 1:
        return np.zeros_like(mascara), 0
    areas = stats[1:, cv2.CC_STAT_AREA]
    validas = [i + 1 for i, area in enumerate(areas) if area >= areas.max() * min_relativo]
    seleccion = np.isin(etiquetas, validas).astype(np.uint8)
    # Dilatación ligera para no perder el borde semitransparente.
    zona = cv2.dilate(seleccion, np.ones((5, 5), np.uint8))
    filtrada = mascara.copy()
    filtrada[zona == 0] = 0
    return filtrada, len(validas)


def suavizar_restos(mascara: np.ndarray, suelo: int) -> np.ndarray:
    """Quita halos y sombras tenues conservando un borde suave."""
    techo = 224
    escalada = (mascara.astype(np.float32) - suelo) * 255.0 / (techo - suelo)
    return np.clip(escalada, 0, 255).astype(np.uint8)


def angulo_inclinacion(mascara: np.ndarray) -> tuple[float, float]:
    """Ángulo (en (-45, 45]) y rectangularidad del objeto principal.

    Un ángulo positivo significa que hay que girar en sentido antihorario para
    enderezar. Normalizar el ángulo de `minAreaRect` lo hace independiente de la
    convención de cada versión de OpenCV.
    """
    binaria = (mascara > 127).astype(np.uint8)
    contornos, _ = cv2.findContours(binaria, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contornos:
        return 0.0, 0.0
    principal = max(contornos, key=cv2.contourArea)
    _, (ancho, alto), angulo = cv2.minAreaRect(principal)
    if ancho <= 0 or alto <= 0:
        return 0.0, 0.0
    angulo %= 90.0
    if angulo > 45.0:
        angulo -= 90.0
    return float(angulo), float(cv2.contourArea(principal) / (ancho * alto))


def evaluar_mascara(mascara: np.ndarray, piezas: int, s: Settings) -> list[str]:
    """Heurísticas de fallo de segmentación. Lista vacía = correcto."""
    binaria = mascara > 127
    area = float(binaria.mean())
    motivos: list[str] = []
    if area < s.min_area_ratio:
        motivos.append(f"objeto muy pequeño ({area:.0%} del encuadre)")
    if area > s.max_area_ratio:
        motivos.append(f"el fondo no parece eliminado ({area:.0%} del encuadre)")

    bordes = (binaria[0, :], binaria[-1, :], binaria[:, 0], binaria[:, -1])
    tocados = sum(float(b.mean()) > 0.02 for b in bordes)
    if tocados >= 2:
        motivos.append(f"el objeto toca {tocados} bordes (posible producto cortado)")

    visibles = int((mascara > 20).sum())
    dudosos = int(((mascara > 20) & (mascara < 235)).sum())
    if visibles and dudosos / visibles > 0.20:
        motivos.append("máscara poco definida (mucha semitransparencia)")
    if piezas > 4:
        motivos.append(f"objeto fragmentado en {piezas} piezas")
    return motivos


def recortar_y_enderezar(
    rgba: Image.Image, angulo: float, s: Settings
) -> tuple[Image.Image, tuple[int, int]]:
    """Gira sin cortar esquinas y recorta al contorno con margen.

    Devuelve el recorte y el tamaño (ancho, alto) del objeto sin el margen.
    """
    if abs(angulo) >= 0.3:
        # "RGBa" (alfa premultiplicado) evita halos oscuros al interpolar.
        rgba = (
            rgba.convert("RGBa")
            .rotate(angulo, resample=Image.Resampling.BICUBIC, expand=True)
            .convert("RGBA")
        )
    bbox = rgba.getchannel("A").point(lambda v: 255 if v > 20 else 0).getbbox()
    if bbox is None:
        raise ValueError("máscara vacía")
    izq, arr, der, aba = bbox
    ancho, alto = der - izq, aba - arr
    margen = round(max(ancho, alto) * s.crop_margin)
    # crop() fuera de la imagen rellena con transparente, así que el margen es uniforme.
    return rgba.crop((izq - margen, arr - margen, der + margen, aba + margen)), (ancho, alto)


def componer_lienzo(
    recorte: Image.Image, objeto: tuple[int, int], s: Settings
) -> tuple[Image.Image, float]:
    """Centra el recorte; el eje mayor del objeto ocupa `occupancy` del lienzo."""
    escala = s.canvas_size * s.occupancy / max(objeto)
    tam = (max(1, round(recorte.width * escala)), max(1, round(recorte.height * escala)))
    escalado = recorte.resize(tam, Image.Resampling.LANCZOS)
    lienzo = Image.new("RGB", (s.canvas_size, s.canvas_size), s.background)
    pos = ((s.canvas_size - tam[0]) // 2, (s.canvas_size - tam[1]) // 2)
    lienzo.paste(escalado, pos, mask=escalado.getchannel("A"))
    return lienzo, escala


def _ajustar_y_guardar(imagen: Image.Image, destino: Path, s: Settings) -> None:
    if s.contrast != 1.0:
        imagen = ImageEnhance.Contrast(imagen).enhance(s.contrast)
    if s.sharpness != 1.0:
        imagen = ImageEnhance.Sharpness(imagen).enhance(s.sharpness)
    imagen.save(destino, "WEBP", quality=s.webp_quality, method=6)


def _abrir(ruta: Path) -> Image.Image:
    """Abre respetando la orientación EXIF y convirtiendo el color a sRGB/RGB."""
    with Image.open(ruta) as original:
        imagen = ImageOps.exif_transpose(original)
        if imagen.mode in ("RGBA", "LA", "P"):
            imagen = imagen.convert("RGBA")
            fondo = Image.new("RGBA", imagen.size, "white")
            imagen = Image.alpha_composite(fondo, imagen)
        icc = original.info.get("icc_profile")
        if icc and imagen.mode in ("RGB", "CMYK"):
            imagen = _a_srgb(imagen, icc)
        return imagen.convert("RGB")


def _a_srgb(imagen: Image.Image, icc: bytes) -> Image.Image:
    """Convierte perfiles como Display P3 (móviles) para no alterar los colores."""
    from io import BytesIO

    from PIL import ImageCms

    try:
        convertida = ImageCms.profileToProfile(
            imagen,
            ImageCms.ImageCmsProfile(BytesIO(icc)),
            ImageCms.createProfile("sRGB"),
            outputMode="RGB",
        )
        return convertida if convertida is not None else imagen
    except (ImageCms.PyCMSError, OSError):
        log.warning("Perfil de color ICC no válido; se usa la imagen tal cual")
        return imagen


def procesar_imagen(
    origen: Path, destino: Path, segmentar: Segmentador, s: Settings
) -> ResultadoImagen:
    """Procesa una foto. Si falla la segmentación, exporta la original para revisarla."""
    try:
        rgb = _abrir(origen)
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        return ResultadoImagen(origen.name, None, False, motivos=[f"no se puede abrir: {exc}"])

    mascara, piezas = limpiar_mascara(np.array(segmentar(rgb).convert("L")))
    motivos = evaluar_mascara(mascara, piezas, s)
    angulo_aplicado = 0.0
    mascara = suavizar_restos(mascara, s.mask_floor)  # tras evaluar la máscara original

    if piezas == 0:
        # Sin objeto: foto completa sobre el lienzo, para que una persona la vea.
        recorte = rgb.convert("RGBA")
        objeto = recorte.size
    else:
        angulo, rectangularidad = angulo_inclinacion(mascara)
        # Solo se endereza lo que es claramente rectangular (cajas, prendas dobladas);
        # en un albornoz colgado el "ángulo" del rectángulo mínimo no significa nada.
        if piezas == 1 and rectangularidad >= s.min_rectangularity:
            if abs(angulo) <= s.max_deskew_deg:
                angulo_aplicado = angulo
            else:
                motivos.append(f"inclinación de {angulo:.0f}°: no se ha corregido")
        rgba = rgb.convert("RGBA")
        rgba.putalpha(Image.fromarray(mascara))
        recorte, objeto = recortar_y_enderezar(rgba, angulo_aplicado, s)

    lienzo, escala = componer_lienzo(recorte, objeto, s)
    if escala > 2.0:
        motivos.append(f"resolución baja (ampliado x{escala:.1f})")
    _ajustar_y_guardar(lienzo, destino, s)
    return ResultadoImagen(
        origen.name, destino.name, not motivos, round(angulo_aplicado, 2), motivos
    )


def fotos_de(carpeta: Path) -> list[Path]:
    return sorted(
        p
        for p in carpeta.iterdir()
        if p.is_file() and p.suffix.lower() in EXTENSIONES and not p.name.startswith(".")
    )


def carpetas_producto(input_dir: Path) -> list[Path]:
    if not input_dir.is_dir():
        raise FileNotFoundError(f"No existe la carpeta de entrada: {input_dir}")
    return sorted(p for p in input_dir.iterdir() if p.is_dir() and not p.name.startswith("."))


def huella_de(fotos: list[Path]) -> str:
    """Hash de las fotos de origen: detecta si un producto ha cambiado."""
    h = hashlib.sha256()
    for foto in fotos:
        h.update(foto.name.encode())
        h.update(foto.read_bytes())
    return h.hexdigest()


def procesar_producto(carpeta: Path, segmentar: Segmentador, s: Settings) -> ResultadoProducto:
    id_producto = carpeta.name
    fotos = fotos_de(carpeta)
    destino = s.output_dir / id_producto
    destino.mkdir(parents=True, exist_ok=True)
    for antigua in destino.glob("*.webp"):  # evita restos de ejecuciones anteriores
        antigua.unlink()

    resultados: list[ResultadoImagen] = []
    for indice, foto in enumerate(fotos, start=1):
        salida = destino / f"{id_producto}_{indice:02d}.webp"
        try:
            resultados.append(procesar_imagen(foto, salida, segmentar, s))
        except Exception as exc:  # una foto defectuosa no debe parar el lote
            log.exception("Error procesando %s", foto)
            resultados.append(ResultadoImagen(foto.name, None, False, motivos=[f"error: {exc}"]))

    producto = ResultadoProducto(id_producto, huella_de(fotos), resultados)
    meta = {"id_producto": id_producto, "huella": producto.huella,
            "imagenes": [asdict(r) for r in resultados]}
    (destino / META_FILENAME).write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return producto


def leer_resultado(carpeta_salida: Path) -> ResultadoProducto | None:
    """Recupera el resultado de la fase 1 para ejecutar la fase 2 por separado."""
    meta = carpeta_salida / META_FILENAME
    if not meta.is_file():
        return None
    datos = json.loads(meta.read_text(encoding="utf-8"))
    return ResultadoProducto(
        datos["id_producto"], datos["huella"], [ResultadoImagen(**i) for i in datos["imagenes"]]
    )


def procesar_lote(
    s: Settings, segmentar: Segmentador | None = None, solo: list[str] | None = None
) -> list[ResultadoProducto]:
    carpetas = [c for c in carpetas_producto(s.input_dir) if not solo or c.name in solo]
    if not carpetas:
        log.warning("No hay carpetas de producto en %s", s.input_dir)
        return []
    segmentar = segmentar or crear_segmentador(s.rembg_model)
    resultados = []
    for carpeta in carpetas:
        producto = procesar_producto(carpeta, segmentar, s)
        log.info(
            "%s: %d imagen(es), visual_ok=%s",
            producto.id_producto, len(producto.rutas_salida), producto.visual_ok,
        )
        for motivo in producto.motivos:
            log.warning("  %s", motivo)
        resultados.append(producto)
    return resultados

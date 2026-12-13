"""Subida al escaparate, producto a producto, con Playwright.

Modos (ver `python main.py subir --help`):
  (sin opciones)  simulacro en consola, sin navegador
  --ensayo        rellena el formulario del primer producto y NO guarda
  --real          publica los productos confirmados
"""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from PIL import Image

from config import ConfigError, Settings
from hitl import cargar_lote_confirmado
from models import Categoria, FilaCatalogo

if TYPE_CHECKING:
    from playwright.sync_api import Locator, Page

log = logging.getLogger(__name__)

REGISTRO = "subidas.json"
SUBIDO = "subido"
DUDOSO = "dudoso"  # se pulsó "Guardar" pero no se pudo comprobar el resultado

# La grabación localiza estas casillas por un fragmento del texto; el resto, por el nombre.
ETIQUETAS_WEB = {
    Categoria.PROTECTORES.value: "Protectores y fundas de colch",
    Categoria.EDREDONES.value: "Edredones, rellenos nórdicos",
}
ZONA_FOTO = "Arrastra una foto aquí o"


class GuardadoDudoso(RuntimeError):
    """No se sabe si el producto quedó publicado."""


class Uploader(Protocol):
    def __enter__(self) -> Uploader: ...
    def __exit__(self, *args: object) -> None: ...
    def subir(self, fila: FilaCatalogo, imagenes: list[Path]) -> None:
        """Publica un producto. Debe lanzar una excepción si no queda publicado."""


class SimulacroUploader:
    def __enter__(self) -> SimulacroUploader:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def subir(self, fila: FilaCatalogo, imagenes: list[Path]) -> None:
        log.info(
            "[SIMULACRO] %s | %s | %s | %d imagen(es)",
            fila.sku, fila.nombre, fila.categoria, len(imagenes),
        )


class PlaywrightUploader:
    def __init__(self, settings: Settings, guardar: bool = True) -> None:
        if not settings.web_login_url:
            raise ConfigError("Define WEB_LOGIN_URL en .env")
        if settings.web_headless and not (settings.web_email and settings.web_password):
            raise ConfigError("Con WEB_HEADLESS=true hacen falta WEB_EMAIL y WEB_PASSWORD")
        self._s = settings
        self._guardar = guardar
        self._pw: Any = None
        self._browser: Any = None
        self._page: Page | None = None
        self._tmp = tempfile.TemporaryDirectory()

    # ----- sesión -----

    def __enter__(self) -> PlaywrightUploader:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise ConfigError(
                "Instala Playwright: pip install -r requirements.txt && "
                "playwright install chromium"
            ) from exc

        self._pw = sync_playwright().start()
        try:
            self._browser = self._pw.chromium.launch(headless=self._s.web_headless)
            self._page = self._browser.new_context(locale="es-ES").new_page()
            self._page.set_default_timeout(self._s.web_timeout_s * 1000)
            self._iniciar_sesion()
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *args: object) -> None:
        if self._browser:
            self._browser.close()
            self._browser = None
        if self._pw:
            self._pw.stop()
            self._pw = None
        self._tmp.cleanup()

    @property
    def page(self) -> Page:
        assert self._page is not None, "usa el uploader dentro de 'with'"
        return self._page

    def _iniciar_sesion(self) -> None:
        page = self.page
        page.goto(self._s.web_login_url)
        administracion = page.get_by_role("link", name="Administración")
        if self._s.web_email and self._s.web_password:
            page.get_by_role("textbox", name="Correo electrónico").fill(self._s.web_email)
            page.get_by_role("textbox", name="Contraseña").fill(self._s.web_password)
            page.get_by_role("button", name="Iniciar sesión").click()
            administracion.wait_for()
        else:
            log.info("Sin credenciales en .env: inicia sesión a mano en el navegador (5 min)")
            administracion.wait_for(timeout=300_000)
        log.info("Sesión iniciada")

    def _abrir_formulario(self) -> None:
        page = self.page
        anadir = page.get_by_role("button", name="Añadir Producto")
        if not anadir.is_visible():
            page.get_by_role("link", name="Administración").click()
            page.get_by_role("link", name="Gestión de productos").click()
        anadir.click()
        page.get_by_role("textbox", name="Nombre*").wait_for()

    # ----- un producto -----

    def subir(self, fila: FilaCatalogo, imagenes: list[Path]) -> None:
        if not imagenes:
            raise ValueError("el producto no tiene imágenes")
        try:
            self._rellenar(fila, imagenes)
            if self._guardar:
                self._guardar_producto()
        except Exception:
            self._capturar(f"error_{fila.id_producto}")
            raise
        if not self._guardar:
            captura = self._capturar(f"ensayo_{fila.id_producto}")
            log.info("Ensayo: formulario relleno, sin guardar. Captura: %s", captura)
            if not self._s.web_headless:
                input("Revisa el navegador y pulsa Intro para cerrarlo... ")

    def _rellenar(self, fila: FilaCatalogo, imagenes: list[Path]) -> None:
        from playwright.sync_api import expect

        page = self.page
        self._abrir_formulario()
        page.get_by_role("textbox", name="Nombre*").fill(fila.nombre)
        page.get_by_role("textbox", name="Marca*").fill(fila.marca)
        page.get_by_role("textbox", name="Descripción").fill(fila.descripcion)
        page.get_by_role(
            "checkbox", name=ETIQUETAS_WEB.get(fila.categoria, fila.categoria)
        ).check()

        zonas: Locator = page.get_by_role("button", name=ZONA_FOTO)
        for indice, imagen in enumerate(imagenes):
            if indice:
                page.get_by_role("button", name="+ Añadir otra imagen").click()
            # Esperar al hueco nuevo evita sobrescribir la foto anterior.
            expect(zonas).to_have_count(indice + 1, timeout=self._s.web_timeout_s * 1000)
            zonas.nth(indice).set_input_files(self._preparar(imagen))

    def _preparar(self, imagen: Path) -> Path:
        """Convierte a JPEG si la web no admite WebP."""
        if self._s.web_image_format == "webp":
            return imagen
        destino = Path(self._tmp.name) / f"{imagen.stem}.jpg"
        with Image.open(imagen) as original:
            original.convert("RGB").save(destino, "JPEG", quality=92)
        return destino

    def _guardar_producto(self) -> None:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import expect

        boton = self.page.get_by_role("button", name="Guardar Producto")
        expect(boton).to_be_enabled(timeout=self._s.web_timeout_s * 1000)
        try:
            boton.click()
            # Éxito: aparece el aviso configurado o, si no hay, se cierra el formulario.
            if self._s.web_success_text:
                self.page.get_by_text(self._s.web_success_text).first.wait_for()
            else:
                # Se mira el campo, no el botón: este puede cambiar a "Guardando...".
                nombre = self.page.get_by_role("textbox", name="Nombre*")
                expect(nombre).to_be_hidden(timeout=self._s.web_timeout_s * 1000)
        except (PlaywrightError, AssertionError) as exc:
            raise GuardadoDudoso("no se pudo confirmar el guardado") from exc

    def _capturar(self, nombre: str) -> Path | None:
        carpeta = self._s.output_dir / "capturas"
        ruta = carpeta / f"{re.sub(r'[^\w.-]', '_', nombre)}.png"
        try:
            carpeta.mkdir(parents=True, exist_ok=True)
            self.page.screenshot(path=ruta, full_page=True)
        except Exception as exc:  # una captura fallida no debe ocultar el error real
            log.warning("No se pudo hacer la captura: %s", exc)
            return None
        return ruta


# ----- lote -----


def _leer_registro(ruta: Path) -> dict[str, str]:
    return json.loads(ruta.read_text("utf-8")) if ruta.is_file() else {}


def _guardar_registro(ruta: Path, registro: dict[str, str]) -> None:
    temporal = ruta.with_suffix(".tmp")
    temporal.write_text(json.dumps(registro, ensure_ascii=False, indent=2), "utf-8")
    os.replace(temporal, ruta)


def subir_lote(
    s: Settings,
    uploader: Uploader,
    registrar: bool,
    solo: list[str] | None = None,
    limite: int | None = None,
    reintentar: list[str] | None = None,
) -> bool:
    """Sube los productos confirmados y se detiene en el primer fallo.

    Antes de cada subida el producto queda anotado como dudoso; solo pasa a subido
    si se confirma. Así, un corte a mitad nunca provoca un duplicado automático.
    """
    filas = cargar_lote_confirmado(s)
    ruta = s.output_dir / REGISTRO
    registro = _leer_registro(ruta)
    for id_producto in reintentar or []:
        if registro.get(id_producto) == DUDOSO:
            del registro[id_producto]

    if solo:
        filas = [f for f in filas if f.id_producto in solo]
    dudosos = [f.id_producto for f in filas if registro.get(f.id_producto) == DUDOSO]
    if dudosos:
        log.warning(
            "Se omiten por dudosos: %s. Mira en la web si existen; si NO, usa --reintentar.",
            ", ".join(dudosos),
        )
    pendientes = [f for f in filas if f.id_producto not in registro][:limite]
    if not pendientes:
        log.info("No queda nada pendiente de subir.")
        return not dudosos

    with uploader:
        for fila in pendientes:
            imagenes = [(s.csv_path.parent / r).resolve() for r in fila.imagenes]
            if registrar:
                registro[fila.id_producto] = DUDOSO
                _guardar_registro(ruta, registro)
            try:
                uploader.subir(fila, imagenes)
            except GuardadoDudoso as exc:
                log.error("%s: %s. Compruébalo en la web. Lote detenido.", fila.id_producto, exc)
                return False
            except Exception as exc:
                if registrar:  # falló antes de guardar: se puede reintentar sin riesgo
                    del registro[fila.id_producto]
                    _guardar_registro(ruta, registro)
                log.error("Fallo al subir %s: %s. Lote detenido.", fila.id_producto, exc)
                return False
            if registrar:
                registro[fila.id_producto] = SUBIDO
                _guardar_registro(ruta, registro)
                log.info("%s: publicado", fila.id_producto)
    return not dudosos

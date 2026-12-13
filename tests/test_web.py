"""Ejecuta el uploader real contra una web falsa con los mismos textos que la grabación."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

import catalogo
import hitl
import uploader
from config import Settings, load_settings
from models import CATEGORIAS, FilaCatalogo

pytest.importorskip("playwright")

PAGINA = """<!doctype html><meta charset="utf-8"><div id="app"></div><script>
const app = document.getElementById('app'), MODO = '__MODO__';
const nav = '<a href="#" onclick="admin();return false">Administración</a>';
function login() {
  app.innerHTML = `<label>Correo electrónico<input id="e"></label>
    <label>Contraseña<input id="p" type="password"></label>
    <button onclick="if(e.value==='yo@x.es'&&p.value==='secreta')app.innerHTML=nav">
    Iniciar sesión</button>`;
}
function admin() {
  app.innerHTML = nav + '<a href="#" onclick="lista();return false">Gestión de productos</a>';
}
function lista() {
  app.innerHTML = nav + '<button onclick="formulario()">Añadir Producto</button>';
}
function zona() {
  const l = document.createElement('input');
  l.type = 'file'; l.setAttribute('aria-label', 'Arrastra una foto aquí o haz clic');
  document.getElementById('fotos').appendChild(l);
}
function formulario() {
  app.innerHTML = nav + `<label>Nombre*<input id="n"></label><label>Marca*<input id="m"></label>
    <label>Descripción<textarea id="d"></textarea></label>` +
    __CATEGORIAS__.map(c => `<label><input type="checkbox" value="${c}">${c}</label>`).join('') +
    `<div id="fotos"></div><button onclick="setTimeout(zona, 300)">+ Añadir otra imagen</button>
    <button onclick="guardar()">Guardar Producto</button>`;
  zona();
}
async function guardar() {
  await fetch('/productos', {method: 'POST', body: JSON.stringify({
    nombre: n.value, marca: m.value, descripcion: d.value,
    categorias: [...document.querySelectorAll('[type=checkbox]:checked')].map(c => c.value),
    fotos: [...document.querySelectorAll('[type=file]')].map(i => i.files[0]?.name)})});
  if (MODO === 'ok') lista();
}
login();
</script>"""


class Tienda:
    def __init__(self) -> None:
        self.modo = "ok"
        self.recibidos: list[dict[str, Any]] = []


@pytest.fixture
def tienda() -> Iterator[tuple[Tienda, str]]:
    estado = Tienda()

    class Manejador(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            html = PAGINA.replace("__MODO__", estado.modo).replace(
                "__CATEGORIAS__", json.dumps(sorted(CATEGORIAS))
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html.encode())

        def do_POST(self) -> None:
            cuerpo = self.rfile.read(int(self.headers["Content-Length"]))
            estado.recibidos.append(json.loads(cuerpo))
            self.send_response(201)
            self.end_headers()

        def log_message(self, *args: object) -> None:
            pass

    servidor = ThreadingHTTPServer(("127.0.0.1", 0), Manejador)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    yield estado, f"http://127.0.0.1:{servidor.server_port}/login"
    servidor.shutdown()


def preparar(tmp_path: Path, url: str, formato: str = "webp") -> Settings:
    s = replace(
        load_settings(),
        output_dir=tmp_path / "output", csv_path=tmp_path / "catalogo.csv",
        web_login_url=url, web_email="yo@x.es", web_password="secreta",
        web_headless=True, web_timeout_s=4, web_success_text="", web_image_format=formato,
    )
    filas = []
    for i, categoria in enumerate(sorted(CATEGORIAS), start=1):
        if categoria not in ("Protectores y fundas de colchón", "Colchas",
                             "Edredones, rellenos nórdicos y sherpa"):
            continue
        carpeta = s.output_dir / f"p{i}"
        carpeta.mkdir(parents=True)
        rutas = []
        for n in (1, 2, 3):
            Image.new("RGB", (20, 20), "white").save(carpeta / f"p{i}_0{n}.webp")
            rutas.append(f"output/p{i}/p{i}_0{n}.webp")
        filas.append(FilaCatalogo(
            f"p{i}", sku=f"p{i}", nombre=f"Producto {i}", marca="Acme",
            descripcion="Algodón suave", categoria=categoria, imagenes=rutas,
            visual_ok=True, needs_review=False, aprobado_subida=True,
        ))
    catalogo.escribir(filas, s.csv_path)
    assert hitl.confirmar(s, lambda _: "si")
    return s


def estados(s: Settings) -> list[str]:
    return list(json.loads((s.output_dir / uploader.REGISTRO).read_text("utf-8")).values())


@pytest.mark.parametrize("formato,extension", [("webp", ".webp"), ("jpeg", ".jpg")])
def test_publica_cada_producto(
    tmp_path: Path, tienda: tuple[Tienda, str], formato: str, extension: str
) -> None:
    web, url = tienda
    s = preparar(tmp_path, url, formato)
    assert uploader.subir_lote(s, uploader.PlaywrightUploader(s), registrar=True)
    assert len(web.recibidos) == 3 and estados(s) == ["subido"] * 3
    for enviado, fila in zip(web.recibidos, catalogo.leer(s.csv_path), strict=True):
        assert enviado["nombre"] == fila.nombre and enviado["marca"] == "Acme"
        assert enviado["categorias"] == [fila.categoria]
        assert enviado["fotos"] == [Path(r).stem + extension for r in fila.imagenes]
    # Repetir no duplica.
    assert uploader.subir_lote(s, uploader.PlaywrightUploader(s), registrar=True)
    assert len(web.recibidos) == 3


def test_ensayo_no_guarda(tmp_path: Path, tienda: tuple[Tienda, str]) -> None:
    web, url = tienda
    s = preparar(tmp_path, url)
    robot = uploader.PlaywrightUploader(s, guardar=False)
    assert uploader.subir_lote(s, robot, registrar=False, limite=1)
    assert not web.recibidos
    assert list((s.output_dir / "capturas").glob("ensayo_*.png"))


def test_guardado_sin_confirmar_no_se_repite(
    tmp_path: Path, tienda: tuple[Tienda, str]
) -> None:
    web, url = tienda
    web.modo = "colgado"  # recibe el producto pero el formulario no se cierra
    s = preparar(tmp_path, url)
    assert not uploader.subir_lote(s, uploader.PlaywrightUploader(s), registrar=True, limite=1)
    assert estados(s) == ["dudoso"] and len(web.recibidos) == 1
    web.modo = "ok"
    primero = web.recibidos[0]["nombre"]
    assert not uploader.subir_lote(s, uploader.PlaywrightUploader(s), registrar=True)
    assert [r["nombre"] for r in web.recibidos].count(primero) == 1


def test_fallo_antes_de_guardar_se_puede_reintentar(
    tmp_path: Path, tienda: tuple[Tienda, str]
) -> None:
    web, url = tienda
    s = preparar(tmp_path, url)
    fila = catalogo.leer(s.csv_path)[0]

    class Roto(uploader.PlaywrightUploader):
        def _preparar(self, imagen: Path) -> Path:
            raise OSError("disco")

    assert not uploader.subir_lote(s, Roto(s), registrar=True, solo=[fila.id_producto])
    assert not web.recibidos and estados(s) == []

"""CLI del proyecto. Ejecuta `python main.py --help`."""

from __future__ import annotations

import argparse
import logging
import sys

import catalogo
import extractor
import hitl
import imagen
import uploader
from config import ConfigError, Settings, load_settings


def _argumentos() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Preparación de productos para el escaparate")
    sub = parser.add_subparsers(dest="comando", required=True)
    ayudas = {
        "procesar": "Fase 1: limpiar imágenes",
        "extraer": "Fase 2: generar catalogo.csv",
        "todo": "Fases 1 y 2",
    }
    for nombre, ayuda in ayudas.items():
        p = sub.add_parser(nombre, help=ayuda)
        p.add_argument("--solo", nargs="+", metavar="ID", help="solo estos productos")
        if nombre != "procesar":
            p.add_argument("--simular", action="store_true", help="sin llamar a Foundry")
            p.add_argument("--forzar", action="store_true",
                           help="reextraer aunque ya exista (pisa ediciones manuales)")
    sub.add_parser("validar", help="Fase 3: validar el CSV sin marcar nada")
    sub.add_parser("confirmar", help="Fase 3: validar y confirmar el lote")
    subir = sub.add_parser("subir", help="Subir el lote confirmado (simulacro por defecto)")
    modo = subir.add_mutually_exclusive_group()
    modo.add_argument("--ensayo", action="store_true",
                      help="rellena el primer producto en la web sin guardar")
    modo.add_argument("--real", action="store_true", help="publicar en la web")
    subir.add_argument("--solo", nargs="+", metavar="ID", help="solo estos productos")
    subir.add_argument("--limite", type=int, metavar="N", help="como máximo N productos")
    subir.add_argument("--reintentar", nargs="+", metavar="ID",
                       help="dudosos que has comprobado que NO están en la web")
    return parser.parse_args()


def _extraer(s: Settings, args: argparse.Namespace) -> None:
    if args.simular:
        extractor.generar_catalogo(s, extractor.extractor_simulado, args.forzar, args.solo)
    else:
        with extractor.FoundryExtractor(s) as cliente:
            extractor.generar_catalogo(s, cliente, args.forzar, args.solo)
    print(f"\nCatálogo: {s.csv_path}\nRevísalo y ejecuta: python main.py confirmar")


def _subir(s: Settings, args: argparse.Namespace) -> int:
    if args.limite is not None and args.limite < 1:
        raise ConfigError("--limite debe ser 1 o más")
    destino: uploader.Uploader = uploader.SimulacroUploader()
    if args.real or args.ensayo:
        destino = uploader.PlaywrightUploader(s, guardar=args.real)
    ok = uploader.subir_lote(
        s, destino, registrar=args.real, solo=args.solo,
        limite=1 if args.ensayo else args.limite, reintentar=args.reintentar,
    )
    return 0 if ok else 1


def main() -> int:
    args = _argumentos()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    for ruidoso in ("azure", "httpx", "openai"):
        logging.getLogger(ruidoso).setLevel(logging.WARNING)
    try:
        s = load_settings()
        if args.comando in ("procesar", "todo"):
            imagen.procesar_lote(s, solo=args.solo)
        if args.comando in ("extraer", "todo"):
            _extraer(s, args)
        if args.comando == "validar":
            informe = hitl.validar(catalogo.leer(s.csv_path), s)
            print(hitl.resumen(informe))
            return 0 if informe.valido else 1
        if args.comando == "confirmar":
            return 0 if hitl.confirmar(s) else 1
        if args.comando == "subir":
            return _subir(s, args)
    except (ConfigError, catalogo.CatalogoError, hitl.LoteError, FileNotFoundError) as exc:
        logging.error("%s", exc)
        return 2
    except PermissionError as exc:
        logging.error("No se puede escribir %s. ¿Está abierto en Excel?", exc.filename)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

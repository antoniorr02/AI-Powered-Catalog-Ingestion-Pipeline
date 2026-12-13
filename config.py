"""Configuración centralizada, leída de variables de entorno y de `.env`."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent


class ConfigError(RuntimeError):
    """Falta una variable obligatoria o tiene un valor no válido."""


def _str(name: str, default: str = "") -> str:
    return os.getenv(name, "").strip() or default


def _float(name: str, default: float, low: float, high: float) -> float:
    raw = _str(name, str(default))
    try:
        value = float(raw.replace(",", "."))
    except ValueError as exc:
        raise ConfigError(f"{name}={raw!r} no es un número") from exc
    if not low <= value <= high:
        raise ConfigError(f"{name}={value} fuera del rango [{low}, {high}]")
    return value


def _int(name: str, default: int, low: int, high: int) -> int:
    return int(_float(name, default, low, high))


def _path(name: str, default: str) -> Path:
    path = Path(_str(name, default)).expanduser()
    return path if path.is_absolute() else BASE_DIR / path


@dataclass(frozen=True)
class Settings:
    # Rutas
    input_dir: Path
    output_dir: Path
    csv_path: Path
    # Foundry
    project_endpoint: str
    model_deployment: str
    image_detail: str
    max_images_per_call: int
    # Imagen
    rembg_model: str
    canvas_size: int
    background: str
    occupancy: float
    crop_margin: float
    max_deskew_deg: float
    mask_floor: int
    min_rectangularity: float
    webp_quality: int
    sharpness: float
    contrast: float
    # Control de calidad
    min_area_ratio: float
    max_area_ratio: float
    # CSV
    csv_delimiter: str
    # Web de destino
    web_login_url: str
    web_email: str
    web_password: str = field(repr=False)
    web_image_format: str
    web_success_text: str
    web_timeout_s: int
    web_headless: bool


def load_settings() -> Settings:
    """Carga `.env` (sin pisar el entorno ya definido) y valida los valores."""
    load_dotenv(BASE_DIR / ".env")

    background = _str("BACKGROUND_COLOR", "#FFFFFF")
    hex_part = background.removeprefix("#")
    if len(hex_part) != 6 or any(c not in "0123456789abcdefABCDEF" for c in hex_part):
        raise ConfigError(f"BACKGROUND_COLOR={background!r} debe tener el formato #RRGGBB")

    delimiter = _str("CSV_DELIMITER", ";")
    if delimiter not in {";", ","}:
        raise ConfigError("CSV_DELIMITER debe ser ';' o ','")

    detail = _str("IMAGE_DETAIL", "high")
    if detail not in {"low", "high", "auto"}:
        raise ConfigError("IMAGE_DETAIL debe ser low, high o auto")

    image_format = _str("WEB_IMAGE_FORMAT", "webp").lower()
    if image_format not in {"webp", "jpeg"}:
        raise ConfigError("WEB_IMAGE_FORMAT debe ser webp o jpeg")

    return Settings(
        input_dir=_path("INPUT_DIR", "input"),
        output_dir=_path("OUTPUT_DIR", "output"),
        csv_path=_path("CSV_PATH", "catalogo.csv"),
        project_endpoint=_str("FOUNDRY_PROJECT_ENDPOINT"),
        model_deployment=_str("FOUNDRY_MODEL_DEPLOYMENT"),
        image_detail=detail,
        max_images_per_call=_int("MAX_IMAGES_PER_CALL", 8, 1, 50),
        rembg_model=_str("REMBG_MODEL", "isnet-general-use"),
        canvas_size=_int("CANVAS_SIZE", 1200, 256, 4096),
        background=f"#{hex_part.upper()}",
        occupancy=_float("OCCUPANCY", 0.83, 0.3, 1.0),
        crop_margin=_float("CROP_MARGIN", 0.07, 0.0, 0.3),
        max_deskew_deg=_float("MAX_DESKEW_DEG", 15.0, 0.0, 45.0),
        mask_floor=_int("MASK_ALPHA_FLOOR", 96, 0, 200),
        min_rectangularity=_float("MIN_RECTANGULARITY", 0.85, 0.0, 1.0),
        webp_quality=_int("WEBP_QUALITY", 84, 1, 100),
        sharpness=_float("SHARPNESS", 1.0, 0.8, 1.5),
        contrast=_float("CONTRAST", 1.0, 0.8, 1.3),
        min_area_ratio=_float("MIN_AREA_RATIO", 0.08, 0.0, 1.0),
        max_area_ratio=_float("MAX_AREA_RATIO", 0.92, 0.0, 1.0),
        csv_delimiter=delimiter,
        web_login_url=_str("WEB_LOGIN_URL"),
        web_email=_str("WEB_EMAIL"),
        web_password=os.getenv("WEB_PASSWORD", ""),
        web_image_format=image_format,
        web_success_text=_str("WEB_SUCCESS_TEXT"),
        web_timeout_s=_int("WEB_TIMEOUT_S", 30, 1, 300),
        web_headless=_str("WEB_HEADLESS", "false").lower() in {"1", "true", "si", "sí"},
    )

"""Tipos de dominio compartidos: categorías, salida del modelo y fila del catálogo."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class Categoria(StrEnum):
    PROTECTORES = "Protectores y fundas de colchón"
    SABANAS = "Sábanas"
    TOALLAS = "Toallas"
    MANTAS = "Mantas"
    ALBORNOCES = "Albornoces"
    PIJAMAS = "Pijamas"
    EDREDONES = "Edredones, rellenos nórdicos y sherpa"
    BATAS = "Batas"
    CORTINAS = "Cortinas"
    COLCHAS = "Colchas"
    ROPA_MESA = "Ropa de mesa"
    COJINES = "Cojines"
    ALMOHADAS = "Almohadas"
    FUNDAS_SOFA = "Fundas sofá y sillón"
    MANTELES = "Manteles"
    FUNDAS_NORDICAS = "Fundas nórdicas"


CATEGORIAS: frozenset[str] = frozenset(c.value for c in Categoria)


class ProductoExtraido(BaseModel):
    """Esquema de Structured Outputs.

    Todos los campos son obligatorios en el esquema; los opcionales admiten null.
    Así el modelo puede decir "no lo veo" en lugar de inventar.
    """

    model_config = ConfigDict(extra="forbid")

    nombre: str = Field(description="Nombre comercial corto en español; vacío si no se sabe.")
    marca: str | None = Field(description="Marca tal como está impresa; null si no se lee.")
    sku: str | None = Field(description="SKU o referencia impresa; null si no se ve.")
    descripcion: str = Field(description="2 a 4 frases comerciales basadas solo en lo visible.")
    categoria: Categoria | None = Field(description="Categoría de la lista; null si no encaja.")
    dudas: list[str] = Field(description="Ambigüedades concretas que una persona debe revisar.")


@dataclass
class FilaCatalogo:
    id_producto: str
    sku: str = ""
    nombre: str = ""
    marca: str = ""
    descripcion: str = ""
    categoria: str = ""
    imagenes: list[str] = field(default_factory=list)
    visual_ok: bool = False
    needs_review: bool = True
    aprobado_subida: bool = False
    motivos_revision: str = ""

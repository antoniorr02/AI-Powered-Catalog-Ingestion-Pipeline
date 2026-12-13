"""Comprueba la petición que se envía a Foundry, con el transporte HTTP simulado."""

from __future__ import annotations

import importlib
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from openai import DefaultHttpxClient, OpenAI

from config import load_settings
from extractor import FoundryExtractor

# openai 3.x usa httpx2 y las versiones anteriores httpx.
http = importlib.import_module(DefaultHttpxClient.__mro__[1].__module__.split(".")[0])


def test_peticion_structured_outputs(tmp_path: Path) -> None:
    capturada: dict[str, Any] = {}
    salida = {
        "nombre": "Toalla", "marca": None, "sku": None, "descripcion": "Toalla azul.",
        "categoria": "Toallas", "dudas": [],
    }

    def responder(peticion: Any) -> Any:
        capturada.update(json.loads(peticion.content))
        return http.Response(200, json={
            "id": "r1", "object": "response", "created_at": 0, "model": "m",
            "status": "completed", "parallel_tool_calls": False, "tool_choice": "auto",
            "tools": [],
            "output": [{
                "type": "message", "id": "m1", "role": "assistant", "status": "completed",
                "content": [{"type": "output_text", "text": json.dumps(salida), "annotations": []}],
            }],
        })

    foto = tmp_path / "p_01.webp"
    foto.write_bytes(b"datos")
    cliente = FoundryExtractor.__new__(FoundryExtractor)  # sin credenciales reales
    cliente._settings = replace(load_settings(), model_deployment="m")
    cliente._client = OpenAI(
        api_key="x", base_url="https://ejemplo.invalid/openai/v1",
        http_client=http.Client(transport=http.MockTransport(responder)),
    )

    resultado = cliente([foto, foto])

    assert resultado.categoria is not None and resultado.categoria.value == "Toallas"
    formato = capturada["text"]["format"]
    assert formato["type"] == "json_schema" and formato["strict"] is True
    assert set(formato["schema"]["required"]) == set(salida)
    tipos = [c["type"] for c in capturada["input"][0]["content"]]
    assert tipos == ["input_text", "input_image", "input_image"]
    assert capturada["store"] is False

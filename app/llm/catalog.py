"""The model names players may use, from a small YAML file (infra/models.yaml): the names the OpenAI-compatible gateway
serves, plus optional per-model prices, parallelism limits and extra request fields.

The file answers three questions the gateway does not: is a name valid (a typo is a 422 at game creation, not a failed
game), what does a call cost when the gateway reports no cost, and how many calls may run against a model at once.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from app.llm.pricing import Price


@dataclass(frozen=True, slots=True)
class ModelInfo:
    name: str
    price: Price | None = None
    max_parallel: int | None = None
    params: dict[str, Any] = field(default_factory=dict)


def parse_catalog(config: dict[str, Any]) -> dict[str, ModelInfo]:
    catalog: dict[str, ModelInfo] = {}
    for name, entry in (config.get("models") or {}).items():
        entry = entry or {}
        price = None
        if "input_per_mtok" in entry or "output_per_mtok" in entry:
            price = Price(float(entry.get("input_per_mtok", 0)), float(entry.get("output_per_mtok", 0)))
        parallel = entry.get("max_parallel")
        catalog[name] = ModelInfo(name, price, int(parallel) if parallel else None, dict(entry.get("params") or {}))
    return catalog


def load_catalog(path: str | Path) -> dict[str, ModelInfo]:
    return parse_catalog(yaml.safe_load(Path(path).read_text()) or {})

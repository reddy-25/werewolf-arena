"""The gateway's model list, read from the same LiteLLM config file the gateway itself loads (infra/litellm.yaml).

One file then answers three questions: which model names the gateway serves (so a typo is a 422 at game creation,
not a failed game), what each costs (LiteLLM's `model_info.input_cost_per_token` / `output_cost_per_token`), and how
many calls may run against it at once (`model_info.max_parallel_requests`, our extension; LiteLLM ignores it).
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from app.llm.pricing import Price


@dataclass(frozen=True, slots=True)
class ModelInfo:
    name: str
    upstream: str
    price: Price | None = None
    max_parallel: int | None = None


def parse_catalog(config: dict[str, Any]) -> dict[str, ModelInfo]:
    catalog: dict[str, ModelInfo] = {}
    for entry in config.get("model_list") or []:
        name = entry["model_name"]
        info = entry.get("model_info") or {}
        price = None
        if "input_cost_per_token" in info or "output_cost_per_token" in info:
            price = Price(float(info.get("input_cost_per_token", 0)) * 1_000_000,
                          float(info.get("output_cost_per_token", 0)) * 1_000_000)
        parallel = info.get("max_parallel_requests")
        catalog[name] = ModelInfo(name, (entry.get("litellm_params") or {}).get("model", name), price,
                                  int(parallel) if parallel else None)
    return catalog


def load_catalog(path: str | Path) -> dict[str, ModelInfo]:
    return parse_catalog(yaml.safe_load(Path(path).read_text()) or {})

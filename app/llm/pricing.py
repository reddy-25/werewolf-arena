from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Price:
    input_per_mtok: float
    output_per_mtok: float

    def cost(self, prompt_tokens: int, completion_tokens: int) -> float:
        return (prompt_tokens * self.input_per_mtok + completion_tokens * self.output_per_mtok) / 1_000_000


# USD per million tokens, used only when neither the gateway (x-litellm-response-cost) nor the catalog (model_info in
# infra/litellm.yaml) gives a cost. Local models are free.
DEFAULT_PRICES: dict[str, Price] = {
    "gpt-4o-mini": Price(0.15, 0.60),
    "claude-haiku": Price(1.00, 5.00),
}


def estimate_cost(model: str, prompt_tokens: int, completion_tokens: int, prices: dict[str, Price]) -> float:
    for name, price in prices.items():
        if name in model:
            return price.cost(prompt_tokens, completion_tokens)
    return 0.0

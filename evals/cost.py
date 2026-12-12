"""Token counts per model across a run, and the cost estimate from them."""

from collections import Counter

# USD per million tokens (input, output), OpenAI list prices assumed for the cost estimate only.
PRICES_PER_M = {"gpt-4.1": (2.00, 8.00), "gpt-4.1-mini": (0.40, 1.60)}


def add_usage(tokens: Counter[str], model: str, input_tokens: int, output_tokens: int) -> None:
    tokens[f"{model}:in"] += input_tokens
    tokens[f"{model}:out"] += output_tokens


def cost_usd(tokens: Counter[str]) -> float:
    total = 0.0
    for key, n in tokens.items():
        model, kind = key.rsplit(":", 1)
        price_in, price_out = PRICES_PER_M.get(model, (0.0, 0.0))
        total += n * (price_in if kind == "in" else price_out) / 1e6
    return round(total, 2)

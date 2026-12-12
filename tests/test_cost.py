from collections import Counter

from evals.cost import add_usage, cost_usd


def test_cost_from_counted_tokens() -> None:
    tokens = Counter[str]()
    add_usage(tokens, "gpt-4.1-mini", 1_000_000, 0)
    add_usage(tokens, "gpt-4.1", 500_000, 250_000)
    add_usage(tokens, "unpriced-model", 10, 10)
    assert tokens["gpt-4.1:in"] == 500_000 and tokens["gpt-4.1:out"] == 250_000
    assert cost_usd(tokens) == 0.40 + 1.00 + 2.00

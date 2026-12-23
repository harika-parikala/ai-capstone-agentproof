"""Exact cost rules. Integers only.

input_tokens includes cached_input_tokens. output_tokens excludes reasoning_tokens;
reasoning tokens are billed at the output price. Each LLM span is rounded UP once
to a whole micro-dollar.
"""
from . import config


class UnknownModel(ValueError):
    pass


def span_cost_micro(model: str, input_tokens=0, cached_input_tokens=0, output_tokens=0,
                    reasoning_tokens=0) -> int:
    price = config.pricing().get(model)
    if price is None:
        raise UnknownModel(f"model '{model}' is not in config/pricing.yaml")
    if cached_input_tokens > input_tokens:
        raise ValueError("cached_input_tokens cannot exceed input_tokens")
    total = ((input_tokens - cached_input_tokens) * price["input"]
             + cached_input_tokens * price["cached_input"]
             + (output_tokens + reasoning_tokens) * price["output"])
    return -(-total // 1_000_000)


def dollars(micro: int) -> str:
    sign, micro = ("-", -micro) if micro < 0 else ("", micro)
    return f"{sign}${micro // 1_000_000}.{micro % 1_000_000:06d}"

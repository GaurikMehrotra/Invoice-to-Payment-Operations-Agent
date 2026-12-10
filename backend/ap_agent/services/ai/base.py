"""Provider-independent structured-output interface."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)

LIVE = "live_model"
DEMO = "demo_deterministic"

# Estimated list prices (USD per million tokens) used when the provider does not report cost.
# Override with AP_AI_PRICE_INPUT_PER_MTOK / AP_AI_PRICE_OUTPUT_PER_MTOK.
PRICES: dict[str, tuple[Decimal, Decimal]] = {
    "claude-opus-5-5": (Decimal("4"), Decimal("20")),
    "claude-sonnet-5-5": (Decimal("2"), Decimal("10")),
    "claude-haiku-5-5": (Decimal("0.10"), Decimal("0.50")),
}


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: Decimal = Decimal("0")
    cost_source: str = "estimated"


@dataclass
class StructuredRequest:
    task: str
    system: str
    user: str
    schema: type[BaseModel]
    max_tokens: int = 8000


class ProviderError(Exception):
    def __init__(self, message: str, category: str = "provider_error", retryable: bool = False):
        super().__init__(message)
        self.category, self.retryable = category, retryable


class AIProvider(Protocol):
    name: str
    model: str
    mode: str  # LIVE | DEMO

    async def structured(self, req: StructuredRequest) -> tuple[BaseModel, Usage]: ...


def strict_json_schema(model: type[BaseModel]) -> dict:
    """Pydantic JSON schema tightened for schema-constrained decoding: every object closed and fully required."""
    schema = model.model_json_schema()

    def walk(node):
        if isinstance(node, dict):
            if node.get("type") == "object" and "properties" in node:
                node["additionalProperties"] = False
                node["required"] = list(node["properties"].keys())
            for k in ("title", "default", "maxLength", "minLength", "maxItems", "minimum", "maximum"):
                node.pop(k, None)
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(schema)
    return schema

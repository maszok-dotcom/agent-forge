"""Warstwa modelu: wywołanie Claude i przeliczenie kosztu na USD."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass
class LLMResult:
    content: list[Any]          # bloki odpowiedzi (przekazywane z powrotem bez zmian)
    stop_reason: str
    input_tokens: int
    output_tokens: int
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0


class LLM(Protocol):
    def create(self, *, model: str, system: str, messages: list, tools: list,
               effort: str) -> LLMResult: ...


def cost_usd(pricing: dict[str, tuple[float, float]], model: str, r: LLMResult) -> float:
    price_in, price_out = pricing[model]
    tokens_in = r.input_tokens + 1.25 * r.cache_write_tokens + 0.1 * r.cache_read_tokens
    return (tokens_in * price_in + r.output_tokens * price_out) / 1_000_000


class AnthropicLLM:
    """Claude przez oficjalne SDK. Adaptive thinking jest domyślny na Opus/Sonnet 5.5;
    głębokość myślenia sterujemy parametrem effort. Fallback po odmowie włączony
    po stronie serwera ("default")."""

    def __init__(self, max_tokens: int = 32000):
        self.max_tokens = max_tokens
        self._client = None

    @property
    def client(self):
        # klient tworzony przy pierwszym zadaniu, żeby panel startował nawet bez klucza
        if self._client is None:
            import anthropic

            self._client = anthropic.Anthropic()
        return self._client

    def create(self, *, model, system, messages, tools, effort) -> LLMResult:
        with self.client.beta.messages.stream(
            model=model,
            max_tokens=self.max_tokens,
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=messages,
            tools=tools,
            output_config={"effort": effort},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        ) as stream:
            msg = stream.get_final_message()
        u = msg.usage
        return LLMResult(
            content=list(msg.content),
            stop_reason=msg.stop_reason,
            input_tokens=u.input_tokens or 0,
            output_tokens=u.output_tokens or 0,
            cache_write_tokens=getattr(u, "cache_creation_input_tokens", 0) or 0,
            cache_read_tokens=getattr(u, "cache_read_input_tokens", 0) or 0,
        )

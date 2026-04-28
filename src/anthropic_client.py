"""Anthropic API wrapper — централизиран клиент с retry."""

from __future__ import annotations

from anthropic import Anthropic

from . import config


_client: Anthropic | None = None


def get_client() -> Anthropic:
    global _client
    if _client is None:
        if not config.ANTHROPIC_API_KEY:
            raise RuntimeError("ANTHROPIC_API_KEY не е зададен в .env")
        _client = Anthropic(api_key=config.ANTHROPIC_API_KEY)
    return _client


def complete(
    system: str,
    messages: list[dict],
    max_tokens: int = 4000,
    temperature: float = 0.3,
) -> str:
    """Извиква Anthropic API и връща текстовия отговор."""
    response = get_client().messages.create(
        model=config.ANTHROPIC_MODEL,
        system=system,
        messages=messages,
        max_tokens=max_tokens,
        temperature=temperature,
    )
    return "".join(block.text for block in response.content if hasattr(block, "text"))

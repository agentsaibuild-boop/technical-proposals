"""Anthropic API wrapper — централизиран клиент + JSON помощници.

SDK-то само прави retry на 429/5xx (max_retries=2 по подразбиране).
"""

from __future__ import annotations

import json
import re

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


_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)
_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")


def _escape_inner_quotes(text: str) -> str:
    """Ескейпва неескейпнати `"` вътре в JSON стрингове.

    Моделът често пише български кавички като „дума" — ASCII `"` в средата
    на стринг. Кавичка се счита за терминатор само ако следващият непразен
    символ е , : } ] или край на текста.
    """
    out: list[str] = []
    in_str = False
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if not in_str:
            if ch == '"':
                in_str = True
            out.append(ch)
        elif ch == "\\":
            out.append(ch)
            if i + 1 < n:
                out.append(text[i + 1])
                i += 1
        elif ch == '"':
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            terminator = False
            if j >= n or text[j] in ":}]":
                terminator = True
            elif text[j] == ",":
                # запетая след истински терминатор → следва нов ключ/стойност/обект
                k = j + 1
                while k < n and text[k] in " \t\r\n":
                    k += 1
                if k >= n or text[k] in '"{[-0123456789tfn':
                    terminator = True
            if terminator:
                in_str = False
                out.append(ch)
            else:
                out.append('\\"')
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _truncate_to_complete(text: str) -> str:
    """При отрязан (max_tokens) масив — реже до последния завършен обект."""
    last = text.rfind("}")
    if last == -1:
        return text
    return text[: last + 1] + "]"


def extract_json_array(text: str) -> list:
    """Извлича JSON масив от отговор на модела.

    Толерира code fences, текст около масива, неескейпнати вътрешни кавички,
    trailing запетаи и отрязан по max_tokens край.
    """
    fenced = _JSON_FENCE_RE.search(text)
    if fenced:
        text = fenced.group(1)
    start = text.find("[")
    if start == -1:
        raise ValueError(f"Няма JSON масив в отговора: {text[:200]!r}")
    end = text.rfind("]")
    candidate = text[start : end + 1] if end > start else text[start:]

    for attempt in (
        candidate,
        _escape_inner_quotes(candidate),
        _TRAILING_COMMA_RE.sub(r"\1", _escape_inner_quotes(candidate)),
        _truncate_to_complete(_escape_inner_quotes(candidate)),
    ):
        try:
            result = json.loads(attempt)
            if isinstance(result, list):
                return result
        except json.JSONDecodeError:
            continue
    raise ValueError(f"Непарсваем JSON масив: {candidate[:300]!r}")

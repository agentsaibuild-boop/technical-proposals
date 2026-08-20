"""Model API wrapper with budget enforcement, usage tracking, and JSON repair."""

from __future__ import annotations

import json
import logging
import re
from typing import Any

from . import config

log = logging.getLogger(__name__)

_client: Any | None = None

# Accumulated usage for the process session.
usage = {"calls": 0, "input_tokens": 0, "output_tokens": 0}

# Per-role usage for cost breakdowns.
usage_by_role: dict[str, dict] = {}

# Persistable metadata from the most recent provider response.
last_meta: dict = {
    "stop_reason": None,
    "request_id": None,
    "truncated": False,
    "model": None,
    "input_tokens": None,
    "output_tokens": None,
}


class BudgetExceededError(RuntimeError):
    """Raised before a request would exceed the configured budget."""


# Input/output USD-per-MTok pricing by model family.
MODEL_PRICES = {
    "haiku": (1.0, 5.0),
    "sonnet": (3.0, 15.0),
    "opus": (5.0, 25.0),
}


def _prices_for(model: str) -> tuple[float, float]:
    low = (model or "").lower()
    for family, prices in MODEL_PRICES.items():
        if family in low:
            return prices
    return (config.PRICE_INPUT_PER_MTOK, config.PRICE_OUTPUT_PER_MTOK)


def resolve_model(role: str) -> str:
    """Resolve the configured model for a workload role."""
    if config.OPENROUTER_API_KEY:
        if role == "reviewer":
            return config.OPENROUTER_REVIEWER_MODEL
        return config.OPENROUTER_MODEL
    if role == "reviewer":
        return config.REVIEWER_MODEL
    return config.ANTHROPIC_MODEL


def _record_usage(role: str, model: str, in_tok: int, out_tok: int) -> None:
    usage["calls"] += 1
    usage["input_tokens"] += in_tok
    usage["output_tokens"] += out_tok
    entry = usage_by_role.setdefault(
        role, {"calls": 0, "input_tokens": 0, "output_tokens": 0, "model": model}
    )
    entry["calls"] += 1
    entry["input_tokens"] += in_tok
    entry["output_tokens"] += out_tok
    entry["model"] = model


def estimated_cost() -> float:
    """Estimate accumulated cost in USD using per-role model prices."""
    if usage_by_role:
        total = 0.0
        for entry in usage_by_role.values():
            p_in, p_out = _prices_for(entry.get("model", ""))
            total += (entry["input_tokens"] / 1_000_000 * p_in
                      + entry["output_tokens"] / 1_000_000 * p_out)
        return total
    return (
        usage["input_tokens"] / 1_000_000 * config.PRICE_INPUT_PER_MTOK
        + usage["output_tokens"] / 1_000_000 * config.PRICE_OUTPUT_PER_MTOK
    )


def cost_breakdown() -> dict[str, float]:
    """Return estimated USD cost grouped by workload role."""
    out: dict[str, float] = {}
    for role, entry in usage_by_role.items():
        p_in, p_out = _prices_for(entry.get("model", ""))
        out[role] = (entry["input_tokens"] / 1_000_000 * p_in
                     + entry["output_tokens"] / 1_000_000 * p_out)
    return out


def get_client() -> Any:
    global _client
    if _client is None:
        if not config.ANTHROPIC_API_KEY:
            raise RuntimeError("ANTHROPIC_API_KEY не е зададен в .env")
        from anthropic import Anthropic

        _client = Anthropic(api_key=config.ANTHROPIC_API_KEY)
    return _client


def worst_case_call_cost(
    system: str,
    messages: list[dict],
    max_tokens: int,
    model: str | None = None,
) -> float:
    """Return a conservative upper-bound cost for one request in USD."""
    input_chars = len(system) + sum(len(str(m.get("content", ""))) for m in messages)
    est_input_tokens = input_chars / 2
    input_price, output_price = (
        _prices_for(model)
        if model
        else (config.PRICE_INPUT_PER_MTOK, config.PRICE_OUTPUT_PER_MTOK)
    )
    return (
        est_input_tokens / 1_000_000 * input_price
        + max_tokens / 1_000_000 * output_price
    )


def _reserve_budget(
    system: str, messages: list[dict], max_tokens: int, model: str
) -> None:
    """Reject a paid request whose worst case would exceed the session cap."""
    cost = estimated_cost()
    reserve = worst_case_call_cost(system, messages, max_tokens, model=model)
    if cost + reserve > config.MAX_BUDGET_USD:
        raise BudgetExceededError(
            f"Бюджетен лимит: изразходвани ~${cost:.2f}, следващата заявка може "
            f"да струва до ~${reserve:.2f}, а лимитът е ${config.MAX_BUDGET_USD:.2f}. "
            "Увеличи MAX_BUDGET_USD в .env, за да продължиш."
        )


def complete(
    system: str,
    messages: list[dict],
    max_tokens: int = 4000,
    temperature: float = 0.3,
    role: str = "general",
) -> str:
    """Run one model request after reserving its worst-case budget."""
    if config.SIMULATION_MODE:
        from . import simulator

        _record_usage(role, "simulation", 0, 0)
        last_meta["stop_reason"] = "end_turn"
        last_meta["request_id"] = "simulated"
        last_meta["truncated"] = False
        last_meta["model"] = "simulation"
        last_meta["input_tokens"] = 0
        last_meta["output_tokens"] = 0
        return simulator.simulate(system, messages, max_tokens)

    if config.OPENROUTER_API_KEY:
        return _complete_openrouter(system, messages, max_tokens, temperature,
                                    role)

    model = resolve_model(role)
    _reserve_budget(system, messages, max_tokens, model)

    response = get_client().messages.create(
        model=model,
        system=system,
        messages=messages,
        max_tokens=max_tokens,
        temperature=temperature,
    )

    _record_usage(role, model, response.usage.input_tokens,
                  response.usage.output_tokens)
    last_meta["stop_reason"] = response.stop_reason
    last_meta["request_id"] = getattr(response, "_request_id", None)
    last_meta["truncated"] = response.stop_reason == "max_tokens"
    last_meta["model"] = model
    last_meta["input_tokens"] = response.usage.input_tokens
    last_meta["output_tokens"] = response.usage.output_tokens
    if last_meta["truncated"]:
        log.warning(
            "Отговорът е отрязан по max_tokens=%d (request %s)",
            max_tokens,
            last_meta["request_id"],
        )

    return "".join(block.text for block in response.content if hasattr(block, "text"))


# ---------------------------------------------------------------------------
# OpenRouter uses an OpenAI-compatible protocol and can access free models.
# ---------------------------------------------------------------------------


def _complete_openrouter(
    system: str, messages: list[dict], max_tokens: int, temperature: float,
    role: str = "general",
) -> str:
    """Send a request through OpenRouter with equivalent budget checks."""
    import httpx

    model = resolve_model(role)
    if not model.endswith(":free"):
        _reserve_budget(system, messages, max_tokens, model)

    payload = {
        "model": model,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "messages": [{"role": "system", "content": system}]
        + [{"role": m["role"], "content": str(m["content"])} for m in messages],
    }
    response = httpx.post(
        "https://openrouter.ai/api/v1/chat/completions",
        headers={
            "Authorization": f"Bearer {config.OPENROUTER_API_KEY}",
            "Content-Type": "application/json",
        },
        json=payload,
        timeout=600,
    )
    if response.status_code != 200:
        raise RuntimeError(
            f"OpenRouter грешка {response.status_code}: {response.text[:300]}"
        )
    data = response.json()
    if "error" in data:
        raise RuntimeError(f"OpenRouter грешка: {str(data['error'])[:300]}")

    choice = data["choices"][0]
    u = data.get("usage") or {}
    _record_usage(role, model, int(u.get("prompt_tokens", 0)),
                  int(u.get("completion_tokens", 0)))
    last_meta["stop_reason"] = choice.get("finish_reason")
    last_meta["request_id"] = data.get("id")
    last_meta["truncated"] = choice.get("finish_reason") == "length"
    last_meta["model"] = model
    last_meta["input_tokens"] = int(u.get("prompt_tokens", 0))
    last_meta["output_tokens"] = int(u.get("completion_tokens", 0))
    if last_meta["truncated"]:
        log.warning("OpenRouter отговорът е отрязан по max_tokens=%d", max_tokens)
    return choice["message"]["content"] or ""


# ---------------------------------------------------------------------------
# JSON helpers
# ---------------------------------------------------------------------------

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)
_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")


def _escape_inner_quotes(text: str) -> str:
    """Escape unescaped double quotes inside JSON strings.

    A quote terminates a string only when followed by a structural delimiter,
    or by a comma that begins the next key or value.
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
    """Trim a truncated array to its last complete object."""
    last = text.rfind("}")
    if last == -1:
        return text
    return text[: last + 1] + "]"


def _json_array_candidate(text: str, start: int) -> str:
    """Return one array without mistaking a bracket inside a string for its end."""
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(text)):
        char = text[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    return text[start:]


def extract_json_array_ex(text: str) -> tuple[list, str]:
    """Extract a JSON array and report the repair method used.

    Methods are ``clean``, ``escaped``, ``trailing``, and ``truncated``.
    A truncated result is explicitly incomplete.
    """
    fenced = _JSON_FENCE_RE.search(text)
    if fenced:
        text = fenced.group(1)
    start = text.find("[")
    if start == -1:
        raise ValueError(f"Няма JSON масив в отговора: {text[:200]!r}")
    candidate = _json_array_candidate(text, start)

    attempts = [
        ("clean", candidate),
        ("escaped", _escape_inner_quotes(candidate)),
        ("trailing", _TRAILING_COMMA_RE.sub(r"\1", _escape_inner_quotes(candidate))),
        ("truncated", _truncate_to_complete(_escape_inner_quotes(candidate))),
    ]
    for method, attempt in attempts:
        try:
            result = json.loads(attempt)
            if isinstance(result, list):
                return result, method
        except json.JSONDecodeError:
            continue
    raise ValueError(f"Непарсваем JSON масив: {candidate[:300]!r}")


def extract_json_array(text: str) -> list:
    """Extract a JSON array from a model response."""
    result, _ = extract_json_array_ex(text)
    return result


def extract_json_object(text: str) -> dict:
    """Extract a JSON object using the same repair layers as arrays."""
    fenced = _JSON_FENCE_RE.search(text)
    if fenced:
        text = fenced.group(1)
    start = text.find("{")
    if start == -1:
        raise ValueError(f"Няма JSON обект в отговора: {text[:200]!r}")
    end = text.rfind("}")
    candidate = text[start : end + 1] if end > start else text[start:]

    attempts = [
        candidate,
        _escape_inner_quotes(candidate),
        _TRAILING_COMMA_RE.sub(r"\1", _escape_inner_quotes(candidate)),
    ]
    for attempt in attempts:
        try:
            result = json.loads(attempt)
            if isinstance(result, dict):
                return result
        except json.JSONDecodeError:
            continue
    raise ValueError(f"Непарсваем JSON обект: {candidate[:300]!r}")

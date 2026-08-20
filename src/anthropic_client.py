"""Anthropic API wrapper — клиент с бюджетен лимит, usage tracking и JSON помощници.

SDK-то само прави retry на 429/5xx (max_retries=2 по подразбиране).
"""

from __future__ import annotations

import json
import logging
import re

from anthropic import Anthropic

from . import config

log = logging.getLogger(__name__)

_client: Anthropic | None = None

# Натрупан usage за процеса (сесията)
usage = {
    "calls": 0,
    "input_tokens": 0,
    "output_tokens": 0,
    "cache_write_tokens": 0,
    "cache_read_tokens": 0,
}

# Множители спрямо цената на входен токен при prompt caching:
# записът в кеша е по-скъп еднократно, четенето — десет пъти по-евтино.
CACHE_WRITE_MULTIPLIER = 1.25
CACHE_READ_MULTIPLIER = 0.1

# Usage по роли — за breakdown на разходите (планер/писар/одитор/...)
usage_by_role: dict[str, dict] = {}

# Метаданни от последния отговор (stop_reason, request id)
last_meta: dict = {"stop_reason": None, "request_id": None, "truncated": False}


class BudgetExceededError(RuntimeError):
    """Достигнат е MAX_BUDGET_USD — по-нататъшни API заявки са спрени."""


# Цени USD/MTok (input, output) по семейство модели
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
    """Моделът за дадена роля (reviewer → Haiku; останалите → основния)."""
    if config.OPENROUTER_API_KEY:
        if role == "reviewer":
            return config.OPENROUTER_REVIEWER_MODEL
        return config.OPENROUTER_MODEL
    if role == "reviewer":
        return config.REVIEWER_MODEL
    return config.ANTHROPIC_MODEL


def _record_usage(role: str, model: str, in_tok: int, out_tok: int,
                  cache_write: int = 0, cache_read: int = 0) -> None:
    """Записва разхода. Кешираните токени се броят ОТДЕЛНО.

    API-то НЕ ги включва в `input_tokens` — ако не се записват тук, целият
    кеширан префикс изчезва от сметката и разходът се показва по-нисък,
    отколкото е (при запис) или по-висок (при четене).
    """
    usage["calls"] += 1
    usage["input_tokens"] += in_tok
    usage["output_tokens"] += out_tok
    usage["cache_write_tokens"] += cache_write
    usage["cache_read_tokens"] += cache_read
    entry = usage_by_role.setdefault(
        role,
        {"calls": 0, "input_tokens": 0, "output_tokens": 0,
         "cache_write_tokens": 0, "cache_read_tokens": 0, "model": model},
    )
    entry["calls"] += 1
    entry["input_tokens"] += in_tok
    entry["output_tokens"] += out_tok
    entry["cache_write_tokens"] = entry.get("cache_write_tokens", 0) + cache_write
    entry["cache_read_tokens"] = entry.get("cache_read_tokens", 0) + cache_read
    entry["model"] = model


def _entry_cost(entry: dict) -> float:
    p_in, p_out = _prices_for(entry.get("model", ""))
    return (
        entry.get("input_tokens", 0) / 1_000_000 * p_in
        + entry.get("output_tokens", 0) / 1_000_000 * p_out
        + entry.get("cache_write_tokens", 0) / 1_000_000 * p_in * CACHE_WRITE_MULTIPLIER
        + entry.get("cache_read_tokens", 0) / 1_000_000 * p_in * CACHE_READ_MULTIPLIER
    )


def estimated_cost() -> float:
    """Приблизителна цена (USD) — по роли, с цените на съответния модел."""
    if usage_by_role:
        return sum(_entry_cost(entry) for entry in usage_by_role.values())
    return _entry_cost({**usage, "model": config.ANTHROPIC_MODEL})


def cost_breakdown() -> dict[str, float]:
    """{роля: USD} за показване в UI."""
    return {role: _entry_cost(entry) for role, entry in usage_by_role.items()}


def cache_stats() -> dict[str, float]:
    """Дял на кеширания вход — доказателството, че кешът работи.

    Ако `read` е нула при повтарящ се префикс, някъде в началото на заявката
    се променя байт (дата, брояч, подредба от речник) и кешът се обезсилва
    мълчаливо — заявките просто струват десет пъти повече.
    """
    read = usage["cache_read_tokens"]
    write = usage["cache_write_tokens"]
    fresh = usage["input_tokens"]
    total = read + write + fresh
    return {
        "read_tokens": read,
        "write_tokens": write,
        "uncached_tokens": fresh,
        "read_share": (read / total) if total else 0.0,
    }


def get_client() -> Anthropic:
    global _client
    if _client is None:
        if not config.ANTHROPIC_API_KEY:
            raise RuntimeError("ANTHROPIC_API_KEY не е зададен в .env")
        _client = Anthropic(api_key=config.ANTHROPIC_API_KEY)
    return _client


def worst_case_call_cost(system: str, messages: list[dict], max_tokens: int,
                         cached_chars: int = 0) -> float:
    """Консервативна горна оценка на цената на ЕДНА заявка (USD).

    Вход: ~2 символа/токен за кирилица (консервативно); изход: пълният
    max_tokens. Така лимитът е истински таван — една голяма заявка не може
    да го надхвърли, защото се резервира предварително.

    Args:
        cached_chars: колко от входа се очаква да дойде от кеша. Без това
            резервът за писар с кеширан образец е ~10 пъти по-голям от
            реалната цена и бюджетният таван спира писането на средата на
            рън, който всъщност е евтин.
    """
    input_chars = len(system) + sum(len(str(m.get("content", ""))) for m in messages)
    cached = max(0, min(cached_chars, input_chars))
    fresh_tokens = (input_chars - cached) / 2
    cached_tokens = cached / 2
    return (
        fresh_tokens / 1_000_000 * config.PRICE_INPUT_PER_MTOK
        # първото извикване ПИШЕ кеша (по-скъпо), следващите четат — резервът
        # ползва по-скъпия случай
        + cached_tokens / 1_000_000 * config.PRICE_INPUT_PER_MTOK
        * CACHE_WRITE_MULTIPLIER
        + max_tokens / 1_000_000 * config.PRICE_OUTPUT_PER_MTOK
    )


def complete(
    system: str,
    messages: list[dict],
    max_tokens: int = 4000,
    temperature: float = 0.3,
    role: str = "general",
    cache_prefix: str | None = None,
    stream: bool = False,
) -> str:
    """Извиква AI и връща текстовия отговор.

    Args:
        role: определя модела ("reviewer" → Haiku; останалите → основния)
            и групира разходите за breakdown-а.
        cache_prefix: стабилната част на system промпта. Подава се като
            отделен блок с `cache_control` и се препрочита от кеша при всяка
            следваща заявка със същия префикс — ~10% от цената. Всичко
            променливо (източници, конкретен раздел) ТРЯБВА да е след него,
            иначе кешът се обезсилва при всяко извикване.
        stream: за големи заявки — избягва изтичане на времето и повторното
            плащане на заявка, която сървърът вече е изпълнил.

    Raises:
        BudgetExceededError: ако натрупаната цена + консервативната цена на
            тази заявка би надхвърлила MAX_BUDGET_USD (проверка ПРЕДИ заявката,
            с резерв — лимитът не може да бъде надхвърлен)
    """
    system_text = (cache_prefix or "") + system

    if config.SIMULATION_MODE:
        from . import simulator

        _record_usage(role, "simulation", 0, 0)
        last_meta["stop_reason"] = "end_turn"
        last_meta["request_id"] = "simulated"
        last_meta["truncated"] = False
        return simulator.simulate(system_text, messages, max_tokens)

    if config.OPENROUTER_API_KEY:
        # OpenRouter няма съвместим механизъм за кеширане — префиксът просто
        # се долепя и се плаща всеки път
        return _complete_openrouter(system_text, messages, max_tokens, temperature,
                                    role)

    model = resolve_model(role)
    cost = estimated_cost()
    reserve = worst_case_call_cost(
        system_text, messages, max_tokens, cached_chars=len(cache_prefix or "")
    )
    if cost + reserve > config.MAX_BUDGET_USD:
        raise BudgetExceededError(
            f"Бюджетен лимит: изразходвани ~${cost:.2f}, следващата заявка може "
            f"да струва до ~${reserve:.2f}, а лимитът е ${config.MAX_BUDGET_USD:.2f}. "
            "Увеличи MAX_BUDGET_USD в .env, за да продължиш."
        )

    if cache_prefix:
        # редът е задължителен: кешираният блок е ПРЪВ и байт-стабилен
        system_param = [
            {"type": "text", "text": cache_prefix,
             "cache_control": {"type": "ephemeral", "ttl": "1h"}},
            {"type": "text", "text": system},
        ]
    else:
        system_param = system

    request = {
        "model": model,
        "system": system_param,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    if stream:
        with get_client().messages.stream(**request) as stream_obj:
            response = stream_obj.get_final_message()
    else:
        response = get_client().messages.create(**request)

    _record_usage(
        role, model,
        response.usage.input_tokens,
        response.usage.output_tokens,
        cache_write=getattr(response.usage, "cache_creation_input_tokens", 0) or 0,
        cache_read=getattr(response.usage, "cache_read_input_tokens", 0) or 0,
    )
    last_meta["stop_reason"] = response.stop_reason
    last_meta["request_id"] = getattr(response, "_request_id", None)
    last_meta["truncated"] = response.stop_reason == "max_tokens"
    if last_meta["truncated"]:
        log.warning(
            "Отговорът е отрязан по max_tokens=%d (request %s)",
            max_tokens,
            last_meta["request_id"],
        )

    return "".join(block.text for block in response.content if hasattr(block, "text"))


# ---------------------------------------------------------------------------
# OpenRouter (OpenAI-съвместим протокол; вкл. безплатни модели)
# ---------------------------------------------------------------------------


def _complete_openrouter(
    system: str, messages: list[dict], max_tokens: int, temperature: float,
    role: str = "general",
) -> str:
    """Изпраща заявката през openrouter.ai вместо Anthropic API.

    За ПЛАТЕНИ модели (без ':free') бюджетният лимит важи както при
    Anthropic — цената се оценява по конфигурираните тарифи (точни за
    Claude Sonnet; приблизителни за други модели). Безплатните модели
    не се ограничават.
    """
    import httpx

    model = resolve_model(role)
    if not model.endswith(":free"):
        cost = estimated_cost()
        reserve = worst_case_call_cost(system, messages, max_tokens)
        if cost + reserve > config.MAX_BUDGET_USD:
            raise BudgetExceededError(
                f"Бюджетен лимит (OpenRouter): изразходвани ~${cost:.2f}, "
                f"следващата заявка може да струва до ~${reserve:.2f}, лимитът "
                f"е ${config.MAX_BUDGET_USD:.2f}. Увеличи MAX_BUDGET_USD в .env."
            )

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
    if last_meta["truncated"]:
        log.warning("OpenRouter отговорът е отрязан по max_tokens=%d", max_tokens)
    return choice["message"]["content"] or ""


# ---------------------------------------------------------------------------
# JSON помощници
# ---------------------------------------------------------------------------

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)
_TRAILING_COMMA_RE = re.compile(r",\s*([}\]])")


def _escape_inner_quotes(text: str) -> str:
    """Ескейпва неескейпнати `"` вътре в JSON стрингове.

    Моделът често пише български кавички като „дума" — ASCII `"` в средата
    на стринг. Кавичка се счита за терминатор само ако следващият непразен
    символ е : } ] — или запетая, следвана от начало на нов ключ/стойност.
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
    """При отрязан (max_tokens) масив — реже до последния завършен обект."""
    last = text.rfind("}")
    if last == -1:
        return text
    return text[: last + 1] + "]"


def extract_json_array_ex(text: str) -> tuple[list, str]:
    """Извлича JSON масив + метод на извличане.

    Методи: "clean" (директно), "escaped" (поправени кавички),
    "trailing" (+ премахнати висящи запетаи), "truncated" (отрязан масив,
    зарязан до последния завършен обект — НЕПЪЛЕН резултат).
    """
    fenced = _JSON_FENCE_RE.search(text)
    if fenced:
        text = fenced.group(1)
    start = text.find("[")
    if start == -1:
        raise ValueError(f"Няма JSON масив в отговора: {text[:200]!r}")
    end = text.rfind("]")
    candidate = text[start : end + 1] if end > start else text[start:]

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
    """Извлича JSON масив от отговор на модела (виж extract_json_array_ex)."""
    result, _ = extract_json_array_ex(text)
    return result


def extract_json_object(text: str) -> dict:
    """Извлича JSON обект от отговор на модела (същите ремонтни слоеве)."""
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

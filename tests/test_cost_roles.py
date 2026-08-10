# -*- coding: utf-8 -*-
"""Тестове за оптимизацията на разходите: модели по роли, отчитане по роли,
кръпкови ревизии (без API — всичко е мокнато)."""

import pytest

from src import anthropic_client, config
from src.proposal_writer import (
    WrittenSection,
    apply_patches,
    revise_with_patches,
)
from src.section_planner import Section


@pytest.fixture(autouse=True)
def _clean_usage():
    """Изолация: нулира броячите преди и след всеки тест."""
    saved = dict(anthropic_client.usage)
    anthropic_client.usage.update(calls=0, input_tokens=0, output_tokens=0)
    anthropic_client.usage_by_role.clear()
    yield
    anthropic_client.usage.update(saved)
    anthropic_client.usage_by_role.clear()


# ---------------------------------------------------------------------------
# resolve_model — роля → модел
# ---------------------------------------------------------------------------


def test_reviewer_gets_haiku_on_openrouter(monkeypatch):
    monkeypatch.setattr(config, "OPENROUTER_API_KEY", "sk-or-test")
    monkeypatch.setattr(config, "OPENROUTER_MODEL", "anthropic/claude-sonnet-4.5")
    monkeypatch.setattr(
        config, "OPENROUTER_REVIEWER_MODEL", "anthropic/claude-haiku-4.5"
    )
    assert anthropic_client.resolve_model("reviewer") == "anthropic/claude-haiku-4.5"
    assert anthropic_client.resolve_model("writer") == "anthropic/claude-sonnet-4.5"
    assert anthropic_client.resolve_model("planner") == "anthropic/claude-sonnet-4.5"
    assert anthropic_client.resolve_model("general") == "anthropic/claude-sonnet-4.5"


def test_reviewer_gets_haiku_direct_anthropic(monkeypatch):
    monkeypatch.setattr(config, "OPENROUTER_API_KEY", "")
    monkeypatch.setattr(config, "ANTHROPIC_MODEL", "claude-sonnet-4-5")
    monkeypatch.setattr(config, "REVIEWER_MODEL", "claude-haiku-4-5")
    assert anthropic_client.resolve_model("reviewer") == "claude-haiku-4-5"
    assert anthropic_client.resolve_model("writer") == "claude-sonnet-4-5"


# ---------------------------------------------------------------------------
# Цени по роли
# ---------------------------------------------------------------------------


def test_prices_for_matches_family():
    assert anthropic_client._prices_for("anthropic/claude-haiku-4.5") == (1.0, 5.0)
    assert anthropic_client._prices_for("claude-sonnet-4-5") == (3.0, 15.0)
    assert anthropic_client._prices_for("claude-opus-4") == (5.0, 25.0)
    # непознат модел → цените по подразбиране от config
    assert anthropic_client._prices_for("mistral-large") == (
        config.PRICE_INPUT_PER_MTOK,
        config.PRICE_OUTPUT_PER_MTOK,
    )


def test_per_role_cost_uses_each_models_prices():
    # 1M input + 1M output на писар (Sonnet) и на проверител (Haiku)
    anthropic_client._record_usage("writer", "claude-sonnet-4-5",
                                   1_000_000, 1_000_000)
    anthropic_client._record_usage("reviewer", "anthropic/claude-haiku-4.5",
                                   1_000_000, 1_000_000)
    breakdown = anthropic_client.cost_breakdown()
    assert breakdown["writer"] == pytest.approx(3.0 + 15.0)
    assert breakdown["reviewer"] == pytest.approx(1.0 + 5.0)
    assert anthropic_client.estimated_cost() == pytest.approx(24.0)
    assert anthropic_client.usage["calls"] == 2


def test_estimated_cost_fallback_without_roles():
    # без записи по роли — старото поведение (цени от config)
    anthropic_client.usage.update(input_tokens=1_000_000, output_tokens=0)
    assert anthropic_client.estimated_cost() == pytest.approx(
        config.PRICE_INPUT_PER_MTOK
    )


# ---------------------------------------------------------------------------
# Кръпкови ревизии
# ---------------------------------------------------------------------------


def _written(text: str) -> WrittenSection:
    section = Section(index=1, title="Тест", brief="тест", target_pages=1.0)
    return WrittenSection(section=section, text=text,
                          sources_used=[], placeholder_count=0)


def test_apply_patches_exact_replace():
    text = "Срокът е 90 дни. Ще се ползва добра практика."
    patched, result = apply_patches(text, [
        {"quote": "Срокът е 90 дни.",
         "replacement": "Срокът е 120 дни [източник: график.pdf, стр. 3]."},
    ])
    assert "120 дни [източник: график.pdf, стр. 3]" in patched
    assert "90 дни" not in patched
    assert result.applied == 1 and not result.failed_quotes


def test_apply_patches_reports_missing_quote():
    patched, result = apply_patches("Няма такъв текст.", [
        {"quote": "несъществуващ цитат", "replacement": "х"},
    ])
    assert patched == "Няма такъв текст."
    assert result.applied == 0
    assert result.failed_quotes == ["несъществуващ цитат"]


def test_revise_with_patches_success(monkeypatch):
    written = _written("Срокът е 90 дни. Общи практики.")
    monkeypatch.setattr(
        anthropic_client, "complete",
        lambda **kw: '[{"quote": "Срокът е 90 дни.", '
                     '"replacement": "Срокът е [ИЗИСКВА ПРОВЕРКА]."}]',
    )
    revised = revise_with_patches(written, {}, "- забележка")
    assert revised is not None
    assert config.CITATION_PLACEHOLDER in revised.text
    assert revised.placeholder_count == 1
    assert "Общи практики." in revised.text  # останалото е непипнато


def test_revise_with_patches_fallback_on_bad_json(monkeypatch):
    monkeypatch.setattr(
        anthropic_client, "complete", lambda **kw: "не е JSON изобщо"
    )
    assert revise_with_patches(_written("Текст."), {}, "- x") is None


def test_revise_with_patches_fallback_on_missing_quote(monkeypatch):
    monkeypatch.setattr(
        anthropic_client, "complete",
        lambda **kw: '[{"quote": "няма ме в текста", "replacement": "х"}]',
    )
    assert revise_with_patches(_written("Друг текст."), {}, "- x") is None


def test_revise_with_patches_fallback_on_empty_patches(monkeypatch):
    monkeypatch.setattr(anthropic_client, "complete", lambda **kw: "[]")
    assert revise_with_patches(_written("Текст."), {}, "- x") is None


def test_revise_with_patches_passes_writer_role(monkeypatch):
    seen = {}

    def fake_complete(**kw):
        seen.update(kw)
        return '[{"quote": "А", "replacement": "Б"}]'

    monkeypatch.setattr(anthropic_client, "complete", fake_complete)
    revise_with_patches(_written("А"), {}, "- x")
    assert seen.get("role") == "writer"

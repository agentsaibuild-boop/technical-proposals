"""Тестове за Tier 1 поправките след професионалното ревю:

1. Цитат без страница към източник СЪС страници не минава валидация
2. Чист експорт: блокиран при неверифицирани раздели; цитатите се премахват
3. Бюджет: резерв преди заявката — лимитът не може да бъде надхвърлен
"""

import pytest

from src import config
from src.anthropic_client import worst_case_call_cost
from src.chat_handler import SectionReport, export
from src.citation_checker import (
    CitationIssue,
    sanitize_citations,
    validate_citations,
)
from src.export_docx import UnverifiedExportError, strip_citations
from src.proposal_writer import WrittenSection
from src.rag_retriever import RetrievedChunk
from src.section_planner import Section


def _retrieved():
    return {
        "offers": [
            RetrievedChunk(text="Полагане 120 м²/ден.",
                           source="Оферта.pdf", page=15, score=0.8),
        ],
        "tender": [
            RetrievedChunk(text="Срок 180 дни.",
                           source="Спецификация.docx", page=None, score=0.9),
        ],
    }


# --- 1. Цитат без страница към paged източник ------------------------------


def test_pageless_citation_to_paged_source_flagged():
    text = "Производителност 120 м²/ден [източник: Оферта.pdf]."
    issues = validate_citations(text, _retrieved())
    assert len(issues) == 1
    assert "без страница" in issues[0].reason


def test_pageless_citation_to_paged_source_sanitized():
    text = "Производителност 120 м²/ден [източник: Оферта.pdf]."
    clean, replaced = sanitize_citations(text, _retrieved())
    assert replaced == 1
    assert config.CITATION_PLACEHOLDER in clean


def test_pageless_citation_to_docx_source_still_ok():
    text = "Срокът е 180 дни [източник: Спецификация.docx]."
    assert validate_citations(text, _retrieved()) == []
    _, replaced = sanitize_citations(text, _retrieved())
    assert replaced == 0


# --- 2. Експортни режими ----------------------------------------------------


def _report(verified: bool, index: int = 1) -> SectionReport:
    written = WrittenSection(
        section=Section(index=index, title=f"Раздел {index}", brief="",
                        target_pages=1),
        text=("Факт със знак [източник: Оферта.pdf, стр. 15]. "
              f"Празнина {config.CITATION_PLACEHOLDER}."),
        sources_used=["Оферта.pdf"],
        placeholder_count=1,
    )
    issues = [] if verified else [CitationIssue(quote="х", reason="тест")]
    return SectionReport(written=written, issues=issues)


def test_strip_citations_removes_tags_keeps_placeholder():
    text = "Факт [източник: Оферта.pdf, стр. 15]. Друго [ИЗИСКВА ПРОВЕРКА]."
    out = strip_citations(text)
    assert "[източник:" not in out
    assert "[ИЗИСКВА ПРОВЕРКА]" in out
    assert "Факт." in out  # интервалът пред точката е почистен


def test_unverified_clean_export_warns_but_does_not_block(tmp_path, monkeypatch):
    """По подразбиране гейтът предупреждава — решението е на човека."""
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(config, "PROCESSED_DIR", tmp_path)
    monkeypatch.setattr(config, "STRICT_EXPORT_GATE", False)
    path, warnings = export([_report(verified=False)], mode="clean")
    assert path.exists()
    assert any("неверифицирани" in w for w in warnings)


def test_strict_gate_still_blocks_when_enabled(tmp_path, monkeypatch):
    """Гейтът е запазен и се включва обратно per клиент."""
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(config, "PROCESSED_DIR", tmp_path)
    monkeypatch.setattr(config, "STRICT_EXPORT_GATE", True)
    with pytest.raises(UnverifiedExportError):
        export([_report(verified=False)], mode="clean")


@pytest.mark.parametrize("strict", [False, True])
def test_clean_export_allowed_with_explicit_approval(tmp_path, monkeypatch, strict):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(config, "PROCESSED_DIR", tmp_path)
    monkeypatch.setattr(config, "STRICT_EXPORT_GATE", strict)
    path, warnings = export([_report(verified=False)], mode="clean",
                            approved_despite_issues=True)
    assert path.exists()
    assert "chista" in path.name
    assert warnings == []


@pytest.mark.parametrize("strict", [False, True])
def test_clean_export_clean_when_all_verified(tmp_path, monkeypatch, strict):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(config, "PROCESSED_DIR", tmp_path)
    monkeypatch.setattr(config, "STRICT_EXPORT_GATE", strict)
    path, warnings = export([_report(verified=True)], mode="clean")
    assert path.exists()
    assert warnings == []


@pytest.mark.parametrize("strict", [False, True])
def test_draft_export_always_allowed(tmp_path, monkeypatch, strict):
    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(config, "PROCESSED_DIR", tmp_path)
    monkeypatch.setattr(config, "STRICT_EXPORT_GATE", strict)
    path, _ = export([_report(verified=False)], mode="draft")
    assert path.exists()
    assert "rabotna" in path.name


def test_clean_docx_contains_no_citation_tags(tmp_path, monkeypatch):
    import docx

    monkeypatch.setattr(config, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(config, "PROCESSED_DIR", tmp_path)
    path, _ = export([_report(verified=True)], mode="clean")
    full_text = "\n".join(p.text for p in docx.Document(str(path)).paragraphs)
    assert "[източник:" not in full_text
    assert "[ИЗИСКВА ПРОВЕРКА]" in full_text


# --- 3. Бюджетен резерв -----------------------------------------------------


def test_worst_case_cost_scales_with_input_and_output():
    small = worst_case_call_cost("s", [{"role": "user", "content": "x"}], 100)
    big = worst_case_call_cost("s" * 100_000,
                               [{"role": "user", "content": "x" * 100_000}],
                               8000)
    assert big > small
    # 200k символа вход ≈ 100k токена ≈ $0.30 + 8k изход ≈ $0.12
    assert 0.3 < big < 1.0


def test_budget_reserve_blocks_call_that_could_overshoot(monkeypatch):
    from src import anthropic_client

    monkeypatch.setattr(config, "MAX_BUDGET_USD", 0.05)
    monkeypatch.setitem(anthropic_client.usage, "input_tokens", 0)
    monkeypatch.setitem(anthropic_client.usage, "output_tokens", 0)
    # голяма заявка: резервът сам по себе си надхвърля лимита → отказ ПРЕДИ call
    with pytest.raises(anthropic_client.BudgetExceededError):
        anthropic_client.complete(
            system="s" * 200_000,
            messages=[{"role": "user", "content": "въпрос"}],
            max_tokens=8000,
        )

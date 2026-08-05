"""Тестове за детерминираната валидация на цитати — anti-халюцинация ядрото.

Възпроизвежда атаките от външното ревю: измислен източник, измислена
страница, счупен reviewer. Всички трябва да са fail-closed.
"""

from src import config
from src.citation_checker import (
    sanitize_citations,
    validate_citations,
)
from src.rag_retriever import RetrievedChunk


def _retrieved():
    return {
        "offers": [
            RetrievedChunk(
                text="Полагане на асфалтобетон 120 м²/ден.",
                source="2024_Оферта_А.pdf",
                page=15,
                score=0.8,
            ),
            RetrievedChunk(
                text="Уплътняване с валяк 10 т.",
                source="2024_Оферта_А.pdf",
                page=16,
                score=0.7,
            ),
        ],
        "tender": [
            RetrievedChunk(
                text="Срок за изпълнение 180 дни.",
                source="Тръжна_документация.docx",
                page=None,  # DOCX — без страници
                score=0.9,
            ),
        ],
    }


def test_valid_citation_passes():
    text = "Производителността е 120 м²/ден [източник: 2024_Оферта_А.pdf, стр. 15]."
    assert validate_citations(text, _retrieved()) == []


def test_invented_source_is_rejected():
    # Сценарият от ревюто: „Производителността е 150 m²/ден [източник: invented.pdf, стр. 999]“
    text = "Производителността е 150 м²/ден [източник: invented.pdf, стр. 999]."
    issues = validate_citations(text, _retrieved())
    assert len(issues) == 1
    assert "измислен" in issues[0].reason


def test_invented_page_is_rejected():
    text = "Уплътняване с валяк [източник: 2024_Оферта_А.pdf, стр. 999]."
    issues = validate_citations(text, _retrieved())
    assert len(issues) == 1
    assert "999" in issues[0].reason


def test_docx_citation_without_page_passes():
    text = "Срокът е 180 дни [източник: Тръжна_документация.docx]."
    assert validate_citations(text, _retrieved()) == []


def test_case_insensitive_source_match():
    text = "Факт [източник: 2024_оферта_а.PDF, стр. 15]."
    assert validate_citations(text, _retrieved()) == []


def test_sanitize_replaces_fake_keeps_valid():
    text = (
        "Реален факт [източник: 2024_Оферта_А.pdf, стр. 15]. "
        "Измислен факт [източник: invented.pdf, стр. 999]."
    )
    clean, replaced = sanitize_citations(text, _retrieved())
    assert replaced == 1
    assert "[източник: 2024_Оферта_А.pdf, стр. 15]" in clean
    assert "invented.pdf" not in clean
    assert config.CITATION_PLACEHOLDER in clean


def test_no_retrieved_sources_rejects_all_citations():
    text = "Факт [източник: каквото-и-да-е.pdf, стр. 1]."
    issues = validate_citations(text, {})
    assert len(issues) == 1
    clean, replaced = sanitize_citations(text, {})
    assert replaced == 1


# --- имена на файлове със запетаи (реални имена от ЦАИС) --------------------

_LONG = ("Приложение_Предложение за проектиране и строителство, вкл. Социални "
         "и екологични аспекти_24cbde2e.pdf")


def _retrieved_comma():
    return {
        "tender": [
            RetrievedChunk(text="Срокът е 180 дни.", source=_LONG, page=7, score=0.9),
        ],
    }


def test_comma_in_filename_valid_citation_passes():
    text = f"Срокът е 180 дни [източник: {_LONG}, стр. 7]."
    assert validate_citations(text, _retrieved_comma()) == []


def test_comma_in_filename_fake_page_rejected():
    text = f"Срокът е 90 дни [източник: {_LONG}, стр. 999]."
    issues = validate_citations(text, _retrieved_comma())
    assert len(issues) == 1


def test_comma_in_filename_fake_source_rejected():
    text = ("Факт [източник: Измислен документ, с уточнение, стр. 3].")
    issues = validate_citations(text, _retrieved_comma())
    assert len(issues) == 1
    clean, replaced = sanitize_citations(text, _retrieved_comma())
    assert replaced == 1
    assert config.CITATION_PLACEHOLDER in clean


def test_comma_in_filename_citation_without_page_now_flagged():
    # Tier 1: източник СЪС страници, цитиран без страница → проблем
    # (преди се приемаше — ревюто посочи, че това прави цитата непроследим)
    text = f"Общ ангажимент [източник: {_LONG}]."
    issues = validate_citations(text, _retrieved_comma())
    assert len(issues) == 1
    assert "без страница" in issues[0].reason

"""Reviewer-ът трябва да е fail-closed: счупен отговор ≠ „няма проблеми“."""

from unittest.mock import patch

from src.citation_checker import (
    REVIEWER_FAILED_QUOTE,
    is_section_clean,
    review_section,
)
from src.proposal_writer import WrittenSection
from src.section_planner import Section


def _written():
    return WrittenSection(
        section=Section(index=1, title="Тест", brief="", target_pages=1),
        text="Някакъв текст с факт 42 м³.",
        sources_used=[],
        placeholder_count=0,
    )


def test_unparseable_reviewer_response_fails_closed():
    # Сценарият от ревюто: счупен reviewer JSON НЕ бива да минава като „чисто“
    with patch(
        "src.citation_checker.anthropic_client.complete",
        return_value="Извинявам се, не мога да форматирам JSON днес.",
    ):
        issues = review_section(_written(), {})
    assert not is_section_clean(issues)
    assert issues[0].quote == REVIEWER_FAILED_QUOTE


def test_reviewer_api_error_fails_closed():
    with patch(
        "src.citation_checker.anthropic_client.complete",
        side_effect=RuntimeError("connection reset"),
    ):
        issues = review_section(_written(), {})
    assert not is_section_clean(issues)


def test_valid_empty_array_is_clean():
    with patch(
        "src.citation_checker.anthropic_client.complete",
        return_value="[]",
    ):
        issues = review_section(_written(), {})
    assert is_section_clean(issues)

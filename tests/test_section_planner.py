"""Offline tests for planner response normalization."""

from src.section_planner import parse_plan_items


def test_parse_plan_items_normalizes_indices_sources_and_defaults():
    sections = parse_plan_items([
        {
            "index": 99,
            "title": "  Scope  ",
            "brief": None,
            "target_pages": "3.5",
            "required_sources": ["tender", "unknown", "tender", 7],
        },
        {
            "title": "",
            "target_pages": float("nan"),
            "required_sources": "schedule",
        },
    ])
    assert [section.index for section in sections] == [1, 2]
    assert sections[0].title == "Scope"
    assert sections[0].brief == ""
    assert sections[0].target_pages == 3.5
    assert sections[0].required_sources == ["tender"]
    assert sections[1].title == "Раздел 2"
    assert sections[1].target_pages == 2.0
    assert sections[1].required_sources == []


def test_parse_plan_items_defaults_invalid_page_values():
    sections = parse_plan_items([
        {"target_pages": "not-a-number"},
        {"target_pages": -1},
        {"target_pages": float("inf")},
    ])
    assert [section.target_pages for section in sections] == [2.0, 2.0, 2.0]

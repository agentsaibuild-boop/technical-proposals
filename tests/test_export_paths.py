from datetime import datetime

from src.export_docx import proposal_output_path


def test_proposal_output_paths_do_not_collide(tmp_path):
    first = proposal_output_path(tmp_path, "draft")
    second = proposal_output_path(tmp_path, "draft")

    assert first != second
    assert first.suffix == ".docx"


def test_proposal_output_path_is_deterministic_when_requested(tmp_path):
    path = proposal_output_path(
        tmp_path,
        "clean",
        now=datetime(2026, 8, 20, 12, 34, 56, 789),
        unique_token="deadbeef",
    )

    assert path.name == (
        "tehnichesko_predlozhenie_chista_20260820_123456_000789_deadbeef.docx"
    )

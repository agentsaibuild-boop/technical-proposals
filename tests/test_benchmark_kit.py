"""Tests for the benchmark manifest and scoring workbook."""

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load(name: str):
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "benchmark" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def test_manifest_contains_required_fields():
    make_manifest = _load("make_manifest")
    manifest = make_manifest.build_manifest()
    for key in ("commit_sha", "model", "run_started_at", "configuration",
                "source_file_hashes", "archive_file_hashes",
                "approved_interview_answers", "approved_facts",
                "api_cost_usd", "generation_duration_minutes"):
        assert key in manifest
    assert manifest["configuration"]["MAX_BUDGET_USD"] is not None
    assert len(manifest["commit_sha"]) >= 7


def test_scoring_sheet_builds_with_claims_sheet(tmp_path, monkeypatch):
    make_sheet = _load("make_scoring_sheet")
    monkeypatch.setattr(make_sheet, "Path", Path)  # Explicit no-op.
    out = make_sheet.build(prefill=False)
    try:
        from openpyxl import load_workbook

        wb = load_workbook(out)
        assert "Твърдения" in wb.sheetnames
        assert "Метрики" in wb.sheetnames
        metrics_names = [
            wb["Метрики"].cell(row=r, column=1).value for r in range(2, 15)
        ]
        joined = " | ".join(str(m) for m in metrics_names if m)
        assert "ниво твърдение" in joined
        assert "Спестено експертно време" in joined
    finally:
        out.unlink(missing_ok=True)

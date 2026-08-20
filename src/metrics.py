"""Метрики на един рън — инструментът за приемане.

Няма бенчмарк и няма архив, а гейтовете вече не блокират. Тогава единственото,
което отличава „подходът с образец работи“ от „подходът с образец ми се струва
по-добър“, са числата от този модул: какъв дял от документа е стабилен текст,
колко празнини има в генерираното, покрити ли са изискванията и колко струва.

Записва се processed/metrics_<час>.json — за да може два ръна да се сравнят,
а не да се помнят.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import anthropic_client, config, requirements_matrix

log = logging.getLogger(__name__)


@dataclass
class RunMetrics:
    """Числата за един рън. `to_dict` е форматът, който се записва."""

    boilerplate_chars: int = 0
    generated_chars: int = 0
    slots_total: int = 0
    slots_filled: int = 0
    placeholders_in_generated: int = 0
    sections_total: int = 0
    sections_verified: int = 0
    requirements_total: int = 0
    requirements_covered: int = 0
    mandatory_uncovered: int = 0
    scored_uncovered: int = 0
    cost_usd: float = 0.0
    cost_by_role: dict = field(default_factory=dict)
    cache: dict = field(default_factory=dict)
    wall_clock_seconds: float = 0.0
    simulation: bool = False

    @property
    def boilerplate_share(self) -> float:
        total = self.boilerplate_chars + self.generated_chars
        return (self.boilerplate_chars / total) if total else 0.0

    @property
    def within_budget(self) -> bool:
        return self.cost_usd <= config.MAX_BUDGET_USD

    def to_dict(self) -> dict:
        data = {k: v for k, v in vars(self).items()}
        data["boilerplate_share"] = round(self.boilerplate_share, 4)
        data["within_budget"] = self.within_budget
        return data


def _generated_stats(reports) -> tuple[int, int, int, int]:
    """(символи, плейсхолдери, брой раздела, верифицирани)."""
    chars = sum(len(r.written.text) for r in reports)
    placeholders = sum(
        r.written.text.count(config.CITATION_PLACEHOLDER) for r in reports
    )
    verified = sum(1 for r in reports if r.verified)
    return chars, placeholders, len(reports), verified


def collect(
    reports,
    boilerplate_text: str | None = None,
    slots_total: int = 0,
    wall_clock_seconds: float = 0.0,
) -> RunMetrics:
    """Сглобява метриките за рън.

    Args:
        boilerplate_text: текстът на образеца БЕЗ слотовете — стабилната част
        slots_total: колко слота има образецът (за дела на попълнените)
    """
    chars, placeholders, sections, verified = _generated_stats(reports)

    metrics = RunMetrics(
        boilerplate_chars=len(boilerplate_text or ""),
        generated_chars=chars,
        slots_total=slots_total,
        slots_filled=sum(1 for r in reports if r.written.section.slot_key),
        placeholders_in_generated=placeholders,
        sections_total=sections,
        sections_verified=verified,
        cost_usd=round(anthropic_client.estimated_cost(), 4),
        cost_by_role={
            role: round(value, 4)
            for role, value in anthropic_client.cost_breakdown().items()
        },
        cache=anthropic_client.cache_stats(),
        wall_clock_seconds=round(wall_clock_seconds, 1),
        simulation=config.SIMULATION_MODE,
    )

    requirements = requirements_matrix.load()
    if requirements:
        coverage = requirements_matrix.coverage_report(requirements)
        metrics.requirements_total = coverage.total
        metrics.requirements_covered = coverage.covered
        metrics.mandatory_uncovered = len(coverage.missing_mandatory)
        metrics.scored_uncovered = len(coverage.missing_scored)

    return metrics


def save(metrics: RunMetrics) -> Path:
    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = config.PROCESSED_DIR / f"metrics_{stamp}.json"
    path.write_text(
        json.dumps(metrics.to_dict(), ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    log.info("Метрики: %s", path.name)
    return path


def summary_lines(metrics: RunMetrics) -> list[str]:
    """Кратък текст за UI — само това, по което се съди дали рънът е добър."""
    lines = [
        f"Дял стабилен текст: {metrics.boilerplate_share * 100:.0f}% "
        f"({metrics.boilerplate_chars} срещу {metrics.generated_chars} символа "
        "генерирани)",
        f"Попълнени слотове: {metrics.slots_filled}/{metrics.slots_total or '—'}",
        f"{config.CITATION_PLACEHOLDER} в генерирания текст: "
        f"{metrics.placeholders_in_generated}",
        f"Верифицирани раздели: {metrics.sections_verified}/{metrics.sections_total}",
    ]
    if metrics.requirements_total:
        lines.append(
            f"Изисквания без раздел: {metrics.mandatory_uncovered} задължителни, "
            f"{metrics.scored_uncovered} оценявани "
            f"(от {metrics.requirements_total})"
        )
    cache = metrics.cache or {}
    if cache.get("read_tokens") or cache.get("write_tokens"):
        lines.append(
            f"Кеш: {cache.get('read_share', 0) * 100:.0f}% от входа е прочетен "
            f"от кеша ({cache.get('read_tokens', 0)} токена)"
        )
    elif not metrics.simulation:
        lines.append(
            "Кеш: 0% — префиксът се обезсилва при всяко извикване. Провери дали "
            "нещо променливо е попаднало ПРЕДИ точката на кеширане."
        )
    lines.append(
        f"Цена: ${metrics.cost_usd:.2f} от ${config.MAX_BUDGET_USD:.0f} лимит | "
        f"време: {metrics.wall_clock_seconds / 60:.0f} мин"
    )
    if metrics.simulation:
        lines.append("⚠️ Симулационен режим — числата за качество не важат.")
    return lines

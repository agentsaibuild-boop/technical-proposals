"""Изважда структурните схеми на подадените оферти в templates/schemes/*.yaml.

Служат за резервен вариант, когато тръжните документи не описват структура.
Изнася се САМО структурата — номера, заглавия и обеми. Текстът остава в
archive/ и не напуска машината.

Употреба (от корена на проекта):
    .venv\\Scripts\\python scripts/extract_schemes.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import yaml  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
ARCHIVE = ROOT / "archive" / "extracted"
OUT_DIR = ROOT / "templates" / "schemes"

MIN_DOC_BYTES = 400_000
SKIP = ("еедоп", "ценово")

TOP_RE = re.compile(r"^(\d{1,2})\.\s+([А-ЯA-Z][^a-zа-я]{6,140})$")
SUB_RE = re.compile(r"^(\d{1,2}\.\d{1,2})\.?\s+(\S.{5,140})$")

TOPIC_HINTS = {
    "organizaciya": ("организац", "подход", "концепц", "екип", "персонал",
                     "ръководств"),
    "tehnologiya": ("технолог", "смр", "изпълнение на отделните", "строителн"),
    "grafik": ("последователн", "продължителност", "график", "етап"),
    "kachestvo": ("качеств", "контрол", "приемане", "изпитван"),
    "bezopasnost": ("безопасн", "здраве", "збут"),
    "okolna_sreda": ("околна среда", "отпадъ", "екологич"),
    "riskove": ("риск",),
    "resursi": ("механизац", "ресурс", "доставк", "материал"),
    "priemane": ("въвеждане", "приемане", "предаване", "гаранц"),
}


def topics_for(title: str) -> list[str]:
    low = title.lower()
    found = [t for t, keys in TOPIC_HINTS.items() if any(k in low for k in keys)]
    return found or ["obshto"]


def per_activity(title: str) -> bool:
    low = title.lower()
    return any(k in low for k in
               ("технологична последователност", "технология и начин",
                "изпълнение на отделните видове", "видове смр"))


def scheme_for(path: Path) -> dict | None:
    import docx

    try:
        document = docx.Document(str(path))
    except Exception:
        return None

    paras = [" ".join(p.text.split()) for p in document.paragraphs]
    total_chars = sum(len(t) for t in paras)

    # заглавията на първо ниво се разпознават по номер + главни букви; за
    # обема се брои текстът до следващото заглавие
    marks: list[tuple[int, str, str]] = []
    for i, text in enumerate(paras):
        m = TOP_RE.match(text)
        if m and len(m.group(2)) > 12:
            marks.append((i, m.group(1), " ".join(m.group(2).split())))

    if len(marks) < 2:
        return None

    sections = []
    for idx, (start, number, title) in enumerate(marks):
        end = marks[idx + 1][0] if idx + 1 < len(marks) else len(paras)
        chars = sum(len(t) for t in paras[start:end])
        subs = [SUB_RE.match(t).group(2)[:110]
                for t in paras[start:end] if SUB_RE.match(t)]
        sections.append({
            "number": number,
            "title": title[:140],
            "brief": ("Подраздели в подадената оферта: " + "; ".join(subs[:12]))
                     if subs else "",
            "target_pages": round(chars / 3000, 1) or 1.0,
            "scored": False,
            "criterion": "",
            "topics": topics_for(title),
            "per_activity": per_activity(title),
            "source": "структура на подадена оферта",
        })

    return {
        "origin": path.parent.parent.parent.name,
        "document_chars": total_chars,
        "document_pages": round(total_chars / 3000),
        "sections": sections,
    }


def main() -> int:
    if not ARCHIVE.exists():
        raise SystemExit(f"Няма архив на {ARCHIVE}")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for old in OUT_DIR.glob("*.yaml"):
        old.unlink()

    written = 0
    for path in sorted(ARCHIVE.rglob("*.docx")):
        if path.name.startswith("~$") or path.stat().st_size < MIN_DOC_BYTES:
            continue
        if any(s in str(path).lower() for s in SKIP):
            continue
        scheme = scheme_for(path)
        if scheme is None:
            continue
        name = re.sub(r"[^\w]+", "_", scheme["origin"]).strip("_").lower()
        (OUT_DIR / f"{name}.yaml").write_text(
            yaml.safe_dump(scheme, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        written += 1
        print(f"  {scheme['origin'][:34]:34} {len(scheme['sections']):2} раздела, "
              f"~{scheme['document_pages']} стр.")
    print(f"\nЗаписани {written} схеми в {OUT_DIR.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

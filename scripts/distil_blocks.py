"""Извлича библиотека от повторяеми текстови блокове от подадените оферти.

Защо от архива: този текст вече е минал комисии. Блок, който се среща
дословно в няколко подадени оферти, е точно онова, което не се променя от
поръчка на поръчка — тоест кандидат за стабилна част.

Как: абзаците от всички подадени ТП се нормализират (без числа, пунктуация и
регистър) и се групират по хеш. Група, срещаща се в ДВЕ или повече РАЗЛИЧНИ
поръчки, е повторяема. След това всеки кандидат минава през същото правило за
допустимост като авторския текст (без срокове, бройки, цени, дати, чл. N) и се
тагва по тема.

⚠️ Изходът е САМО текст. Изходните документи са данни на клиента, стоят в
archive/ и НЕ влизат в git — скриптът проверява това и отказва да работи, ако
archive/ не е игнорирана.

Употреба (от корена на проекта):
    .venv\\Scripts\\python scripts/distil_blocks.py
    .venv\\Scripts\\python scripts/distil_blocks.py --min-tenders 3 --min-chars 200
"""

from __future__ import annotations

import argparse
import hashlib
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import yaml  # noqa: E402

from scripts.check_boilerplate import check_line  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
ARCHIVE = ROOT / "archive" / "extracted"
OUT_DIR = ROOT / "templates" / "blocks"

# Файлът със съществената част е голям; образецът и ценовото са малки
MIN_DOC_BYTES = 200_000

SKIP_DIR_MARKERS = ("еедоп", "ценово", "ценово предложение")

# Нормализация: махат се числа, пунктуация и регистър — така „30 дни" и
# „45 дни" се групират заедно и се отсяват от правилото за допустимост.
_NUM_RE = re.compile(r"\d+")
_PUNCT_RE = re.compile(r"[^\w\s]", re.UNICODE)
_WS_RE = re.compile(r"\s+")

TOPICS: dict[str, tuple[str, ...]] = {
    "organizaciya": ("организац", "ръководител", "отговорнос", "екип",
                     "работна група", "звено", "координац"),
    "tehnologiya": ("технолог", "изкоп", "насип", "бетон", "армир", "зидар",
                    "асфалт", "тръб", "заваряв", "монтаж", "уплътняв",
                    "хидроизолац", "топлоизолац", "полаган"),
    "kachestvo": ("качеств", "контрол", "изпитван", "проба", "протокол",
                  "съответстви", "приемане", "лаборатор", "несъответстви"),
    "bezopasnost": ("безопасн", "здраве", "зб ут", "збут", "инструктаж",
                    "предпазн", "злополук", "риск за живота", "каска"),
    "okolna_sreda": ("околна среда", "отпадъ", "замърсяв", "прах", "шум",
                     "рециклир", "хумус", "екологич"),
    "riskove": ("риск", "вероятност", "мярка за преодоляв", "непредвиден",
                "форсмажор", "закъснени"),
    "grafik": ("график", "последователн", "етап", "критичен път", "срок за",
               "продължителност"),
    "resursi": ("механизац", "техника", "материал", "доставк", "склад",
                "оборудван", "ресурс"),
    "komunikaciya": ("възложител", "надзор", "проектант", "уведом",
                     "кореспонденц", "съвещан", "отчет"),
    "priemane": ("въвеждане в експлоатация", "акт обр", "наредба 3",
                 "екзекутив", "предаване на обекта", "гаранцион"),
}


def ensure_archive_not_tracked() -> None:
    """Отказва да работи, ако архивът може да влезе в git."""
    try:
        result = subprocess.run(
            ["git", "check-ignore", "-q", "archive"],
            cwd=ROOT, capture_output=True,
        )
    except FileNotFoundError:
        print("ВНИМАНИЕ: git липсва — не мога да проверя дали archive/ е игнорирана.")
        return
    if result.returncode != 0:
        raise SystemExit(
            "ОТКАЗ: archive/ НЕ е в .gitignore. Подадените оферти са данни на "
            "клиента и не бива да попадат в хранилището. Добави archive/ в "
            ".gitignore и пусни отново."
        )
    tracked = subprocess.run(
        ["git", "ls-files", "archive"], cwd=ROOT, capture_output=True, text=True
    )
    if tracked.stdout.strip():
        raise SystemExit(
            "ОТКАЗ: файлове от archive/ вече са проследени от git:\n"
            + tracked.stdout[:500]
        )


def normalise(text: str) -> str:
    text = _NUM_RE.sub("", text.lower())
    text = _PUNCT_RE.sub(" ", text)
    return _WS_RE.sub(" ", text).strip()


def tender_documents() -> list[tuple[str, Path]]:
    """[(име на поръчка, път до същественото ТП)]."""
    if not ARCHIVE.exists():
        raise SystemExit(f"Няма архив на {ARCHIVE}.")
    found: list[tuple[str, Path]] = []
    for root in sorted(ARCHIVE.iterdir()):
        if not root.is_dir():
            continue
        for tender in sorted(p for p in root.iterdir() if p.is_dir()):
            for path in sorted(tender.rglob("*.docx")):
                if path.name.startswith("~$"):
                    continue
                if any(m in str(path).lower() for m in SKIP_DIR_MARKERS):
                    continue
                if path.stat().st_size < MIN_DOC_BYTES:
                    continue
                found.append((tender.name, path))
    return found


def paragraphs(path: Path) -> list[str]:
    import docx

    document = docx.Document(str(path))
    return [" ".join(p.text.split()) for p in document.paragraphs]


def topic_of(text: str) -> str:
    low = text.lower()
    best, score = "obshto", 0
    for topic, keywords in TOPICS.items():
        hits = sum(1 for k in keywords if k in low)
        if hits > score:
            best, score = topic, hits
    return best


# Идентификатори, които издават конкретна поръчка или конкретно дружество.
# Правилото за ангажименти не ги хваща (те не са числа), а тъкмо те са онова,
# което не бива да изтече от една оферта в друга.
IDENTIFIER_RE = re.compile(
    r"\b(?:Е?АД|ЕООД|ООД|ДЗЗД|ЕИК|БУЛСТАТ)\b"          # дружества
    r"|\b(?:гр\.|с\.|кв\.|ж\.к\.|м\.с\.)\s*[А-ЯA-Z]"    # населени места
    r"|\bобщина\s+[А-ЯA-Z]"                             # община Х
    r"|\bул\.\s*[„\"]?[А-ЯA-Z]"                         # улица Х
    r"|[„\"][А-ЯA-Z][^„\"]{2,40}[\"“]\s*(?:Е?АД|ЕООД|ООД)",
    re.UNICODE,
)


def contains_identifier(text: str) -> str | None:
    match = IDENTIFIER_RE.search(text)
    return match.group(0) if match else None


def eligible(text: str) -> bool:
    """Правилото за ангажименти + без идентификатори на поръчка/дружество."""
    return not check_line(text) and contains_identifier(text) is None


def distil(min_tenders: int, min_chars: int, max_chars: int) -> dict:
    documents = tender_documents()
    if not documents:
        raise SystemExit("Не намерих подадени ТП в архива.")
    print(f"Източници: {len(documents)} подадени ТП")

    # хеш на нормализирания текст → {поръчки}, оригинален текст
    groups: dict[str, dict] = defaultdict(
        lambda: {"tenders": set(), "text": "", "count": 0}
    )
    for tender, path in documents:
        seen_here: set[str] = set()
        for text in paragraphs(path):
            if not (min_chars <= len(text) <= max_chars):
                continue
            key = normalise(text)
            if len(key) < min_chars // 2:
                continue
            digest = hashlib.md5(key.encode("utf-8")).hexdigest()
            group = groups[digest]
            group["tenders"].add(tender)
            group["count"] += 1
            if not group["text"] or len(text) > len(group["text"]):
                group["text"] = text
            seen_here.add(digest)
        print(f"  {tender[:38]:38} {path.stat().st_size // 1024:6} KB  "
              f"{len(seen_here)} уникални абзаца")

    recurring = [g for g in groups.values() if len(g["tenders"]) >= min_tenders]
    print(f"\nПовтарящи се в ≥{min_tenders} поръчки: {len(recurring)} абзаца")

    kept, rejected, identified = [], 0, 0
    for group in recurring:
        marker = contains_identifier(group["text"])
        if marker is not None:
            identified += 1
            continue
        if check_line(group["text"]):
            rejected += 1
            continue
        kept.append(group)
    print(f"Отпаднали заради ангажименти (числа, дати, чл. N): {rejected}")
    print(f"Отпаднали заради идентификатор (дружество/обект/община): {identified}")
    print(f"Годни за библиотеката: {len(kept)}")

    by_topic: dict[str, list[dict]] = defaultdict(list)
    for group in kept:
        by_topic[topic_of(group["text"])].append(group)

    return {
        topic: sorted(items, key=lambda g: (-len(g["tenders"]), -len(g["text"])))
        for topic, items in by_topic.items()
    }


def write_library(by_topic: dict, min_tenders: int) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for existing in OUT_DIR.glob("*.md"):
        existing.unlink()

    index = {}
    for topic, items in sorted(by_topic.items()):
        lines = [
            f"# Блокове: {topic}",
            "",
            "<!-- Генерирано от scripts/distil_blocks.py. Текстът е извлечен от",
            "     подадени оферти и е ПРОВЕРЕН да не съдържа ангажименти.",
            "     Не редактирай тук — редактирай в образеца. -->",
            "",
        ]
        for i, group in enumerate(items, start=1):
            lines.append(f"## {topic}-{i:03d}")
            lines.append("")
            lines.append(f"<!-- среща се в {len(group['tenders'])} поръчки -->")
            lines.append("")
            lines.append(group["text"])
            lines.append("")
        (OUT_DIR / f"{topic}.md").write_text("\n".join(lines), encoding="utf-8")
        index[topic] = {
            "blocks": len(items),
            "chars": sum(len(g["text"]) for g in items),
        }

    (OUT_DIR / "index.yaml").write_text(
        yaml.safe_dump(
            {"min_tenders": min_tenders, "topics": index},
            allow_unicode=True, sort_keys=True,
        ),
        encoding="utf-8",
    )

    total_blocks = sum(v["blocks"] for v in index.values())
    total_chars = sum(v["chars"] for v in index.values())
    print(f"\nЗаписани в {OUT_DIR.relative_to(ROOT)}: {total_blocks} блока, "
          f"{total_chars:,} символа (~{total_chars / 3000:.1f} стр.)")
    for topic, info in sorted(index.items(), key=lambda x: -x[1]["chars"]):
        print(f"  {topic:16} {info['blocks']:4} блока  {info['chars']:7,} символа")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--min-tenders", type=int, default=2,
                        help="в колко различни поръчки трябва да се среща блокът")
    parser.add_argument("--min-chars", type=int, default=180)
    parser.add_argument("--max-chars", type=int, default=2500)
    args = parser.parse_args()

    ensure_archive_not_tracked()
    by_topic = distil(args.min_tenders, args.min_chars, args.max_chars)
    write_library(by_topic, args.min_tenders)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

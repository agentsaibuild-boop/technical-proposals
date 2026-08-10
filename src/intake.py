"""Входно интервю — класификация на документите по съдържание + въпроси.

Преди генериране на план системата:
1. Класифицира качените тръжни документи по СЪДЪРЖАНИЕ (не по име на файл)
2. Съобщава кои класове документи липсват
3. Задава до 10 целеви въпроса (базирани на канонния списък от
   професионалното ревю), пропускайки тези, на които документите вече
   отговарят
4. Отговорите на потребителя влизат в контекста на планирането

Един API call на анализ (~$0.20–0.50). Резултатът се пази на диск.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

from . import anthropic_client, config

log = logging.getLogger(__name__)

# Класове документи (вкл. добавените от професионалното ревю)
INTAKE_CLASSES: dict[str, str] = {
    "tehnicheska_specifikacia": "Техническа спецификация",
    "dokumentacia_ukazania": "Документация / Указания към участниците",
    "obrazec_tp": "Образец на техническото предложение",
    "metodika": "Методика за оценка",
    "raziasnenia": "Разяснения / кориджендуми на възложителя",
    "dogovor": "Проект на договор / специални условия",
    "kss": "КСС / количествена сметка",
    "chertezhi": "Чертежи / проектни материали",
    "drugo": "Друго",
}

# Класове, които определят структурата на ТП (липсата им се докладва)
STRUCTURE_CLASSES = ("dokumentacia_ukazania", "obrazec_tp", "metodika")

# Канонните 10 въпроса от професионалното ревю
CANONICAL_QUESTIONS: list[str] = [
    "Кои от качените документи са последните авторитетни версии, вкл. "
    "разяснения и изменения от възложителя?",
    "Има ли задължителен образец на техническото предложение или предписан "
    "ред на разделите?",
    "Кои елементи от методиката за оценка са задължителни и кои носят "
    "допълнителни точки?",
    "Какъв е авторитетният обхват на проекта — опции, етапи, изключени "
    "дейности?",
    "Кои версии на линейния график и КСС са одобрени за това подаване?",
    "Какви персонал, техника, сертификати и производствени бази реално могат "
    "да бъдат ангажирани в офертата?",
    "Участват ли подизпълнители или трети лица и какво може да се заяви за "
    "тях?",
    "Кои минали оферти от архива са технически сравними с този проект "
    "(тип работи, терен, мащаб)?",
    "Какви специфични ограничения на обекта трябва да повлияят на "
    "технологията — достъп, съществуващи комуникации, почви, трафик, заети "
    "сгради, екологични ограничения?",
    "Кои твърдения изискват вътрешно одобрение (ръководство, юрист, инженер) "
    "преди включване в предложението?",
]

INTAKE_SYSTEM_PROMPT = f"""Ти си експерт по строителни обществени поръчки в България.
Получаваш откъси от качените документи за една поръчка. Задачи:

1. КЛАСИФИЦИРАЙ всеки документ по съдържанието му (НЕ по името на файла) в
   един от класовете: {", ".join(INTAKE_CLASSES)}

2. ВЪПРОСИ: подбери до 10 въпроса към потребителя, като започнеш от канонния
   списък по-долу. ПРОПУСНИ въпрос, ако качените документи вече му отговарят
   еднозначно (посочи в "skipped" защо). ДОБАВИ конкретен въпрос, ако откриеш
   двусмислие или противоречие в документите.

КАНОНЕН СПИСЪК:
{chr(10).join(f"{i+1}. {q}" for i, q in enumerate(CANONICAL_QUESTIONS))}

Отговори САМО с JSON обект, без друг текст:
{{"classifications": [{{"file": "<име>", "class": "<клас>", "reason": "<1 изречение>"}}],
 "questions": [{{"id": <int>, "question": "<въпрос>", "why": "<защо е важен тук>"}}],
 "skipped": [{{"question": "<пропуснат канонен въпрос>", "answer": "<отговорът от документите>"}}]}}
"""

EXCERPT_CHARS = 3000


@dataclass
class IntakeResult:
    classifications: list[dict] = field(default_factory=list)
    questions: list[dict] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)

    def missing_structure_classes(self) -> list[str]:
        """Липсващи класове, определящи структурата на ТП (човешки етикети)."""
        present = {c.get("class") for c in self.classifications}
        return [
            INTAKE_CLASSES[cls]
            for cls in STRUCTURE_CLASSES
            if cls not in present
        ]


def _result_path() -> Path:
    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    return config.PROCESSED_DIR / "_intake.json"


def _answers_path() -> Path:
    config.PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    return config.PROCESSED_DIR / "_intake_answers.json"


def parse_analysis(raw: str) -> IntakeResult:
    """Парсва отговора на модела (отделено за тестове без API)."""
    data = anthropic_client.extract_json_object(raw)
    return IntakeResult(
        classifications=[
            c for c in data.get("classifications", []) if c.get("file")
        ],
        questions=[q for q in data.get("questions", []) if q.get("question")],
        skipped=list(data.get("skipped", [])),
    )


def analyze(documents: list[tuple[str, str]]) -> IntakeResult:
    """Класифицира документите и генерира въпросите (1 API call).

    Args:
        documents: [(име на файл, текст), ...] — текстът се реже до откъс
    """
    parts = []
    for name, text in documents:
        excerpt = text[:EXCERPT_CHARS]
        parts.append(f"=== ФАЙЛ: {name} ===\n{excerpt}\n")

    raw = anthropic_client.complete(
        system=INTAKE_SYSTEM_PROMPT,
        messages=[{"role": "user", "content": "\n".join(parts)}],
        max_tokens=3000,
        temperature=0.1,
        role="planner",
    )
    result = parse_analysis(raw)
    save_result(result)
    log.info(
        "Интервю: %d документа класифицирани, %d въпроса, %d пропуснати",
        len(result.classifications), len(result.questions), len(result.skipped),
    )
    return result


def save_result(result: IntakeResult) -> None:
    _result_path().write_text(
        json.dumps(vars(result), ensure_ascii=False, indent=1), encoding="utf-8"
    )


def load_result() -> IntakeResult | None:
    path = _result_path()
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return IntakeResult(**data)
    except Exception:
        return None


def save_answers(answers: dict[str, str]) -> None:
    """Записва {въпрос: отговор} (само непразните отговори)."""
    clean = {q: a.strip() for q, a in answers.items() if a and a.strip()}
    _answers_path().write_text(
        json.dumps(clean, ensure_ascii=False, indent=1), encoding="utf-8"
    )


def load_answers() -> dict[str, str]:
    path = _answers_path()
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def clear() -> None:
    """Нова поръчка → старото интервю не важи."""
    for path in (_result_path(), _answers_path()):
        if path.exists():
            path.unlink()


def build_planner_context() -> str:
    """Сглобява интервюто като контекст за планера ('' ако няма интервю)."""
    result = load_result()
    answers = load_answers()
    if result is None and not answers:
        return ""

    parts: list[str] = ["=== ВХОДНО ИНТЕРВЮ (потвърдена информация) ==="]
    if result and result.classifications:
        parts.append("Класификация на качените документи:")
        for c in result.classifications:
            label = INTAKE_CLASSES.get(c.get("class", ""), c.get("class", "?"))
            parts.append(f"- {c.get('file')}: {label}")
        missing = result.missing_structure_classes()
        if missing:
            parts.append(
                "ЛИПСВАЩИ документи (структурата се базира на наличните): "
                + ", ".join(missing)
            )
    if result and result.skipped:
        parts.append("Отговорено от документите:")
        for s in result.skipped:
            parts.append(f"- {s.get('question')}: {s.get('answer')}")
    if answers:
        parts.append("Отговори от потребителя (задължително ги съобрази):")
        for question, answer in answers.items():
            parts.append(f"- В: {question}\n  О: {answer}")
    return "\n".join(parts)

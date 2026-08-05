# -*- coding: utf-8 -*-
"""Генерира scoring_sheet.xlsx за бенчмарк на една поръчка.

Употреба (от корена на проекта):
    .venv\\Scripts\\python benchmark\\make_scoring_sheet.py           # празен
    .venv\\Scripts\\python benchmark\\make_scoring_sheet.py --prefill # + изискванията
"""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

HEADER_FILL = PatternFill("solid", fgColor="2F6B8F")
HEADER_FONT = Font(color="FFFFFF", bold=True)

ANSWERED = '"изцяло,частично,не,противоречи"'
YESNO = '"да,не"'
SEVERITY = '"лека,средна,тежка"'


def _style_header(ws, ncols: int) -> None:
    for col in range(1, ncols + 1):
        cell = ws.cell(row=1, column=col)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(vertical="center", wrap_text=True)
    ws.freeze_panes = "A2"


def _set_widths(ws, widths: list[int]) -> None:
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w


def build(prefill: bool) -> Path:
    wb = Workbook()

    # --- Инструкции --------------------------------------------------------
    ws = wb.active
    ws.title = "Инструкции"
    lines = [
        "БЕНЧМАРК SCORING SHEET — една поръчка = един файл",
        "",
        "1. Попълни листа „Поръчка“ (метаданни, разходи, време).",
        "2. Лист „Изисквания“: тръжният специалист проверява всяко извлечено",
        "   изискване и ДОБАВЯ пропуснатите като нови редове с",
        "   „Извлечено = не“ (това дава recall).",
        "3. Лист „Раздели“: инженерът оценява всеки раздел и записва времето",
        "   за корекция в минути.",
        "4. Лист „Факти“: проверка на одобрените канонични стойности.",
        "5. Лист „Метрики“ се смята сам от попълненото.",
        "",
        "Преглеждай срещу РАБОТНАТА версия на документа (с цитатите).",
        "Пълната процедура: benchmark/PROTOCOL.md",
    ]
    for i, line in enumerate(lines, start=1):
        ws.cell(row=i, column=1, value=line)
    ws.column_dimensions["A"].width = 80

    # --- Поръчка -----------------------------------------------------------
    ws = wb.create_sheet("Поръчка")
    fields = [
        "Име на поръчката", "Възложител", "Категория строителство",
        "Година", "Резултат тогава (спечелена/не)", "Сканирана документация (да/не)",
        "Има разяснения/кориджендуми (да/не)", "Дата на теста",
        "API разход ($)", "Общо време на системата (мин)",
        "Общо време за човешки преглед (мин)",
        "Типично време за ръчно писане на такова ТП (часове)",
    ]
    ws.cell(row=1, column=1, value="Поле").fill = HEADER_FILL
    ws.cell(row=1, column=1).font = HEADER_FONT
    ws.cell(row=1, column=2, value="Стойност").fill = HEADER_FILL
    ws.cell(row=1, column=2).font = HEADER_FONT
    for i, f in enumerate(fields, start=2):
        ws.cell(row=i, column=1, value=f)
    ws.cell(row=9, column=2, value=date.today().isoformat())
    _set_widths(ws, [45, 40])

    # --- Изисквания --------------------------------------------------------
    ws = wb.create_sheet("Изисквания")
    headers = [
        "ID", "Тип (mandatory/scored/informational)", "Тежест",
        "Изискване", "Източник", "Място",
        "Извлечено от системата (да/не)", "Назначени раздели",
        "Отговорено в текста (изцяло/частично/не/противоречи)",
        "Подкрепено с доказателства (да/не)", "Бележки",
    ]
    for c, h in enumerate(headers, start=1):
        ws.cell(row=1, column=c, value=h)
    _style_header(ws, len(headers))
    _set_widths(ws, [9, 16, 8, 60, 22, 12, 14, 14, 20, 14, 40])

    dv_answered = DataValidation(type="list", formula1=ANSWERED, allow_blank=True)
    dv_yesno = DataValidation(type="list", formula1=YESNO, allow_blank=True)
    ws.add_data_validation(dv_answered)
    ws.add_data_validation(dv_yesno)
    dv_answered.add("I2:I500")
    dv_yesno.add("G2:G500")
    dv_yesno.add("J2:J500")

    if prefill:
        try:
            from src import requirements_matrix
            for r_i, req in enumerate(requirements_matrix.load(), start=2):
                ws.cell(row=r_i, column=1, value=req.req_id)
                ws.cell(row=r_i, column=2, value=req.rtype)
                ws.cell(row=r_i, column=3, value=req.weight)
                ws.cell(row=r_i, column=4, value=req.text)
                ws.cell(row=r_i, column=5, value=req.source_document)
                ws.cell(row=r_i, column=6, value=req.location)
                ws.cell(row=r_i, column=7, value="да")
                ws.cell(row=r_i, column=8,
                        value=", ".join(map(str, req.sections)))
        except Exception as exc:  # noqa: BLE001
            print(f"(prefill пропуснат: {exc})")

    # --- Раздели -----------------------------------------------------------
    ws = wb.create_sheet("Раздели")
    headers = [
        "№", "Раздел", "Технологично верен (да/не)",
        "Стойности от минали оферти — приложими (да/не/няма)",
        "Тежест на нужните корекции (лека/средна/тежка)",
        "Време за корекция (мин)", "Противоречие с друг раздел (опиши)",
        "Бележки",
    ]
    for c, h in enumerate(headers, start=1):
        ws.cell(row=1, column=c, value=h)
    _style_header(ws, len(headers))
    _set_widths(ws, [6, 45, 14, 18, 18, 12, 30, 40])
    dv_sev = DataValidation(type="list", formula1=SEVERITY, allow_blank=True)
    ws.add_data_validation(dv_sev)
    dv_sev.add("E2:E100")

    # --- Твърдения (claim-level проверка) ----------------------------------
    ws = wb.create_sheet("Твърдения")
    headers = [
        "ID", "Раздел", "Генерирано твърдение",
        "Тип (високорисково/извадка)", "Цитат",
        "Локацията валидна (да/не)", "Източникът подкрепя (да/не)",
        "Приложимо за текущия обект (да/не)", "Проверил", "Бележки",
    ]
    for c, h in enumerate(headers, start=1):
        ws.cell(row=1, column=c, value=h)
    _style_header(ws, len(headers))
    _set_widths(ws, [8, 8, 55, 16, 35, 14, 14, 16, 14, 30])
    dv_ctype = DataValidation(
        type="list", formula1='"високорисково,извадка"', allow_blank=True)
    dv_yn2 = DataValidation(type="list", formula1=YESNO, allow_blank=True)
    ws.add_data_validation(dv_ctype)
    ws.add_data_validation(dv_yn2)
    dv_ctype.add("D2:D1000")
    for col in ("F", "G", "H"):
        dv_yn2.add(f"{col}2:{col}1000")
    ws.cell(row=1, column=12,
            value="Проверяват се ВСИЧКИ високорискови твърдения + извадка от "
                  "≥30 обикновени (виж PROTOCOL §4).")

    # --- Факти -------------------------------------------------------------
    ws = wb.create_sheet("Факти")
    headers = ["Факт", "Одобрена стойност", "Вярна (да/не)",
               "Противоречи на документ (кой)", "Бележки"]
    for c, h in enumerate(headers, start=1):
        ws.cell(row=1, column=c, value=h)
    _style_header(ws, len(headers))
    _set_widths(ws, [35, 25, 12, 30, 40])

    # --- Метрики -----------------------------------------------------------
    ws = wb.create_sheet("Метрики")
    ws.cell(row=1, column=1, value="Метрика").fill = HEADER_FILL
    ws.cell(row=1, column=1).font = HEADER_FONT
    ws.cell(row=1, column=2, value="Стойност").fill = HEADER_FILL
    ws.cell(row=1, column=2).font = HEADER_FONT
    ws.cell(row=1, column=3, value="Цел").fill = HEADER_FILL
    ws.cell(row=1, column=3).font = HEADER_FONT

    R = "Изисквания"
    metrics = [
        ("Recall задължителни изисквания",
         f'=IFERROR(COUNTIFS({R}!B:B,"mandatory",{R}!G:G,"да")/'
         f'COUNTIF({R}!B:B,"mandatory"),"—")', ">98%"),
        ("Recall оценявани показатели",
         f'=IFERROR(COUNTIFS({R}!B:B,"scored",{R}!G:G,"да")/'
         f'COUNTIF({R}!B:B,"scored"),"—")', ">98%"),
        ("Задължителни, отговорени изцяло",
         f'=IFERROR(COUNTIFS({R}!B:B,"mandatory",{R}!I:I,"изцяло")/'
         f'COUNTIF({R}!B:B,"mandatory"),"—")', "100%"),
        ("Изисквания с подкрепен отговор (ниво изискване)",
         f'=IFERROR(COUNTIF({R}!J:J,"да")/'
         f'(COUNTIF({R}!J:J,"да")+COUNTIF({R}!J:J,"не")),"—")', "—"),
        ("Подкрепени твърдения (ниво твърдение, извадка)",
         '=IFERROR(COUNTIF(Твърдения!G:G,"да")/'
         '(COUNTIF(Твърдения!G:G,"да")+COUNTIF(Твърдения!G:G,"не")),"—")',
         ">95%"),
        ("Неприложими твърдения от минали оферти",
         '=COUNTIF(Твърдения!H:H,"не")', "0"),
        ("Изисквания в противоречие с текста",
         f'=COUNTIF({R}!I:I,"противоречи")', "0"),
        ("Раздели с тежки корекции",
         '=COUNTIF(Раздели!E:E,"тежка")', "0"),
        ("Общо време за корекции (мин)",
         "=SUM(Раздели!F:F)", "—"),
        ("Спестено експертно време",
         "=IFERROR(1-((SUM(Раздели!F:F)+Поръчка!B12)/60)/Поръчка!B13,\"—\")",
         ">50%"),
        ("Неверни факти в регистъра",
         '=COUNTIF(Факти!C:C,"не")', "0"),
    ]
    for i, (name, formula, target) in enumerate(metrics, start=2):
        ws.cell(row=i, column=1, value=name)
        ws.cell(row=i, column=2, value=formula)
        ws.cell(row=i, column=3, value=target)
    _set_widths(ws, [45, 18, 10])

    out = Path(__file__).parent / f"scoring_sheet_{date.today().isoformat()}.xlsx"
    wb.save(out)
    return out


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    prefill = "--prefill" in sys.argv
    path = build(prefill)
    print(f"Създаден: {path}" + (" (с изискванията от текущата поръчка)"
                                  if prefill else " (празен шаблон)"))

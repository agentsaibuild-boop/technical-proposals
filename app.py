"""Streamlit chat — entry point за Technical Proposals Agent."""

from __future__ import annotations

import logging

import pandas as pd
import streamlit as st

from src import anthropic_client, chat_handler, config

logging.basicConfig(level=logging.INFO)

st.set_page_config(
    page_title="Технически предложения — ЦАИС",
    page_icon="📝",
    layout="wide",
)

st.title("📝 Технически предложения за ЦАИС")
st.caption("Anti-халюцинационен агент с RAG върху минали оферти")

if config.SIMULATION_MODE:
    st.warning(
        "⚠️ СИМУЛАЦИОНЕН РЕЖИМ — AI отговорите се заместват локално ($0). "
        "Репетиция на процеса; текстът НЕ подлежи на оценка за качество."
    )
elif config.OPENROUTER_API_KEY:
    st.warning(
        f"⚠️ OPENROUTER РЕЖИМ — модел: {config.OPENROUTER_MODEL}. Реални AI "
        "отговори, но НЕ Claude Sonnet 4.6: качеството не е представително "
        "за реалния режим и не важи за бенчмарка. Документите минават през "
        "openrouter.ai."
    )


# ---------------------------------------------------------------------------
# Session state
# ---------------------------------------------------------------------------

if "messages" not in st.session_state:
    st.session_state.messages = []
    # tender-ът се възстановява от диска — рестарт не изисква повторно качване
    st.session_state.tender_text = chat_handler.load_tender_text()
    st.session_state.plan = chat_handler.load_plan()
    st.session_state.reports = None
    st.session_state.export_path = None
    st.session_state.cover_form_path = None
    if st.session_state.tender_text:
        st.session_state.messages.append({
            "role": "assistant",
            "content": (
                "Възстанових индексираната тръжна документация от предишната "
                f"сесия ({len(st.session_state.tender_text):,} символа). Можеш "
                "директно да генерираш план или да качиш нова поръчка."
            ),
        })


def say(role: str, content: str) -> None:
    st.session_state.messages.append({"role": role, "content": content})


def show_warnings(warnings: list[str]) -> None:
    for w in warnings:
        st.warning(w)


# ---------------------------------------------------------------------------
# Sidebar — входни данни и индексиране
# ---------------------------------------------------------------------------

with st.sidebar:
    st.header("⚙️ Входни данни")

    st.subheader("1. Тръжна документация")
    st.caption(
        "Качи ВСИЧКО от поръчката, което описва изисквания: Техническа "
        "спецификация, Документация/Указания към участниците, Образец на ТП, "
        "Методика за оценка. Структурата на плана следва тях."
    )
    tender_files = st.file_uploader(
        "PDF/DOCX от ЦАИС",
        type=["pdf", "docx"],
        accept_multiple_files=True,
        key="tender",
    )
    if st.button("📥 Индексирай тръжната док.", use_container_width=True,
                 disabled=not tender_files):
        with st.spinner("Конвертиране и индексиране..."):
            try:
                paths = chat_handler.save_uploads(tender_files, "tender")
                n, text, warnings = chat_handler.index_tender(paths)
                st.session_state.tender_text = text
                st.session_state.plan = None
                st.session_state.reports = None
                show_warnings(warnings)
                say("assistant", f"Тръжната документация е индексирана ({n} чанка, "
                                 f"{len(paths)} файла). Можеш да генерираш план.")
                st.success(f"{n} чанка индексирани")
            except Exception as exc:
                st.error(f"Грешка: {exc}")

    st.subheader("2. Линеен график")
    schedule_files = st.file_uploader(
        "Excel/PDF/DOCX (график, КСС)",
        type=["xlsx", "pdf", "docx"],
        accept_multiple_files=True,
        key="schedule",
    )
    if st.button("📥 Индексирай графика", use_container_width=True,
                 disabled=not schedule_files):
        with st.spinner("Индексиране на графика..."):
            try:
                paths = chat_handler.save_uploads(schedule_files, "schedule")
                n, warnings = chat_handler.index_schedule(paths)
                show_warnings(warnings)
                st.success(f"{n} чанка индексирани")
            except Exception as exc:
                st.error(f"Грешка: {exc}")

    st.subheader("3. Архив минали оферти")
    st.text(f"От: {config.ARCHIVE_DIR}")
    if config.ARCHIVE_DIR.exists():
        offer_count = sum(
            1 for p in config.ARCHIVE_DIR.rglob("*")
            if p.suffix.lower() in (".pdf", ".docx")
        )
        st.metric("Оферти в архива", offer_count)

    st.subheader("4. Нормативи")
    st.text(f"От: {config.KNOWLEDGE_DIR}")

    st.divider()
    if st.button("🔄 Преиндексирай архив + нормативи", use_container_width=True):
        with st.spinner("Индексиране (при първо пускане тегли embedding модел)..."):
            try:
                n_offers, w1 = chat_handler.reindex_archive()
                n_regs, w2 = chat_handler.reindex_knowledge()
                show_warnings(w1 + w2)
                st.success(f"Оферти: {n_offers} чанка · Нормативи: {n_regs} чанка")
            except Exception as exc:
                st.error(f"Грешка: {exc}")

    st.divider()
    st.caption(
        f"💰 API тази сесия: {anthropic_client.usage['calls']} заявки · "
        f"~${anthropic_client.estimated_cost():.2f} "
        f"(лимит ${config.MAX_BUDGET_USD:.0f})"
    )
    breakdown = anthropic_client.cost_breakdown()
    if breakdown:
        _ROLE_LABELS = {
            "planner": "Планер", "writer": "Писар",
            "reviewer": "Проверител", "general": "Друго",
        }
        st.caption(
            " · ".join(
                f"{_ROLE_LABELS.get(role, role)} ${cost:.2f}"
                for role, cost in sorted(
                    breakdown.items(), key=lambda kv: -kv[1]
                )
            )
        )


# ---------------------------------------------------------------------------
# Статус на входа — видими липси, преди да се харчи
# ---------------------------------------------------------------------------

input_warnings = chat_handler.input_status()
if input_warnings:
    with st.expander(
        f"⚠️ Статус на входа — {len(input_warnings)} предупреждения",
        expanded=True,
    ):
        for w in input_warnings:
            st.warning(w)
else:
    st.success("✅ Входът е пълен — всички препоръчани данни са налични.")


# ---------------------------------------------------------------------------
# Входно интервю — класификация на документите + въпроси (Tier 2)
# ---------------------------------------------------------------------------

from src import intake as intake_mod

if st.session_state.tender_text is not None:
    intake_result = intake_mod.load_result()
    label = ("🕵️ Входно интервю" if intake_result is None
             else "🕵️ Входно интервю ✓")
    with st.expander(label, expanded=intake_result is None):
        st.caption(
            "Препоръчително преди плана: системата класифицира качените "
            "документи по съдържание, съобщава какво липсва и задава целеви "
            "въпроси. Отговорите влизат в контекста на планирането. "
            "(~$0.20–0.50 за анализа)"
        )
        if st.button("Анализирай документите", key="run_intake"):
            with st.spinner("Класифициране и подготовка на въпросите..."):
                try:
                    intake_result = chat_handler.run_intake()
                    st.rerun()
                except Exception as exc:
                    st.error(f"Грешка при анализа: {exc}")

        if intake_result is not None:
            st.markdown("**Класификация на документите:**")
            for c in intake_result.classifications:
                label_bg = intake_mod.INTAKE_CLASSES.get(
                    c.get("class", ""), c.get("class", "?"))
                st.markdown(f"- `{c.get('file')}` → **{label_bg}** — "
                            f"{c.get('reason', '')}")
            missing = intake_result.missing_structure_classes()
            if missing:
                st.warning("Липсват: " + ", ".join(missing))

            if intake_result.skipped:
                st.markdown("**Отговорено от документите:**")
                for s in intake_result.skipped:
                    st.markdown(f"- {s.get('question')} → *{s.get('answer')}*")

            if intake_result.questions:
                st.markdown("**Въпроси към теб** (попълни каквото знаеш — "
                            "празните се пропускат):")
                saved = intake_mod.load_answers()
                answers: dict[str, str] = {}
                for i, q in enumerate(intake_result.questions):
                    question = q.get("question", "")
                    help_text = q.get("why") or None
                    answers[question] = st.text_area(
                        question, value=saved.get(question, ""),
                        key=f"intake_q_{i}", height=68, help=help_text,
                    )
                if st.button("💾 Запази отговорите", key="save_intake"):
                    intake_mod.save_answers(answers)
                    st.success("Записани — ще бъдат подадени на планера.")


# ---------------------------------------------------------------------------
# Матрица на изискванията + Регистър на фактите (Tier 3)
# ---------------------------------------------------------------------------

from src import facts_registry as facts_mod
from src import requirements_matrix as matrix_mod

if st.session_state.tender_text is not None:
    requirements = matrix_mod.load()
    matrix_label = ("📐 Матрица на изискванията"
                    if not requirements
                    else f"📐 Матрица на изискванията ({len(requirements)})")
    with st.expander(matrix_label, expanded=False):
        st.caption(
            "Извлича изисквания от документите (задължителни/оценявани/"
            "информативни), свързва ги с плана и показва кои имат назначен "
            "раздел. Чистият експорт се блокира при задължително/оценявано "
            "изискване без раздел. ⚠️ „Назначен раздел“ ≠ „доказано отговорено "
            "в текста“ — финалната проверка е човешка (виж работната версия)."
        )
        if st.button("Извлечи изискванията (~$0.50–2)", key="extract_reqs"):
            with st.spinner("Извличане документ по документ..."):
                try:
                    requirements = chat_handler.run_requirements_extraction()
                    st.rerun()
                except Exception as exc:
                    st.error(f"Грешка: {exc}")

        if requirements:
            if st.session_state.plan and st.button(
                "Свържи с плана (~$0.30)", key="map_reqs"
            ):
                with st.spinner("Свързване на изисквания с раздели..."):
                    try:
                        chat_handler.map_requirements(st.session_state.plan)
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Грешка: {exc}")

            coverage = matrix_mod.coverage_report(requirements)
            c1, c2, c3 = st.columns(3)
            c1.metric("Извлечени изисквания", coverage.total)
            c2.metric("С назначен раздел", coverage.covered)
            c3.metric("Без раздел (задълж./оцен.)",
                      len(coverage.missing_mandatory)
                      + len(coverage.missing_scored))
            for req in coverage.missing_mandatory:
                st.error(f"{req.req_id} [задължително] {req.text} "
                         f"({req.source_document}, {req.location})")
            for req in coverage.missing_scored:
                st.warning(f"{req.req_id} [оценявано] {req.text} "
                           f"({req.source_document}, {req.location})")
            df_reqs = pd.DataFrame([
                {"ID": r.req_id, "Тип": r.rtype, "Тежест": r.weight,
                 "Изискване": r.text, "Източник": r.source_document,
                 "Място": r.location,
                 "Раздели": ", ".join(map(str, r.sections)) or "—"}
                for r in requirements
            ])
            st.dataframe(df_reqs, use_container_width=True, hide_index=True)

    facts = facts_mod.load()
    facts_label = ("📚 Регистър на фактите" if not facts
                   else f"📚 Регистър на фактите "
                        f"({sum(1 for f in facts if f.approved)}/{len(facts)} "
                        "одобрени)")
    with st.expander(facts_label, expanded=False):
        st.caption(
            "Каноничните стойности на проекта (срокове, количества, машини...) "
            "— единственият валиден източник при противоречие. Одобрените "
            "факти влизат във всеки раздел като цитируем източник "
            "„Регистър на фактите“."
        )
        if st.button("Предложи факти от документите (~$0.30)", key="propose_facts"):
            with st.spinner("Извличане на факти..."):
                try:
                    facts = chat_handler.propose_facts()
                    st.rerun()
                except Exception as exc:
                    st.error(f"Грешка: {exc}")

        if facts:
            df_facts = pd.DataFrame([
                {"Одобрен": f.approved, "Категория": f.category,
                 "Име": f.name, "Стойност": f.value, "Произход": f.source}
                for f in facts
            ])
            edited = st.data_editor(
                df_facts, use_container_width=True, hide_index=True,
                key="facts_editor",
                column_config={
                    "Одобрен": st.column_config.CheckboxColumn(
                        "Одобрен", help="Само одобрените влизат в писането"),
                },
            )
            if st.button("💾 Запази регистъра", key="save_facts"):
                facts_mod.save([
                    facts_mod.Fact(
                        category=row["Категория"], name=row["Име"],
                        value=row["Стойност"], source=row["Произход"],
                        approved=bool(row["Одобрен"]),
                    )
                    for _, row in edited.iterrows()
                    if row["Име"] and row["Стойност"]
                ])
                st.success("Записан — одобрените факти влизат в писането.")


# ---------------------------------------------------------------------------
# Работен процес — план → писане → експорт
# ---------------------------------------------------------------------------

col_plan, col_write, col_export = st.columns(3)

with col_plan:
    plan_allowed = st.session_state.tender_text is not None
    if plan_allowed:
        missing_docs = chat_handler.check_tender_completeness()
        if missing_docs:
            st.warning(
                "**Липсват документи, определящи структурата на ТП:**\n\n- "
                + "\n- ".join(missing_docs)
                + "\n\nПравилно техническо предложение НЕ се прави само по "
                "Техническа спецификация — изискванията към съдържанието му "
                "са в тези документи. Качи ги в слот 1, ако поръчката ги има."
            )
            plan_allowed = st.checkbox(
                "Поръчката няма такива документи / продължи с наличните",
                key="confirm_incomplete_tender",
            )
    # --- Структурата на ТАЗИ поръчка -------------------------------------
    # Идва от Методиката и Указанията и се различава от поръчка до поръчка
    # (виж IMPROVEMENTS.md §0), затова се извежда преди плана.
    if st.button("🧭 Изведи структурата", use_container_width=True,
                 disabled=not plan_allowed,
                 help="От Методиката и Указанията — кои раздели трябва да има "
                      "предложението и кои показатели се оценяват"):
        with st.spinner("Извеждане на структурата от Методиката и Указанията..."):
            try:
                sections, notes = chat_handler.derive_structure(
                    st.session_state.tender_text
                )
                scored = sum(1 for s in sections if s.scored)
                pages = sum(s.target_pages for s in sections)
                for note in notes:
                    st.warning(note)
                say("assistant",
                    f"Структура: **{len(sections)} раздела**, ~{pages:.0f} страници, "
                    f"{scored} оценявани показателя. "
                    "Следва извличане на дейностите и сглобяване на образеца.")
                st.rerun()
            except Exception as exc:
                st.error(f"Грешка при извеждане на структурата: {exc}")

    _sections, _ = chat_handler.structure.load()
    if _sections:
        if st.button("🧱 Извлечи дейностите", use_container_width=True,
                     help="От линейния график и КСС — редовете, по които се "
                          "разгръщат разделите за технология"):
            with st.spinner("Извличане на дейностите от графика и КСС..."):
                try:
                    found = chat_handler.extract_activities()
                    for gap in chat_handler.activities_mod.gaps(found):
                        st.warning(gap)
                    say("assistant",
                        f"Извлечени **{len(found)} дейности**. Прегледай ги в "
                        "`processed/_activities.json` — сроковете и ресурсите "
                        "оттам влизат в документа като ангажимент.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Грешка при извличане на дейностите: {exc}")

        if st.button("🧩 Сглоби образеца", use_container_width=True,
                     help="Структура + блокове от минали оферти + дейности → "
                          "работен образец за тази поръчка"):
            with st.spinner("Сглобяване на работния образец..."):
                try:
                    path, slots, warnings = chat_handler.build_working_template()
                    for warning in warnings:
                        st.warning(warning)
                    say("assistant",
                        f"Готов работен образец: **{slots} слота** "
                        f"(`{path.name}`). Може да генерираш плана.")
                    st.rerun()
                except Exception as exc:
                    st.error(f"Грешка при сглобяване: {exc}")

    if st.button("📋 Генерирай план", use_container_width=True,
                 disabled=not plan_allowed):
        tender_text = st.session_state.tender_text
        if len(tender_text) > config.PLANNER_CONTEXT_CHARS:
            st.warning(
                f"Тръжната документация е {len(tender_text):,} символа — планерът "
                f"вижда първите {config.PLANNER_CONTEXT_CHARS:,}. Провери дали "
                "планът покрива всички изисквания, вкл. от края на документите."
            )
        with st.spinner("Планиране на разделите..."):
            try:
                plan = chat_handler.generate_plan(tender_text)
                st.session_state.plan = plan
                st.session_state.reports = None
                total_pages = sum(s.target_pages for s in plan)
                say("assistant",
                    f"Готов план: **{len(plan)} раздела**, ~{total_pages:.0f} страници. "
                    "Прегледай таблицата. Ако искаш промени — напиши ги в чата и ще "
                    "прегенерирам плана. Ако е ОК — натисни „Напиши разделите“.")
                st.rerun()
            except Exception as exc:
                st.error(f"Грешка при планиране: {exc}")

with col_write:
    if st.button("✍️ Напиши разделите", use_container_width=True,
                 disabled=st.session_state.plan is None):
        plan = st.session_state.plan
        existing = chat_handler.load_checkpoints(plan)
        if existing:
            st.info(f"Продължаване: {len(existing)} раздела вече са готови "
                    "(checkpoint) и няма да се плащат повторно.")
        progress = st.progress(0.0)
        status = st.empty()

        def _cb(done: int, total: int, title: str) -> None:
            progress.progress(done / total if total else 1.0)
            status.caption(f"{done}/{total} · {title}")

        try:
            reports, stop_message = chat_handler.write_full_proposal(
                plan, progress_cb=_cb, resume=True
            )
            st.session_state.reports = reports
            unverified = sum(1 for r in reports if not r.verified)
            placeholders = sum(r.written.placeholder_count for r in reports)
            if stop_message:
                st.warning(f"Писането е спряно преждевременно: {stop_message}")
                say("assistant",
                    f"Написани са {len(reports)}/{len(plan)} раздела, после процесът "
                    f"спря: {stop_message} Готовите раздели са запазени — при "
                    "следващо натискане на „Напиши разделите“ продължавам от тук.")
            else:
                say("assistant",
                    f"Написани са {len(reports)} раздела. "
                    f"Неверифицирани раздела: {unverified}. "
                    f"Плейсхолдери {config.CITATION_PLACEHOLDER}: {placeholders}. "
                    "Можеш да експортираш DOCX.")
            if reports:
                try:
                    from src import metrics as _metrics

                    run_metrics = chat_handler.record_metrics(reports)
                    with st.expander("📊 Метрики на ръна", expanded=True):
                        for line in _metrics.summary_lines(run_metrics):
                            st.caption(line)
                except Exception as exc:
                    st.caption(f"(метриките не се сглобиха: {exc})")
        except Exception as exc:
            st.error(f"Грешка при писане: {exc}")

with col_export:
    reports = st.session_state.reports
    export_mode = st.radio(
        "Режим на експорт",
        options=["draft", "clean"],
        format_func=lambda m: ("📄 Работна версия (воден знак + цитати)"
                               if m == "draft"
                               else "📄 Чиста версия (за оформяне)"),
        key="export_mode",
        disabled=not reports,
    )
    approved = False
    if reports and export_mode == "clean":
        unverified = [r for r in reports if not r.verified]
        if unverified:
            blocked = " — чистият експорт е блокиран" if config.STRICT_EXPORT_GATE \
                else ""
            st.warning(
                f"{len(unverified)} раздела не са верифицирани{blocked}."
            )
            approved = st.checkbox(
                "Прегледах ги и одобрявам експорта въпреки това",
                key="approve_unverified_export",
            )
    if st.button("Експортирай", use_container_width=True, disabled=not reports):
        try:
            path, export_warnings = chat_handler.export(
                reports, mode=export_mode, approved_despite_issues=approved
            )
            st.session_state.export_path = path
            for warning in export_warnings:
                st.warning(warning)
            say("assistant", f"Документът е готов: `{path.name}`")

            # придружаващият образец на възложителя — кратък, но носи
            # ангажиментите; сверява се със самото предложение
            try:
                form_path, form_warnings = chat_handler.export_cover_form(
                    reports, mode=export_mode
                )
                st.session_state.cover_form_path = form_path
                for warning in form_warnings:
                    st.warning("Образец: " + warning)
                say("assistant",
                    f"Придружаващият образец също е попълнен: `{form_path.name}`")
            except FileNotFoundError as exc:
                st.info(str(exc))
            except Exception as exc:
                st.warning(f"Придружаващият образец не се попълни: {exc}")
        except Exception as exc:
            st.error(f"Грешка при експорт: {exc}")

if st.session_state.get("cover_form_path"):
    with open(st.session_state.cover_form_path, "rb") as fh:
        st.download_button(
            "⬇️ Свали придружаващия образец (Образец № 1)",
            data=fh.read(),
            file_name=st.session_state.cover_form_path.name,
            mime="application/vnd.openxmlformats-officedocument"
                 ".wordprocessingml.document",
        )

if st.session_state.export_path:
    with open(st.session_state.export_path, "rb") as fh:
        st.download_button(
            "⬇️ Свали техническото предложение",
            data=fh.read(),
            file_name=st.session_state.export_path.name,
            mime="application/vnd.openxmlformats-officedocument"
                 ".wordprocessingml.document",
        )


# ---------------------------------------------------------------------------
# План — таблица
# ---------------------------------------------------------------------------

if st.session_state.plan:
    with st.expander("📋 План на предложението", expanded=True):
        df = pd.DataFrame(
            [
                {
                    "№": s.index,
                    "Раздел": s.title,
                    "Brief": s.brief,
                    "Стр.": s.target_pages,
                    "Източници": ", ".join(s.required_sources),
                }
                for s in st.session_state.plan
            ]
        )
        st.dataframe(df, use_container_width=True, hide_index=True)


# ---------------------------------------------------------------------------
# Прогрес и резултати
# ---------------------------------------------------------------------------

with st.expander("📊 Прогрес", expanded=False):
    if st.session_state.plan:
        total = len(st.session_state.plan)
        done = len(st.session_state.reports or [])
        st.progress(done / total if total else 0)
        st.caption(f"{done}/{total} раздела готови")
    else:
        st.caption("Качи тръжна документация и започни планирането")

if st.session_state.reports:
    with st.expander("📑 Написани раздели", expanded=False):
        for report in st.session_state.reports:
            written = report.written
            flags = []
            if report.issues:
                flags.append(f"⚠️ {len(report.issues)} проблема")
            if report.sanitized_citations:
                flags.append(f"🚫 {report.sanitized_citations} отхвърлени цитата")
            if written.placeholder_count:
                flags.append(f"🔎 {written.placeholder_count} за проверка")
            if report.warnings:
                flags.append(f"⚖️ {len(report.warnings)} за приложимост")
            suffix = f" ({', '.join(flags)})" if flags else " ✅ верифициран"
            st.markdown(f"**{written.section.index}. {written.section.title}**{suffix}")
            with st.container(border=True):
                st.markdown(written.text)
                if report.warnings:
                    st.markdown("**⚖️ Провери приложимостта (стойности от "
                                "минали оферти):**")
                    for w in report.warnings:
                        st.markdown(f"- {w}")
                if report.evidence:
                    with st.expander(
                        f"🔍 Доказателства (раздел {written.section.index}) — "
                        "откъсите, подадени на писаря"
                    ):
                        for group, chunks in report.evidence.items():
                            for c in chunks:
                                page = (f", стр. {c['page']}"
                                        if c.get("page") is not None else "")
                                st.markdown(
                                    f"**[{group}] {c['source']}{page}** "
                                    f"(сходство {c.get('score', '—')})")
                                st.text(c["text"][:600])


# ---------------------------------------------------------------------------
# Чат
# ---------------------------------------------------------------------------

for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])

if prompt := st.chat_input("Питай или дай инструкция..."):
    say("user", prompt)
    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        if st.session_state.plan and st.session_state.reports is None:
            # feedback по плана → прегенериране
            with st.spinner("Прегенериране на плана с твоята обратна връзка..."):
                try:
                    plan = chat_handler.generate_plan(
                        st.session_state.tender_text, feedback=prompt
                    )
                    st.session_state.plan = plan
                    response = (f"Планът е обновен: {len(plan)} раздела, "
                                f"~{sum(s.target_pages for s in plan):.0f} страници.")
                except Exception as exc:
                    response = f"Грешка при прегенериране: {exc}"
        elif st.session_state.tender_text is None:
            response = ("Първо качи тръжната документация в страничния панел и "
                        "натисни „Индексирай тръжната док.“ После генерирай план.")
        else:
            response = ("Работният процес е: 📋 план → ✍️ писане → 📄 експорт. "
                        "Обратна връзка по плана можеш да дадеш тук в чата, преди "
                        "да започне писането.")
        st.markdown(response)
        say("assistant", response)
        st.rerun()

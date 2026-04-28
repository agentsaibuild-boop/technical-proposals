# Technical Proposals Agent — Знание за проекта

## Цел

Чат-агент, който автоматично пише **технически предложения за строителни обществени поръчки в ЦАИС** (Централизирана автоматизирана информационна система — България). Изход: ~80 страници кохерентен български технически текст.

## Ключово изискване: anti-халюцинация

Когато потребителят казва "затворена система", той има предвид **агентът да не измисля** — НЕ изолация от облак.
- Всеки факт/число/срок трябва да е цитиран от източник
- Ако източникът липсва → агентът пише `[ИЗИСКВА ПРОВЕРКА]`, не измисля
- Производителности, машини, материали идват САМО от линейния график + стари оферти

## Входове (предварително подавани от потребителя)

1. **Тръжна документация** — PDF/DOCX от ЦАИС за конкретна поръчка
2. **Нормативни актове** — ЗУТ, Наредба №2, БДС, НСССП и др. (готови, в `knowledge/`)
3. **Линеен график** — генериран от [schedule-generator](../schedule-generator/) (срокове, ресурси, последователност)
4. **20 предходни оферти** — корпус от изиграни/спечелени оферти (DOCX/PDF) — индексират се за RAG

## Изход

- Един DOCX файл с пълно техническо предложение, ~80 страници
- Структуриран по стандартните раздели на тръжна процедура
- Цитати към източниците (оферта_X.docx стр. Y, наредба Z чл. N)

## Архитектура

```
technical-proposals/
  app.py                       ← Streamlit chat UI
  src/
    document_indexer.py        ← PDF/DOCX → Markdown → ChromaDB
    rag_retriever.py           ← Семантично търсене с цитати
    section_planner.py         ← Чете тръжна док → план от ~30-40 раздела
    proposal_writer.py         ← Section-by-section генериране
    citation_checker.py        ← Reviewer, проверява цитати
    export_docx.py             ← python-docx експорт с кирилица
  knowledge/                   ← Нормативи (ЗУТ, БДС, НСССП)
  archive/                     ← 20 стари оферти (gitignored — чувствителни)
  processed/                   ← Markdown след preprocessor (gitignored)
  requirements.txt
  KNOWLEDGE.md                 ← този файл
```

## Стек (решен)

| Слой | Избор | Причина |
|------|-------|---------|
| UI | Streamlit | Консистентност с schedule-generator |
| Worker AI | Anthropic Sonnet 4.6 | Дълъг BG текст + следване на правила за цитиране |
| Reviewer AI | Anthropic Sonnet 4.6 | Проверка за нецитирани твърдения |
| Vector store | ChromaDB | Локален, прост, multilingual embedding |
| PDF → MD | rag/preprocessor (от ai-agent) | Готов модул, виж по-долу |
| DOCX export | python-docx | Кирилица OK |

## Преизползване от съседни проекти

### От `/home/nikolay-zarov/ai-agent/rag/`

Готов е цял `preprocessor/` слой за PDF → структуриран Markdown:

| Файл | Какво прави |
|------|-------------|
| `preprocessor/extractor.py` | PyMuPDF extractor — text + tables + images, font-size heading detection |
| `preprocessor/assembler.py` | Сглобява Markdown с YAML frontmatter, тагва cross-references (Чл., ал., т.) |
| `preprocessor/processor.py` | Главен entry point — `process(pdf_path) → markdown + meta.json` |
| `preprocessor/vision.py` | Vision API за описване на изображения (с кеш) |
| `preprocessor/office_extractor.py` | DOCX/XLSX extractor |
| `preprocessor/toc_extractor.py` | Извлича съдържание |
| `preprocessor/modal_processors.py` | Type-specific (закон/наредба/учебник) обработка |
| `pipeline/chunker.py` | Структуриран chunker (Член/Алинея/Точка за закони) |
| `pipeline/indexer.py` | Qdrant indexer |
| `pipeline/batch_processor.py` | Batch обработка |

**Стратегия:** import от `ai-agent/rag/preprocessor` като библиотека ИЛИ копирай нужните файлове. Препоръка: import — за да получаваш ъпдейти.

### От `/home/nikolay-zarov/schedule-generator/`

| Файл | Какво взимаме |
|------|---------------|
| `src/file_manager.py` | PDF/Excel/DOCX → JSON конвертиране |
| `src/ai_router.py` | Anthropic API wrapper с fallback |
| `src/export_pdf.py` | DejaVu Sans fonts за кирилица |
| `knowledge/` | Seed данни за ВиК домейн (вече копирани в rag/knowledge/) |

## Workflow на агента

```
1. User качва тръжна документация → PDF/DOCX
2. document_indexer:
   - Преобразува през rag/preprocessor → Markdown
   - Чанкира → ChromaDB
3. section_planner (Sonnet):
   - Чете цялата тръжна документация
   - Генерира план: ~30-40 раздела
   - User одобрява плана в чата
4. За всеки раздел (loop):
   - rag_retriever взима 3-5 най-подобни откъса от 20-те оферти
   - + релевантни нормативи
   - + релевантни срокове от линейния график
   - proposal_writer (Sonnet) пише 2-3 страници със strict citation prompt
   - citation_checker (Sonnet, fresh context) маркира нецитирани твърдения
   - Ако > 0 проблеми → loop с feedback
5. export_docx сглобява всички раздели в един DOCX
```

## Anti-halluciation tactics

1. **Структуриран prompt:** "Пиши само факти от подадените източници. Ако източник липсва, пиши [ИЗИСКВА ПРОВЕРКА]. Не измисляй числа."
2. **Citation enforcement:** Всеки абзац трябва да завършва с `[източник: X]`
3. **Whitelist числа:** Производителности, машини, материали идват САМО от ChromaDB. Ако retrieval върне 0 резултата → въпрос към user
4. **Fresh-context reviewer:** Втори Sonnet чете раздела БЕЗ да вижда контекста на писаря — само текста и източниците. Маркира всеки нецитиран факт
5. **Структуриран план първо:** User одобрява плана преди писане → агентът не може да "избяга" в нерелевантни теми

## Git репо

- Local: `/home/nikolay-zarov/technical-proposals/`
- Remote: `https://github.com/agentsaibuild-boop/technical-proposals.git`
- Branch: `main`
- `archive/` (стари оферти) — gitignored (чувствителни данни)
- `processed/` (генерирани Markdown файлове) — gitignored (regen-able)
- `.env` — gitignored (API keys)

## TODO checkpoints

- [ ] requirements.txt
- [ ] .gitignore
- [ ] src/ скелет с stubs
- [ ] document_indexer през rag/preprocessor
- [ ] ChromaDB setup
- [ ] section_planner с тръжен PDF
- [ ] proposal_writer loop
- [ ] citation_checker
- [ ] export_docx
- [ ] Streamlit chat UI
- [ ] First end-to-end test с 1 тръжна процедура

## Важни правила (от потребителя)

- **Не халюцинирай.** Цитати са задължителни. Без източник → `[ИЗИСКВА ПРОВЕРКА]`.
- **Документацията е готова** — потребителят я подава, агентът НЕ я генерира
- **Линейният график е готов** — идва от schedule-generator, агентът НЕ го прави
- **20-те оферти са референция за стил/качество** — агентът ги имитира, не ги копира

## Версия
0.1.0 (skeleton phase)

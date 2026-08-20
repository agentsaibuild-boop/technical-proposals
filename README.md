# Technical Proposals Agent — ЦАИС

Чат-агент, който пише технически предложения (~80 стр.) за строителни обществени
поръчки в ЦАИС, с RAG върху минали оферти и strict anti-халюцинационни правила:
всеки факт е цитиран `[източник: файл, стр. N]`, а факт без източник става
`[ИЗИСКВА ПРОВЕРКА]` вместо измислен. Детайли: [KNOWLEDGE.md](KNOWLEDGE.md).

## Инсталация на нов компютър (Windows)

Репото съдържа **само кода** — данните (минали оферти, API ключ, индекси) са
изключени от git и се набавят локално.

1. **Python 3.14.6** — от [python.org/downloads](https://www.python.org/downloads/).
   При инсталацията сложи отметка **"Add Python to PATH"**.

2. **Изтегли кода** — или `git clone https://github.com/agentsaibuild-boop/technical-proposals.git`,
   или бутона **Code → Download ZIP** в GitHub (не изисква git) и разархивирай.

3. **Инсталирай зависимостите** — отвори Command Prompt в папката на проекта:

   ```
   py -3.14 -m venv .venv
   .venv\Scripts\python.exe -m pip install -r requirements.txt -c constraints-py314.txt
   ```

   (Тегли ~2 GB библиотеки; отнема няколко минути.)

4. **API ключ** — копирай `.env.example` като `.env` и на първия ред постави
   валиден Anthropic API ключ (Console → API Keys → Create key). Всеки потребител
   може да ползва собствен ключ от същия Console акаунт.

5. **Минали оферти (по избор, но препоръчително)** — създай папка `archive\` в
   проекта и копирай в нея PDF/DOCX файловете на предишните технически
   предложения (те се предават отделно — по USB/Drive, не са в репото).

6. **Нормативи (по избор)** — сложи ЗУТ, Наредба №2, БДС и др. в `knowledge\`.

## Стартиране

Двоен клик на **START.bat** (или `\.venv\Scripts\streamlit run app.py`).
Отваря се браузър на `http://localhost:8501`. Черният прозорец е сървърът —
не го затваряй, докато работиш.

При първо стартиране: натисни **🔄 Преиндексирай архив + нормативи** (тегли
~1 GB embedding модел еднократно и индексира документите).

**Безплатен тест:** двоен клик на **SIMULATION.bat** — целият процес работи
с локално симулирани AI отговори ($0). Жълт банер показва режима. Текстът от
симулация НЕ подлежи на оценка за качество.

## Работен процес

1. **Качи** тръжната документация и линейния график в страничния панел → **📥 Индексирай**

   > ⚠️ **Кои документи в слот 1 „Тръжна документация“:** качи ВСИЧКИ файлове
   > от поръчката, които описват изисквания — не само Техническата спецификация
   > (тя дава обхвата на дейностите). Изискванията към СЪДЪРЖАНИЕТО на ТП
   > най-често са в **Документацията/Указанията към участниците**, понякога в
   > отделен описан **Образец**, а в някои поръчки — в **Методиката за оценка**.
   > Планерът приоритизира точно тези документи при определяне на структурата.
2. **📋 Генерирай план** → прегледай таблицата; корекции пишеш в чата долу
3. **✍️ Напиши разделите** — retrieve → писане → независим reviewer за цитати →
   ревизия (30–60+ мин за пълен документ)
4. **📄 Експорт DOCX** → свали файла; в Word потърси `ИЗИСКВА ПРОВЕРКА` и
   попълни ръчно местата без източник

## Разходи

Индексирането и търсенето са локални и безплатни. API се ползва само при
план (~$0.30) и писане (~$5–15 за пълен документ с Claude Sonnet 4.6).

## Структура

| Файл | Роля |
|---|---|
| `app.py` | Streamlit UI |
| `src/document_indexer.py` | PDF/DOCX/XLSX → Markdown → ChromaDB |
| `src/rag_retriever.py` | Семантично търсене с цитати |
| `src/section_planner.py` | Тръжна док. → план от раздели |
| `src/proposal_writer.py` | Писане по раздел (strict citations) |
| `src/citation_checker.py` | Fresh-context reviewer |
| `src/export_docx.py` | Финален DOCX |
| `src/chat_handler.py` | Оркестрация на целия workflow |

# Development verification

The checked Python version is recorded in `.python-version`. Reproduce the
verified Python 3.14 environment with exact constraints:

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt -c constraints-py314.txt
```

The offline quality gates make no provider calls and require no API key:

```powershell
.\.venv\Scripts\python.exe -m pytest --cov
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m mypy
.\.venv\Scripts\python.exe -m pip check
```

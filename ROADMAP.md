# Roadmap — по професионалното ревю от август 2026

Външно ревю (пълният текст по-долу, запазен дословно) оцени продукта като
„силна вертикална концепция с достоверен инженеринг“, но НЕ готов за
комерсиален пилот. Централната му теза: **проследимост ≠ коректност** —
системата доказва, че фактът идва от файл и страница, не че покрива поръчката.

## Статус на препоръките

### Tier 1 — конкретните кодови дупки (ЗАВЪРШЕН)

- [x] Цитат без страница към източник СЪС страници вече не минава валидация
- [x] Два експортни режима: работна версия (воден знак „РАБОТНА ЧЕРНОВА — НЕ Е
  ЗА ПОДАВАНЕ“ на всяка страница + приложение с неразрешените проблеми) и
  чиста версия (цитатите премахнати; блокирана при неверифицирани раздели,
  освен при изрично одобрение)
- [x] Бюджетът резервира консервативната цена на следващата заявка ПРЕДИ
  извикване — лимитът е истински таван, не праг за спиране

### Tier 2 — входно интервю + класификация на документи (ЗАВЪРШЕН)

- [x] Съдържателна класификация на качените документи (не по име на файл)
- [x] Интервю с 10-те въпроса от ревюто преди генериране на план
- [x] Отговорите влизат в контекста на планирането
- [x] Класове документи от ревюто: разяснения/кориджендуми (най-висок
  приоритет), проект на договор, КСС, чертежи, образец, указания за подаване

### Tier 3 — стратегическият пивот (ЧАСТИЧНО ЗАВЪРШЕН — 3a/3b/3c кодирани, чакат реален тест)

- [x] **Матрица на изискванията**: извличане документ по документ (на части
  — решава и отрязания контекст), тип+тежест+локация, свързване с плана,
  метрики за покритие; чистият експорт се блокира при непокрито
  mandatory/scored изискване; изискванията на раздела влизат в промпта на
  писаря. (Оставащо: отговорник/одобрение per изискване)
- [x] **Регистър на каноничните факти**: AI предлага, човек одобрява в
  редактор; одобрените влизат във всеки раздел като цитируем приоритетен
  източник „Регистър на фактите“
- [x] **Правила за приложимост** (v1): писарят е инструктиран минали оферти
  = стил/общи описания; детерминиран детектор маркира числови стойности,
  цитирани към минала оферта → предупреждение „провери приложимостта“ per
  раздел. (Оставащо: метаданни на архива + одобрителен workflow)
- [x] **Преглед на доказателства** (v1): всеки раздел пази откъсите, от
  които е писан (checkpoint), и UI ги показва — група, файл, страница,
  сходство, текст. (Оставащо: per-твърдение approve/reject/edit)
- [ ] **Бенчмарк**: 5–10 пълни исторически поръчки, метрики от ревюто
  (>98% открити задължителни изисквания, 100% валидни цитати, >95% подкрепа,
  >50% спестено експертно време, 0 неверни ангажименти)
- [ ] Immutable evidence identifiers (hash+span вместо име+страница)
- [ ] Hybrid retrieval (BM25 + dense + reranker + exact identifier match)
- [ ] OCR; попълване на официалния образец; инсталатор/Docker за деплой

## Одит (a) — false-covered и export-gate bypasses (август 2026)

Фокусиран преглед по искане на второто ревю. Констатации и действия:

**Какво ГАРАНТИРАТ гейтовете днес (честна семантика):**
- „Покрито“ = изискването има НАЗНАЧЕН раздел в плана — НЕ „доказуемо
  отговорено в написания текст“. Кодът, UI и съобщенията вече го казват
  изрично. Проверката „отговорено ли е“ е следващ етап (requirement states).
- Верифициран раздел = всички цитати сочат реално подадени откъси (файл+
  страница) И AI одиторът не е намерил неподкрепени твърдения. НЕ гарантира
  приложимост/изпълнимост.

**Затворени fail-open дупки:**
- [x] Mapping: липсващо req_id в отговора на модела вече е ГРЕШКА
  (check_mapping_complete), не мълчаливо „непокрито“; свързването е на
  партиди по 80; отрязан отговор се отхвърля
- [x] Извличане: отрязан по max_tokens отговор се отхвърля; частите се
  застъпват (3k символа); дубликатите от застъпването се премахват
- [x] UI: „Извлечени изисквания“ / „С назначен раздел“ вместо претенция за
  пълнота/покритие

**Известни, документирани bypasses (отворени, в Tier 3 остатъка):**
- approved_despite_issues е ЕДИН глобален чекбокс, който отключва и
  неверифицирани раздели, и непокрити изисквания — без роля/причина/одит
  запис. Планирано: per-item одобрения с автор и причина.
- Одобрен факт с грешна стойност би надделял над документите (регистърът е
  с най-висок приоритет). Планирано: прецеденс разяснения > текущи документи
  > одобрени факти + блокиране при конфликт.
- Детекторът за приложимост хваща само числови стойности; имена на персонал/
  машини/сертификати минават без предупреждение.

## Бенчмарк (b)

- benchmark/PROTOCOL.md — протокол за първите 5 пълни поръчки
- benchmark/make_scoring_sheet.py — генерира scoring sheet (Инструкции/
  Поръчка/Изисквания/Раздели/Факти/Метрики с автоматични формули по целите
  от ревюто); --prefill зарежда извлечените изисквания на текущата поръчка

## Позициониране (от ревюто)

> „Traceable technical-proposal copilot that reduces drafting work and exposes
> risks for expert review“ — НЕ „AI, който произвежда защитимо 80-странично
> предложение“.

---

# Пълният текст на ревюто (дословно)

This is a strong vertical-product concept with credible engineering, but it is not yet ready to be marketed as a reliably verified proposal-production system.

My stage-adjusted scores:

| Area | Score |
|---|---|
| Problem and customer value | 9/10 |
| Product differentiation | 8/10 |
| Technical architecture | 7.5/10 |
| Usability and deployment | 6/10 |
| Validation evidence | 5.5/10 |
| Commercial potential | 8/10 |
| Current production readiness | 6/10 |

The best positioning is:

A traceable technical-proposal copilot that reduces drafting work and exposes risks for expert review.

Not:

"An AI that produces a defensible 80-page proposal."

I reviewed both the uploaded description and the current public source code. I did not run a complete tender through the application, so this is a design-and-code review rather than an end-to-end acceptance test.

## What is genuinely good

### 1. The problem is narrow, expensive and painful

You are not building a generic "write documents with AI" product. You are addressing a repeated, specialized workflow where firms already spend many professional hours assembling similar but contract-specific material.

That is a much better business opportunity than a horizontal writing assistant.

### 2. The human-in-the-loop philosophy is correct

The document is unusually honest about the product's limitations:

It produces a working draft. It does not replace an engineer. Missing facts become visible markers. The final submission remains a human responsibility.

That honesty increases trust. Keep it.

### 3. The anti-hallucination architecture is materially better than prompt-only solutions

The current code implements: deterministic checking that a cited filename and page were present in the retrieved context; a reviewer that sees both the generated text and retrieved excerpts; fail-closed handling of reviewer failures; replacement of invalid citations; checkpointing and cost tracking.

The 21 tests are focused on meaningful failure scenarios rather than cosmetic coverage: invented sources, invented pages, filenames containing commas, malformed model JSON and reviewer failures.

### 4. The workflow reflects real procurement practice

Prioritizing: documentation/instructions and the required template; evaluation methodology; technical specification — is directionally correct. It is significantly better than treating the technical specification as the sole source of proposal structure. The planner prompt and interface both implement this hierarchy.

### 5. The economics are attractive

An estimated API cost around $8–10 is insignificant relative to the cost of engineering and tender-specialist time. The value proposition should therefore be based on: professional hours saved; fewer missed requirements; faster tender turnaround; better reuse of company knowledge — not on cheap AI generation.

## The largest weakness: traceability is not correctness

The product currently combines several different ideas under "verification":

1. The cited file exists.
2. The cited page was retrieved.
3. The excerpt supports the sentence.
4. The sentence is applicable to this project.
5. The overall proposal satisfies the tender.
6. The company can actually perform what it promises.

Only the first two are deterministic today. The AI reviewer attempts number three. Numbers four through six remain primarily human responsibilities.

That distinction should be explicit everywhere in the interface and marketing.

## Concrete technical gaps

### Page-less citations can pass validation

The citation parser treats page numbers as optional. If a known PDF is cited without a page number, the deterministic checker accepts it because it checks the page only when one was provided. DOCX documents also have no page anchors in the current extractor.

Therefore, the current statement "every fact is traceable to file and page" is slightly stronger than the implementation.

Replace filenames and optional pages with immutable evidence identifiers: PDF: file hash + page + text span or bounding box; DOCX: file hash + heading path + paragraph index; XLSX: file hash + sheet + cell range; all formats: chunk ID and exact quoted excerpt.

### An unsupported claim can remain in an exported document

After two revisions, the final sanitizer replaces citations that reference invalid files or pages. It does not automatically remove a claim that has a valid-looking citation but is still judged unsupported by the reviewer.

The section remains marked unverified, but the application still permits DOCX export whenever reports exist.

Use two export modes: Review draft: export allowed, prominently watermarked, unresolved issues included. Submission candidate: blocked until every critical issue is resolved or explicitly approved by an authorized user.

### The planner is order-dependent

For large inputs, the planner receives the first 300,000 characters of the concatenated documents. Requirements near the end may be excluded. The interface warns about this, but warning the user does not eliminate the structural risk.

Instead: classify every uploaded document; extract requirements document by document; summarize each document separately; build the plan from those structured requirements; retain links to the original evidence.

### Document completeness is inferred from filenames

The application looks for words such as "методика" and "образец" in filenames. This is acceptable as an early warning, but too fragile for a quality gate.

Classify documents from their content and ask the user to confirm the classification.

### Retrieval is currently basic

Retrieval uses one query composed of the section title and brief, fixed top-k values, dense-vector similarity and a fixed threshold. There is no hybrid keyword retrieval, query decomposition or reranking.

For procurement documents, exact terms, identifiers, quantities, standards and article references matter. Add: dense semantic retrieval; BM25 or full-text keyword search; metadata filters; query decomposition; a cross-encoder reranker; exact identifier matching for standards, clauses and activity codes.

### The budget limit can overshoot

The code checks accumulated cost before making the next API call. It does not reserve or estimate the possible cost of that call, so one large request can take the session above the configured limit.

Call it a "budget stop threshold" unless you add pre-call token estimation and a reserved maximum-output cost.

## What I would build next

### Priority 0 — before a paid production pilot

#### 1. Requirements compliance matrix

This should become the product's central object, not the 80-page document.

Each requirement should contain: requirement_id, source_document, source_location, exact_requirement, type (mandatory | scored | informational), evaluation_weight, proposal_sections, supporting_evidence, status (covered | partial | missing | conflict), human_owner, approval.

The document should be generated from this matrix.

This creates a machine-checkable answer to: "Did we cover everything the contracting authority will evaluate?"

#### 2. Canonical facts registry

Create one project-level source of truth for: duration; start/end assumptions; personnel; machines; materials; quantities; productivity; standards; subcontractors; certificates; warranties.

Sections should reference these facts rather than independently regenerating them. This addresses the acknowledged cross-section consistency problem.

#### 3. Source applicability rules

Past proposals should not be treated as equivalent to current tender documents.

Recommended priority: current clarifications and corrigenda; current instructions, template and methodology; current specification, drawings, KSS and schedule; approved company profile; current legislation and standards; previous offers.

By default, previous offers should be usable for style and generic process descriptions only. Reuse of project-specific commitments should require matching metadata and human approval.

#### 4. Evidence review interface

For every generated claim, let the reviewer click and see: generated sentence; exact source excerpt; source location; source category; applicability warning; approve, reject or edit.

Do not make professionals manually search a PDF to verify every citation.

#### 5. Real benchmark

The existing three-section test is encouraging, but too small to justify production claims. Run at least: 5–10 complete historical tenders; several construction categories; successful and unsuccessful past submissions; scanned and digitally generated documentation; documents with contradictory amendments.

Measure:

| Metric | Target |
|---|---|
| Mandatory requirements detected | >98% |
| Mandatory requirements covered | 100% before clean export |
| Citation location validity | 100% |
| Human-rated evidence support | >95% |
| Cross-section contradictions | <1 critical issue/document |
| Expert editing time saved | >50% |
| Incorrect company commitments | 0 |

Do not use win rate as the first success metric. Too many factors outside the proposal affect awards.

## Answers to the six professional questions

### 1. Is the document hierarchy correct?

Mostly yes, but add several document classes: contracting-authority clarifications and answers; corrigenda and amended documents; draft contract and special contractual conditions; KSS/bill of quantities; drawings and design materials; mandatory technical-proposal template; submission instructions and file-format constraints; environmental, social or funding-program requirements.

Clarifications and amendments should have the highest precedence because they may modify earlier documents.

### 2. Is the verification logic sufficient?

It is sufficient for calling the output traceable. It is not yet sufficient for calling it defensible or compliant.

Also verify: complete coverage of mandatory requirements; complete coverage of scoring criteria; consistency between sections; consistency with KSS, schedule and price proposal; applicability of reused historical material; current validity of standards and certificates; absence of unauthorized commitments; absence of qualifications or deviations prohibited by the tender; approval by the responsible engineer and tender specialist.

### 3. When are past offers risky?

They are risky when they contain: productivity based on different soil, access or quantities; machines not currently owned or available; named personnel no longer employed; subcontractors not participating in the current tender; project-specific methods; old standards or legislation; durations derived from another schedule; commitments that increase current contractual risk; client-specific terminology; guarantees or response times not approved for the current bid.

Add metadata to every historical document: year, work type, contract size, terrain, technology, result, validity and approved reuse categories.

### 4. How should methodology coverage be formalized?

Parse the methodology into atomic evaluation criteria. Example:

    M-03
    Criterion: Organization of construction activities
    Weight: 12 points
    Required elements:
      M-03.1 sequence of activities
      M-03.2 allocation of responsibilities
      M-03.3 coordination mechanisms
      M-03.4 reaction to delays
    Mapped sections: 6.2, 6.4, 11.1
    Coverage: complete
    Evidence: methodology.pdf, page 18

The clean export should be blocked when any mandatory criterion has no mapped section or any scored subcriterion has incomplete coverage.

### 5. Is the human/machine division complete?

Add mandatory human approval for: chosen construction technology; resource availability; personnel and subcontractors; productivity and duration; compliance with pricing and schedule; contractual commitments; deviations and assumptions; the final clean document.

The machine should extract, compare, draft and flag. The human should authorize what the company is promising.

### 6. Ten questions for the intake interview

1. Which uploaded documents are the latest authoritative versions, including clarifications and amendments?
2. Is there a mandatory technical-proposal template or prescribed section order?
3. Which methodology elements are mandatory, and which earn additional points?
4. What is the authoritative project scope, including options, stages and excluded work?
5. Which schedule and KSS versions are approved for this submission?
6. Which personnel, equipment, certificates and facilities may actually be committed?
7. Are subcontractors or third parties involved, and what may be stated about them?
8. Which historical offers are technically comparable to this project?
9. What project-specific constraints must influence the method: access, utilities, soil, traffic, occupied premises or environmental restrictions?
10. Which statements require internal management, legal or engineering approval before inclusion?

## Product and business advice

### Position it as assurance, not generation

The strongest headline is not "Generate 80 pages." It is: "Turn tender requirements into a traceable, reviewable technical proposal without missing scored criteria."

Generation will become commoditized. Your defensibility lies in: requirement extraction; firm-specific knowledge; evidence mapping; consistency checking; approval history; template integration; domain-specific benchmark data.

### Target customer

The best initial customer is likely a construction company that: submits tenders repeatedly; has an archive of previous proposals; has at least one tender specialist; repeatedly operates in similar construction categories; loses substantial time copying and adapting old documents.

This is likely a high-touch B2B product, not a self-service mass-market SaaS.

### Deployment

The current local Streamlit setup is appropriate for a prototype, but the installation requires Python, large dependencies, an embedding model and an API key.

For commercial deployment, provide one of: signed Windows installer; managed private-cloud deployment; Dockerized on-premises deployment; centrally managed desktop client.

Include encrypted storage, project separation, backups, audit logs and configurable retention.

## Bottom line

This is worth continuing.

It is more thoughtfully designed than most "RAG document generator" prototypes, particularly because you have confronted failure modes rather than hiding them.

The next leap is not better prose. It is transforming the system from:

retrieve → write → check citations

into:

extract obligations → build compliance model → approve facts → generate → verify coverage and consistency → human sign-off

Achieve that, and the product could move from a useful internal automation tool to a credible specialized tender platform.

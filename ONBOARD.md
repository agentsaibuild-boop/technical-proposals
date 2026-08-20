# ONBOARD.md — code-derived analysis of `technical-proposals`

> **Scope and method.** This document was written by reading *the source code only*
> (`app.py`, `src/*.py`, `tests/*.py`, `benchmark/*.py`, `*.bat`, `.env.example`,
> `requirements.txt`, `.gitignore`, `.gitattributes`). The repository's own prose
> documents were deliberately excluded as evidence — every claim below is traceable
> to a file and line. Where I could not execute something, I say so explicitly and
> give the command to verify it.
>
> **Environment note.** No `.venv` exists in this checkout and none of the runtime
> dependencies are importable from the system Python (3.14.7 at `C:\Python314`).
> No `ANTHROPIC_API_KEY`, no `.env`, no `ant` CLI. So: the test suite was **not**
> executed, and token counts were **not** measured against the live tokenizer.
> Everything marked *(estimated)* below is arithmetic over the code's own constants,
> not a measurement.

---

## 1. What the system actually does

It is a **local, single-process Streamlit application that drafts a Bulgarian
construction-tender technical proposal (~80 A4 pages) from the tender's own
documents, using RAG over the firm's past proposals, and refuses to state any
specific fact it cannot cite back to a retrieved excerpt.**

The domain is ЦАИС (the Bulgarian centralised public-procurement system). The
non-negotiable product property, visible everywhere in the code, is *anti-fabrication*:
a concrete claim either carries `[източник: <file>, стр. <N>]` that resolves to a
chunk actually placed in the model's context, or it is replaced by the literal
marker `[ИЗИСКВА ПРОВЕРКА]` (`src/config.py:89`) for a human to fill in.

The pipeline, as implemented:

```
 upload  ─►  convert (PDF/DOCX/XLSX → Markdown w/ page markers)  ─►  chunk  ─►  ChromaDB
                                                                                  │
 intake interview  ── classify docs by content + ask ≤10 questions ────────┐       │
 requirements matrix ── extract atomic requirements per document ──────────┤       │
 facts registry    ── propose canonical project values, human approves ────┤       │
                                                                          ▼       │
 section planner ── tender text (≤300k chars) + intake context ──► JSON plan of    │
                                                                  25–40 sections   │
                                                                          │       │
        ┌─────────────────────────── per section ──────────────────────────┘       │
        ▼                                                                          │
   retrieve (4 collections, per-collection top-k)  ◄────────────────────────────────┘
        ▼
   write_section  (strict-citation system prompt + the section's requirements)
        ▼
   _check = validate_citations (deterministic, $0)  +  review_section (AI auditor)
        ▼
   while issues and revisions < 2:  patch-revise → re-check
        ▼
   sanitize_citations  (any surviving invalid citation → [ИЗИСКВА ПРОВЕРКА])
        ▼
   checkpoint to disk (processed/sections/section_NNN.json)
        ▼
 export DOCX:  "draft" (watermark + citations + issues annex)  |  "clean" (gated)
```

Three execution modes, selected in `src/config.py` and routed in
`src/anthropic_client.py:complete()` (`:129–189`):

| Mode | Trigger | Behaviour |
|---|---|---|
| Simulation | `SIMULATION_MODE=1` | `src/simulator.py` fabricates model responses locally from the *real* retrieved excerpts. $0. Exercises every gate, checkpoint and export path. |
| OpenRouter | `OPENROUTER_API_KEY` set | Raw `httpx.post` to the OpenAI-compatible endpoint (`:213–252`). |
| Anthropic | default | Official SDK, `client.messages.create`. |

---

## 2. Architecture as implemented

### 2.1 Module map

| File | LoC | Responsibility |
|---|---:|---|
| `app.py` | 578 | All UI. Sidebar uploads, input-status panel, three expanders (intake / requirements / facts), the 📋/✍️/📄 buttons, plan table, per-section results with evidence, chat. |
| `src/config.py` | 90 | Every tunable. Paths, model IDs, token caps, char budgets, thresholds, prices, `MAX_BUDGET_USD`. All env-overridable via `python-dotenv`. |
| `src/anthropic_client.py` | 374 | **The single door to any LLM.** Mode routing, budget reservation, usage/cost accounting by role, truncation detection, and the JSON repair layer. |
| `src/document_indexer.py` | 317 | PyMuPDF/python-docx/openpyxl → Markdown; scanned-PDF guard; char-based chunking; ChromaDB collections. |
| `src/rag_retriever.py` | 94 | Dense query per section over 4 collections, similarity floor, citation formatting. |
| `src/intake.py` | 222 | Content-based document classification (9 classes) + ≤10 targeted questions; answers feed the planner. |
| `src/requirements_matrix.py` | 331 | Atomic requirement extraction (overlapping windows + recursive auto-split), batched mapping to plan sections, coverage report. |
| `src/facts_registry.py` | 154 | AI-proposed canonical project values; human approval; approved set injected into *every* section as a synthetic citable source. |
| `src/section_planner.py` | 134 | Tender → JSON plan; sanity gates (truncation, minimum section count); renumbering. |
| `src/proposal_writer.py` | 239 | Section writing + **patch-based revision** (`apply_patches` / `revise_with_patches`). |
| `src/citation_checker.py` | 265 | Three verification layers + past-offer applicability detector. |
| `src/export_docx.py` | 190 | Two export modes, watermark, issues annex, citation stripping. |
| `src/chat_handler.py` | 600 | Orchestration, disk persistence, checkpointing, export gates. |
| `src/simulator.py` | 193 | Deterministic offline stand-in for the model. |
| `benchmark/` | 361 | Run manifest (SHA-256 of every input) + Excel scoring sheet with live metric formulas. |
| `tests/` | 1,072 | **74 test functions** across 11 files (note: no `conftest.py`, no pytest config). |

**Total: ~4,200 LoC of Python.** Small enough to hold in your head; the density of
guard logic is unusually high for that size.

### 2.2 State — everything lives on disk, nothing in a database

There is no server-side database beyond ChromaDB. Durable state is a set of JSON
and Markdown files under `processed/` (all gitignored):

| Path | Written by | Purpose |
|---|---|---|
| `processed/<stem>.md` | `document_indexer` | Converted Markdown, with `<!-- стр. N -->` page markers |
| `processed/_current_tender.txt` | `chat_handler:82` | Concatenated tender text → survives restart |
| `processed/_tender_files.json`, `_schedule_files.json` | `chat_handler:84,236` | Which files are in which slot |
| `processed/_intake.json`, `_intake_answers.json` | `intake` | Classification + human answers |
| `processed/_requirements.json` | `requirements_matrix` | The compliance matrix |
| `processed/_facts.json` | `facts_registry` | Canonical facts + approval flags |
| `processed/_plan.json` | `chat_handler:327` | The section plan → survives restart |
| `processed/_plan_raw.txt` | `section_planner:102` | Raw planner output, so a parse failure can be debugged **without paying for a second call** |
| `processed/sections/section_NNN.json` | `chat_handler:save_checkpoint` | One checkpoint per completed section: text, sources, issues, revisions, warnings, **and the evidence excerpts** |

This design choice is the right one for this product: a Streamlit rerun, a browser
close, a crash, or a budget stop never loses paid work. `load_checkpoints`
(`chat_handler:472`) re-attaches checkpoints only when *both* index and title match
the current plan, so a re-plan correctly invalidates them (`generate_plan` calls
`clear_checkpoints` at `:325`).

### 2.3 The verification model — precisely what the code guarantees

This is the heart of the system and worth stating exactly, because the difference
between the three layers matters:

**Layer 1 — `validate_citations` (`citation_checker.py:88–142`). Deterministic, $0.**
Builds `allowed = {normalised filename: {pages}}` from the chunks actually passed to
the writer, then walks every `[източник: …]` match. Three rejection rules:

* filename not in the allowed set → *"вероятно е измислен"*;
* page given but not among the retrieved pages for that file → rejected;
* **page omitted while that file has paged chunks → rejected** (`:130–141`). This
  closes the obvious hole where a model drops the page number to dodge validation.

Sources with no pages at all (DOCX, XLSX, the synthetic *Регистър на фактите*) are
legitimately citable without a page.

**Layer 2 — `review_section` (`:169–221`). An AI auditor on a fresh context**, given
the text *and* the excerpts, asked to flag uncited specifics and claims the cited
excerpt does not support. It is **fail-closed on failure**: an API exception (`:196`)
or an unparseable response (`:203`) returns a synthetic issue
`REVIEWER_FAILED_QUOTE`, so a broken auditor can never read as "clean". The tests
in `tests/test_reviewer_failclosed.py` assert exactly this.

**Layer 3 — `sanitize_citations` (`:145–166`). Last-resort rewrite.** Any citation
that still fails the Layer-1 rules after all revisions is *replaced* by
`[ИЗИСКВА ПРОВЕРКА]`. An invalid citation therefore cannot reach the DOCX.

**Plus an applicability detector** (`:227–256`): a number appearing within 180
characters before a citation to a *past offer* raises a non-blocking warning. The
premise — a productivity figure from another site may not transfer — is domain-correct.

`SectionReport.verified` (`chat_handler:381`) is `not issues and sanitized == 0`, and
that flag is what gates the clean export (`chat_handler:565`).

### 2.4 Cost control

`complete()` refuses a call *before* making it when
`estimated_cost() + worst_case_call_cost(...) > MAX_BUDGET_USD`
(`anthropic_client.py:164`). `worst_case_call_cost` (`:108–120`) assumes **2 characters
per token for Cyrillic input** and charges the **full `max_tokens`** as output. That is
a genuine reservation, not a threshold check — the distinction matters and the code
gets it right.

Cost is tracked *per role* (`usage_by_role`, `:24`), priced per model family
(`MODEL_PRICES`, `:33–37`), and displayed as a breakdown in the sidebar
(`app.py:147–162`). `resolve_model` (`:50`) sends the `reviewer` role to
`claude-haiku-4-5` and everything else to `ANTHROPIC_MODEL` (default
`claude-sonnet-4-6`).

The price table is **correct** against current Anthropic list pricing:
Haiku 4.5 $1/$5, Sonnet 4.6 $3/$15, Opus $5/$25 per MTok.

---

## 3. Cost model, derived from the code's own constants

Prices: Sonnet 4.6 = $3 in / $15 out per MTok; Haiku 4.5 = $1 in / $5 out.
Token estimate for Bulgarian: **~2.0–2.5 characters per token** (the code itself
assumes 2.0 at `anthropic_client.py:116`). I use 2.0 below, which makes these
figures *upper* estimates for input.

### 3.1 Per written section

| Component | Derivation | Tokens | Cost |
|---|---|---:|---:|
| Writer input — retrieved chunks | (5 offers + 3 regs + 4 tender + 3 schedule) × `CHUNK_SIZE_CHARS` 1500 = 22,500 chars | 11,250 | $0.034 |
| Writer input — system prompt + labels + section requirements | ~3,400 chars | 1,700 | $0.005 |
| Writer output | `target_pages` 2.5 × `CHARS_PER_PAGE` 3000 = 7,500 chars | 3,750 | $0.056 |
| Reviewer (Haiku) input | excerpts + section text | ~15,750 | $0.016 |
| Reviewer output | JSON issue list | ~600 | $0.003 |
| **Clean section subtotal** | | | **~$0.114** |
| One patch-revision round | patch call (Sonnet, in 16k / out 1.2k) + re-check | | +$0.085 |

A 30-section plan therefore lands at roughly:

* **$3.4** if every section passes first time,
* **$6.2** with one revision round each,
* **$8.7** at the `MAX_REVISION_ROUNDS = 2` ceiling.

Note the revision path is genuinely cheaper than the obvious design: `revise_with_patches`
(`proposal_writer.py:97`) asks for `{quote, replacement}` pairs and applies them with
`str.replace`, so a revision pays for ~1.2k output tokens instead of re-emitting the
whole 3.75k-token section. It falls back to a full rewrite only when the patch JSON is
unparseable, empty, or a quote does not literally match (`:129–143`). That is a well-judged
optimisation, and `tests/test_cost_roles.py` covers all four fallback paths.

### 3.2 Per full run

| Stage | Derivation | Estimated cost |
|---|---|---:|
| Intake | 13 docs × `EXCERPT_CHARS` 3000 = 39k chars in, ~3k tok out | ~$0.10 |
| Requirements extraction | step = 30k − 3k overlap = 27k chars → ~23 calls over ~600k chars; 12k `max_tokens` each | ~$2.6 |
| Facts proposal | up to 40k chars **per document** in one call — 14 docs = 560k chars ≈ 280k tokens | ~$0.93 |
| Plan | `PLANNER_CONTEXT_CHARS` 300,000 chars = 150k tok in, ≤16k out | ~$0.57 **per attempt** |
| Requirement→section mapping | `MAP_BATCH_SIZE` 80 → 12 batches for ~950 requirements | ~$0.75 |
| Writing | above | $3.4 – $8.7 |
| **Total** | | **~$8.5 – $13.7** |

Against a default `MAX_BUDGET_USD = 15` (`config.py:70`), **a single full run just fits**.
Two plan regenerations via the chat-feedback path (`app.py:551`), or a couple of
extraction chunks that truncate and trigger the recursive auto-split (each truncated
call is *paid for* and then redone as two calls, so ~3× that chunk), will push it over.

---

## 4. Cyrillic: handling, and what it costs

The user asked specifically about this. There are two separate questions — *does the
code handle Cyrillic correctly* (mostly yes, deliberately, with scar tissue) and
*what does Cyrillic cost* (roughly double, and it propagates everywhere).

### 4.1 What the code does right — this is clearly hard-won

Every one of these looks like the result of a real production incident:

1. **Explicit `encoding="utf-8"` on every single file read and write.** I checked all
   of them: `document_indexer.py:83,131,149`, `chat_handler.py:82,84,236,252,328,469`,
   `intake.py:155,174`, `facts_registry.py:67`, `requirements_matrix.py:92`,
   `section_planner.py:103`, `benchmark/make_manifest.py:112,118`. Not one relies on
   the platform default, which on Windows would be cp1251 and would corrupt everything.
   This is the single most important correctness decision in the repo and it is
   applied without exception.

2. **`ensure_ascii=False` on every `json.dumps`** (14 call sites). Keeps the artefacts
   human-readable in an editor *and* cuts their size by ~3× versus `\uXXXX` escaping.

3. **`sys.stdout.reconfigure(encoding="utf-8")`** in both benchmark CLIs
   (`make_manifest.py:99`, `make_scoring_sheet.py:229`) — without it, printing
   Cyrillic to a cp866 `cmd.exe` raises `UnicodeEncodeError`.

4. **ASCII-only launcher names and contents.** `START.bat` / `SIMULATION.bat` are
   pure ASCII English *inside*, and `.gitattributes` forces `*.bat text eol=crlf`.
   Both are correct: `cmd.exe` mangles Cyrillic filenames under the OEM codepage, and
   an LF-only `.bat` misbehaves. Someone learned this the hard way.

5. **The JSON repair layer exists *because of* Bulgarian typography.**
   `_escape_inner_quotes` (`anthropic_client.py:262–303`) is a hand-written character
   scanner whose entire purpose is that the model writes Bulgarian quotes as
   `„дума"` — an unescaped ASCII `"` in the middle of a JSON string. It decides a `"`
   is a real terminator only when the next non-space character is `:`, `}`, `]`, or a
   comma followed by a plausible new key/value start. Four repair strategies are tried
   in order (`clean` → `escaped` → `trailing` → `truncated`) and
   `extract_json_array_ex` **returns which one worked**, so the planner can reject a
   `truncated` parse (`section_planner.py:105–113`). That is a genuinely thoughtful bit
   of engineering.

6. **Filenames with commas.** `CITATION_RE` (`proposal_writer.py:15–17`) uses a lazy
   `([^\]]+?)` with an *optional* trailing `,\s*стр\.\s*(\d+)` precisely because real
   ЦАИС filenames contain commas — `tests/test_citations.py` pins this with a genuine
   93-character example. A naive `([^,\]]+)` would have made every such citation
   invisible to validation, i.e. silently fail-open.

7. **Case-insensitive source matching** via `_normalize` → `.lower()`
   (`citation_checker.py:73`). Python's `str.lower()` is Unicode-aware, so
   `2024_Оферта_А.pdf` matches `2024_оферта_а.PDF` — asserted by
   `test_case_insensitive_source_match`.

8. **Cyrillic literals in the machine-readable protocol.** Page markers
   `<!-- стр. N -->` (`document_indexer.py:21`), the citation tag, unit patterns in
   `simulator.py:26–28` (`дни|месеца|м2|м³|бр.|мм|МПа`). Consistent and correct.

9. **DOCX output.** `_setup_styles` (`export_docx.py:44`) sets Times New Roman on
   `Normal` and `Heading 1–3`. python-docx writes both `w:ascii` and `w:hAnsi`, and
   Word resolves Cyrillic through `hAnsi` — so the classic "Cyrillic renders in the
   fallback font" bug does not apply here. Times New Roman has full Cyrillic coverage
   and is the conventional face for Bulgarian official documents.

### 4.2 Where Cyrillic handling is weak

**(a) Sentence splitting breaks on Bulgarian legal abbreviations.**
`_split_text` (`document_indexer.py:174`) prefers a chunk boundary at
`window.rfind(". ")`. In this domain the text is saturated with `чл.`, `ал.`, `т.`,
`стр.`, `бр.`, `напр.`, `и др.` — every one of which is `". "`. Chunks will routinely
be cut mid-sentence, immediately after an article reference, which is exactly the
place where cutting destroys retrievability ("чл. | 137 ЗУТ"). Cheap fix: reject a
candidate cut whose preceding token is a known abbreviation.

**(b) The simulator dispatches on Cyrillic substrings of the system prompts.**
`simulator.py:41–58` routes with `if "генерирай детайлен план" in system`,
`if "експерт писар" in system`, etc. Reword any prompt by one character and the
simulator silently falls through to `return "OK (симулация)"` (`:58`) — which then
fails JSON parsing downstream in a confusing way. The free rehearsal mode, which is
the primary way to test this system without spending money, is coupled to prompt
*prose*. Fix: give each prompt a stable ID constant and dispatch on that.

**(c) `strip_citations` (`export_docx.py:31`) does not tidy Bulgarian quote pairs.**
It collapses spaces before `.,;:!?` but leaves a dangling `„ …"` if a citation sat
inside one. Cosmetic, but the clean export is the customer-facing artefact.

**(d) Filename-stem collision, aggravated by Cyrillic naming conventions.**
`convert_to_markdown` writes `processed/<stem>.md` (`document_indexer.py:56,96,139`)
and `_load_documents` reads back `PROCESSED_DIR / f"{Path(name).stem}.md"`
(`chat_handler.py:252`). Two uploads sharing a stem — e.g. `КСС.pdf` in the tender
slot and `КСС.xlsx` in the schedule slot, which is an entirely normal ЦАИС package —
**overwrite each other**, and `_load_documents` then feeds the wrong content to the
requirements extractor and the facts proposer. Not strictly a Cyrillic bug, but
Bulgarian tender packages reuse a small vocabulary of document names (`ТС`, `КСС`,
`Образец`, `Методика`), so collisions are likelier here than in an English corpus.

### 4.3 The cost of Cyrillic

**Tokenisation.** Claude's tokeniser is BPE trained predominantly on Latin-script
text. English runs at roughly **3.5–4.0 characters per token**; Bulgarian Cyrillic
runs at roughly **2.0–2.5**. The repo's own reservation function encodes 2.0
(`anthropic_client.py:111,116`), which is the conservative end of that band and a
reasonable engineering choice.

> ⚠️ **I could not measure this.** There is no API credential in this environment
> and the `anthropic` package is not installed, so I did not call
> `messages.count_tokens`. Treat the ratio as a well-supported estimate, not a
> measurement. To pin it down exactly — it is a **free** endpoint:
>
> ```python
> import anthropic, pathlib
> c = anthropic.Anthropic()
> bg = pathlib.Path("processed/<any>.md").read_text(encoding="utf-8")[:20000]
> n = c.messages.count_tokens(model="claude-sonnet-4-6",
>                             messages=[{"role": "user", "content": bg}]).input_tokens
> print(len(bg) / n, "chars per token")
> ```
>
> Run that once and hard-code the measured constant in `config.py`. Every char-based
> limit in this codebase is silently calibrated against this number.

**What that multiplier costs, concretely.** At ~2.2 chars/token for Bulgarian versus
~3.9 for English, the *same document* costs about **1.75–1.8× more tokens**. Applied
to the run above:

| | Bulgarian (actual) | English equivalent | Cyrillic tax |
|---|---:|---:|---:|
| Planner input (300k chars) | ~150k tok → $0.45 | ~77k tok → $0.23 | **+$0.22/plan** |
| Requirements extraction (~600k chars in) | ~300k tok → $0.90 | ~154k tok → $0.46 | **+$0.44** |
| Facts proposal (560k chars) | ~280k tok → $0.84 | ~144k tok → $0.43 | **+$0.41** |
| Writing output (80 pp × 3000 chars = 240k chars) | ~109k tok → $1.64 | ~62k tok → $0.93 | **+$0.71** |
| **Whole run** | **~$8.5–13.7** | **~$5–8** | **≈ +70–80%** |

So: **working in Bulgarian roughly doubles the API bill relative to an identical
English pipeline**, and it is the input side — not the generated prose — that
dominates, because extraction and planning re-read the whole tender package.

**Second-order costs that are easy to miss:**

* **Every budget in `config.py` is denominated in characters, not tokens** —
  `CHUNK_SIZE_CHARS` 1500, `PLANNER_CONTEXT_CHARS` 300,000, `EXTRACT_CHUNK_CHARS`
  30,000, `CHARS_PER_PAGE` 3000. That is a defensible choice (no local Claude
  tokeniser exists), but it means each limit carries an *unvalidated* chars/token
  assumption. `PLANNER_CONTEXT_CHARS = 300_000` ≈ 150k tokens in Bulgarian but would
  be ~77k in English — the same constant means a very different thing per language.
* **`WRITER_MAX_TOKENS = 8000` bounds a section at ~16,000 Cyrillic characters ≈ 5.3
  pages** at `CHARS_PER_PAGE = 3000`. Any plan section with `target_pages > 5` will be
  truncated by the cap, and — unlike the planner and the mapper — the writer path
  never inspects `last_meta["truncated"]`. A truncated section is checkpointed and
  exported as if complete.
* **Storage.** UTF-8 Cyrillic is 2 bytes/char, so `processed/` and the ChromaDB
  payloads are ~2× the byte size of an equivalent English corpus. Irrelevant for
  cost, relevant when someone eventually zips a project for support.
* **Embedding.** The multilingual XLM-R tokeniser behind
  `paraphrase-multilingual-mpnet-base-v2` also produces *more* subword tokens per
  character on Cyrillic than on English — which interacts badly with §5.1 below.

---

## 5. Weaknesses and bugs

Ordered by consequence. Everything here is from the code, with line references.

### 5.1 🔴 The embedder almost certainly sees only ~⅕ of each chunk

`config.py:82` selects `paraphrase-multilingual-mpnet-base-v2`; `config.py:84` sets
`CHUNK_SIZE_CHARS = 1500`.

That sentence-transformers model is published with **`max_seq_length = 128` word-piece
tokens**. A 1,500-character Bulgarian chunk is roughly 500–700 XLM-R tokens. If the
limit is 128, the embedder **silently truncates each chunk to its first ~300–400
characters** and the remaining ~75% of every chunk is invisible to retrieval — while
`document_indexer._index_chunks` (`:281`) still stores and later returns the *full*
1,500-character text to the writer. Retrieval quality would be materially worse than
it appears, and nothing anywhere would report an error.

This is my highest-value finding and also the one I could not execute. **Verify first:**

```python
from sentence_transformers import SentenceTransformer
m = SentenceTransformer("paraphrase-multilingual-mpnet-base-v2")
print(m.max_seq_length)      # if 128 → the bug is real
```

If it prints 128, the options are: raise `m.max_seq_length` (quality degrades beyond
the training length), drop `CHUNK_SIZE_CHARS` to ~400 with proportional overlap, or
switch to an embedding model with a 512-token window. Cheapest correct fix: embed a
~350-character *window* per chunk while keeping the full 1,500-character text as the
stored document.

### 5.2 🔴 `req_id` collisions across documents can defeat the clean-export gate

`parse_extracted` allocates `req_id = f"R-{start_index + len(requirements) + 1:03d}"`
(`requirements_matrix.py:131`). `extract_from_document` returns **`dedupe(requirements)`**
(`:213`) — i.e. *fewer* items than IDs it allocated. `extract_all` then starts the next
document at `start_index=len(requirements)`, the **post-dedupe** count (`:224`).

Concretely: document 1 allocates `R-001…R-010`, dedupe drops 4, leaving six survivors
whose IDs may include `R-007`, `R-009`, `R-010`. Document 2 then starts at
`start_index = 6` and allocates `R-007, R-008, …` — **colliding**.

The consequences are not cosmetic. `parse_mapping` (`:236`) builds a `dict` keyed by
`req_id`, so duplicates collapse to one entry. `check_mapping_complete` (`:246`) then
*passes*, because membership is satisfied. `map_to_plan` (`:277`) assigns
`mapping.get(req.req_id)` to **both** requirements — so a genuinely uncovered mandatory
requirement inherits the sections of its ID twin and is reported as covered. That
silently disarms `blocks_clean_export` (`:322`), the single strongest guarantee in the
product.

Fix is three lines: assign IDs *after* dedupe, or use one module-level counter in
`extract_all`. Worth a regression test asserting `len({r.req_id}) == len(reqs)`.

### 5.3 🟠 The budget ceiling is not a ceiling if the model is changed

`worst_case_call_cost` (`:108–120`) prices the reservation with the **hard-coded
constants** `config.PRICE_INPUT_PER_MTOK` / `PRICE_OUTPUT_PER_MTOK` (3.0 / 15.0),
ignoring which model the call will actually use — even though `_prices_for` (`:40`)
exists and is used for the *retrospective* `estimated_cost()`.

* `ANTHROPIC_MODEL` is env-configurable (`config.py:20`) and the reviewer already
  runs on a different model. Point `ANTHROPIC_MODEL` at any Opus-tier model ($5/$25)
  and the reservation under-prices every call by 40%, so `MAX_BUDGET_USD` is
  silently overshot. The docstring's promise — *"лимитът е истински таван"* — becomes
  false.
* In the other direction, the Haiku reviewer reserves 3× its real cost, tightening
  the effective budget.

One-line fix: `p_in, p_out = _prices_for(resolve_model(role))` and pass `role` into
`worst_case_call_cost`.

### 5.4 🟠 `MAX_BUDGET_USD` is per-*process*, not per-session, and never resets

`usage` and `usage_by_role` are module-level dicts (`anthropic_client.py:21,24`). There
is no reset function anywhere in the repo — I grepped for it. Streamlit serves every
browser session from one process, so:

* the counter accumulates across *documents*, not sessions. After one ~$13 run, the
  next tender in the same process hits `BudgetExceededError` on its first call, and
  the only remedy is to close the black console window and restart;
* the sidebar label *"API тази сесия"* (`app.py:145`) is inaccurate — it is
  "since the server started";
* two browser tabs share one budget and one counter.

Fix: a `reset_usage()` called from `index_tender` (a new tender is a new job), plus
relabel the sidebar.

### 5.5 🟠 The AI auditor is the one call site that does not check truncation

`section_planner.py:108` rejects a truncated plan. `requirements_matrix.py:178` and
`:283` reject truncated extraction and mapping. But `review_section`
(`citation_checker.py:207`) calls `extract_json_array` — the variant that *discards*
the repair method — and never reads `last_meta["truncated"]`.

With `REVIEWER_MAX_TOKENS = 2000` (`config.py:47`) and a section that has many
problems, the issue array truncates, `_truncate_to_complete` silently trims to the
last complete object, and **the audit result is quietly shortened**. The section is
not falsely marked clean (surviving issues keep it dirty), but the writer is handed an
incomplete problem list to fix, and after `MAX_REVISION_ROUNDS` the unreported problems
remain. In the module whose whole design principle is fail-closed, this is the
asymmetry to close: use `extract_json_array_ex`, and treat `truncated` like a reviewer
failure.

### 5.6 🟠 No `pytest` configuration — the suite may not import as invoked

There is no `conftest.py`, no `pytest.ini`, no `pyproject.toml`, no `setup.cfg`. Tests
do `from src import …` and `tests/test_tier3.py:78` does
`from tests.test_tier1 import _report`, both of which need the repository root on
`sys.path`. Under pytest's default `prepend` import mode the inserted path is
`tests/`, not the root — so plain `pytest` can fail with `ModuleNotFoundError` while
`python -m pytest` works (the latter puts CWD on `sys.path`). For a project where the
test suite *is* the safety argument, that is too fragile.

Fix, one file:

```toml
# pyproject.toml
[tool.pytest.ini_options]
pythonpath = ["."]
testpaths = ["tests"]
```

### 5.7 🟠 The app has no bind address and no authentication

`START.bat` runs `streamlit run app.py` with no `--server.address`, and there is no
`.streamlit/config.toml` in the repo. Streamlit's default is to listen on all
interfaces. This application holds **unpublished tender strategy, competitor-sensitive
pricing inputs, and the firm's entire proposal archive**, with no login. On any office
LAN or café Wi-Fi it is reachable at `http://<host>:8501`.

Fix (30 seconds):

```
.venv\Scripts\python.exe -m streamlit run app.py --server.address=127.0.0.1
```

or a committed `.streamlit/config.toml` with `[server] address = "localhost"`.

### 5.8 🟡 Paid writer output is discarded when the budget stops mid-section

`write_full_proposal` (`chat_handler.py:534`) catches `BudgetExceededError` and
`break`s *before* `save_checkpoint`. If the ~$0.09 writer call succeeded and the
reviewer call is the one refused, the completed section text is thrown away. The
checkpoint promise ("interruption never loses paid work") holds at section
granularity but not within a section. Fix: checkpoint the unverified section with an
explicit `verified=False` marker before re-raising.

### 5.9 🟡 `collection_count` fails silently to zero

`document_indexer.collection_count` (`:262`) calls `_chroma_client().get_collection(name)`
**without an embedding function**, wrapped in a bare `except Exception: return 0`.
Chroma has changed the behaviour of `get_collection` on collections with a persisted
embedding-function config across versions. Combined with the unpinned
`chromadb>=0.5.0` in `requirements.txt`, a routine dependency upgrade can turn every
status check into "everything is empty" — the input-status panel (`app.py:171`) would
report all four collections missing while the index is perfectly fine, and the user's
only signal is a wall of spurious warnings.

### 5.10 🟡 No dependency pinning — which also undermines the benchmark's own claim

`requirements.txt` uses only lower bounds (`chromadb>=0.5.0`,
`sentence-transformers>=3.0.0`, `PyMuPDF>=1.23.0`, …). Two consequences:

* A non-developer installing from a ZIP months apart gets materially different
  behaviour — different Chroma API, different embedding weights, different PDF text
  extraction.
* `benchmark/make_manifest.py:build_manifest` freezes commit SHA, model,
  configuration, and SHA-256 of every input file (`:74–98`) — but **not the installed
  package versions**. A run reproduced from that manifest is not actually reproducible,
  because retrieval depends on the embedding model build and extraction depends on the
  PyMuPDF build. Adding `pip freeze` output to the manifest is a five-line change and
  closes the gap.

### 5.11 🟡 Forward-compatibility landmine: `temperature`

Every call passes `temperature=` (`anthropic_client.py:171`, and `:126` as a default).
On Sonnet 4.6 that is fine. But `ANTHROPIC_MODEL` is a `.env` knob, and the
sampling parameters (`temperature` / `top_p` / `top_k`) are **rejected with a 400** on
the newer Sonnet 5 / Opus 5 generation. Anyone who "upgrades the model" by editing one
line in `.env` will get a hard failure on every call with no obvious cause. Also
`MODEL_PRICES` (`:33`) has no entry for newer families, so such a model would be
mis-priced against the Sonnet fallback in `_prices_for`.

### 5.12 🟡 Smaller items

* **`revise_with_patches` is defined at `proposal_writer.py:97`, above the
  `WrittenSection` dataclass it constructs (`:157`).** It works — `from __future__ import
  annotations` defers the annotation, and the constructor call happens at runtime — but
  it reads as a merge accident and will confuse the next reader.
* **`chat_handler.index_tender` calls the private `document_indexer._index_chunks`**
  (`:79`). Promote it or add a public wrapper.
* **`applicability_warnings` false-positives on adjacent citations** — the 180-char
  look-back (`citation_checker.py:250`) will find the digits of a *preceding
  citation's* page number and flag a claim that contains no numbers of its own.
* **`app.py` has mid-file imports** (`:167`, `:220–221`) instead of a header block.
* **`st.session_state.reports` is not restored on startup.** `tender_text` and `plan`
  are rehydrated from disk (`app.py:44–45`) but `reports` is set to `None`, so after a
  restart the export controls stay disabled until the user presses "✍️ Напиши
  разделите" again. That press is free — `write_full_proposal(resume=True)` finds every
  checkpoint and makes zero API calls — but nothing in the UI says so, and the button
  looks like it will cost $9. Restoring `reports` from `load_checkpoints` at startup is
  ~4 lines.
* **Intake classifies from the first 3,000 characters only** (`intake.py:87`). A
  Методика whose distinguishing content starts on page 4 will be misclassified — and
  that classification feeds the *structural completeness gate* (`chat_handler:129`).
* **The scoring sheet's "saved expert time" formula adds `SUM(Раздели!F:F)` to
  `Поръчка!B12`** (`make_scoring_sheet.py:203`), i.e. per-section correction minutes
  *plus* a separately-entered total human review time. Those overlap, so the metric
  will understate savings unless reviewers are told B12 excludes section corrections.

---

## 6. Strengths — what this codebase gets genuinely right

1. **A single choke point for every LLM call.** `anthropic_client.complete()` is the
   only function in the repo that talks to a model. Mode routing, budget enforcement,
   usage accounting, truncation detection and JSON repair are therefore *impossible to
   bypass*. Most projects of this shape have five scattered `client.messages.create`
   calls and no way to add a global guarantee later.

2. **The deterministic citation validator is the right primitive.** `validate_citations`
   is pure code with zero API cost, and it verifies the one thing that can actually be
   verified mechanically: that the cited file and page were physically in the model's
   context. It cannot be talked out of it by a persuasive model.

3. **Fail-closed is applied consistently, and tested as such.** Reviewer exception →
   issue. Unparseable reviewer JSON → issue. Truncated plan → `ValueError`. Plan under
   `MIN_PLAN_SECTIONS` → `ValueError`. Missing `req_id` in a mapping response →
   `ValueError` rather than silently "uncovered" (`requirements_matrix.py:246–260` — the
   distinction between *"the model said no sections"* and *"the model did not answer"*
   is exactly right). `tests/test_reviewer_failclosed.py` and `tests/test_audit_a.py`
   pin these. §5.5 is the one exception, which is why it stands out.

4. **The tests target failure modes, not coverage.** 74 tests, and they read like an
   adversary's list: invented source, invented page, page-less citation to a paged
   source, filename containing commas, Bulgarian quotes inside JSON, trailing commas,
   truncated arrays, broken reviewer, budget overshoot, incomplete mapping, auto-split
   recursion, overlap window coverage, export gates in both directions. That is a far
   better use of a test budget than line coverage.

5. **The simulation mode is a genuinely good idea.** `SIMULATION_MODE=1` assembles
   sections from *real* retrieved excerpts with their *real* citations
   (`simulator.py:82–96`), so indexing, retrieval, citation validation, revision loops,
   checkpoints, gates and both exports all execute for real at $0. Most teams test this
   class of system by spending money.

6. **Recursive auto-split on truncated extraction** (`requirements_matrix.py:167–194`)
   — when a 30k-character window's requirement list overflows `max_tokens`, the code
   halves the window with 1k overlap on each side and recurses, and only gives up below
   `MIN_CHUNK_CHARS = 4000`. It never accepts a partial list. That is the correct
   response to a hard problem.

7. **Patch-based revision** (§3.1) cuts revision cost by roughly 3× versus re-emitting
   the section, with a clean fallback chain when patching is unsafe.

8. **Honest gate semantics in the code itself.** `Requirement.covered` (`:79–89`)
   carries a docstring stating that "covered" means *"a section is planned to cover
   it"* and explicitly **not** *"the written text demonstrably answers it"*. Encoding
   the limitation next to the property, rather than in marketing copy, is the right
   instinct and rare.

9. **Checkpoint-per-section with plan-identity matching** (`chat_handler.py:472–500`) —
   resume is correct, and a re-plan properly invalidates stale work.

10. **Two export modes with a real difference.** Draft carries a red header watermark
    on every page plus an annex enumerating every unresolved issue by section
    (`export_docx.py:130–154`); clean strips citations and is blocked behind both the
    verification gate and the requirements-coverage gate (`chat_handler.py:562–585`).
    The placeholder `[ИЗИСКВА ПРОВЕРКА]` survives *both* modes by design — the human's
    to-do list is never masked.

11. **`processed/_plan_raw.txt`** (`section_planner.py:102`) — the raw model response is
    persisted before parsing, so a parse failure is debuggable without paying for a
    second 150k-token call. Small, and exactly the kind of thing that only gets written
    after someone has been burned.

---

## 7. Low-hanging fruit, ranked by value ÷ effort

| # | Change | Effort | Why it pays |
|---|---|---|---|
| 1 | **Verify `max_seq_length` on the embedder** (§5.1) | 2 min to check | If it is 128, retrieval is operating on ~25% of every chunk. Nothing else on this list matters as much. |
| 2 | **Enable prompt caching on the planner and extractor** | ~1 h | See below — the single largest cost lever available. |
| 3 | **Allocate `req_id` after dedupe** (§5.2) | 15 min | Closes a silent bypass of the clean-export gate. |
| 4 | **`--server.address=127.0.0.1`** (§5.7) | 2 min | Removes unauthenticated LAN exposure of confidential tender data. |
| 5 | **Add `pyproject.toml` with `pythonpath = ["."]`** (§5.6) | 5 min | Makes the safety argument (the test suite) reliably runnable. |
| 6 | **Reset usage counters on new tender + relabel the sidebar** (§5.4) | 20 min | Removes a confusing hard stop that currently requires restarting the app. |
| 7 | **Price the budget reservation with `_prices_for(resolve_model(role))`** (§5.3) | 10 min | Restores the "hard ceiling" guarantee under any model configuration. |
| 8 | **Check `truncated` in `review_section`** (§5.5) | 10 min | Closes the last fail-open path in the verification chain. |
| 9 | **Restore `reports` from checkpoints at startup** (§5.12) | 15 min | Removes a UX cliff after every restart. |
| 10 | **Pin dependencies + record `pip freeze` in the manifest** (§5.10) | 30 min | Makes the benchmark's reproducibility claim true. |
| 11 | **Abbreviation-aware sentence splitting** (§4.2a) | 30 min | Stops chunks being cut immediately after `чл.` / `ал.` / `т.` |
| 12 | **Dispatch the simulator on prompt IDs, not Bulgarian prose** (§4.2b) | 30 min | Stops the free test mode breaking silently on prompt edits. |
| 13 | **Namespace `processed/` by slot** (§4.2d) | 20 min | `processed/tender/КСС.md` vs `processed/schedule/КСС.md` — ends stem collisions. |
| 14 | **Add CI** (`python -m pytest` on push) | 30 min | There is no `.github/` at all; 74 good tests currently run only when someone remembers. |

### On #2 — prompt caching, the biggest cost lever

There is **no `cache_control` anywhere in the repo** (grepped: zero hits for
`cache_control`, `betas`, `output_config`, `.stream(`). Two call sites would benefit
immediately:

**The planner.** `build_planner_input` (`section_planner.py:56–86`) assembles
`intake_context + tender_summary + instruction + feedback`, with **feedback appended
last** (`:82`). That is already a cache-friendly layout: the ~150k-token tender prefix
is byte-stable across regenerations, and only the tail varies. Every chat-feedback
re-plan (`app.py:551`) currently re-pays ~$0.45 of input; with a cache breakpoint after
the tender text, a cached read costs ~10% of that. Three or four planning iterations —
entirely normal — go from ~$1.80 to ~$0.60.

**Requirements extraction.** The 23-odd calls in `extract_from_document` share an
identical system prompt but different bodies, so caching helps less there; the bigger
win is that a *re-run* of extraction after a corrigendum currently re-pays for every
unchanged document.

Second lever, cheaper still: `messages.create` is used non-streaming everywhere,
including the planner's 150k-in/16k-out call. The SDK's default 10-minute timeout with
`max_retries=2` means a slow large call can be retried — and a retried request that the
server already completed is still billed, while `usage` only records the final
response. Switching the two largest calls (planner, extractor) to `.stream()` +
`get_final_message()` removes that failure mode.

---

## 8. Things I could not verify

Stated plainly so nobody treats them as established:

1. **`max_seq_length` of the embedding model** (§5.1) — dependencies are not installed.
   Highest-priority check on the list.
2. **The test suite passes.** 74 tests read as coherent and self-consistent, but none
   were executed. To run them:
   `py -3 -m venv .venv && .venv\Scripts\pip install -r requirements.txt && .venv\Scripts\python -m pytest -q`
   (expect a ~2 GB download, mostly torch).
3. **The exact Bulgarian chars-per-token ratio** (§4.3) — no API credential available;
   the verification snippet is in §4.3 and the endpoint is free.
4. **Real-world costs.** Every dollar figure in §3 is arithmetic over `config.py`
   constants and list prices, using assumed document sizes (~600k characters of tender
   text, 30 sections, 2.5 pages each). Real packages will differ; the *structure* of
   the estimate is what matters — input-heavy stages dominate, and the writing stage is
   the smaller half of the bill.
5. **Streamlit's default bind address** on this specific version — §5.7's
   recommendation is correct to apply regardless, since the code sets no address at all.
6. **Whether the observed ChromaDB API surface matches the installed version**
   (§5.9) — `include=["documents","metadatas","distances"]` and
   `get_or_create_collection(embedding_function=…)` are used, both of which have moved
   across Chroma releases.

---

## 9. Summary judgement

The core engineering instinct here is unusually sound: **make the machine prove
provenance mechanically, and make every failure of that proof fail closed.** The
deterministic citation validator, the single LLM choke point, the checkpointing, the
free simulation mode, and a test suite that reads like an attacker's checklist are all
above the standard for a project this size.

The weaknesses cluster in two places. First, **silent degradation** — the embedder
possibly truncating chunks (§5.1), the `req_id` collision quietly disarming the export
gate (§5.2), `collection_count` swallowing exceptions to zero (§5.9). Each is
individually small; collectively they matter because this system's entire value
proposition is that it does not fail silently. Second, **the cost model is
under-engineered relative to how expensive Cyrillic makes it** — no prompt caching, a
budget ceiling that is model-dependent and never resets, and every limit denominated in
characters against an assumed and unmeasured chars-per-token ratio.

Fixing items 1–8 in §7 is well under a day's work and addresses every 🔴 and 🟠 above.

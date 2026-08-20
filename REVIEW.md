# REVIEW.md — what changed on `stable-boilerplate`

Range: **`dcd82e5..cd9e042`** — 2 commits, **67 files, +21,214 / −140**.
Design reasoning lives in [IMPROVEMENTS.md](IMPROVEMENTS.md) (§0 supersedes §1–§6);
this file is the change list.

---

## 1. What it does

The proposal stops being generated end to end and starts being **assembled**:

1. The required section tree is derived **per tender** from Методика + Указания.
2. Sections that expand по дейности get **one slot per schedule/КСС row**, each
   ending in a `Елемент | Обезпечаване` card.
3. Reusable prose comes from a **block library distilled from 7 submitted
   proposals**; only the tender-specific remainder is written by AI.
4. The result is filled **into a working template**, in house style, and the
   authority's own `Образец № 1` is filled alongside it and cross-checked.

Retrieval, cost accounting, gates and metrics were rebuilt in the first commit and
are unchanged by the second.

---

## 2. Breaking changes — read before merging

| Change | Where | Impact |
|---|---|---|
| **`chat_handler.export()` returns `(Path, list[str])`** instead of `Path` | `chat_handler.py` | Any caller must unpack. `app.py` updated; `tests/test_tier1.py`, `tests/test_tier3.py` updated |
| **Clean export no longer raises by default.** Unverified sections and uncovered mandatory/scored requirements become warnings | `chat_handler.export()` | Deliberate (IMPROVEMENTS §3.2). `STRICT_EXPORT_GATE=1` restores the old raise; `UnverifiedExportError` and the strict path are kept and tested both ways |
| **`EMBEDDING_VERSION = 2` — existing `chroma_db/` is stale** | `config.py`, `document_indexer.py` | Vectors are incomparable after the windowed-embedding fix. `stale_collections()` detects it and `input_status()` warns. **Reindex is required** |
| **Headings render as bold `Normal`, not `Heading N`** | `export_docx.py` | House style — no `Heading` styles exist anywhere in the 7 archived proposals. `iter_markdown_blocks` now yields `"Normal"` for headings |
| **`Section` gained `slot_key`** (default `None`) | `section_planner.py` | Old checkpoints still load because of the default |
| **`_split_text()` returns `(text, start, end)`** and `DocChunk` gained `start`/`end` | `document_indexer.py` | Internal; only caller is `chunk_markdown` |

---

## 3. New modules

| File | Lines | What it does |
|---|---|---|
| `src/lexical.py` | 154 | Self-contained BM25 + Bulgarian stemmer and RRF fusion. **No new dependency** — the plan called for `rank-bm25`; a local implementation avoided it and is fully testable offline |
| `src/template.py` | 288 | Slot discovery/validation/fill. Slots are paragraphs styled `Slot` with `SLOT: key \| pages \| brief`. Fill inserts at the slot position and removes it, preserving surrounding styles, tables and numbering |
| `src/metrics.py` | 161 | Per-run numbers: boilerplate share, placeholders in generated text, requirement coverage, cache read/write split, cost, wall clock. Writes `processed/metrics_*.json` |
| `src/structure.py` | 231 | Derives the required section tree from Методика + Указания. Marks `scored`/`criterion` and `per_activity`. Loads fallback schemes from `templates/schemes/` |
| `src/activities.py` | 202 | Extracts schedule/КСС rows with their source. `card_rows()` emits only rows it actually has data for; `gaps()` reports missing durations/resources rather than inventing them |
| `src/assembly.py` | 222 | Structure + blocks + activities → slot-marked working DOCX in `processed/`. One slot per activity for `per_activity` sections; blocks are not repeated across sections |
| `src/cover_form.py` | 188 | Fills `Образец № 1` **in the authority's own file**; `cross_check()` compares its declared deadlines against the proposal text |

## 4. Modified modules

**`src/rag_retriever.py`** (+207/−~90, effectively rewritten)
- `retrieve()` now runs dense + BM25, fuses by **Reciprocal Rank Fusion**, then reranks with a local cross-encoder.
- `MIN_RETRIEVAL_SCORE` applies **only to dense-only candidates** — an exact identifier match with low cosine similarity is precisely what BM25 exists to rescue.
- Reranker failure or absence degrades to RRF order; it never fails a run.
- New: `clear_cache()`, `_corpus()`, `_get_reranker()`, `_to_chunk()`. `RetrievedChunk` gained `chunk_id`, `start`, `end`, `dense_score`, `lexical_score`.

**`src/document_indexer.py`** (+190)
- `WindowedEmbeddingFunction` — fixes `ONBOARD.md:388`: the model takes 128 word-pieces (~350 chars) while chunks are 1500, so **~⅘ of every chunk was silently invisible to search**. Chunks are now encoded in windows and mean-pooled.
- `stale_collections()`; `_invalidate_lexical_cache()` called from `_index_chunks` and `reset_collection`.
- Chunk spans stored in metadata → evidence is addressable as hash + range, not filename + page.

**`src/anthropic_client.py`** (+156)
- `complete()` gained `cache_prefix` (emits a `cache_control` block, 1h TTL) and `stream`.
- `_record_usage()` records `cache_creation_input_tokens` / `cache_read_input_tokens` — the API does **not** include these in `input_tokens`, so without this the cost display under-reports.
- `worst_case_call_cost()` prices the cached prefix; otherwise the pre-flight reserve over-estimates ~10× and trips the budget ceiling on a cheap run.
- New `cache_stats()`, `_entry_cost()`.

**`src/export_docx.py`** (+198)
- `iter_blocks()` — typed blocks including **pipe tables**; `render_blocks()` renders at end or inserts before a slot (tables via `addprevious`).
- `_style_heading()` — bold `Normal`, manual numbering.
- `export_from_template()` added; `export_proposal()` untouched for the no-template path.

**`src/proposal_writer.py`** (+63) — `build_cache_prefix()`; `write_section()` gained `document_context`; prompt split into stable `WRITER_SYSTEM_PROMPT` + `TEMPLATE_RULES` (cached) and variable `STRUCTURE_TMPL` (not cached).

**`src/section_planner.py`** (+149) — `plan_within_slots()` plans *inside* given slots; `plan_proposal()` retained for the no-template path.

**`src/chat_handler.py`** (+355) — `template_path()` prefers the per-tender working template; new `derive_structure()`, `use_scheme()`, `extract_activities()`, `build_working_template()`, `cover_form_source()`, `export_cover_form()`, `record_metrics()`. A new tender clears structure, activities and the working template.

**`src/simulator.py`** (+121) — knows the structure, activities and slot-planning prompts, and emits an activity card so the $0 rehearsal exercises table rendering.

**`app.py`** (+102/−3) — three new actions (🧭 Изведи структурата → 🧱 Извлечи дейностите → 🧩 Сглоби образеца), a metrics panel, export warnings rendered instead of caught, and a download for the filled cover form.

## 5. Config added

| Name | Default | Purpose |
|---|---|---|
| `RETRIEVAL_CANDIDATES` | `30` | Candidates per ranking before rerank |
| `RRF_K` | `60` | RRF smoothing constant |
| `RERANKER_MODEL` | `BAAI/bge-reranker-v2-m3` | Local cross-encoder; ~1 GB one-time download |
| `RERANK_ENABLED` | `1` | Off-switch for weak machines |
| `EMBED_WINDOW_CHARS` | `350` | Window size for the embedder fix |
| `EMBEDDING_VERSION` | `2` | Stale-index detection |
| `TEMPLATE_DIR` / `TEMPLATE_PATH` | `templates/obrazec_tp.docx` | Fallback template |
| `STRICT_EXPORT_GATE` | **off** | `1` restores blocking export gates |

## 6. Committed artifacts, and their provenance

| Path | Size | Origin |
|---|---|---|
| `templates/blocks/*.md` + `index.yaml` | **995 blocks, 332,829 chars** | Distilled from 7 submitted proposals by `scripts/distil_blocks.py` |
| `templates/schemes/*.yaml` | 7 files | Section trees of the same proposals, `scripts/extract_schemes.py` |
| `templates/seed/*.md` + `manifest.yaml` | 11 files, ~129k chars | Prose authored in this branch |
| `templates/obrazec_tp.docx` / `.md` | 88.7 KB / 3,854 lines | Generic fallback template + its diffable mirror |

**Privacy.** `archive/` is gitignored and no file under it is tracked — verified before
each commit. Both scripts refuse to run if that stops being true. A block qualifies
only if it recurs in **≥2 different procurements** *and* passes the commitment linter
(no dates, durations, quantities, prices, `чл. N`) *and* an identifier guard
(ЕАД/ООД/ЕИК, гр./с./кв., община X, ул. X). I also grepped the output for every site,
municipality and company name in the corpus — none present.

> **Reviewer decision:** `templates/blocks/` is text *derived* from client documents.
> It is commitment-free and identifier-free by construction, but whether derived text
> belongs in the repo is a call worth making explicitly. Removing it is
> `git rm -r templates/blocks` plus a regeneration step for anyone cloning.

## 7. Tests

**145 passing** (74 at `dcd82e5`).

New files: `test_retrieval.py` (259), `test_template.py` (260), `test_per_tender_flow.py`
(278), `test_end_to_end_template.py` (169), `test_cover_form.py` (101).

Changed with cause — no coverage dropped:
- `test_tier1.py`, `test_tier3.py`: the two gate tests were `pytest.raises(UnverifiedExportError)`. Now **parametrised over `STRICT_EXPORT_GATE`** — strict still raises, default returns a warning naming the same sections.
- `test_template.py`: heading assertions follow the house style (`Normal`, bold) instead of `Heading 2`.
- `test_input_status.py`: fixtures provide a derived structure, since `input_status()` now reports its absence.

## 8. How to verify

```
.venv\Scripts\python -m pytest tests/ -q          # 145 passed
.venv\Scripts\python scripts/check_boilerplate.py # 2,636 lines, no commitments
.venv\Scripts\python scripts/mirror_template.py --check
.venv\Scripts\python scripts/distil_blocks.py     # refuses if archive/ is tracked
```

Simulation run (no API, no chromadb) exercises the whole path: 6 derived sections →
6 activities → 12 slots → 12 sections written → export carrying **one activity card
per activity**, no `Heading` styles, citations intact, no unfilled slots.

## 9. Not verified here

- **Real indexing, the reranker, and any real API call.** `chromadb` and
  `sentence-transformers` are not installed on this machine; the venv holds only the
  light dependencies. The retrieval A/B (`recall@5`, old vs hybrid) is therefore unrun.
- **Cache hit rate.** Wired and reported (`cache_stats()`, metrics panel) but needs one
  real run. A 0% reading means a volatile byte entered the prefix.
- **Cost and time against the ceiling.** The corpus showed real documents are 190–245
  pages, ~3× the earlier assumption, so the $40 / 2 h target from IMPROVEMENTS §3.6 is
  untested against reality. The metrics harness measures it on the first real run.
- **Whether derived structures match what committees expect.** Only a real tender tells.

## 10. Worth a reviewer's attention

1. `chat_handler.export()` signature change. The only caller is `app.py:524` (grepped across `src/`, `app.py`, `benchmark/`) — but confirm nothing outside the repo calls it.
2. The non-blocking gate default: acceptable risk, or should `STRICT_EXPORT_GATE` ship on?
3. `templates/blocks/` provenance (§6).
4. `MIN_RETRIEVAL_SCORE` now applies only to dense-only hits — deliberate, but it does let lexically-matched low-similarity chunks reach the writer.
5. The reindex requirement: anyone pulling this needs 🔄 and 📥 before retrieval is trustworthy.

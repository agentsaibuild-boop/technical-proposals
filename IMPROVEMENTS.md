# IMPROVEMENTS.md — the boilerplate-first rebuild

Design record from the grilling session of 2026-08-18. It supersedes nothing in
[ROADMAP.md](ROADMAP.md); it is the plan for the *next* build, decided question
by question with the owner. Written in English to match [ONBOARD.md](ONBOARD.md).

---

## 1. The premise, in one paragraph

Today the system plans a structure with AI, writes every section with AI, and
verifies every sentence with AI. The next version inverts that: the technical
proposal is a **stable, human-approved образец** whose text is written once and
reused across every tender, and the AI writes **only the parts that genuinely
vary** — this site, this schedule, these requirements, these Методика criteria.
Target split: **60–70% boilerplate, 30–40% generated**. The generated portion is
also the portion that actually scores.

This is a smaller, cheaper and more defensible product than the current one:
less text to review, less text that can hallucinate, and a document whose
skeleton has already passed committees.

> Terminology. "Boilerplate" in this document means **the fixed text of the
> образец**, not a code layer. The owner was explicit: no module is frozen, the
> code is 100% changeable.

---

## 2. State of the repository as this was written

Verified on the machine, not assumed:

| Fact | Evidence |
|---|---|
| Pipeline is `intake → requirements_matrix → section_planner → proposal_writer → citation_checker → facts_registry → export_docx`, orchestrated by `chat_handler.py` | `src/`, 3 206 lines total |
| Export builds a **fresh** document — there is no template-filling path anywhere | `src/export_docx.py:162` (`docx.Document()`) |
| The образец is already *detected* at intake, just never *filled* | `src/intake.py:29,45`; `src/chat_handler.py:109`; class `obrazec_tp` |
| No образец, no `.docx`, no `.pdf` anywhere in the project | `find` over the project tree |
| No corpus on this machine — no `archive/`, `processed/`, `uploads/` | `.gitignore` lines 21–26; nothing on disk |
| `knowledge/` is empty — no ЗУТ, no Наредба №2, no БДС | contains only `.gitkeep` |
| Retrieval is dense-only ChromaDB, 94 lines | `src/rag_retriever.py` |
| The embedder likely sees only ~⅕ of each chunk (Cyrillic token/char mismatch) | `ONBOARD.md:388` 🔴 |
| Prompt caching is the largest untapped cost lever | `ONBOARD.md:681` |
| Tier 3 is coded but never benchmarked; the 5-tender benchmark is the single open item that would upgrade the project's standing | `ROADMAP.md:44-46`, `ANALYSIS.md:313` |
| Cost and time today: ~$5–15 and 30–60+ min per document | `README.md`, `ONBOARD.md:176` |

---

## 3. Decisions

Each row is a decision the owner made, with the reason it went that way.

### 3.1 Scope and shape

| Decision | Reasoning |
|---|---|
| **Reasoning upgrade in place**, one domain. No plugin architecture, no `core/` + `profiles/` split. | An abstraction with one consumer is a guess. There is no second document type coming. |
| **"Full document generation" = filling the official образец.** Not unattended one-click, not document-level TOC/cross-reference machinery. | The образец is the artefact a committee accepts. Everything else is secondary. |
| **Refactor in place** on `stable-boilerplate`, merged to `main` when tests and simulation output hold. | No repo split until a second consumer exists. |
| **No frozen modules.** | Owner's call; `rag_retriever.py` in particular must be replaced, so a freeze line would have been fiction. |

### 3.2 The verification gates

| Decision | Reasoning |
|---|---|
| **Gates stay, but stop blocking.** `citation_checker` still runs, `[ИЗИСКВА ПРОВЕРКА]` still appears, `UnverifiedExportError` no longer refuses to emit — everything surfaces as a UI warning and the human decides. | Chosen over ripping them out. Deletion is a one-way door: the fail-closed reviewer and the export gate are the hardest parts of this codebase to rebuild, and they are the difference between "assurance" and "another tender writer" (`ROADMAP.md:322`). Non-blocking gives the freedom that was wanted at zero cost. |
| **Boilerplate is exempt from citation checking** — pre-approved standing text, never flagged, never carries `[ИЗИСКВА ПРОВЕРКА]`. | It is human-authored and human-approved. Running the checker over it would flag every paragraph and drown the real findings. |
| **Normative references inside boilerplate stay checkable.** A sentence claiming `съгласно чл. X от ЗУТ` is verified against the indexed normatives. | Article numbering changes. A stale legal reference in *stable* text ships in every future bid, invisibly. This is the worst failure mode in the design. |
| **All existing human approval points are kept**, made resumable and batched rather than blocking. | The human-in-the-loop philosophy is what the professional review called correct (`ROADMAP.md:132`). Batching addresses the friction without removing the control. |

### 3.3 The образец

| Decision | Reasoning |
|---|---|
| **One образец, authored in-house**, not obtained from an authority. There is no external form to conform to. | Owner's direction: create it and stabilise around it. |
| **The form dictates the skeleton; the planner decides sub-structure within each slot.** | An 80-page ТП has real planning work inside a section. Letting the form dictate everything throws away the depth; letting the planner run free reintroduces the order-dependence being fixed. This split is where "only the thinking part is different" literally cashes out — same skeleton every tender, different reasoning inside it. |
| **One universal skeleton, swappable leaf text blocks per work type** (пътища / сгради / ВиК / реконструкция). | A single universal text would be too generic to score, or wrong for most tenders. The skeleton stays literally stable; only leaves fork. |
| **Filled in place** with `python-docx`, preserving styles, tables and numbering. The existing fresh-document exporter is kept for the no-образец path. | Format deviation on a mandated form is a rejection risk that no writing quality compensates for. |
| **Eligibility rule for boilerplate:** text qualifies **only if it contains no commitment and no tender-specific fact** — no deadlines, headcounts, equipment lists, prices, site names, quantities. Those are always slots. | Boilerplate carrying numbers reproduces exactly the failure the review warns about — past-offer values leaking into a new bid (`неверни ангажименти`) — except silently, by design, and with the gates now non-blocking nothing would catch it. |
| Eligible content: methodology descriptions, quality control procedures, safety approach, normative references, organisational principles, standard risk treatments. | These are the parts that repeat across tenders without varying. |

### 3.4 Authoring workflow

| Decision | Reasoning |
|---|---|
| **DOCX is the authoring format.** | Owner's call, over a Markdown recommendation. Experts live in Word. |
| **Slots are marked by a dedicated paragraph style** (e.g. `Slot`) — not literal `{{TOKEN}}` text, not content controls, not heading names. | The only option both natural in Word and structurally detectable — `python-docx` reads `paragraph.style.name` directly. A slot that loses its style fails loudly at build time instead of vanishing silently. |
| **Build-time validator** lists every slot found against every slot expected. | The failure mode of style-marked slots is an expert accidentally clearing a style. The validator makes that loud. |
| **Auto-extracted Markdown mirror**, regenerated on every build and committed alongside the DOCX. | Word files are binary to git — no diffs, no blame, unresolvable merges. When a committee rejects a phrasing you need to know when it changed and to what. One extraction function buys real text history without touching the Word workflow. |

### 3.5 The thinking layer

Three defects to fix, all named by the project's own audit:

1. **Planner order-dependence** (`ROADMAP.md:187`) — dissolved largely by
   construction: the skeleton is fixed, so the planner only orders sub-structure
   within a slot.
2. **Cross-section isolation** — sections are written blind to each other, so
   ~80 pages read as 20 disconnected essays.
3. **Retrieval quality** (`ROADMAP.md:199`) — dense-only, no lexical matching,
   no reranking.

| Decision | Reasoning |
|---|---|
| **The writer sees the full document context for every slot**, made affordable by **prompt caching**. | The single highest-value item in the build. Boilerplate is the ideal cached prefix — identical across every slot in a run *and* across every tender. Cached, full context costs roughly a tenth of the naive price and dissolves the isolation defect outright rather than mitigating it. `ONBOARD.md:681` already identifies caching as the biggest cost lever. |
| **Replace `rag_retriever.py`**: local BM25 + dense hybrid, local cross-encoder reranker, exact identifier matching. | The project's offline, zero-cost search is a selling point (`README.md`); an API reranker would forfeit it. The $40 ceiling is better spent on the thinking layer. |
| **Immutable evidence identifiers** — hash + span instead of filename + page — land in the same rewrite. | With gates non-blocking, hash+span is what keeps evidence review trustworthy. Retrofitting after the retriever is rewritten means rewriting it twice. |
| **Fix the ⅕-chunk embedder bug** (`ONBOARD.md:388`) inside the same rewrite. | Free win; the code is being replaced anyway. |
| Out of scope: **document completeness inferred from filenames** (`ROADMAP.md:193`). | An intake concern, and far less material once the образец is fixed. |

### 3.6 Budget and acceptance

| Decision | Reasoning |
|---|---|
| **≤ $40 and ≤ 2 h per document.** The existing per-role model configuration (commit `dcd82e5`) keeps a cheap path available. | Deeper reasoning multiplies token spend 2–4×; caching (§3.5) pulls most of it back. |
| **Simulation mode and the test suite stay green.** Tests change only with cause. | With the gates non-blocking, the suite is the only remaining automatic regression signal. |
| **Acceptance is metric-driven, then expert-judged**: % of document that is boilerplate, count of `[ИЗИСКВА ПРОВЕРКА]` in generated text, Методика criteria coverage, cost and wall-clock against the ceiling. An expert reads one full ТП before any real submission. | There is no observed failure driving this — it is an experiment (owner's words). Without metrics an experiment yields an opinion, not a result. |

---

## 4. Open dependencies — owner-supplied

Neither blocks the machinery. Both block the *text*.

1. **Work type for the first leaf block set** — пътища / сгради / ВиК /
   реконструкция. Unanswered. Standing default: **реконструкция/рехабилитация**,
   because its methodology text overlaps the others more than any other pair, so
   it is the cheapest source of blocks to fork from.
2. **Normative PDFs into `knowledge/`** — ЗУТ, Наредба №2, Наредба №3, relevant
   БДС. The boilerplate is to be authored *from the normatives* with real article
   numbers, and none are on this machine. Fallback if they cannot be supplied:
   generic references (`съгласно действащата нормативна уредба`) rather than
   article-level ones. Explicitly rejected fallback: writing article numbers from
   model knowledge and marking each `[ИЗИСКВА ПРОВЕРКА]` — that leaves the
   "stable" text permanently unfinished.

Related, not required: the **archive of past offers** is not on this machine. If
it is delivered, the boilerplate text should be distilled from offers that have
already passed committees rather than authored from normatives alone — a
higher-quality source, and a data task rather than a redesign.

---

## 5. Build sequence

Each stage lands behind passing tests before the next begins.

1. **Retriever** — hybrid BM25 + dense + local reranker, hash+span evidence ids,
   ⅕-chunk embedder fix. Self-contained, testable without any образец.
2. **Template and exporter** — `Slot` paragraph style, slot discovery, build-time
   validator, in-place DOCX fill, Markdown mirror extraction. Skeleton with
   placeholder text; real text back-filled later.
3. **Cached writer** — full-document context per slot with prompt caching,
   sub-structure planning within slots, boilerplate exempted from the checker.
4. **Metrics harness** — the §3.6 numbers, emitted per run.

---

## 6. Risks carried knowingly

| Risk | Status |
|---|---|
| Non-blocking gates mean an unsupported claim can reach a submitted document with nothing refusing to emit it. | Accepted deliberately. Mitigated by keeping the gates as visible warnings rather than deleting them, and by the boilerplate eligibility rule keeping commitments out of stable text. |
| Boilerplate authored from model knowledge could carry stale legal references into every future bid. | Mitigated by requiring the normatives (§4, item 2); the fallback is generic references, not guessed article numbers. |
| DOCX authoring loses line-level history. | Mitigated by the committed Markdown mirror (§3.4). |
| No benchmark exists, so "better" is unproven. | Mitigated by the metrics harness; the 5-tender benchmark from `ROADMAP.md:44` remains the thing that would settle it, and remains undone. |
| Boilerplate that is too generic scores nothing on Методика criteria. | Mitigated by per-work-type leaf blocks, and by keeping all scored content in the generated 30–40%. |

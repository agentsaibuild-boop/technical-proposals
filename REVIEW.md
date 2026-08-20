# Codebase Review and Improvement Summary

## Scope

This review used the Python implementation as the authoritative source. Existing
Markdown documentation was treated as supporting context only. The work focused
on deterministic and offline behavior: document conversion, RAG chunking and
retrieval, persistence, planner parsing, citations, budgeting, and regression
coverage. No paid model calls or API credentials were used for verification.

## Defects fixed

### RAG chunking and source provenance

- Replaced raw character-window splitting. The old overlap could begin chunks in
  the middle of words and duplicate arbitrary text.
- Added paragraph- and sentence-aware splitting for prose.
- Added Markdown-table-aware splitting. Table rows remain intact and each chunk
  repeats its column header so retrieved rows retain their meaning.
- Kept PDF pages as hard chunk boundaries, preserving exact citation provenance.
- Removed the generated PDF title-only chunk, which previously had no page and
  could produce an untraceable citation.
- Replaced localized internal page markers with stable `<!-- page: N -->`
  markers. Internal metadata no longer depends on UI language.
- Escaped pipes and normalized whitespace in DOCX/XLSX table cells so generated
  Markdown remains structurally valid.
- Replaced the deprecated `fitz` import with the supported `pymupdf` API.

### Indexing correctness

- Added collision-resistant Markdown artifact names based on the source path.
  Files with the same stem, such as `scope.pdf` and `scope.docx`, no longer
  overwrite one another in `processed/`.
- Preserved relative source paths when recursively indexing archive and knowledge
  directories, avoiding collisions between equal basenames in subdirectories.
- Deduplicated identical chunks before Chroma upsert.
- Replaced MD5-based short IDs with longer SHA-256-derived IDs.
- Prevented duplicate upload names with different content from silently replacing
  an existing source. Duplicate identical uploads are collapsed.
- Added blank-query and invalid-`top_k` guards before opening a collection.
- Made retrieval robust to empty or partial Chroma result arrays.
- Deduplicated repeated retrieval results and retained the similarity threshold.

### Persistence defects

- Added `src/storage.py` as the single JSON persistence boundary.
- Writes now use a fully written sibling temporary file followed by atomic
  replacement, reducing the chance of truncated state after interruption.
- Missing state still produces the appropriate empty/default value.
- Malformed persisted JSON now raises `InvalidStateError` instead of silently
  pretending that facts, requirements, intake data, or plans are empty.
- Invalid individual checkpoints are logged and skipped explicitly.
- Facts, requirements, intake answers, upload manifests, plans, and checkpoints
  now use the same persistence behavior.

### Planner and provider boundaries

- Added deterministic planner-response normalization:
  - indices are sequential and unique;
  - titles and briefs are normalized;
  - invalid, negative, infinite, and `NaN` page counts use a safe default;
  - unknown or malformed required-source values are removed;
  - repeated required sources are deduplicated.
- Made the Anthropic SDK import lazy. Offline parsing, validation, persistence,
  and simulation no longer require importing the network provider at module load.
- Centralized paid-request budget reservation for direct Anthropic and OpenRouter
  calls.
- Budget reservation now uses the resolved model's actual price family. Reviewer
  requests are no longer conservatively priced as writer-model requests.

## Architectural improvements

### Batched document indexing

Tender, schedule, archive, and knowledge ingestion now share one public
`index_paths()` operation. It converts the input set, builds all chunks, and sends
them through the existing Chroma upsert batches rather than running a separate
indexing path for every document.

### Batched query embedding

Section retrieval previously embedded the same section query independently for
every requested collection. The query is now embedded once and the resulting
vector is reused for tender, schedule, regulations, and prior-offer searches.

### Smaller orchestration layer

`chat_handler.py` no longer reaches into the indexer's private `_index_chunks()`
implementation and no longer owns multiple forms of JSON serialization. It now
coordinates public indexing and persistence boundaries.

### Explicit offline boundaries

Model-response parsing and normalization are exposed as deterministic functions
for requirements, facts, intake, citations, JSON repair, patch application, and
section plans. This makes malformed input behavior testable without network calls.

## Code and documentation cleanup

- Converted Python comments and docstrings in application code, tests, and
  benchmark scripts to English.
- Retained Bulgarian where it is functional runtime content: UI messages, model
  prompts, citation syntax, proposal output, and Bulgarian test fixtures.
- Added an AST/tokenizer regression test that rejects Cyrillic in Python comments
  or docstrings while allowing it in runtime strings.
- Removed duplicated explanatory prose where the implementation is self-evident.
- Narrowed broad persistence exception handling; broad catches remain only around
  model-provider/reviewer boundaries where fail-closed fallback is intentional.

## Offline test coverage added

- Prose splitting without mid-word overlap.
- PDF title removal and page provenance.
- Markdown table header repetition across chunks.
- Chunk and retrieval deduplication.
- Blank-query and similarity filtering behavior.
- Batch indexing and explicit citation labels.
- One query embedding reused across multiple collections.
- Collision-resistant processed Markdown paths.
- Real generated PDF conversion with page numbers.
- Real generated DOCX conversion with body order and escaped tables.
- Real generated XLSX conversion with empty-row handling and escaped cells.
- Planner normalization for malformed fields and non-finite values.
- Atomic JSON round trips, absent-state defaults, corruption errors, and
  idempotent deletion.
- English-only Python comment/docstring enforcement.
- Model-aware budget reservation.

## Verification result

The final credential-free regression run completed successfully:

```text
129 passed
84.04% branch-aware coverage (80% gate)
Ruff passed
mypy passed
No broken requirements found.
```

Additional checks:

- Real ephemeral Chroma indexing and retrieval passed with deterministic local
  embeddings; no model download was needed.
- Crash/restart simulation reused section 1, retried the failed section 2, and
  completed section 3 without regenerating finished work.
- Hypothesis property tests cover chunk preservation, JSON boundaries, and
  citation round trips.
- No external model request was made.

## Restart and completion hardening

- Added a durable run manifest with a run ID, timestamps, complete workflow
  fingerprint, and per-section pending/running/failed/completed state.
- Fingerprints cover source hashes and index revisions, the complete plan,
  requirements, approved facts, models, prompts, and retrieval configuration.
- Checkpoints are accepted only when their workflow and section fingerprints
  match. Changed inputs cannot silently resume old output.
- A section checkpoint is atomically saved before its status becomes completed.
  Restart reconciliation repairs a crash between those two writes without
  paying to generate the section again.
- Failed sections retain their attempt count and error and resume on the next
  explicit invocation. No automatic retry classification was added.
- Index builds now persist building/ready manifests, validate final chunk counts,
  reject incomplete collections, and support deterministic rebuild after failure.
- Tender/schedule indexing rejects critically incomplete PDF extraction, empty
  content, and spreadsheets whose formulas have no cached values.
- Writer, patch, and reviewer truncation are fail-closed. Writer/reviewer model,
  request ID, stop reason, and token counts are persisted in checkpoints.
- Retrieval now includes exact assigned requirement IDs, text, source, and
  clause/page context.
- Mandatory and scored requirements need a substantive marked response and a
  retained valid citation in the same paragraph before clean export.
- Added an API-free annotated retrieval benchmark runner reporting recall@k and
  MRR for representative query-to-source/page cases.
- Export filenames now use microsecond timestamps and random suffixes, avoiding
  overwrite on rapid re-export.
- Added an exact Windows/Python 3.14.6 constraint set and separate development
  dependencies.

## Operational notes and remaining limits

- Existing Chroma collections should be rebuilt once after these changes because
  chunk boundaries, internal page markers, source labels, and artifact names have
  changed.
- Scanned PDFs still require OCR. Critical tender/schedule extraction now stops
  instead of indexing a misleading partial corpus; archive/knowledge ingestion
  remains warning-only so older reference material can be used selectively.
- Failed index replacement does not restore the prior collection, but partial
  data is marked non-ready, emptied where possible, and cannot be used for
  writing. Re-running indexing deterministically rebuilds it.
- Model-backed planning, writing, and reviewer quality still require a separate
  credentialed benchmark. Offline tests prove orchestration and fail-closed
  behavior, not generated-proposal quality.
- The repository intentionally keeps Bulgarian runtime text because the product
  generates Bulgarian procurement documents. The English-only rule applies to
  code comments and docstrings, not functional content.

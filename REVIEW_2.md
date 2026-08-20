# Restart-Safe Initial Product Review

## Scope

This pass hardened the application for its intended initial operating model:

- one user;
- one active proposal flow;
- the program may stop or be restarted;
- a section may fail;
- completed work must survive;
- the failed section must be retried explicitly and the proposal must continue.

Automatic retry classification was intentionally excluded. The application does
not silently decide whether an error is transient. It records the failure and
continues only after the user starts the operation again.

No paid provider call or API credential was used during implementation or
verification.

## Defects fixed

### Stale checkpoints could be reused

Previously, a checkpoint matched the current plan using only its section index
and title. A section could therefore be restored after its tender documents,
schedule, requirements, facts, prompts, models, or retrieval configuration had
changed.

Checkpoints now contain deterministic SHA-256 fingerprints covering:

- source file hashes and index revisions;
- the complete plan and section definition;
- mapped requirements;
- the facts registry;
- writer, reviewer, and provider configuration;
- prompt contents;
- embedding and retrieval configuration;
- the workflow-state schema version.

A checkpoint is reused only when its workflow and section fingerprints match the
current state. Changing a content-defining input starts a new run and rejects all
stale generated sections.

### A new tender could leave an obsolete plan behind

Tender replacement previously cleared intake, requirements, and facts but left
the persisted plan and section checkpoints available after restart.

Indexing a new tender now invalidates:

- the previous plan;
- raw plan output;
- section checkpoints;
- the active run state;
- intake, requirements, and facts derived from the previous tender.

Schedule, archive, knowledge, requirements, facts, and plan changes also
invalidate generated writing at the appropriate boundary.

### A failed section had no durable lifecycle state

The application now persists one active `_run.json` containing:

- a durable run ID;
- creation and update timestamps;
- the workflow fingerprint and manifest;
- overall run status;
- per-section fingerprint;
- `pending`, `running`, `failed`, or `completed` status;
- attempt count;
- the most recent error.

If the process stops while a section is marked `running`, restart converts that
state to `failed`. Completed sections are reused and the next explicit invocation
starts at the failed section.

### Completion could be recorded before durable output

The persistence order is now:

1. Generate the section.
2. Review and validate it.
3. Atomically save the fingerprinted checkpoint.
4. Atomically mark the section completed.

If the process stops between steps 3 and 4, restart reconciliation recognizes the
valid checkpoint and repairs the status without generating or paying for the
section again.

### Index replacement could leave usable partial data

Index builds now use durable `building` and `ready` manifests. Each manifest
records:

- source file hashes;
- embedding and chunking configuration;
- deterministic index revision;
- expected and actual chunk counts;
- build status;
- the most recent build error.

Document conversion finishes before the existing collection is touched. Once a
replacement begins, a failed or count-mismatched collection remains non-ready and
cannot be used for proposal writing. Re-running indexing deterministically
rebuilds it from the same sources.

### Incomplete model output could be checkpointed

Generation now fails closed when:

- writer output reaches `max_tokens`;
- writer output is empty;
- writer output is implausibly short for the requested section;
- reviewer output is truncated;
- patch output is truncated.

Truncated patches fall back to the existing full-section revision path. A
truncated or suspicious writer response never becomes a completed checkpoint.

### Reviewer truncation could look like a valid partial review

The reviewer now checks the provider stop reason before accepting parsed JSON.
A truncated response produces a blocking review issue even if its partial JSON
can be repaired successfully.

### Retrieval ignored the exact assigned requirements

Section retrieval previously searched only the section title and brief. The
exact obligations assigned to the section could be present in the writer prompt
without being present in the retrieval query.

Retrieval queries now also contain each assigned requirement's:

- requirement ID;
- type;
- exact text;
- source document;
- clause or page location.

The same requirement context is supplied to the writer.

### Planning coverage could be mistaken for written fulfillment

Having a requirement assigned to a section no longer proves that the generated
section fulfills it.

The writer marks the paragraph addressing each requirement. After citation
sanitization, the application deterministically checks that:

- the expected requirement marker exists;
- the paragraph contains a substantive response;
- mandatory and scored requirements have a retained valid citation in the same
  paragraph.

The resulting per-requirement audit data is stored in the section checkpoint and
shown in the UI. Clean export is blocked when a mandatory or scored requirement
is not fulfilled with evidence, unless the user uses the existing explicit
override.

Internal requirement markers remain visible in the review draft but are removed
from clean DOCX output.

### Critical document extraction could continue with missing content

Fail-closed extraction now rejects:

- PDFs with no pages;
- PDFs with no extractable text;
- tender or schedule PDFs with mostly empty pages or implausibly sparse text;
- inputs that produce zero indexable chunks;
- XLSX files containing formulas without cached calculated values.

Sparse PDFs in archive and knowledge collections remain warning-only because
those documents are optional reference material. Critical tender and schedule
documents require OCR or correction before the workflow continues.

### Rapid exports could overwrite one another

Export paths now include microsecond precision and a random suffix. Two rapid
draft or clean exports no longer share a filename.

### JSON arrays containing `]` inside strings could be parsed incorrectly

Property-based tests found that the JSON extractor used the last closing bracket
without respecting quoted strings. It now scans string and escape state while
finding the actual array boundary.

## Product improvements

### Auditable provider metadata

Section checkpoints now retain provider audit metadata for writer, reviewer, and
accepted patch operations:

- model;
- provider request ID;
- stop reason;
- truncation state;
- input tokens;
- output tokens;
- reviewer errors where applicable.

### Structured run logging

Run lifecycle logs are emitted as machine-readable JSON events containing the
durable run ID. Events cover run creation, resume, section start, section
failure, section completion, and complete-run completion.

### Real local RAG integration coverage

The test suite now exercises a real ephemeral Chroma client with a deterministic
local embedding function. This proves the actual boundary:

`chunks -> Chroma upsert -> vector query -> expected source and page`

It requires neither a provider API nor an embedding-model download.

### Property-based regression testing

Hypothesis now explores generated edge cases for:

- word-preserving text chunking;
- clean and truncated JSON arrays;
- citation generation and deterministic validation.

### Annotated retrieval benchmark

`benchmark/retrieval_benchmark.py` evaluates representative queries against the
local indexes and reports:

- recall at the configured `k`;
- mean reciprocal rank;
- first relevant rank per query;
- retrieved source, page, and score details.

`benchmark/retrieval_cases.example.json` documents the annotation format. A real
benchmark requires 20–50 cases populated from the actual tender corpus after it
has been indexed.

### Reproducible Python 3.14 environment

The repository now contains:

- `.python-version` for Python 3.14.6;
- `constraints-py314.txt` with the exact verified dependency set;
- `requirements-dev.txt` for offline quality tools;
- `pyproject.toml` configuration for pytest, branch coverage, Ruff, and mypy.

Runtime and development dependencies are separated. README installation commands
use the Python 3.14 constraints file.

### Stronger local quality gates

The offline pipeline now enforces:

- an 80% branch-aware coverage floor over the configured offline core;
- Ruff import, syntax, and correctness checks;
- mypy checks over the configured typed core;
- dependency consistency through `pip check`;
- English-only Python comments and docstrings;
- whitespace validation through `git diff --check`.

## Restart behavior now guaranteed by tests

The restart regression test performs this exact sequence:

1. A three-section run begins.
2. Section 1 completes and is checkpointed.
3. Section 2 raises an error.
4. The run records section 2 as failed.
5. The workflow is invoked again, representing a restart/retry.
6. Section 1 is reused without another generation call.
7. Sections 2 and 3 complete.
8. The original run ID is retained.
9. Attempt counts and structured lifecycle events are verified.

Separate tests prove that changed facts or plan content reject all old
checkpoints and start a new run.

## Verification

Final credential-free verification on Python 3.14.6:

```text
129 tests passed
84.04% branch-aware coverage
Required 80% coverage gate passed
Ruff passed
Configured mypy scope passed
pip check: no broken requirements
git diff --check passed
API calls: 0
```

The only warning is from Chroma using an asyncio compatibility function that is
deprecated for eventual removal in Python 3.16. It does not affect Python 3.14.

## Intentionally not implemented

Automatic retry classification was excluded by request. The application does
not automatically retry timeouts, rate limits, provider failures, or logical
validation errors. It records the error and attempt count, preserves completed
sections, and waits for the next explicit invocation.

## Remaining limits

- Offline tests prove orchestration, persistence, retrieval mechanics, and
  fail-closed behavior. They do not prove the semantic quality of a real model's
  Bulgarian technical proposal.
- Scanned critical documents still require an external OCR step.
- A failed index replacement blocks partial data and supports deterministic
  rebuilding, but it does not preserve and restore the previous Chroma
  collection.
- The annotated retrieval runner is ready, but useful recall/MRR results require
  real source-specific annotations.
- The application remains intentionally designed for a single user and one
  active proposal flow. Multi-user isolation and concurrent project execution
  were not added.

# structured-review-output Specification

## Purpose

Defines the harness-agnostic structured JSON output contract for automated pull-request code reviews, deterministic extraction from agent traces, and standalone template rendering into human-readable GitHub pull-request comments.

## Requirements

### Requirement: Emit canonical semantic-only structured review JSON
The `code-review` skill and automated reviewer profile SHALL require the agent to read the canonical JSON Schema asset (`assets/review-schema.json`) and emit a single structured JSON payload containing only semantic review fields (`summary`, `stacks`, and `findings`) without redundant computed fields such as overall verdict, per-severity summary counts, or scope footer totals.

#### Scenario: Review with findings omits computed verdict and counts
- **WHEN** an automated review identifies one or more issues in a pull request
- **THEN** the emitted JSON payload includes `summary`, `stacks`, and `findings` entries conforming to `assets/review-schema.json` and omits top-level verdict or severity count summary fields

#### Scenario: Clean review with zero findings
- **WHEN** an automated review finds zero defects across all severities
- **THEN** the emitted JSON payload includes a non-empty `summary`, `stacks`, and `"findings": []`

### Requirement: Represent finding citations and structured remediation fields
Each finding in the structured review JSON SHALL specify `severity` (`BLOCKING`, `IMPORTANT`, or `SUGGESTION`), repository-relative `file_path`, 1-indexed `line_start` (and optional `line_end` >= `line_start`), `title`, `what`, `why`, and a structured `fix` object containing a required prose `instruction` plus optional `code_snippet` and `code_language` fields without requiring embedded Markdown code fences inside JSON strings.

#### Scenario: Finding with multi-line code remediation
- **WHEN** a finding includes a concrete code replacement spanning lines `84` through `89` of `src/charm.py`
- **THEN** the finding records `file_path = "src/charm.py"`, `line_start = 84`, `line_end = 89`, prose guidance in `fix.instruction`, raw unfenced source code in `fix.code_snippet`, and language identifier in `fix.code_language`

#### Scenario: Finding with prose-only remediation
- **WHEN** a finding recommends adding an integration test case or updating documentation without a literal replacement snippet
- **THEN** the finding records `fix.instruction` and sets `fix.code_snippet` and `fix.code_language` to `null` (or omits them)

### Requirement: Strip outer Markdown JSON fences during trace extraction
When extracting the final assistant response from an agent execution trace, the trace extractor SHALL extract the last Markdown fenced code block (` ```json ... ``` ` or ` ``` ... ``` `) when present before writing `review.json`, logging a warning if surrounding prose was stripped, and SHALL exit `0` so trace telemetry (`run-meta.json`) is preserved even when the assistant response is empty or non-JSON.

#### Scenario: Assistant wraps valid JSON in a fenced json block
- **WHEN** the final assistant message in the trace is wrapped in ```` ```json\n{...}\n``` ````
- **THEN** the trace extractor writes the unwrapped `{...}` JSON payload to `review.json` without emitting a prose-stripping warning and writes execution telemetry to `run-meta.json`

#### Scenario: Assistant includes prose around a fenced json block
- **WHEN** the final assistant message contains reasoning prose before or after a ```` ```json\n{...}\n``` ```` block (or multiple fenced blocks where the last contains the review payload)
- **THEN** the trace extractor writes the inner content of the last fenced block to `review.json` and logs a warning to standard error

#### Scenario: Assistant emits raw unfenced JSON
- **WHEN** the final assistant message in the trace starts and ends directly with `{...}`
- **THEN** the trace extractor writes the JSON payload verbatim to `review.json`

#### Scenario: Assistant emits empty or truncated output
- **WHEN** the agent exits before producing valid JSON
- **THEN** the trace extractor still writes `run-meta.json` and exits `0` without discarding trace telemetry

### Requirement: Deterministically validate and render review Markdown from structured JSON
A standalone, harness-agnostic renderer SHALL validate `review.json` against the canonical structured review schema, deterministically compute the overall review verdict (`REQUEST_CHANGES` if any `BLOCKING` finding exists, `COMMENT` if zero `BLOCKING` and at least one `IMPORTANT` finding exists, otherwise `APPROVE`) and per-severity counts, and render the GitHub pull-request comment Markdown (`review.md`) with `<!-- OPENCODE_CODE_REVIEW -->` on line 1.

#### Scenario: Render mixed-severity findings and omit empty severity subsections
- **WHEN** `review.json` contains `1` `BLOCKING` finding, `0` `IMPORTANT` findings, and `2` `SUGGESTION` findings
- **THEN** the renderer outputs `review.md` starting with `<!-- OPENCODE_CODE_REVIEW -->`, sets verdict to `REQUEST_CHANGES`, populates the summary table (`1`, `0`, `2`), renders `#### 🔴 BLOCKING` and `#### 🟡 SUGGESTION` with fenced `code_snippet` blocks where provided, and omits `#### 🟠 IMPORTANT`

#### Scenario: Render zero-finding clean review
- **WHEN** `review.json` contains `"findings": []`
- **THEN** the renderer outputs `review.md` with verdict `APPROVE`, `0` across all severities in the summary table, and `No issues found.` under `### Findings`

#### Scenario: Reject empty or schema-invalid review JSON before comment publication
- **WHEN** `review.json` is missing, empty, malformed JSON, or violates schema constraints (such as `line_end < line_start` or missing required fields)
- **THEN** the renderer exits non-zero with a diagnostic error on standard error and does not publish a malformed `review.md` comment

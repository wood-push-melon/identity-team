# code-review-evaluation Specification Delta

## ADDED Requirements

### Requirement: Normalize structured review artifacts for evaluation
The evaluation system SHALL ingest `run-meta.json`, `run-context.json`, structured `review.json`, repository state, and pull-request diffs directly into a normalized evaluation artifact with computed verdict, severity counts, and discrete findings without parsing Markdown. Invalid or empty `review.json` MUST fall back to zero findings without aborting run-level evaluation.

#### Scenario: Load structured findings directly from JSON
- **WHEN** `review.json` contains valid findings across severities (`BLOCKING`, `IMPORTANT`, `SUGGESTION`) whose structured `fix` objects include multi-line `code_snippet` blocks with `#` comments or numbered lines
- **THEN** the system normalizes each finding directly from `review.json` with deterministic `finding_id`, severity, file path, line span, title, `what`, `why`, and formatted remediation intact without invoking any Markdown parser

#### Scenario: Clean structured review with zero findings
- **WHEN** `review.json` validates cleanly with `"findings": []`
- **THEN** the system produces an empty findings list and computes verdict `APPROVE` with zero counts across all severities

#### Scenario: Invalid or empty review JSON preserves run-level trace evaluation
- **WHEN** `review.json` is empty or fails structured schema validation after an aborted or malformed agent run
- **THEN** the system records `0` findings (`verdict = "UNKNOWN"`) and still executes run-level trajectory and progressive-disclosure evaluation over `run-meta.json`

### Requirement: Evaluate trace execution health and telemetry
The system SHALL deterministically verify trace execution health (`clean_exit` and `no_tool_error_loops`) over completed run metadata while recording token, step, tool-call, and cost metrics.

#### Scenario: Clean agent execution with zero trace errors or loops
- **WHEN** the review run exits with code `0`, zero trace errors, zero sandbox policy denials, and no repeated failing tool loops
- **THEN** `clean_exit` and `no_tool_error_loops` both evaluate to `true` and run telemetry metrics (`step_count`, `tool_call_count`, `cost_usd`, `total_tokens`) are recorded

#### Scenario: Repeated tool error loop or policy denial detected
- **WHEN** trace metadata contains consecutive repeated failing tool invocations or sandbox policy denials
- **THEN** `no_tool_error_loops` evaluates to `false` while run telemetry metrics (`step_count`, `tool_call_count`, `cost_usd`, `total_tokens`) are still recorded

## MODIFIED Requirements

### Requirement: Evaluate skill activation and progressive-disclosure reference selection
The system SHALL deterministically evaluate completed trace tool calls to verify `code-review` skill invocation (`skill_loaded`), canonical schema inspection (`schema_read` on `assets/review-schema.json`), and stack reference selection (`expected_refs_loaded`, `no_irrelevant_refs`, and `progressive_disclosure_f1` from `0.0` to `1.0`).

#### Scenario: Exact stack reference match
- **WHEN** changed files touch `charmcraft.yaml` and `src/charm.py` in a charm repository and completed trace reads include `assets/review-schema.json`, `references/juju-charm.md`, and `references/python.md` with no other stack references
- **THEN** `schema_read` is `true`, `expected_refs_loaded` is `true`, `no_irrelevant_refs` is `true`, and `progressive_disclosure_f1` is `1.0`

#### Scenario: Missing or extra stack references
- **WHEN** expected references are `references/juju-charm.md` and `references/python.md` but completed trace reads include only `references/python.md`
- **THEN** `expected_refs_loaded` is `false`, `no_irrelevant_refs` is `true`, and `progressive_disclosure_f1` is `0.6667`

#### Scenario: Cross-cutting change requiring zero stack references
- **WHEN** changed files match no stack-specific reference rules and the agent reads `assets/review-schema.json` with zero stack reference files
- **THEN** `schema_read` is `true`, `expected_refs_loaded` is `true`, `no_irrelevant_refs` is `true`, and `progressive_disclosure_f1` is `1.0`

## REMOVED Requirements

### Requirement: Normalize post-trace review artifacts and extract discrete findings
**Reason**: Replaced by direct ingestion of structured `review.json` now that `review.md` is deterministically rendered downstream rather than parsed with `markdown-it-py`.
**Migration**: Use `Normalize structured review artifacts for evaluation` consuming `review.json`.

### Requirement: Evaluate review template compliance and trace execution health
**Reason**: Markdown template framing, summary table counts, and verdict alignment are now guaranteed invariants of deterministic template rendering in `structured-review-output`, making `TemplateContractEvaluator` obsolete.
**Migration**: Trace health and operational telemetry checks continue under `Evaluate trace execution health and telemetry`.

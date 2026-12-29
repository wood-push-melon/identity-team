# code-review-evaluation Specification

## Purpose

Evaluates completed automated pull-request code review runs after trace extraction to verify agent trajectory compliance, skill and progressive-disclosure reference selection, per-finding code grounding, actionability, and resistance to adversarial falsification.

## Requirements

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

### Requirement: Assemble bounded evidence per extracted finding
For each extracted finding with a valid repository file citation, the system SHALL assemble bounded evaluation context consisting of the surrounding target file window at `HEAD` and the corresponding file diff hunk, rather than passing the entire repository or unbounded full pull-request diff to per-finding evaluation.

#### Scenario: Slice target file window and diff hunk
- **WHEN** an extracted finding cites `src/charm.py` at line `45` against a checked-out target repository and unified pull-request diff
- **THEN** the assembled finding context contains a bounded line-numbered window around line `45` of `src/charm.py` and only the matching diff hunk for `src/charm.py`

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

### Requirement: Evaluate trace execution health and telemetry
The system SHALL deterministically verify trace execution health (`clean_exit` and `no_tool_error_loops`) over completed run metadata while recording token, step, tool-call, and cost metrics.

#### Scenario: Clean agent execution with zero trace errors or loops
- **WHEN** the review run exits with code `0`, zero trace errors, zero sandbox policy denials, and no repeated failing tool loops
- **THEN** `clean_exit` and `no_tool_error_loops` both evaluate to `true` and run telemetry metrics (`step_count`, `tool_call_count`, `cost_usd`, `total_tokens`) are recorded

#### Scenario: Repeated tool error loop or policy denial detected
- **WHEN** trace metadata contains consecutive repeated failing tool invocations or sandbox policy denials
- **THEN** `no_tool_error_loops` evaluates to `false` while run telemetry metrics (`step_count`, `tool_call_count`, `cost_usd`, `total_tokens`) are still recorded

### Requirement: Gate per-finding evaluation on deterministic target existence
Before invoking any large language model (LLM) judge for an extracted finding, the system SHALL deterministically verify `target_exists`: the cited file path MUST resolve safely within the repository root without path traversal, the file MUST exist at `HEAD`, and cited line bounds MUST fall within `[1, file_line_count]`. When `target_exists` is `false`, the system MUST short-circuit and fail the finding immediately with zero LLM calls.

#### Scenario: Hallucinated path or out-of-bounds line short-circuits judge
- **WHEN** a finding cites a nonexistent repository file, a `../` traversal path outside the repository root, or a line number exceeding the file's total lines
- **THEN** `target_exists`, `is_actionable_defect`, and `survives_disproof` all evaluate to `false` with diagnostic reasons and zero LLM judge calls are made for that finding

### Requirement: Judge grounded findings via adversarial disproof
For every finding that passes `target_exists`, the system SHALL execute a single structured large language model (LLM) judge call using the configured judge model. The judge MUST attempt to falsify the finding against the bounded file window and diff hunk before producing boolean verdicts and reasons for `is_actionable_defect` and `survives_disproof`. On `0`-finding reviews, per-finding judging MUST be skipped.

#### Scenario: Concrete defect survives adversarial disproof
- **WHEN** a finding identifies an unguarded runtime failure supported by the target file window and diff hunk and the judge's falsification attempt cannot disprove it
- **THEN** `is_actionable_defect` and `survives_disproof` both evaluate to `true` with recorded explanations

#### Scenario: Claim falsified by surrounding repository context
- **WHEN** a finding claims an input is unchecked at line `50` but line `38` of the target file window already validates and guards that exact input
- **THEN** `survives_disproof` evaluates to `false` with a reason citing the upstream guard

#### Scenario: Cosmetic nitpick rejected as non-actionable
- **WHEN** a finding proposes a subjective stylistic preference without a concrete defect, security exposure, or maintainability risk
- **THEN** `is_actionable_defect` evaluates to `false`

#### Scenario: Zero-finding clean review incurs zero judge calls
- **WHEN** a review run yields `0` extracted findings
- **THEN** per-finding evaluation is skipped completely and zero LLM judge calls are executed

### Requirement: Configure judge model and enforce required credential invariant
The evaluation runner SHALL require the `OPENROUTER_API_KEY` environment variable (application programming interface key) to be present and SHALL resolve the judge model using deterministic precedence: explicit `--judge-model` CLI option, then `EVAL_JUDGE_MODEL` environment variable, then `DEFAULT_JUDGE_MODEL` (`openrouter:anthropic/claude-sonnet-4.6`), normalizing `openrouter/` prefixes to `openrouter:`. Same-family judge and review models SHALL be accepted without error or automatic fallback.

#### Scenario: Missing OpenRouter credential fails fast
- **WHEN** the evaluation runner starts without `OPENROUTER_API_KEY` set in the environment
- **THEN** it exits non-zero with an explicit configuration error rather than silently skipping judge evaluation

#### Scenario: Judge model precedence selects CLI flag over environment and default
- **WHEN** both `--judge-model` and `EVAL_JUDGE_MODEL` are supplied (including values matching the reviewer's provider family or prefixed with `openrouter/`)
- **THEN** the runner selects the `--judge-model` value with any leading `openrouter/` normalized to `openrouter:`

#### Scenario: Judge model falls back from environment variable to default
- **WHEN** `--judge-model` is omitted and `EVAL_JUDGE_MODEL` is set, or both are omitted or blank
- **THEN** the runner selects `EVAL_JUDGE_MODEL` when non-blank and otherwise selects `DEFAULT_JUDGE_MODEL`

### Requirement: Emit quality scorecards, structured reports, and non-blocking workflow summaries
The system SHALL compute run-level summary quality metrics—`verified_actionable_rate`, `false_positive_rate`, `nitpick_rate` (each `null` when finding count is `0`), and `progressive_disclosure_f1`—and SHALL write both a Markdown scorecard and a JavaScript Object Notation (JSON) report containing pull-request, commit, and finding correlation metadata. In continuous integration (CI), evaluation MUST execute after trace extraction without blocking review comment publication.

#### Scenario: Multi-finding run produces summary quality metrics and correlation metadata
- **WHEN** evaluation completes on a review with `2` findings where `1` passes all checks and `1` fails `survives_disproof`
- **THEN** the JSON report records `verified_actionable_rate = 0.5`, `false_positive_rate = 0.5`, per-finding verdicts keyed by `finding_id` alongside `{target_repo, pr_number, base_sha, head_sha}`, and the Markdown summary renders both the run-level scorecard and the per-finding breakdown table

#### Scenario: Zero-finding run serializes null finding metric rates
- **WHEN** evaluation completes on a review with `0` findings
- **THEN** `verified_actionable_rate`, `false_positive_rate`, and `nitpick_rate` are `null` in JSON (`"not applicable"` in Markdown) while run-level assertions and `progressive_disclosure_f1` are still reported

#### Scenario: Workflow evaluation failure does not block review comment publication
- **WHEN** the post-trace evaluation step exits non-zero in the GitHub Actions workflow
- **THEN** the workflow continues past the evaluation step and publishes or updates the pull-request review comment as normal

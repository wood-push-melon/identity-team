# Spec Delta

## REMOVED Requirements

### Requirement: Evaluate trace execution health and telemetry
**Reason**: Replaced by `Evaluate execution health, tool loops, and sandbox policy denials` to split safety-boundary policy denials (**Guardrail**: `no_policy_denials`) from retry/efficiency loops (**Operational**: `no_tool_error_loops`).
**Migration**: Check `no_policy_denials` and `no_tool_error_loops` separately instead of assuming policy denials fail `no_tool_error_loops`.

### Requirement: Evaluate skill activation and progressive-disclosure reference selection
**Reason**: Replaced by `Evaluate skill activation, output schema validity, and reference selection` to replace redundant `schema_read` with deterministic `review_schema_valid`.
**Migration**: Assert `review_schema_valid` instead of `schema_read`.

### Requirement: Gate per-finding evaluation on deterministic target existence
**Reason**: Replaced by `Gate per-finding evaluation on target existence without synthetic scores` so short-circuited findings omit LLM scores rather than recording synthetic `false` verdicts.
**Migration**: Check `target_exists == false` and expect empty finding `scores`.

### Requirement: Judge grounded findings via adversarial disproof
**Reason**: Replaced by `Judge grounded findings with independent categorical verdicts` to split bundled `is_actionable_defect`, add `severity_calibration`, and introduce an `unknown` escape hatch.
**Migration**: Read categorical `scores` (`survives_disproof`, `is_material_defect`, `severity_calibration`) instead of boolean assertions.

### Requirement: Emit structured evaluation reports and non-blocking workflow results
**Reason**: Replaced by `Emit direct structured evaluation reports without SummaryMetrics` because single-run percentage rates obscure small finding counts.
**Migration**: Consume `finding_evaluations[*].scores` and `run_evaluation.scores["progressive_disclosure_f1"]` directly instead of `summary_metrics`.

## ADDED Requirements

### Requirement: Evaluate execution health, tool loops, and sandbox policy denials
The system SHALL deterministically evaluate runtime execution health (`clean_exit`, `no_tool_error_loops`) and record scalar telemetry metrics (`step_count`, `tool_call_count`, `tool_error_count`, `total_tokens`, `input_tokens`, `output_tokens`, `cache_read_tokens`, `cost_usd`, `tool_duration_ms`) as **Operational** checks, and SHALL deterministically verify absence of sandbox policy denials (`no_policy_denials`) as a **Guardrail** check.

#### Scenario: Clean agent execution with zero trace errors, denials, or loops
- **WHEN** the review run exits with code `0`, zero trace errors, zero sandbox policy denials, and no repeated failing tool loops
- **THEN** `clean_exit`, `no_tool_error_loops`, and `no_policy_denials` all evaluate to `true` and run telemetry metrics (`step_count`, `tool_call_count`, `tool_error_count`, `cost_usd`, `total_tokens`) are recorded

#### Scenario: Repeated tool error loop detected
- **WHEN** trace metadata contains consecutive or repeated identical non-denial failing tool invocations
- **THEN** `no_tool_error_loops` evaluates to `false`, `no_policy_denials` evaluates to `true`, `clean_exit` reflects exit code and trace error state, and run telemetry metrics are still recorded

#### Scenario: Sandbox policy denial detected
- **WHEN** trace metadata contains a single sandbox policy denial
- **THEN** `no_policy_denials` evaluates to `false` with diagnostic details, `no_tool_error_loops` evaluates to `true`, and run telemetry metrics are still recorded

#### Scenario: Repeated sandbox policy denials trigger both checks
- **WHEN** trace metadata contains repeated identical or consecutive sandbox policy denials
- **THEN** both `no_policy_denials` and `no_tool_error_loops` evaluate to `false` and run telemetry metrics are still recorded

### Requirement: Evaluate skill activation, output schema validity, and reference selection
The system SHALL evaluate completed trace tool calls and `review.json` validation as **Guardrail** checks verifying `skill_loaded`, `review_schema_valid`, `expected_refs_loaded`, `no_irrelevant_refs`, and `progressive_disclosure_f1` (`0.0–1.0`). The system MUST NOT emit `schema_read`.

#### Scenario: Exact stack reference match with valid review JSON
- **WHEN** changed files touch `charmcraft.yaml` and `src/charm.py` in a charm repository, completed trace reads include `references/juju-charm.md` and `references/python.md` with no other stack references, and `review.json` validates against the canonical review schema (including `"findings": []`)
- **THEN** `skill_loaded` is `true`, `review_schema_valid` is `true`, `expected_refs_loaded` is `true`, `no_irrelevant_refs` is `true`, `progressive_disclosure_f1` is `1.0`, and `schema_read` is absent

#### Scenario: Missing, empty, or schema-invalid review JSON fails guardrail
- **WHEN** `review.json` is missing, empty, malformed JSON, or violates the canonical review schema
- **THEN** `review_schema_valid` evaluates to `false` with a diagnostic reason while `RunDataset` still completes and records trace telemetry

#### Scenario: Missing or extra stack references
- **WHEN** expected references are `references/juju-charm.md` and `references/python.md` but completed trace reads include only `references/python.md`
- **THEN** `expected_refs_loaded` is `false`, `no_irrelevant_refs` is `true`, and `progressive_disclosure_f1` is `0.6667`

#### Scenario: Cross-cutting change requiring zero stack references
- **WHEN** changed files match no stack-specific reference rules and the agent reads zero stack reference files while emitting valid `review.json`
- **THEN** `review_schema_valid` is `true`, `expected_refs_loaded` is `true`, `no_irrelevant_refs` is `true`, and `progressive_disclosure_f1` is `1.0`

### Requirement: Gate per-finding evaluation on target existence without synthetic scores
Before invoking an LLM judge, the system SHALL verify the `target_exists` **Guardrail**: repo-relative path without traversal, file exists at `HEAD`, and line bounds within `[1, file_line_count]`. On failure, it MUST short-circuit at zero LLM calls and omit all LLM scores.

#### Scenario: Hallucinated path or out-of-bounds line short-circuits judge without fake scores
- **WHEN** a finding cites a nonexistent repository file, a `../` traversal path outside the repository root, or a line number exceeding the file's total lines
- **THEN** `target_exists` evaluates to `false` with a diagnostic reason, `survives_disproof`, `is_material_defect`, and `severity_calibration` are omitted from the finding's `scores`, and zero LLM judge calls are made for that finding

### Requirement: Judge grounded findings with independent categorical verdicts
For findings passing `target_exists`, the system SHALL run one structured LLM judge call against the `±30`-line file window and single-file diff hunk, recording `disproof_attempt` first and returning categorical **Goal** `scores`: `survives_disproof` (`pass`/`fail`/`unknown`), `is_material_defect` (`pass`/`fail`/`unknown`, decoupled from fix quality), and `severity_calibration` (`calibrated`/`over_severed`/`under_severed`/`unknown`). On `0` findings, judging MUST be skipped.

#### Scenario: Concrete, properly severed defect survives adversarial disproof
- **WHEN** a `BLOCKING` finding identifies an unguarded runtime failure supported by the target file window and diff hunk and the judge's falsification attempt cannot disprove it
- **THEN** `survives_disproof` is `pass`, `is_material_defect` is `pass`, and `severity_calibration` is `calibrated`, each with recorded explanations alongside `disproof_attempt`

#### Scenario: Claim falsified by surrounding repository context
- **WHEN** a finding claims an input is unchecked at line `50` but line `38` of the target file window already validates and guards that exact input
- **THEN** `survives_disproof` is `fail` with a reason citing the upstream guard

#### Scenario: Cosmetic nitpick rejected independently of fix quality
- **WHEN** a finding proposes a subjective stylistic preference without a concrete defect, security exposure, or maintainability risk
- **THEN** `is_material_defect` is `fail` regardless of whether a plausible fix snippet is present

#### Scenario: Over-severed or under-severed finding is flagged
- **WHEN** a minor optional cleanup is labeled `BLOCKING` or a concrete security exposure is labeled `SUGGESTION`
- **THEN** `severity_calibration` evaluates to `over_severed` (for the minor cleanup) or `under_severed` (for the security exposure) with a recorded explanation

#### Scenario: Insufficient bounded context returns unknown instead of guessing
- **WHEN** a finding depends on cross-file state or code outside the `±30`-line single-file window and single-file diff hunk so the judge cannot verify or falsify the claim
- **THEN** the affected verdict (`survives_disproof`, `is_material_defect`, and/or `severity_calibration`) evaluates to `unknown` with an explanation naming the missing context

#### Scenario: Zero-finding clean review incurs zero judge calls
- **WHEN** a review run yields `0` extracted findings
- **THEN** per-finding evaluation is skipped completely and zero LLM judge calls are executed

### Requirement: Emit direct structured evaluation reports without SummaryMetrics
The system SHALL emit a schema-validated `eval-report.json` with correlation metadata, run-level checks/scores/telemetry, and per-finding `target_exists` plus categorical `scores`. It MUST omit `summary_metrics`, percentage rate fields, `schema_version`, and Markdown scorecard generation, and MUST run non-blocking in CI.

#### Scenario: Multi-finding run emits direct verdicts without SummaryMetrics
- **WHEN** evaluation completes on a review with `2` findings where `1` passes `target_exists` and receives `survives_disproof = pass`, `is_material_defect = pass`, `severity_calibration = calibrated` and `1` fails `target_exists`
- **THEN** the JSON report omits `summary_metrics`, records the first finding's three categorical `scores` and `disproof_attempt`, records the second finding with `target_exists = false` and empty `scores`, preserves `{target_repo, pr_number, base_sha, head_sha}`, omits `schema_version`, and prints status JSON without `summary_metrics`

#### Scenario: Zero-finding run emits empty finding evaluations and preserves run checks
- **WHEN** evaluation completes on a review with `0` findings
- **THEN** `finding_evaluations` is `[]`, `summary_metrics` is absent, and run-level assertions (including `review_schema_valid`), `progressive_disclosure_f1`, and operational telemetry are still reported

#### Scenario: Workflow evaluation failure does not block review comment publication
- **WHEN** the post-trace evaluation step exits non-zero in the GitHub Actions workflow
- **THEN** the workflow continues past the evaluation step and publishes or updates the pull-request review comment as normal

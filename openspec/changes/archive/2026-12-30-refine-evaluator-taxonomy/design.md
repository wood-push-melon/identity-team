# Design

## Context

See `proposal.md` for motivation and scope. Currently:
- `scripts/review_models.py` defines `FindingVerdict` (boolean `is_actionable_defect`, `survives_disproof`), `SummaryMetrics` (single-run rate floats), `FindingEvaluation` (`assertions` only, no `scores`, plus `verified_actionable: bool`), and `EvalReport.summary_metrics`.
- `scripts/evaluate-review.py` runs `RunDataset` (`SkillAndReferenceEvaluator`, `TraceHealthEvaluator`) and `CommentDataset` (`FindingQualityEvaluator`). `_load_artifacts()` catches `ValidationError` and returns `review_output = None`, but `RunDataset` records no `review_schema_valid` assertion. Short-circuiting `target_exists = False` writes `False` to both judge assertions.
- `scripts/render-gh-summary.py` and `scripts/templates/gh-summary.md.j2` render `Summary Quality Metrics` percentages and boolean columns for `Actionable Defect` and `Survives Disproof`.
- Evaluation remains strictly **online post-trace and non-blocking** while collecting real runs before introducing offline benchmarks, recall grading, or human-label calibration.

## Evaluator Taxonomy (Tracking Record)

| Category | Level | Check | Method | Pydantic Evals Field & Values | Change vs. Current |
| --- | --- | --- | --- | --- | --- |
| **Operational** | Run | `clean_exit` | Deterministic | `assertion` (`bool`: exit 0 & zero trace errors) | Reclassified to Operational |
| **Operational** | Run | `no_tool_error_loops` (repeated failing tool calls only) | Deterministic | `assertion` (`bool`) | Split policy denials out; Operational |
| **Operational** | Run | Trace telemetry (`step_count`, `tool_call_count`, `tool_error_count`, tokens, `cost_usd`, `tool_duration_ms`) | Deterministic | `metrics` (scalars) | Keep as-is |
| **Guardrail** | Run | `no_policy_denials` (sandbox policy denials) | Deterministic | `assertion` (`bool`) | **Add** (split from `no_tool_error_loops`) |
| **Guardrail** | Run | `skill_loaded` | Deterministic | `assertion` (`bool`) | Keep |
| **Guardrail** | Run | `review_schema_valid` | Deterministic | `assertion` (`bool`) | **Add** (replaces `schema_read`) |
| **Guardrail** | Run | `expected_refs_loaded` | Deterministic | `assertion` (`bool`) | Keep |
| **Guardrail** | Run | `no_irrelevant_refs` | Deterministic | `assertion` (`bool`) | Keep |
| **Guardrail** | Run | `progressive_disclosure_f1` | Deterministic | `score` (`float` `0.0–1.0`) | Keep |
| **Guardrail** | Per-finding | `target_exists` | Deterministic | `assertion` (`bool`, short-circuits judge at `$0`) | Keep |
| **Goal** *(Trust & Noise)* | Per-finding | `survives_disproof` | LLM judge (1 call, reasoning first) | `score` (`pass` / `fail` / `unknown`) | Change from `bool` assertion → ternary `score` |
| **Goal** *(Trust & Noise)* | Per-finding | `is_material_defect` | LLM judge (same 1 call) | `score` (`pass` / `fail` / `unknown`) | Split out from `is_actionable_defect` (decouple from fix quality) |
| **Goal** *(Trust & Noise)* | Per-finding | `severity_calibration` | LLM judge (same 1 call) | `score` (`calibrated` / `over_severed` / `under_severed` / `unknown`) | **Add** |

## Goals / Non-Goals

**Goals:**
- Separate `RunDataset` checks cleanly into **Operational** (`clean_exit`, `no_tool_error_loops`, + telemetry) and **Guardrail** (`no_policy_denials`, `skill_loaded`, `review_schema_valid`, `expected_refs_loaded`, `no_irrelevant_refs`, `progressive_disclosure_f1`).
- Replace bundled boolean judge verdicts with three single-failure-mode categorical `scores` with explicit `unknown` escape hatch inside a single judge call.
- Keep `target_exists = False` short-circuit honest by omitting all three LLM `scores` rather than emitting fake `"fail"` values.
- Remove `SummaryMetrics` completely and render direct categorical verdicts plus raw outcome counts.
- Capture deferred improvements (evidence-window expansion, offline recall, judge calibration, deferred checks) in `docs/eval-todos.md`.

**Non-Goals:**
- Widening the `±30`-line single-file evidence window or adding cross-file/tool-equipped judge reads.
- Introducing offline benchmark datasets (`evals/code-review/review-cases.json`), recall checks, or active comment gating.
- Adding `fix_quality`, `duplicate_findings`, `in_diff_scope`, or user feedback signals.
- Backward-compatibility shims for `schema_read`, `is_actionable_defect`, or `SummaryMetrics`.

## Decisions

### 1. Explicit `review_schema_valid` status propagated from `_load_artifacts()`
- **Decision**: `_load_artifacts()` returns `(run_meta, run_context, review_output, review_schema_valid, review_schema_reason)` (or passes a typed validation status through `RunEvalMetadata`), setting `review_schema_valid=True` only when `review.json` exists, is non-empty, and passes `ReviewOutput.model_validate_json()`. Valid empty `"findings": []` passes `review_schema_valid`. Missing/empty/malformed JSON/schema error sets `review_schema_valid=False` with a concise reason string (bounded so giant Pydantic error dumps stay readable).
- **Placement**: `SkillAndReferenceEvaluator` drops `schema_read` and emits `review_schema_valid` from `ctx.metadata`.
- **Alternative considered**: Inferring validity from `artifact.verdict != "UNKNOWN"`. Rejected because explicit reason strings give actionable diagnostics in `eval-report.json` and `gh-summary.md`.

### 2. Split `no_policy_denials` (Guardrail) from `no_tool_error_loops` (Operational)
- **Decision**: Remove the `denied_tool_calls` parameter check from `detect_tool_error_loops()` so it detects only consecutive error streaks (`>= consecutive_error_limit`) and repeated identical failing calls. Emit `no_policy_denials` directly in `TraceHealthEvaluator.evaluate()` from `ctx.metadata.denied_tool_calls`.
- **Rationale**: Sandbox policy denials are safety/boundary violations (e.g., attempted `.env` reads or mutating calls), whereas tool error loops are efficiency/retry failures; keeping them separate prevents retry noise from masking policy denials.

### 3. Categorical `scores` on `CommentDataset` and `FindingEvaluation`
- **Decision**:
  - Define `TernaryVerdict = Literal["pass", "fail", "unknown"]` and `SeverityCalibrationVerdict = Literal["calibrated", "over_severed", "under_severed", "unknown"]` in `scripts/review_models.py`.
  - Update `FindingVerdict` fields to:
    - `disproof_attempt: str` (reasoning first)
    - `survives_disproof: TernaryVerdict`
    - `disproof_reason: str`
    - `is_material_defect: TernaryVerdict`
    - `materiality_reason: str`
    - `severity_calibration: SeverityCalibrationVerdict`
    - `severity_reason: str`
  - Update `FindingEvaluation` to add `scores: dict[str, ScoreResult] = Field(default_factory=dict)` and remove `verified_actionable` (derived compound bools conflict with `unknown` and direct display). Keep `assertions` containing `target_exists`.
  - When `target_exists` is `False`, `FindingQualityEvaluator.evaluate()` returns only `{"target_exists": EvaluationReason(value=False, reason=evidence.target_reason)}` — omitting the three score keys so Pydantic Evals records them as not evaluated.
  - Note: Pydantic Evals routes `str` evaluator outputs into `ReportCase.labels` (while `bool` → `assertions`, `int | float` → `scores`), so `serialize_evaluation_report()` reads `case.labels` into `FindingEvaluation.scores` for `eval-report.json`.
- **Judge prompt**: Update `_ADVERSARIAL_JUDGE_INSTRUCTIONS` to follow Langfuse's 5-part structure (context, precise independent criteria + what to ignore, reasoning-first `disproof_attempt`, explicit `unknown` way out when the bounded window cannot settle the claim, and the `SKILL.md` Step 4 `BLOCKING`/`IMPORTANT`/`SUGGESTION` rubric for `severity_calibration`). Decouple `is_material_defect` strictly from `fix` quality.

### 4. Remove `SummaryMetrics` and render direct counts in `gh-summary.md`
- **Decision**:
  - Delete `SummaryMetrics` from `scripts/review_models.py`, `summary_metrics` from `EvalReport`, and `compute_summary_metrics()` from `scripts/evaluate-review.py`.
  - In `scripts/evaluate-review.py` stdout status JSON, drop `summary_metrics` and keep stdout minimal (`case_id`, `verdict`, `finding_count`, `finding_counts`, `judge_model`, `run_assertion_pass_rate`, `evaluator_failures`).
  - In `scripts/render-gh-summary.py` and `scripts/templates/gh-summary.md.j2`:
    - Remove `format_rate_cell()` and the `Summary Quality Metrics` table.
    - Partition `run_evaluation.assertions` explicitly in `render-gh-summary.py` into `operational_checks` (`clean_exit`, `no_tool_error_loops`) and `guardrail_checks` (`no_policy_denials`, `skill_loaded`, `review_schema_valid`, `expected_refs_loaded`, `no_irrelevant_refs`), rendering `progressive_disclosure_f1` with the Guardrail checks.
    - Omit any per-finding verdict counts summary table and display `not evaluated` directly in the per-finding table for any omitted score (when `target_exists` is `False`).

### 5. Track future evaluator improvements in `docs/eval-todos.md`
- **Decision**: Create `docs/eval-todos.md` listing concrete follow-ups triggered by real online data:
  1. Widen judge evidence window (full-file slice, cross-file diff hunks, or read-tool-equipped judge) if `unknown` verdicts are frequent.
  2. Calibrate the LLM judge against 10–20 human-labeled findings per class (agreement per class, criteria drift review).
  3. Build offline benchmark suite from `evals/code-review/review-cases.json` to measure recall and clean-PR restraint.
  4. Revisit deferred checks (`fix_quality`, `duplicate_findings`, `in_diff_scope`, user feedback signals) only when error analysis reveals recurring failures.
  5. Tighten `_DENIAL_MARKERS` substring matching (`"permission denied"`, `"policy"`) if unrelated OS/app errors trigger false-positive `no_policy_denials` failures.

## Risks / Trade-offs

- **Breaking change to `eval-report.json` schema (`extra="forbid"`)**: Old archived `eval-report.json` artifacts will fail strict validation against the new `EvalReport` model in `render-gh-summary.py`. → Acceptable because the repo is pre-data with no external report consumers; document in `docs/code-review-skill.md` and avoid shims.
- **High `unknown` rate with `±30`-line window**: Cross-file bugs (`charmcraft.yaml` ↔ `terraform/outputs.tf`) and far-away guards will likely return `unknown`. → Intentional diagnostic signal; tracked in `docs/eval-todos.md` to guide the next iteration.
- **Single-call judge coupling**: Asking for 3 verdicts in one call saves cost (~3× cheaper than 3 calls) with a small risk of prompt interference. → Mitigated by keeping each criterion explicit with its own reason field and reasoning-first `disproof_attempt`.
- **`_DENIAL_MARKERS` substring false positives**: `derive_denied_tool_calls()` matches bare `"permission denied"` and `"policy"` substrings in tool error messages, so unrelated errors mentioning those words can trip `no_policy_denials`. Acceptable for starter monitoring; revisit if real traces show false positives (tracked in `docs/eval-todos.md`).

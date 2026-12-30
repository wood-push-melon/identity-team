# Proposal

## Why

The current online post-trace evaluator (`scripts/evaluate-review.py`) conflates failure modes and leaves gaps when monitoring live code reviews before enough trace data exists for offline benchmarks: invalid or empty `review.json` passes `RunDataset` without a failing contract check, `schema_read` duplicates schema compliance, `is_actionable_defect` bundles defect materiality with fix usability, forced booleans have no `unknown` escape hatch despite a `±30`-line single-file evidence window, `severity_calibration` is unmeasured, and `SummaryMetrics` reports misleading single-run percentages over small finding counts (typically `0–5` findings). Realigning the evaluator set to Langfuse's three metric roles (**Operational**, **Guardrail**, **Goal**) gives a lean, honest, non-blocking starter set that collects clean signal from real PR runs.

## What Changes

- **Adopt a three-role online post-trace evaluator taxonomy** (non-blocking monitoring only; no offline benchmark, recall grading, or user feedback signals yet):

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

- **Split `no_policy_denials` from `no_tool_error_loops`**: Separate safety/sandbox policy denials (**Guardrail**: `no_policy_denials`) from repeated failing tool-call loops (**Operational**: `no_tool_error_loops`) so harmless retry loops never blur with blocked forbidden actions (e.g., `.env` reads or mutating calls).
- **Add `review_schema_valid` and remove `schema_read`**: Deterministically record whether `review.json` existed, was non-empty, and validated against `ReviewOutput` (passing when `findings` is validly `[]`, failing when missing/empty/malformed JSON/schema-invalid). Remove the redundant `schema_read` assertion from `SkillAndReferenceEvaluator`.
- **Decompose `FindingQualityEvaluator` into single-failure-mode categorical verdicts with `unknown` escape hatch** (**BREAKING** for `FindingVerdict` and `FindingEvaluation` consumers):
  - Keep `target_exists` as a deterministic `bool` assertion that short-circuits the LLM judge at `$0`.
  - When `target_exists` is `false`, omit the three LLM scores instead of writing synthetic `"fail"` values for checks that never ran.
  - When `target_exists` is `true`, run a single structured judge call (reasoning first via `disproof_attempt`) returning `survives_disproof` (`pass`/`fail`/`unknown`), `is_material_defect` (`pass`/`fail`/`unknown`, decoupled from `fix` quality), and `severity_calibration` (`calibrated`/`over_severed`/`under_severed`/`unknown`) as Pydantic Evals categorical `scores`.
- **BREAKING — Remove `SummaryMetrics` from `EvalReport` and `gh-summary.md`**: Replace single-run percentage rates (`verified_actionable_rate`, `false_positive_rate`, `nitpick_rate`, and duplicated `progressive_disclosure_f1`) with direct per-finding categorical verdicts and simple counts (`k` per outcome) alongside `run_evaluation.scores["progressive_disclosure_f1"]`.
- **Keep the `±30`-line single-file evidence window unchanged** for now, letting `unknown` counts expose real cross-file or long-file blind spots before adding cost/complexity.
- **Add a TODO markdown document** (e.g. `docs/eval-todos.md`) tracking deferred improvements: widening the judge evidence window for cross-file / long-file `unknown` verdicts, offline benchmark / recall evaluation, judge calibration against human labels, and deferred checks (`fix_quality`, `duplicate_findings`, `in_diff_scope`, user feedback signals).

### Out of Scope
- Offline benchmark datasets (`evals/code-review/review-cases.json`) and recall grading.
- Active gating or auto-suppressing PR review comments with the LLM judge.
- New checks: `fix_quality`, `duplicate_findings`, `in_diff_scope`, and user feedback signals.
- Expanding the judge's `±30`-line single-file evidence window in this change.

## Capabilities

### New Capabilities
- None.

### Modified Capabilities
- `code-review-evaluation`: Update run-level guardrails (`review_schema_valid` replacing `schema_read`), classify checks into Operational / Guardrail / Goal roles, replace bundled boolean per-finding judge assertions with ternary/categorical Pydantic Evals `scores` (`survives_disproof`, `is_material_defect`, `severity_calibration`) plus `unknown` escape hatch and omitted scores on `target_exists` short-circuit, and remove `SummaryMetrics` from `eval-report.json`.
- `gh-summary-rendering`: Remove the `Summary Quality Metrics` percentage table (which consumed `SummaryMetrics`), render run checks grouped by role (Operational vs. Guardrail, preserving `progressive_disclosure_f1`), and render the per-finding table with direct categorical verdicts (`survives_disproof`, `is_material_defect`, `severity_calibration`), `target_exists`, and simple verdict counts (handling short-circuited omitted scores cleanly).

## Impact

- `scripts/review_models.py`: Update `FindingVerdict`, `FindingEvaluation` (add `scores: dict[str, ScoreResult]`, remove `verified_actionable` or update contract consistently), `EvalReport` (remove `summary_metrics`), and delete `SummaryMetrics`.
- `scripts/evaluate-review.py`: Split `no_policy_denials` (Guardrail) from `no_tool_error_loops` (Operational) in `TraceHealthEvaluator` / `detect_tool_error_loops()`, track `review_schema_valid` in `RunEvalMetadata` / `RunDataset`, remove `schema_read`, update `FindingQualityEvaluator` prompt and categorical score outputs, omit LLM scores on `target_exists` short-circuit, remove `compute_summary_metrics`, and update CLI stdout status JSON (`summary_metrics` removed; emit direct counts).
- `scripts/render-gh-summary.py` & `scripts/templates/gh-summary.md.j2`: Remove `format_rate_cell` / `Summary Quality Metrics` table, separate Operational vs. Guardrail display, show `progressive_disclosure_f1` and direct per-finding verdicts + counts (`not evaluated` when short-circuited).
- `tests/test_evaluate_review.py` & `tests/test_render_gh_summary.py`: Update tests for the new assertions, categorical scores, omitted short-circuit scores, `review_schema_valid`, removed `schema_read`, and removed `SummaryMetrics`.
- `docs/code-review-skill.md` & new `docs/eval-todos.md`: Update artifact/evaluator documentation and track deferred evaluator improvements.

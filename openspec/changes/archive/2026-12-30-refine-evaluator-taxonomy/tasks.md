# Tasks

## 1. Shared Evaluation Contract Models (`scripts/review_models.py`)

- [x] 1.1 Define `TernaryVerdict = Literal["pass", "fail", "unknown"]` and `SeverityCalibrationVerdict = Literal["calibrated", "over_severed", "under_severed", "unknown"]` in `scripts/review_models.py`.
- [x] 1.2 Replace `FindingVerdict`'s boolean fields (`is_actionable_defect`, `actionable_reason`, `survives_disproof`, `disproof_reason`) with `disproof_attempt`, `survives_disproof: TernaryVerdict`, `disproof_reason`, `is_material_defect: TernaryVerdict`, `materiality_reason`, `severity_calibration: SeverityCalibrationVerdict`, and `severity_reason`.
- [x] 1.3 Update `FindingEvaluation` to add `scores: dict[str, ScoreResult] = Field(default_factory=dict)` and remove `verified_actionable`.
- [x] 1.4 Remove `SummaryMetrics` and remove `summary_metrics` from `EvalReport`.

## 2. Post-Trace Evaluator (`scripts/evaluate-review.py`)

- [x] 2.1 Update `_load_artifacts()` to return explicit `review_schema_valid: bool` and concise `review_schema_reason: str` (passing on valid `review.json` including `"findings": []`; failing on missing, empty, malformed JSON, or schema validation error), and carry both on `RunEvalMetadata`.
- [x] 2.2 Update `SkillAndReferenceEvaluator` to drop `schema_read` and emit `review_schema_valid` from `ctx.metadata` alongside `skill_loaded`, `expected_refs_loaded`, `no_irrelevant_refs`, and `progressive_disclosure_f1`.
- [x] 2.3 Split `no_policy_denials` out of `detect_tool_error_loops()` / `TraceHealthEvaluator` so `no_policy_denials` checks `ctx.metadata.denied_tool_calls` (Guardrail) and `no_tool_error_loops` checks only consecutive error streaks and repeated identical failing calls (Operational).
- [x] 2.4 Update `_ADVERSARIAL_JUDGE_INSTRUCTIONS` with the 5-part Langfuse prompt structure: context, independent criteria for `survives_disproof`, `is_material_defect` (explicitly decoupled from `fix` quality), and `severity_calibration` (citing the `SKILL.md` Step 4 `BLOCKING` / `IMPORTANT` / `SUGGESTION` rubric), reasoning-first `disproof_attempt`, and explicit `unknown` escape hatch when the `±30`-line single-file window is insufficient.
- [x] 2.5 Update `FindingQualityEvaluator.evaluate()` so `target_exists = False` short-circuits with only `{"target_exists": ...}` (omitting the three LLM scores), and `target_exists = True` records `survives_disproof`, `is_material_defect`, and `severity_calibration` as `EvaluationReason` categorical scores.
- [x] 2.6 Remove `compute_summary_metrics()`, update `serialize_evaluation_report()` to populate `FindingEvaluation.scores` (omitting `summary_metrics` and `verified_actionable`), and update stdout status JSON to drop `summary_metrics` and report direct verdict counts instead.

## 3. GitHub Summary Renderer (`scripts/render-gh-summary.py` & `scripts/templates/gh-summary.md.j2`)

- [x] 3.1 Remove `format_rate_cell()` and all `summary_metrics` references from `scripts/render-gh-summary.py` and `scripts/templates/gh-summary.md.j2`.
- [x] 3.2 Partition `run_evaluation.assertions` into Operational checks (`clean_exit`, `no_tool_error_loops`) and Guardrail checks (`no_policy_denials`, `skill_loaded`, `review_schema_valid`, `expected_refs_loaded`, `no_irrelevant_refs`), rendering `progressive_disclosure_f1` with the Guardrail checks.
- [x] 3.3 Update `_build_finding_rows()` and the template to compute and display direct per-finding verdict counts (including `unknown` and `not evaluated`) and per-finding categorical verdicts (`target_exists`, `survives_disproof`, `is_material_defect`, `severity_calibration`), displaying `not evaluated` when scores are omitted after a `target_exists = False` short-circuit.

## 4. Tests & Documentation

- [x] 4.1 Update `tests/test_evaluate_review.py` to verify `review_schema_valid` (pass on valid JSON including `findings: []`, fail on missing/empty/malformed/invalid JSON), absence of `schema_read`, independent `no_policy_denials` vs. `no_tool_error_loops` behavior (including policy-denial-only and loop-only cases), `clean_exit`, omitted LLM scores on `target_exists = False` short-circuit, categorical scores (`pass`/`fail`/`unknown` and `calibrated`/`over_severed`/`under_severed`/`unknown`) on grounded findings, and absence of `summary_metrics` in `EvalReport` and CLI stdout JSON.
- [x] 4.2 Update `tests/test_render_gh_summary.py` to verify omitted `Summary Quality Metrics` table, Operational vs. Guardrail check grouping (with `progressive_disclosure_f1`), direct verdict counts, `not evaluated` rendering for short-circuited findings, and zero-finding scorecard rendering.
- [x] 4.3 Create `docs/eval-todos.md` tracking deferred improvements: widening the judge evidence window (cross-file / long-file `unknown` cases), calibrating the LLM judge against 10–20 human-labeled findings per class, building an offline benchmark from `evals/code-review/review-cases.json`, revisiting deferred checks (`fix_quality`, `duplicate_findings`, `in_diff_scope`, user feedback signals), and tightening `_DENIAL_MARKERS` substring matching if false-positive `no_policy_denials` appear.
- [x] 4.4 Update `docs/code-review-skill.md` to reflect the revised evaluator taxonomy, `review_schema_valid`, categorical per-finding scores, and removal of `schema_read` and `SummaryMetrics`.

## 5. Verification

- [x] 5.1 Run `uv run tests/test_evaluate_review.py` and `uv run tests/test_render_gh_summary.py` (plus `uv run tests/test_review_scripts.py` to confirm shared `review_models.py` compatibility) and confirm all tests pass.
- [x] 5.2 Run `openspec validate refine-evaluator-taxonomy --strict` to confirm the change artifacts pass strict validation.

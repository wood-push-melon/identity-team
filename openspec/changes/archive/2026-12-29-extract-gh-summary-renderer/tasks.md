# Tasks

## 1. Shared Pydantic Models & Evaluation Report Contract

- [x] 1.1 Reorganize `scripts/review_models.py` into logical sections (Shared Helpers, Trace & Execution Metadata, Structured Review Output, Evaluation Normalization & Adversarial Verdict, Evaluation Report Contract) with class docstrings and `Field(description=...)` annotations on trace and evaluation models while leaving `ReviewOutput`, `ReviewFindingItem`, and `FindingFix` descriptions unchanged so `.agents/skills/code-review/assets/review-schema.json` stays identical
- [x] 1.2 Add `extra="forbid"` evaluation report contract models (`AssertionResult`, `ScoreResult`, `EvaluatorFailure`, `RunEvaluation`, `FindingEvaluation`, `EvalReport` without `schema_version`, preserving lowercase `finding_counts` keys) to `scripts/review_models.py` and verify `test_skill_schema_matches_review_output_model_json_schema` passes

## 2. Clean Cutover of Data-Producing Scripts

- [x] 2.1 Remove `--summary-out`, `format_step_summary`, and unused imports from `scripts/extract-review-trace.py` so it emits only `review.json`, `run-meta.json`, and its stdout status JSON
- [x] 2.2 Update `scripts/evaluate-review.py` to return a typed `EvalReport` from `serialize_evaluation_report`, serialize via `model_dump_json(indent=2)`, and remove `REPORT_SCHEMA_VERSION`, `schema_version` (from both `eval-report.json` and stdout status JSON), `--summary-out`, `_escape_md_cell`, `_format_rate_cell`, and `format_eval_summary`

## 3. Standalone GitHub Step Summary Renderer

- [x] 3.1 Create `scripts/templates/gh-summary.md.j2` rendering the run header (`OpenCode v2 Centralized Code Review Run`), trace telemetry (`Agent Trace Telemetry` with errors when present), and evaluation scorecard (`Code Review Evaluation Scorecard` with summary quality metrics, run/trajectory checks, per-finding audit table or zero-finding note, and evaluator failures when present), omitting each section cleanly when its input is absent
- [x] 3.2 Create PEP 723 script `scripts/render-gh-summary.py` accepting optional `--context-json`, `--meta-json`, `--eval-report` and required `--output`, validating existing files against `RunContext`, `RunMeta`, and `EvalReport`, failing non-zero without writing output on empty/malformed/invalid existing files, writing an empty file and exiting `0` when all inputs are missing, and registering `md_cell` and `rate_cell` Jinja2 filters

## 4. Workflow Wiring, Documentation & Tests

- [x] 4.1 Update `.github/workflows/central-opencode-review.yaml` to remove inline `Write Run Context` summary output and `--summary-out` flags from extract/eval steps, move `Post or Update PR Review Comment on Target Repo` before summary rendering and artifact upload, add `Render GitHub Step Summary` (`if: always() && steps.pr.outputs.state == 'open' && steps.stage.outcome == 'success'`, `continue-on-error: true`) appending `gh-summary.md` to `$GITHUB_STEP_SUMMARY` only when non-empty, replace `eval-summary.md` with `gh-summary.md` in `upload-artifact`, and leave the PR comment footer untouched; verify with `actionlint`
- [x] 4.2 Update `docs/code-review-skill.md` to remove `schema_version` / `eval-summary.md` / `--summary-out` references and document `gh-summary.md` and `uv run scripts/render-gh-summary.py` matching `--help` output
- [x] 4.3 Update `tests/test_review_scripts.py` and `tests/test_evaluate_review.py` to remove `--summary-out`, `format_step_summary`, `format_eval_summary`, and `schema_version` assertions (asserting `schema_version` is absent and `EvalReport.model_validate` succeeds), and add `tests/test_render_gh_summary.py` covering all-present, partial/missing-file omission, all-missing empty output, zero-finding `"not applicable"` rates, `|`/`\n` escaping, and non-zero failure on malformed/schema-invalid existing files
- [x] 4.4 Run unit tests covering `test_review_scripts.py`, `test_evaluate_review.py`, and `test_render_gh_summary.py` and verify `openspec validate` / `actionlint` pass

# Proposal

## Why

GitHub Actions step summary Markdown is currently fragmented across three places—an inline `printf` block in `.github/workflows/central-opencode-review.yaml` (`Write Run Context`), `format_step_summary` in `scripts/extract-review-trace.py`, and `format_eval_summary` in `scripts/evaluate-review.py`—mixing CI-specific presentation logic and manual Markdown string escaping into data-producing scripts and shell steps. Extracting summary rendering into a single standalone Jinja2 renderer fed by typed Pydantic JSON contracts eliminates inline Markdown from extraction, evaluation, and workflow shell steps, matches the existing `scripts/render-review-comment.py` architecture, and isolates summary generation so it can never block PR comment publication or artifact upload.

## What Changes

- Add standalone `scripts/render-gh-summary.py` and `scripts/templates/gh-summary.md.j2` to deterministically render unified GitHub Actions job summary Markdown (`gh-summary.md`) from optional JSON inputs (`--context-json`, `--meta-json`, `--eval-report`) validated against shared Pydantic models.
- Missing input files silently omit their corresponding summary sections (writing an empty file and exiting `0` when all three inputs are absent); existing files that fail JSON or Pydantic validation fail non-zero with an explicit error on stderr.
- Reorganize `scripts/review_models.py` into logical sections with class docstrings and `Field(description=...)` annotations across trace and evaluation models (preserving `ReviewOutput` / `FindingFix` / `ReviewFindingItem` descriptions unchanged so `.agents/skills/code-review/assets/review-schema.json` remains identical).
- Add typed evaluation report contract models (`AssertionResult`, `ScoreResult`, `EvaluatorFailure`, `RunEvaluation`, `FindingEvaluation`, `EvalReport` with `extra="forbid"`) to `scripts/review_models.py`, preserving lowercase `finding_counts` keys (`blocking`, `important`, `suggestion`).
- **BREAKING**: Remove `schema_version` / `REPORT_SCHEMA_VERSION` from `EvalReport`, `eval-report.json`, and `scripts/evaluate-review.py`'s stdout status line.
- **BREAKING**: Remove `--summary-out`, `format_step_summary`, `format_eval_summary`, and Markdown formatting helpers (`_escape_md_cell`, `_format_rate_cell`) from `scripts/extract-review-trace.py` and `scripts/evaluate-review.py` with no compatibility shims.
- Update `.github/workflows/central-opencode-review.yaml` to remove the inline `Write Run Context` summary `printf`, drop `--summary-out` from extract and eval steps, run a single `Render GitHub Step Summary` step (`if: always()`, `continue-on-error: true`) after `Post or Update PR Review Comment` and before `Upload Trace & Review Evaluation Artifacts`, skip appending to `$GITHUB_STEP_SUMMARY` when `gh-summary.md` is empty, and replace `eval-summary.md` with `gh-summary.md` in `upload-artifact`.
- Leave the inline PR comment footer in `.github/workflows/central-opencode-review.yaml` (`<sub>Reviewed commit ...</sub>`) out of scope.
- Update documentation (`docs/code-review-skill.md`) and unit tests (`tests/test_review_scripts.py`, `tests/test_evaluate_review.py`, plus new renderer tests).

## Capabilities

### New Capabilities
- `gh-summary-rendering`: Standalone, file-driven deterministic rendering of unified GitHub Actions job step summary Markdown (`gh-summary.md`) from Pydantic-validated `run-context.json`, `run-meta.json`, and `eval-report.json` artifacts.

### Modified Capabilities
- `code-review-evaluation`: Emit typed `EvalReport` JSON without `schema_version` and stop requiring `evaluate-review.py` to write Markdown scorecards (`eval-summary.md` / `--summary-out`), delegating Markdown presentation to `gh-summary-rendering`.

## Impact

- Affected scripts: `scripts/review_models.py`, `scripts/extract-review-trace.py`, `scripts/evaluate-review.py`, new `scripts/render-gh-summary.py`, new `scripts/templates/gh-summary.md.j2`.
- Affected workflow: `.github/workflows/central-opencode-review.yaml`.
- Affected docs and tests: `docs/code-review-skill.md`, `tests/test_review_scripts.py`, `tests/test_evaluate_review.py`, new `tests/test_render_gh_summary.py`.
- Unchanged contract: `.agents/skills/code-review/assets/review-schema.json`, `scripts/render-review-comment.py`, `scripts/templates/review-comment.md.j2`, and the PR comment footer in the workflow.
- Local replay CLI change: users who previously passed `--summary-out` to `extract-review-trace.py` or `evaluate-review.py` now invoke `uv run scripts/render-gh-summary.py` against the emitted JSON artifacts.

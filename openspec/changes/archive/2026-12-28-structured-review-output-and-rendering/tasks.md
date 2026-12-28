# Tasks

## 1. Canonical Structured Review Models & Skill JSON Contract

- [x] 1.1 Define `FindingFix`, `ReviewFindingItem`, and `ReviewOutput` (plus deterministic verdict, severity-count, and `ReviewFinding` conversion helpers) in `scripts/review_models.py`, remove obsolete Markdown-parsing fields (`review_markdown`, `template_parseable`, `template_parse_error`) from `ReviewArtifact`, and verify model validation tests pass in `tests/test_review_scripts.py`
- [x] 1.2 Create `.agents/skills/code-review/assets/review-schema.json` matching `ReviewOutput.model_json_schema()`, delete `.agents/skills/code-review/assets/review-template.md`, and verify a unit test in `tests/test_review_scripts.py` confirms `assets/review-schema.json` matches `ReviewOutput.model_json_schema()`
- [x] 1.3 Update `.agents/skills/code-review/SKILL.md` (Step 5 and self-validation checklist), `.github/opencode/agents/code-reviewer.md`, and `evals/code-review/review-cases.json` to reference `assets/review-schema.json` and canonical JSON output unconditionally, verifying zero remaining references to `assets/review-template.md` across `.agents/skills/code-review/`, `.github/opencode/`, and `evals/code-review/`

## 2. Trace JSON Fence Stripping & Standalone Jinja2 Comment Renderer

- [x] 2.1 Update `scripts/extract-review-trace.py` (`--review-out review.json`) to deterministically strip a single outer ```` ```json ```` or ```` ``` ```` Markdown fence while preserving exit code `0` and `run-meta.json` on empty/malformed output, and verify trace extraction unit tests pass in `tests/test_review_scripts.py`
- [x] 2.2 Create `scripts/templates/review-comment.md.j2` and `scripts/render-review-comment.py` (PEP 723 with `pydantic` and `jinja2`) taking only `--review-json` and `--output` to validate `review.json` against `ReviewOutput`, compute `verdict` and per-severity counts/subsections (without `<details>` scope boilerplate), render `review.md` with `<!-- OPENCODE_CODE_REVIEW -->` on line 1, and exit `1` on missing/empty/invalid JSON; verify unit tests in `tests/test_review_scripts.py` cover mixed-severity rendering, `code_snippet` vs prose-only fixes, `0`-finding `No issues found.` output, and non-zero exit on invalid JSON

## 3. Direct Structured Evaluation & Removal of Markdown Parsing

- [x] 3.1 Remove `markdown-it-py` from PEP 723 dependencies in `scripts/evaluate-review.py` and `tests/test_evaluate_review.py`, delete `TemplateContractEvaluator` and all Markdown AST/regex parsing functions, update `SkillAndReferenceEvaluator` to check `schema_read` (`assets/review-schema.json`), and ingest `review.json` directly (falling back to `0` findings + `verdict = "UNKNOWN"` while still running `RunDataset` when `review.json` is invalid); verify all unit tests in `uv run tests/test_evaluate_review.py` pass

## 4. CI Workflow Wiring & Documentation Alignment

- [x] 4.1 Update `.github/workflows/central-opencode-review.yaml` to extract `review.json`, run `evaluate-review.py` (`continue-on-error: true`), run `render-review-comment.py` to produce `review.md` before PR comment publication, remove the duplicate `<!-- OPENCODE_CODE_REVIEW -->` grep/prepend logic in the PR comment step, and upload `review.json` alongside `review.md` in workflow artifacts, verifying workflow syntax passes `actionlint`
- [x] 4.2 Update `docs/code-review-skill.md` to document the `review.json` contract, `scripts/render-review-comment.py` + `scripts/templates/review-comment.md.j2`, and the simplified `evaluate-review.py` checks (`schema_read`, no `markdown-it-py`), verifying documented CLI flags match `--help` output of `extract-review-trace.py`, `render-review-comment.py`, and `evaluate-review.py`

## 5. End-to-End Pipeline Verification

- [x] 5.1 Execute full end-to-end tests (`uv run tests/test_review_scripts.py` and `uv run tests/test_evaluate_review.py`) and repository `pre-commit` hooks across all modified files, verifying exit code `0` with zero failures

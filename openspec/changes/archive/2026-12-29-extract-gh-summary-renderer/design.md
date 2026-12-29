# Design

## Context

Three separate writers currently emit GitHub Actions step summary Markdown:
1. `.github/workflows/central-opencode-review.yaml` (`Write Run Context` step) appends a run-header line directly via `printf` (with `# shellcheck disable=SC2016` for literal backticks).
2. `scripts/extract-review-trace.py` (`format_step_summary`) builds a telemetry table from `RunMeta` when `--summary-out` is passed (`step-summary.md`, not uploaded as an artifact).
3. `scripts/evaluate-review.py` (`format_eval_summary`) builds a scorecard from the raw `dict[str, Any]` returned by `serialize_evaluation_report` when `--summary-out` is passed (`eval-summary.md`, uploaded as an artifact).

All values rendered by those three writers already exist verbatim in `run-context.json`, `run-meta.json`, and `eval-report.json`. Meanwhile, the repository already uses a standalone Pydantic + Jinja2 renderer (`scripts/render-review-comment.py` + `scripts/templates/review-comment.md.j2`) for `review.json` → `review.md`.

In addition, `Post or Update PR Review Comment on Target Repo` in `.github/workflows/central-opencode-review.yaml` runs with `if: success()`; any summary rendering failure placed before it without error isolation would block PR comment publication. See `proposal.md` for motivation.

## Architecture

```mermaid
flowchart LR
  C["Write Run Context"] --> J1["run-context.json"]
  E["extract-review-trace.py"] --> J2["run-meta.json"]
  V["evaluate-review.py"] --> J3["eval-report.json"]
  R1["render-review-comment.py<br/>+ review-comment.md.j2"] --> PM["review.md"]
  J1 --> R2["render-gh-summary.py<br/>+ gh-summary.md.j2"]
  J2 --> R2
  J3 --> R2
  R2 --> GH["gh-summary.md → $GITHUB_STEP_SUMMARY<br/>(+ upload-artifact)"]
```

## Goals / Non-Goals

**Goals:**
- Decouple JSON data emission from GitHub Actions Markdown presentation across all three summary sources via standalone `scripts/render-gh-summary.py` and `scripts/templates/gh-summary.md.j2`.
- Bind `evaluate-review.py` and `render-gh-summary.py` with strict shared Pydantic models in `scripts/review_models.py` (`extra="forbid"`).
- Reorganize `scripts/review_models.py` into clear logical sections with docstrings and `Field(description=...)` annotations.
- Remove `schema_version` / `REPORT_SCHEMA_VERSION`, `--summary-out`, `format_step_summary`, `format_eval_summary`, and Markdown formatting helpers from the data scripts.
- Guarantee summary rendering never blocks PR comment publication or artifact upload.

**Non-Goals:**
- Refactoring the inline PR comment footer (`<sub>Reviewed commit ...</sub>`) in `.github/workflows/central-opencode-review.yaml` or modifying `scripts/render-review-comment.py` / `scripts/templates/review-comment.md.j2`.
- Modifying `ReviewOutput`, `ReviewFindingItem`, or `FindingFix` field descriptions (to keep `ReviewOutput.model_json_schema()` identical to `.agents/skills/code-review/assets/review-schema.json`, asserted by `tests/test_review_scripts.py`).
- Adding CI step-outcome flags (such as `--eval-status`) to `scripts/render-gh-summary.py`; missing files simply omit their section.
- Emitting placeholder prose for absent input files.

## Decisions

### 1. Standalone Jinja2 renderer symmetric with `render-review-comment.py`
- **Choice**: Create `scripts/render-gh-summary.py` (PEP 723 dependencies: `jinja2>=3.1,<4`, `pydantic>=2,<3`) and `scripts/templates/gh-summary.md.j2`.
- **CLI**:
  - `--context-json PATH` (optional) — validated against `RunContext`
  - `--meta-json PATH` (optional) — validated against `RunMeta`
  - `--eval-report PATH` (optional) — validated against `EvalReport`
  - `--output PATH` (required) — output Markdown path (e.g., `gh-summary.md`)
- **Behavior**:
  - Missing file path (omitted flag or non-existent path) → `None` → corresponding template section omitted with no placeholder text.
  - All three absent → write empty string (`""`) to `--output`, print JSON status line on stdout, exit `0`.
  - Present file that is empty, invalid JSON, or fails Pydantic `ValidationError` → log error to stderr, do not write `--output`, exit `1`.
- **Jinja2 environment & filters**: Same env settings as `render-review-comment.py` (`autoescape=False`, `trim_blocks=True`, `lstrip_blocks=True`, `keep_trailing_newline=True`), plus:
  - `md_cell` filter: replaces `|` with `\|`, collapses newlines to spaces, strips whitespace.
  - `rate_cell` filter: formats `float | None` as `"not applicable"` when `None`, else `` `{rate * 100:.1f}%` (`{rate:.4f}`) ``.
  - Tool-call breakdown string (`\`tool\`×count` sorted by tool name, or `"none"`) computed in Python before template rendering to keep template logic minimal.
- **Alternatives rejected**:
  - *Inline bash + `jq` in workflow YAML*: worsens escaping (`SC2016`, `|`/`\n`), loses Pydantic contract checks, and is untestable with `unittest`.
  - *Multi-mode unified renderer CLI*: touches `render-review-comment.py` unnecessarily and couples PR comment failure semantics to optional job summaries.

### 2. Reorganize `scripts/review_models.py` and add typed `EvalReport` contract
- **Logical section groupings** (with section headers, module/class docstrings, and `Field(description=...)` on non-schema models):
  1. *Shared Helpers* — `markdown_fence`
  2. *Trace & Execution Metadata* — `TokenUsage`, `ToolCallRecord`, `RunMeta`, `RunContext`
  3. *Structured Review Output (Canonical Skill Schema)* — `FindingSeverity`, `FindingFix`, `ReviewFindingItem`, `ReviewOutput`, `compute_summary_counts`, `compute_verdict` (**keep existing `Field(description=...)` unchanged** so `.agents/skills/code-review/assets/review-schema.json` does not churn)
  4. *Evaluation Normalization & Adversarial Verdict* — `EvalCorrelation`, `ReviewFinding`, `FindingEvidence`, `FindingVerdict`, `SummaryMetrics`, `ReviewArtifact`
  5. *Evaluation Report Contract* — new `extra="forbid"` models:
     - `AssertionResult`: `value: bool`, `reason: str | None = None`
     - `ScoreResult`: `value: int | float | str | bool`, `reason: str | None = None`
     - `EvaluatorFailure`: `dataset: str`, `case: str`, `name: str`, `error_message: str`
     - `RunEvaluation`: `dataset_name: str`, `skill_loaded: bool`, `references_read: list[str]`, `assertion_pass_rate: float` (`ge=0.0, le=1.0`), `assertions: dict[str, AssertionResult]`, `scores: dict[str, ScoreResult]`, `metrics: dict[str, int | float | str | bool]`, `attributes: dict[str, Any]`, `evaluator_failures: list[EvaluatorFailure]`
     - `FindingEvaluation`: `finding_id: str`, `severity: FindingSeverity`, `citation: str | None = None`, `file_path: str | None = None`, `line_start: int | None = None`, `line_end: int | None = None`, `title: str`, `verified_actionable: bool`, `disproof_attempt: str | None = None`, `assertions: dict[str, AssertionResult]`, `finding: ReviewFinding`, `evidence: FindingEvidence`, `evaluator_failures: list[EvaluatorFailure]`
     - `EvalReport`: `experiment_name: str`, `correlation: EvalCorrelation`, `judge_model: str`, `verdict: str`, `finding_counts: dict[str, int]`, `summary_metrics: SummaryMetrics`, `run_evaluation: RunEvaluation`, `finding_evaluations: list[FindingEvaluation]`, `evaluator_failures: list[EvaluatorFailure]`, `timestamp_utc: str`
- **Compatibility**: Keep lowercase `finding_counts` keys (`"blocking"`, `"important"`, `"suggestion"`) as emitted today. Remove `schema_version` completely (verified referenced only in `evaluate-review.py`, `tests/test_evaluate_review.py`, `docs/code-review-skill.md`, and an archived design doc).
- `serialize_evaluation_report` in `scripts/evaluate-review.py` returns `EvalReport` directly, and `main()` writes `report.model_dump_json(indent=2) + "\n"`.

### 3. Clean cutover of data-producing scripts
- `scripts/extract-review-trace.py`: remove `--summary-out`, `format_step_summary`, and any now-unused imports (e.g., `Counter`). Keep stdout status JSON and `run-meta.json` / `review.json` unchanged.
- `scripts/evaluate-review.py`: remove `REPORT_SCHEMA_VERSION`, `--summary-out`, `_escape_md_cell`, `_format_rate_cell`, `format_eval_summary`, and `schema_version` from both `eval-report.json` and the stdout status JSON line. Keep CLI replay flags (`--artifact-dir`, `--repo-dir`, `--diff-file`, `--changed-files`, `--judge-model`, `--report-out`, `--verbose`) unchanged.

### 4. Workflow step ordering and error isolation
Update `.github/workflows/central-opencode-review.yaml`:
1. `Write Run Context`: remove the `printf ... >> "$GITHUB_STEP_SUMMARY"` block.
2. `Extract Review & Export Sanitized Session`: remove `--summary-out` and `cat ... >> "$GITHUB_STEP_SUMMARY"`.
3. `Evaluate Code Review Result (Pydantic Evals)`: remove `--summary-out` and `cat ... >> "$GITHUB_STEP_SUMMARY"`.
4. `Render PR Review Comment from Structured JSON`: unchanged (`if: success()`).
5. `Post or Update PR Review Comment on Target Repo`: moved *above* summary rendering and artifact upload (unchanged `if: success()`).
6. New `Render GitHub Step Summary`:
   - `if: always() && steps.pr.outputs.state == 'open' && steps.stage.outcome == 'success'`
   - `continue-on-error: true`
   - Calls `uv run _central/scripts/render-gh-summary.py --context-json ... --meta-json ... --eval-report ... --output "$RUNNER_TEMP/review-artifacts/gh-summary.md"`.
   - Appends to `$GITHUB_STEP_SUMMARY` only when `[[ -s "$RUNNER_TEMP/review-artifacts/gh-summary.md" ]]`.
7. `Upload Trace & Review Evaluation Artifacts`: replace `eval-summary.md` with `gh-summary.md`.
8. `Post Execution Failure Notice on Target PR`: unchanged (`if: failure()`).

### 5. `render-gh-summary.py` import path for sibling `review_models.py`
Match `scripts/render-review-comment.py` directly (PEP 723 script invoking `from review_models import ...` from the same `scripts/` directory).

## Risks / Trade-offs

- **Breaking CLI/JSON change for external callers of `--summary-out` or `schema_version`**: Mitigated by keeping `docs/code-review-skill.md` and tests updated in the same change; repository grep confirmed no other callers exist.
- **`eval_report.attributes` / `metrics` / `scores` value types from `pydantic-evals`**: `pydantic-evals` returns scalar/primitive JSON values (`int | float | str | bool`) for scores/metrics and free-form JSON dicts for attributes (e.g., `denied_tool_calls: list[str]`). Typing `attributes: dict[str, Any]` avoids brittle validation failures while keeping every structural field strictly checked under `extra="forbid"`.
- **Step ordering change in CI**: Running `Post or Update PR Review Comment` before `Upload Trace & Review Evaluation Artifacts` slightly delays artifact upload if comment posting takes a second, in exchange for guaranteeing summary rendering and artifact upload never interfere with PR comment publication.
- **Template vs Python output parity**: Subtle whitespace or formatting diffs between old string concatenation and Jinja2 could break brittle substring assertions in tests; keep rendered Markdown headers/tables matching existing format and update tests to exercise `render-gh-summary.py` directly.

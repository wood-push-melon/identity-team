# Design

## Context

In the initial evaluation iteration, `.agents/skills/code-review/` remained a Markdown-first skill (`assets/review-template.md`), forcing `scripts/evaluate-review.py` to reverse-engineer discrete findings out of human prose using `markdown-it-py` CommonMark token streams, regular-expression citation parsers, 2-space sibling list workarounds, and `TemplateContractEvaluator` checks (~595 lines of code). See `proposal.md` (`Why`) for motivation and `specs/structured-review-output/spec.md` + `specs/code-review-evaluation/spec.md` for normative behavior contracts.

Two architectural constraints shape how we replace Markdown parsing:
1. **Zero Agent-Harness Lock-In**: OpenCode v2.6.6 lacks a CLI `--schema` flag on `opencode run`, and custom `@opencode/plugin` tool wrappers (`submit_review`) would bind the skill to OpenCode's TypeScript plugin runtime. Any future harness (`claude -p`, `codex exec`, Goose, or local interactive CLI) must be able to execute `.agents/skills/code-review/` using standard file reads and plain text output.
2. **Separation of Domain Intelligence from GitHub Presentation**: The skill owns code-review analysis and structured finding emission; GitHub pull-request comment layout (`<!-- OPENCODE_CODE_REVIEW -->`, verdict header, summary table, and severity-grouped findings) belongs to a deterministic downstream renderer in the workflow pipeline.

### Architecture & Data Flow

```mermaid
flowchart LR
    subgraph Skill[".agents/skills/code-review/ (Harness-Agnostic)"]
        SM["SKILL.md"]
        RS["assets/review-schema.json"]
        REFS["references/*.md"]
    end

    subgraph Harness["Any Agent Harness (OpenCode v2 today)"]
        AG["Agent Run"]
    end

    subgraph Pipeline["scripts/ (Python + Pydantic v2 + Jinja2)"]
        EX["1. extract-review-trace.py<br/>(thin OpenCode adapter)"]
        RN["2. render-review-comment.py<br/>+ scripts/templates/review-comment.md.j2"]
        EV["3. evaluate-review.py<br/>(zero Markdown parsing)"]
    end

    Skill --> AG
    AG -->|"trace.jsonl"| EX
    EX -->|"review.json"| RN
    RN -->|"validates ReviewOutput<br/>computes verdict & counts"| MD["review.md<br/>(Sticky GitHub PR Comment)"]
    EX -->|"run-meta.json + review.json"| EV
    EV -->|"RunDataset + CommentDataset"| RPT["eval-report.json + eval-summary.md"]
```

## Goals / Non-Goals

**Goals:**
- Make structured JSON (`ReviewOutput` / `.agents/skills/code-review/assets/review-schema.json`) the single canonical output of `.agents/skills/code-review/` across both CI and local invocations, with zero OpenCode plugin dependencies.
- Eliminate `markdown-it-py`, all Markdown AST/regex parsing functions, and `TemplateContractEvaluator` from `scripts/evaluate-review.py`.
- Compute `verdict` and per-severity summary counts deterministically in Python from `review.json` alone (omitting the legacy `<details>` scope/checklist footer) so arithmetic and verdict-alignment defects are impossible by construction.
- Model finding remediation as structured fields (`FindingFix`: prose `instruction` + optional `code_snippet` + optional `code_language`) so multi-line code never requires nested Markdown backtick fences inside JSON strings and remains 1:1 compatible with future GitHub Pull Request Review inline suggestion comments.
- Isolate OpenCode trace parsing inside `scripts/extract-review-trace.py` while keeping `scripts/render-review-comment.py` and `scripts/evaluate-review.py` 100% harness-agnostic.

**Non-Goals:**
- Automated schema-sync CLI flags or pre-commit hooks between `scripts/review_models.py` and `.agents/skills/code-review/assets/review-schema.json` (kept deliberately simple for now; both files are updated directly when the schema changes).
- Replacing `TemplateContractEvaluator` with a new `OutputSchemaEvaluator` in `RunDataset` (`render-review-comment.py` enforces hard schema validation before PR comment publication).
- Switching PR comment delivery from the single sticky issue comment to inline GitHub Pull Request Review threads in this change (schema is forward-compatible; comment transport stays unchanged).
- LLM-based JSON repair fallbacks on malformed model output.

## Decisions

### 1. Skill-Native Canonical JSON (`assets/review-schema.json`) Over Harness Tool Plugins

- **Choice**: Replace `.agents/skills/code-review/assets/review-template.md` with static `.agents/skills/code-review/assets/review-schema.json` (matching `ReviewOutput.model_json_schema()` in `scripts/review_models.py`), and update `SKILL.md` Step 5 + `.github/opencode/agents/code-reviewer.md` to emit a single JSON object (raw or inside one ```` ```json ```` block) unconditionally.
- **Rationale**: Every LLM agent harness can read a JSON Schema file and emit JSON text. Keeping a static `assets/review-schema.json` inside `.agents/skills/code-review/` preserves standalone `agentskills.io` portability while avoiding OpenCode-specific TypeScript plugins (`@opencode/plugin`) and YAML indentation/colon traps.
- **Alternatives Considered**:
  - *OpenCode v2 `submit_review` custom tool plugin*: Provides in-loop validation retries, but locks the architecture to OpenCode's plugin host and policy configuration.
  - *Dual-mode skill (Markdown locally, JSON in CI)*: Splits the skill into two output paths to maintain and test.
  - *YAML output*: Multi-line blocks look clean, but unquoted colons (`:`) and indentation errors in LLM-generated YAML cause frequent parser failures.

### 2. Semantic-Only `ReviewOutput` & Structured `FindingFix` Schema

- **Choice**: Define the model-authored schema in `scripts/review_models.py` with `ConfigDict(extra="forbid")`:
  - `FindingFix`: `instruction: str` (required non-empty prose remediation), `code_snippet: str | None = None` (raw code without triple-backtick fences), `code_language: str | None = None` (e.g. `"python"`, `"go"`, `"hcl"`).
  - `ReviewFindingItem`: `severity: FindingSeverity`, `file_path: str` (non-empty repo-relative path), `line_start: int >= 1`, `line_end: int | None = None` (defaults to `line_start`; validated `line_end >= line_start`), `title: str`, `what: str`, `why: str`, `fix: FindingFix`.
  - `ReviewOutput`: `summary: str`, `stacks: list[str]`, `findings: list[ReviewFindingItem]`.
  - Provide deterministic helpers in `scripts/review_models.py` (`compute_verdict`, `compute_summary_counts`, and conversion from `ReviewOutput` into `list[ReviewFinding]` with stable `finding_id = f"{severity.lower()}-{ordinal}:{file_path}:{line_start}"` and formatted `fix` text for the adversarial judge prompt).
- **Rationale**: Removing `verdict`, `summary_counts`, and commit/checklist stats from the LLM's output shrinks token output and eliminates an entire class of hallucinated count/verdict mismatches. Separating `fix.instruction` from `fix.code_snippet` prevents nested Markdown fence escaping errors in JSON and maps cleanly onto both Jinja2 code blocks today and GitHub `suggestion` blocks later.
- **Alternatives Considered**:
  - *Single `fix: str` containing embedded Markdown fences*: Forces the LLM to interleave prose and ```` ```lang ```` fences inside JSON-escaped strings and complicates future inline GitHub suggestion rendering.
  - *Keeping `verdict` and `counts` in `ReviewOutput`*: Reintroduces redundant LLM arithmetic that can disagree with `findings[]`.

### 3. Three-Stage Unix Pipeline (`extract-review-trace.py` -> `render-review-comment.py` -> `evaluate-review.py`)

- **Choice**:
  1. **`scripts/extract-review-trace.py`**: Remains the sole OpenCode-aware script. Extracts `run-meta.json` and writes `--review-out review.json` after applying a minimal (~6-line) deterministic outer fence stripper (`strip_json_fence`: unwraps a single leading ```` ```json ```` / ```` ``` ```` and trailing ```` ``` ```` if present, otherwise trims whitespace). Always exits `0` on valid CLI arguments so telemetry is never lost.
  2. **`scripts/render-review-comment.py` + `scripts/templates/review-comment.md.j2`**: New standalone PEP 723 script (`pydantic>=2,<3`, `jinja2>=3.1,<4`). Takes only `--review-json` and `--output`, validates `ReviewOutput.model_validate_json()`, computes `verdict`, grouped findings (`BLOCKING`, `IMPORTANT`, `SUGGESTION`), and `summary_counts`, and renders `review.md` via `scripts/templates/review-comment.md.j2` (`autoescape=False`, `trim_blocks=True`, `lstrip_blocks=True`, omitting the legacy `<details>` scope footer). Exits `1` if `review.json` is missing, empty, or fails `ValidationError`.
  3. **`scripts/evaluate-review.py`**: Loads `run-meta.json`, optional `run-context.json`, and `review.json` from `--artifact-dir`. If `review.json` validates against `ReviewOutput`, normalizes findings and evidence directly into `ReviewArtifact` and runs `RunDataset` + `CommentDataset`. If `review.json` is missing, empty, or invalid JSON/schema, logs a warning, sets `verdict = "UNKNOWN"` and `findings = []`, and still runs `RunDataset` (`SkillAndReferenceEvaluator` + `TraceHealthEvaluator`) so `$GITHUB_STEP_SUMMARY` preserves trajectory, tool-loop, and cost diagnostics.
- **Rationale**: If the team swaps OpenCode for another CLI agent later, only step 1 changes; `render-review-comment.py` and `evaluate-review.py` work unchanged on any `review.json`. Keeping `render-review-comment.py` strict (exit `1`) prevents broken JSON from ever reaching a pull request comment, while keeping `evaluate-review.py` resilient (`continue-on-error: true` + `RunDataset` fallback) preserves observability on failed runs.
- **Alternatives Considered**:
  - *Folding Jinja2 rendering into `extract-review-trace.py`*: Couples GitHub Markdown presentation to OpenCode NDJSON trace extraction.

### 4. Pruning `evaluate-review.py` & Updating `SkillAndReferenceEvaluator`

- **Choice**:
  - Remove `"markdown-it-py>=3.0.0,<5"` from PEP 723 dependencies in `scripts/evaluate-review.py` and `tests/test_evaluate_review.py`.
  - Delete `TemplateContractEvaluator`, `ParsedReview`, `parse_review_markdown`, and all token-slicing/header-regex helpers; remove `template_parseable`, `template_parse_error`, and `review_markdown` from `ReviewArtifact` (storing normalized `findings`, `verdict`, and `summary_counts` directly, and dropping `template_compliant` from `eval-report.json`).
  - Update `SCHEMA_SUFFIX = "assets/review-schema.json"` in `SkillAndReferenceEvaluator`, replacing the `template_read` assertion with `schema_read`.
- **Rationale**: Once `render-review-comment.py` owns `review.md` generation from a validated `ReviewOutput` model, marker placement, preamble absence, summary counts, empty-heading omission, and verdict alignment are guaranteed invariants of our own template code rather than probabilistic LLM behaviors worth grading on every run.

## Risks / Trade-offs

- **[Risk] Open-weights or smaller models emit prose around the JSON block or unescaped quotes inside `code_snippet`** -> **Mitigation**: `SKILL.md` and `code-reviewer.md` explicitly forbid prose outside the JSON payload, `FindingFix` separates `instruction` from raw `code_snippet` to minimize complex nested quoting, `render-review-comment.py` fails fast (exit `1`) so broken output never posts to the PR (routing cleanly to the workflow's failure notice step), and `evaluate-review.py` still emits `RunDataset` trace telemetry.
- **[Risk] Manual drift between `ReviewOutput` in `scripts/review_models.py` and `.agents/skills/code-review/assets/review-schema.json`** -> **Mitigation**: Keep `ReviewOutput` small and stable (3 top-level keys) and assert schema structural equivalence in `tests/` so test runs catch unintentional divergence immediately without introducing extra sync tooling.
- **[Risk] Workflow step ordering and duplicate marker framing** -> **Mitigation**: In `.github/workflows/central-opencode-review.yaml`, run `extract-review-trace.py` first, then run `evaluate-review.py` (`if: always() && ...`, `continue-on-error: true`) and `render-review-comment.py` so trace extraction, evaluation summaries, and 90-day artifact uploads (`review.json`, `run-meta.json`, `eval-report.json`) still succeed even when `render-review-comment.py` fails and halts PR comment publication; also remove the redundant `if grep -qF '<!-- OPENCODE_CODE_REVIEW -->'` fallback in the comment-posting step since `render-review-comment.py` guarantees line 1 starts with `<!-- OPENCODE_CODE_REVIEW -->`.

## Migration Plan

1. Update `scripts/review_models.py` with `FindingFix`, `ReviewFindingItem`, `ReviewOutput`, and deterministic verdict/count/normalization helpers; update `ReviewArtifact` to drop Markdown-parsing fields.
2. Add `.agents/skills/code-review/assets/review-schema.json`, delete `.agents/skills/code-review/assets/review-template.md`, and update `.agents/skills/code-review/SKILL.md` (Step 5 + self-validation checklist) and `.github/opencode/agents/code-reviewer.md`.
3. Update `scripts/extract-review-trace.py` to strip outer JSON fences and write `review.json`.
4. Add `scripts/templates/review-comment.md.j2` and `scripts/render-review-comment.py`.
5. Refactor `scripts/evaluate-review.py` to drop `markdown-it-py` and `TemplateContractEvaluator`, consume `review.json`, and check `schema_read`.
6. Update `.github/workflows/central-opencode-review.yaml`, `tests/test_review_scripts.py`, `tests/test_evaluate_review.py`, `evals/code-review/review-cases.json`, and `docs/code-review-skill.md`.
7. **Rollback**: Single-commit revert restores `assets/review-template.md` and the Markdown-based pipeline cleanly.

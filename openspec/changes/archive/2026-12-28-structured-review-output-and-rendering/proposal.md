# Proposal

## Why

The post-trace evaluation runner (`scripts/evaluate-review.py`) currently spends nearly 600 lines (~30% of the script) decompiling human-oriented review Markdown (`review.md`) back into structured findings via `markdown-it-py` syntax-tree walking, regular-expression citation splitters, indentation workarounds, and `TemplateContractEvaluator` checks for model arithmetic or formatting mistakes. Treating presentation Markdown as the canonical data interchange format is fragile and hard to extend; inverting the contract so the `code-review` skill emits canonical structured JSON (`review.json`)—while deterministic Python scripts validate, evaluate, and render the GitHub pull-request comment Markdown (`review.md`)—eliminates Markdown parsing by construction while keeping the skill 100% portable across agent harnesses.

## What Changes

- **BREAKING**: Invert the `.agents/skills/code-review/` output contract from freeform Markdown (`assets/review-template.md`) to canonical structured JavaScript Object Notation (JSON) backed by `.agents/skills/code-review/assets/review-schema.json` (and `ReviewOutput` in `scripts/review_models.py`), removing `assets/review-template.md` and updating `SKILL.md` and `.github/opencode/agents/code-reviewer.md` to emit structured JSON unconditionally without OpenCode-specific plugin lock-in.
- Strip redundant, computable fields (`verdict`, severity summary counts, and commit/checklist footer boilerplate) from the model-authored `ReviewOutput` payload so the reviewer authors only semantic content (`summary`, `stacks`, and `findings[]` with structured remediation: prose `instruction` plus optional `code_snippet` and `code_language`), making count/verdict inconsistencies impossible by construction and keeping findings compatible with future GitHub inline pull-request review threads.
- Update `scripts/extract-review-trace.py` to remain a thin OpenCode trace adapter that emits `run-meta.json` and deterministically strips any outer ```` ```json ```` Markdown code fence when writing `review.json` (preserving telemetry on exit code `0` even if model text is empty or malformed).
- Add a standalone, harness-agnostic renderer script (`scripts/render-review-comment.py`) paired with a declarative Jinja2 template (`scripts/templates/review-comment.md.j2`) that takes only `review.json`, validates it against `ReviewOutput`, deterministically computes `verdict` and per-severity finding lists/counts, and renders the final sticky GitHub pull-request comment (`review.md`) without the legacy `<details>` scope footer, exiting non-zero on invalid or empty JSON so broken reviews are never published.
- **BREAKING**: Simplify `scripts/evaluate-review.py` by removing `markdown-it-py`, deleting all Markdown AST/regex parsing and `TemplateContractEvaluator` checks completely, consuming `review.json` (`ReviewOutput`) directly, replacing `template_read` with `schema_read` (`assets/review-schema.json`) in `SkillAndReferenceEvaluator`, and falling back gracefully to `RunDataset` (`0` findings) when `review.json` is invalid so CI summaries still report trace health, tool loops, and cost telemetry.
- Wire the 3-stage pipeline (`extract-review-trace.py` -> `render-review-comment.py` -> `evaluate-review.py`) into `.github/workflows/central-opencode-review.yaml`, upload `review.json` alongside `review.md` in workflow artifacts, and update `tests/`, `evals/code-review/review-cases.json`, and `docs/code-review-skill.md`.

## Capabilities

### New Capabilities
- `structured-review-output`: Harness-agnostic structured JSON code-review output contract (`ReviewOutput` / `assets/review-schema.json`), thin trace fence stripping to `review.json`, and deterministic Jinja2 rendering (`scripts/render-review-comment.py` + `scripts/templates/review-comment.md.j2`) into GitHub pull-request comment Markdown.

### Modified Capabilities
- `code-review-evaluation`: Ingest structured `review.json` directly instead of parsing `review.md` via `markdown-it-py`, check `schema_read` (`assets/review-schema.json`) in place of `template_read`, remove `TemplateContractEvaluator` Markdown structural checks completely, and preserve `RunDataset` trajectory evaluation when `review.json` fails validation.

## Impact

- **Skill & Agent Profile**: `.agents/skills/code-review/SKILL.md`, `.agents/skills/code-review/assets/review-schema.json` (new), `.agents/skills/code-review/assets/review-template.md` (removed), and `.github/opencode/agents/code-reviewer.md`.
- **Pipeline Scripts & Templates**: `scripts/review_models.py` (adds `FindingFix`, `ReviewFindingItem`, `ReviewOutput`; updates `ReviewFinding` / `ReviewArtifact`), `scripts/extract-review-trace.py` (`--review-out review.json` + outer JSON fence stripping), `scripts/render-review-comment.py` + `scripts/templates/review-comment.md.j2` (new PEP 723 script adding `jinja2`), and `scripts/evaluate-review.py` (removes `markdown-it-py` dependency and ~595 lines of Markdown parsing/template contract code).
- **CI Workflow, Tests & Docs**: `.github/workflows/central-opencode-review.yaml`, `tests/test_review_scripts.py`, `tests/test_evaluate_review.py`, `evals/code-review/review-cases.json`, and `docs/code-review-skill.md`.

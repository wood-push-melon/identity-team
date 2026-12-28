# Design

## Context

The centralized pull-request code review workflow (`.github/workflows/central-opencode-review.yaml`) executes `opencode run --format json` via the OpenCode command-line interface (CLI) using the read-only `.agents/skills/code-review/` skill, then runs `scripts/extract-review-trace.py` to emit pure trace facts (`run-meta.json` via `RunMeta`), continuous integration (CI) provenance (`run-context.json` via `RunContext`), and raw assistant Markdown (`review.md`) before publishing a single pull-request issue comment. See `proposal.md` (`Why`) for motivation and `specs/code-review-evaluation/spec.md` for normative behavior requirements.

Two structural constraints shape this design:
1. **External Command-Line Execution Boundary**: `pydantic-evals` is natively centered on `Dataset.evaluate(task_fn)` capturing live in-process spans. Because `opencode` has already completed in a separate operating-system process before evaluation starts, post-trace evaluation must replay normalized artifacts into typed `Dataset` cases rather than relying on live `opencode` instrumentation.
2. **Zero Upstream Blast Radius**: `.agents/skills/code-review/` (`SKILL.md`, `assets/review-template.md`, `references/*.md`) and `scripts/extract-review-trace.py` remain untouched in version 1; discrete findings must be extracted reliably from raw `review.md`.

## Goals / Non-Goals

**Goals:**
- Decouple evaluation logic from `opencode`-specific trace internals via a canonical Pydantic v2 `ReviewArtifact` contract (`RunEvalCase` + `list[FindingEvalCase]`) that can also be serialized into future offline golden-dataset JavaScript Object Notation (JSON) files.
- Extract discrete findings (`ReviewFinding`) from `review.md` deterministically without regular-expression corruption from nested fenced code blocks.
- Keep run/trajectory, skill activation, and progressive-disclosure reference evaluation (`expected_refs_loaded`, `no_irrelevant_refs`, and the `progressive_disclosure_f1` harmonic-mean score of precision and recall) 100% deterministic at `$0` large language model (LLM) cost.
- Evaluate each finding individually with deterministic file and line short-circuiting (`target_exists`) followed by a single-pass, bounded-context, cross-family adversarial disproof judge (`pydantic-ai` structured output over OpenRouter).
- Produce actionable per-pull-request and per-finding diagnostics in `$GITHUB_STEP_SUMMARY` (`eval-summary.md`) alongside a versioned JSON artifact (`eval-report.json`) with pull-request, commit, and finding correlation identifiers.

**Non-Goals:**
- Offline batch golden-dataset execution runner or synthetic bug-seeding harness in version 1 (deferred until a golden pull-request dataset is curated; schemas are designed for forward compatibility).
- Delayed pull-request-close or merge GitHub workflow for harvesting human developer actions (deferred; correlation fields `{target_repo, pr_number, base_sha, head_sha, finding_id}` are persisted now).
- Active pre-publish comment gating or suppression (evaluation runs strictly as a non-blocking passive observer with `continue-on-error: true`).
- Diff-exploration file coverage metrics or diff-hunk line-offset remapping.
- Injecting `references/*.md` prose into per-finding LLM judge prompts in version 1 (stack reference usage is verified deterministically from trace tool calls).

## Decisions

### 1. Harness-Agnostic `ReviewArtifact` Adapter & Two-Dataset `pydantic-evals` Topology

- **Choice**: Normalize inputs (`run-meta.json`, `run-context.json`, `review.md`, `--repo-dir`, `--diff-file`, `--changed-files`) into a `ReviewArtifact` model and execute two separate `pydantic-evals` datasets:
  1. **`RunDataset` (`Dataset[RunEvalInput, str, RunEvalMetadata]`, `1 Case`)**: Always runs; grades trajectory health, skill/reference routing, and template compliance while recording operational metrics via `increment_eval_metric` / `set_eval_attribute`.
  2. **`CommentDataset` (`Dataset[FindingEvalInput, ReviewFinding, FindingEvalMetadata]`, `N Cases`)**: Runs `1 Case` per extracted `ReviewFinding` (with bounded concurrency, e.g. `max_concurrency=4`); skipped completely when `N = 0`.
- **Rationale**: Modeling findings as individual `Case` items gives per-finding `EvaluationReason` rows natively in `pydantic-evals`, avoids zero-division ambiguity and unnecessary LLM calls on clean `"No issues found."` pull requests, eliminates any need for `logfire` synthetic OpenTelemetry span replay, and keeps evaluators portable across future agent harnesses.
- **Alternatives Considered**:
  - *Single monolithic `Case` per pull request*: Obscures which specific finding failed grounding or disproof and forces holistic whole-review judging.
  - *Custom `asyncio` pipeline without `pydantic-evals`*: Reinvents case serialization, concurrency management, evaluator versioning, and future offline `Dataset` compatibility.
  - *Hosted observability software development kits (SDKs) such as Langfuse, Arize Phoenix, or Braintrust*: Requires external service infrastructure beyond GitHub Actions summaries and artifacts.

### 2. `markdown-it-py` Token-Stream Syntax-Tree Extraction Over `review.md`

- **Choice**: Add `markdown-it-py` to the Python Enhancement Proposal (PEP) 723 inline script dependencies and parse `review.md` into a CommonMark syntax token stream:
  1. Locate the `### Findings` heading token through `<details>` (or end-of-review footer).
  2. Track active severity subsections (`#### 🔴 BLOCKING`, `#### 🟠 IMPORTANT`, `#### 🟡 SUGGESTION`).
  3. Walk top-level `list_item_open`..`list_item_close` blocks inside `ordered_list_open`, extracting the header citation/title (`**\`<path>:<start>[-<end>]\` — <title>**`) and nested `What` / `Why` / `Fix` bullet content (preserving `fence` tokens verbatim) into `ReviewFinding` with deterministic `finding_id = f"{severity.lower()}-{idx}:{file_path or 'unanchored'}:{line_start or 0}"`.
- **Rationale**: Fix snippets inside `review.md` routinely contain fenced Python, Bash, or YAML comments (`# ...`) or numbered lines (`1. ...`) that break regular-expression splitters. A CommonMark token parser handles nested fences and lists deterministically in ~50 lines without touching `SKILL.md` or `assets/review-template.md`.
- **Alternatives Considered**:
  - *Multiline regular-expression splitting*: Fragile whenever fenced code blocks contain headings, numbered lists, or backticks.
  - *JSON-first agent output + deterministic Markdown renderer*: Eliminates Markdown parsing and count mismatches altogether, but requires modifying `SKILL.md`, `review-template.md`, and `extract-review-trace.py`—deferred to a future pipeline iteration.

### 3. Bounded `FindingEvidence` Slicing

- **Choice**: Precompute a per-file diff index (`dict[str, str]`) once from `--diff-file` by splitting unified `diff --git a/... b/...` headers, and for each `ReviewFinding` assemble `FindingEvidence`:
  - `file_window`: Line-numbered slice of `repo_dir / file_path` covering `[max(1, line_start - 30), min(total_lines, line_end + 30)]` when `target_exists` is true.
  - `diff_hunk`: Unified diff section for `file_path` (bounded to e.g. `12,000` characters).
- **Rationale**: Gives the adversarial judge surrounding local context (such as upstream guards, imports, and function signatures outside a 3-line diff hunk) to falsify false positives accurately while keeping prompt size small and predictable regardless of total pull-request size.
- **Alternatives Considered**: Passing the entire truncated `pr.diff` to every finding call (wastes tokens $O(N \times \lvert\text{diff}\rvert)$ and dilutes attention on unrelated files).

### 4. Short-Circuited Custom `FindingQualityEvaluator` with Single-Pass Adversarial Disproof

- **Choice**: Implement `@dataclass class FindingQualityEvaluator(Evaluator[FindingEvalInput, ReviewFinding, FindingEvalMetadata])` with `get_evaluator_version() -> "v1"`:
  1. **Deterministic Gate (`target_exists`)**: Verify `file_path` is present, resolves inside `repo_root` (`resolved.is_relative_to(repo_root)`), points to a regular file, and satisfies `1 <= line_start <= line_end <= line_count`. If false, immediately return `target_exists=False`, `is_actionable_defect=False`, `survives_disproof=False` with `EvaluationReason`—making **zero** network or LLM calls.
  2. **Adversarial Structured Judge (`pydantic-ai` `Agent(..., output_type=FindingVerdict)`)**: Execute one call at `temperature=0.0` returning:
     - `disproof_attempt: str` — Mandatory skeptic step attempting to prove why the code at `file_window` / `diff_hunk` is already safe, guarded, intentional, or misread.
     - `is_actionable_defect: bool` + `actionable_reason: str`
     - `survives_disproof: bool` + `disproof_reason: str`
     Unpack into `{"target_exists": ..., "is_actionable_defect": ..., "survives_disproof": ...}` so `pydantic-evals` records three distinct assertions per finding.
- **Rationale**: Halves LLM calls and latency compared to separate per-rubric `LLMJudge` instances, guarantees zero LLM spend on ungrounded citations, and mitigates LLM-judging-LLM rubber-stamping by requiring an explicit falsification attempt before assigning `survives_disproof`.
- **Alternatives Considered**: Built-in `pydantic_evals.evaluators.LLMJudge` per criterion (fires 2+ LLM calls per finding, cannot short-circuit on `target_exists`, and evaluates rubrics affirmatively rather than adversarially).

### 5. Cross-Family Judge Routing & Required `OPENROUTER_API_KEY`

- **Choice**:
  - Require non-empty `OPENROUTER_API_KEY` (OpenRouter application programming interface key) at CLI startup (exit code `1` if missing; delete legacy missing-key skip branches).
  - Parse provider family from OpenRouter model slugs (`openrouter/<family>/<name>` or `openrouter:<family>/<name>` -> `<family>`).
  - Maintain a primary default judge (`openrouter:anthropic/claude-sonnet-4.6`) and a cross-family fallback (`openrouter:google/gemini-2.5-pro`). When `--judge-model` is not explicitly overridden and `RunContext.model` shares the primary default's `<family>`, automatically select the fallback; if an explicit `--judge-model` override matches `RunContext.model`'s `<family>`, fail fast with a clear configuration error.
- **Rationale**: Reuses the single `OPENROUTER_CI_KEY` secret already provisioned in CI while guaranteeing that `/opencode-review model=openrouter/anthropic/...` runs never grade their own output with the same model family.
- **Alternatives Considered**: Allowing same-family judging with a warning (silently reintroduces correlated blind spots).

### 6. Deterministic `RunDataset` Suite & Summary Quality Metric Aggregation Schema

- **Choice**:
  - **`SkillAndReferenceEvaluator`**: Checks `skill_loaded` (`tool == "skill" and status == "completed" and target == "code-review"`), `template_read` (`assets/review-template.md`), and compares loaded `references/*.md` against `SKILL.md` Step 2 path rules to emit `expected_refs_loaded` (`bool`), `no_irrelevant_refs` (`bool`), and `progressive_disclosure_f1` (`float` harmonic-mean score).
  - **`TemplateContractEvaluator`**: Checks `single_review_marker`, `no_leaked_preamble`, `template_parseable`, `verdict_matches_severity`, and `counts_match_findings` (comparing `Findings Summary` table counts directly against syntax-tree-extracted `ReviewFinding` counts per severity).
  - **`TraceHealthEvaluator`**: Checks `clean_exit` (`exit_code == 0 and not run_meta.errors`) and `no_tool_error_loops` (false if any sandbox policy denial occurred or if $\ge 3$ consecutive tool calls failed or repeated identical failing `(tool, target/args_summary)`), while recording `step_count`, `tool_call_count`, `tool_error_count`, `input_tokens`, `output_tokens`, `cache_read_tokens`, and `cost_usd` in `ctx.metrics`.
  - **Report & Summary Sinks**: Combine both dataset reports into a versioned `eval-report.json` (`schema_version: "2.0"`, `correlation`, `summary_metrics`, `run_evaluation`, `finding_evaluations`) and render `eval-summary.md` with summary quality metric cards, run-level assertion/score tables, and a per-finding verdict table.

## Risks / Trade-offs

- **[Risk] Non-standard Markdown phrasing inside `### Findings` (e.g., missing backticks around `path:line` or inline vs bulleted `What`/`Why`/`Fix`)** -> **Mitigation**: Keep citation header extraction tolerant of optional backticks and en/em/hyphen dashes while relying on `markdown-it-py` syntax tokens for item boundaries; unanchored items still appear in `CommentDataset` and deterministically fail `target_exists` (`$0` LLM cost) with an explicit reason.
- **[Risk] Cross-file false negatives in disproof when a guard lives in an imported caller or callee outside `file_window`** -> **Mitigation**: Include both the ±30-line `file_window` and the full per-file `diff_hunk`, and instruct the judge prompt to falsify a finding only on concrete evidence visible in the provided code/diff rather than speculative external assumptions.
- **[Risk] OpenRouter transient rate limits or model latency spikes on pull requests with many findings** -> **Mitigation**: Bound `CommentDataset.evaluate` concurrency (`max_concurrency=4`), bound per-finding context size, and keep step timeout (`5` minutes) and `continue-on-error: true` in `.github/workflows/central-opencode-review.yaml` so CI review comment publication is never blocked.

## Migration Plan

1. Add normalized evaluation and finding Pydantic models to `scripts/review_models.py` (preserving existing `TokenUsage`, `ToolCallRecord`, `RunMeta`, and `RunContext` fields unchanged for `extract-review-trace.py` compatibility).
2. Update `scripts/evaluate-review.py` (PEP 723 dependencies + syntax-tree parser + `RunDataset` / `CommentDataset` runner + cross-family judge router + version 2 JSON and Markdown formatters) while keeping CLI flags (`--artifact-dir`, `--repo-dir`, `--diff-file`, `--changed-files`, `--judge-model`, `--report-out`, `--summary-out`, `--verbose`) compatible with `.github/workflows/central-opencode-review.yaml`.
3. Update `.github/workflows/central-opencode-review.yaml` if needed for cross-family judge environment defaults, update `tests/test_evaluate_review.py` using deterministic `pydantic-ai` `FunctionModel` / `TestModel` doubles (no live network calls in unit tests), and update Section 4 of `docs/code-review-skill.md`.
4. **Rollback**: Single-commit revert; `continue-on-error: true` on the workflow evaluation step ensures zero impact on live pull-request review comments during rollout.

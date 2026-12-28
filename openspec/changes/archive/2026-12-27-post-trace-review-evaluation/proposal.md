# Proposal

## Why

Automated pull-request code reviews executed via the OpenCode command-line interface (CLI) and the trace extraction pipeline produce raw review Markdown and execution telemetry, but lack a systematic mechanism to measure whether individual review findings are grounded in real code, actionable for authors, and resistant to false positives, or whether the agent followed its skill and progressive-disclosure reference rules. Introducing a structured post-trace evaluation pipeline powered by Pydantic Evals delivers clear per-pull-request quality metrics and trajectory insights in continuous integration (CI) while producing normalized artifacts ready for future offline golden-dataset benchmarking.

## What Changes

- Introduce a harness-agnostic `ReviewArtifact` normalization layer with a `markdown-it-py` syntax-tree extractor that parses `review.md` (`### Findings` -> severity headings -> top-level ordered list items) into discrete `ReviewFinding` records paired with bounded repository file windows and diff hunks (`FindingEvidence`), without modifying the `code-review` skill or trace extractor.
- Split post-trace evaluation in `pydantic-evals` into two typed dataset passes executed immediately after trace extraction as a non-blocking passive observer:
  - **`RunDataset` (`1 Case` per workflow run, 100% deterministic, `$0` large language model (LLM) cost)**: Evaluates skill activation (`skill_loaded`, `template_read`), progressive-disclosure stack reference selection (`expected_refs_loaded`, `no_irrelevant_refs`, and numeric `progressive_disclosure_f1` harmonic-mean score of precision and recall), Markdown template/verdict/count structural integrity (`template_parseable`, `verdict_matches_severity`, `counts_match_findings`, `no_leaked_preamble`), and trace execution health (`clean_exit`, `no_tool_error_loops`, plus step/token/cost telemetry).
  - **`CommentDataset` (`N Cases`, 1 per extracted `ReviewFinding`; skipped cleanly when `N = 0`)**: Executes a custom short-circuited `FindingQualityEvaluator` that checks deterministic file and line existence (`target_exists`) first—short-circuiting with `0` LLM calls on failure—and otherwise invokes a single-pass cross-family structured LLM judge (`pydantic-ai` via OpenRouter using the required `OPENROUTER_API_KEY` application programming interface (API) key) that performs an explicit `disproof_attempt` before scoring `is_actionable_defect` and `survives_disproof`.
- Compute run-level summary quality metrics (**Verified Actionable Rate**, **False-Positive / Disproved Rate**, **Nitpick / Noise Rate**, and **Progressive Disclosure F1**, emitting `null` in JavaScript Object Notation (JSON) and `"not applicable"` in Markdown for finding rates on 0-finding clean pull requests) and output both a per-run + per-finding Markdown scorecard (`eval-summary.md` for `$GITHUB_STEP_SUMMARY`) and a versioned JSON artifact (`eval-report.json`) carrying pull-request, commit, and finding correlation metadata.
- Enforce cross-family judge selection (ensuring the OpenRouter judge model provider family differs from the review model) and treat `OPENROUTER_API_KEY` as a required runtime invariant rather than silently skipping judge evaluation on missing credentials.

## Capabilities

### New Capabilities
- `code-review-evaluation`: Post-trace evaluation of automated pull-request code review runs, encompassing harness-agnostic artifact normalization, Markdown syntax-tree finding extraction, deterministic run/trajectory and progressive-disclosure grading (`RunDataset`), short-circuited per-finding adversarial disproof judging (`CommentDataset`), and continuous integration scorecard and JSON reporting.

### Modified Capabilities

## Impact

- **Evaluation Runner & Contracts**: Post-trace evaluation command-line runner (`scripts/evaluate-review.py`) and shared/normalized Pydantic v2 evaluation schemas (`scripts/review_models.py`), consuming existing `run-meta.json`, `run-context.json`, `review.md`, checked-out target repository, and pull-request diff artifacts.
- **Dependencies**: Adds `markdown-it-py` alongside `pydantic-evals` and `pydantic-ai-slim[openrouter]` in Python Enhancement Proposal (PEP) 723 inline script metadata.
- **Continuous Integration Workflow & Documentation**: Non-blocking post-extraction evaluation step and cross-family judge configuration in `.github/workflows/central-opencode-review.yaml`, unit test coverage in `tests/`, and evaluation documentation in `docs/code-review-skill.md`.

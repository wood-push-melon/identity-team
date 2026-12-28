# Tasks

## 1. Normalized Data Contracts & Markdown Syntax-Tree Extraction

- [x] 1.1 Add `markdown-it-py` to Python Enhancement Proposal (PEP) 723 inline script dependencies in `scripts/evaluate-review.py` and `tests/test_evaluate_review.py`, and verify `uv run scripts/evaluate-review.py --help` resolves the environment cleanly
- [x] 1.2 Define normalized Pydantic v2 models (`ReviewFinding`, `FindingEvidence`, `FindingVerdict`, `ReviewArtifact`, and pull-request/commit/finding correlation metadata) in `scripts/review_models.py` without breaking `TokenUsage`, `ToolCallRecord`, `RunMeta`, or `RunContext`, and verify model validation unit tests pass in `tests/test_evaluate_review.py`
- [x] 1.3 Implement `markdown-it-py` token-stream finding extraction (`### Findings` -> severity subsections -> ordered list items) and bounded `FindingEvidence` slicing (`±30`-line `file_window` + per-file `diff_hunk`) in `scripts/evaluate-review.py`, and verify unit tests pass for nested fenced code blocks (`#` comments and `1.` lines), `No issues found.`, and malformed Markdown inputs

## 2. Deterministic RunDataset Evaluators

- [x] 2.1 Implement `SkillAndReferenceEvaluator` (`skill_loaded`, `template_read`, `expected_refs_loaded`, `no_irrelevant_refs`, and the `progressive_disclosure_f1` harmonic-mean score) over completed `RunMeta.tool_calls` and `SKILL.md` Step 2 path rules, and verify unit tests pass for exact match, partial load, extra load, and zero-reference pull requests
- [x] 2.2 Implement `TemplateContractEvaluator` (`single_review_marker`, `no_leaked_preamble`, `template_parseable`, `verdict_matches_severity`, and `counts_match_findings` against syntax-tree-extracted findings) and `TraceHealthEvaluator` (`clean_exit`, `no_tool_error_loops`, and run telemetry metrics), and verify unit tests pass for table/verdict mismatches, sandbox policy denials, and consecutive tool-error loops

## 3. Cross-Family Judge Routing & Short-Circuited CommentDataset Evaluator

- [x] 3.1 Enforce the required `OPENROUTER_API_KEY` (OpenRouter application programming interface key) startup invariant and cross-family OpenRouter judge selection (automatic fallback judge when `RunContext.model` shares the default judge's provider family, fail-fast error on explicit same-family `--judge-model` overrides), and verify unit tests pass for missing credentials, automatic cross-family fallback, and explicit same-family rejection
- [x] 3.2 Implement `FindingQualityEvaluator` (`target_exists` path-traversal/file/line gate with immediate zero-large-language-model (LLM) short-circuiting + single-pass `pydantic-ai` structured `FindingVerdict` adversarial disproof judge) and `CommentDataset` execution (skipping `CommentDataset` when `N = 0`), and verify unit tests using deterministic `pydantic-ai` `FunctionModel` doubles pass for ungrounded short-circuiting, `0`-finding skips, valid defects, disproved claims, and cosmetic nitpicks

## 4. Summary Quality Metric Aggregation, Reporting Sinks & Continuous Integration Alignment

- [x] 4.1 Implement summary quality metric aggregation (`verified_actionable_rate`, `false_positive_rate`, `nitpick_rate` as `null` in JavaScript Object Notation (JSON) and `"not applicable"` in Markdown when `N = 0`, plus `progressive_disclosure_f1`), versioned `eval-report.json` serialization with correlation metadata, and `$GITHUB_STEP_SUMMARY` Markdown rendering (`eval-summary.md`), and verify unit tests pass for both multi-finding and `0`-finding reports
- [x] 4.2 Align `.github/workflows/central-opencode-review.yaml` post-extraction evaluation step configuration (preserving `continue-on-error: true` and cross-family judge defaults) and update Section 4 of `docs/code-review-skill.md` to reflect the required `OPENROUTER_API_KEY`, two-dataset evaluators, and summary quality metric report format, verifying workflow syntax passes `actionlint` and documented command-line interface (CLI) flags match `uv run scripts/evaluate-review.py --help`

## 5. End-to-End Integration Verification

- [x] 5.1 Run the end-to-end command-line replay and full test suites (`uv run tests/test_evaluate_review.py` and `uv run tests/test_review_scripts.py`) plus repository `pre-commit` checks across modified files, verifying exit code `0` with zero test or hook failures

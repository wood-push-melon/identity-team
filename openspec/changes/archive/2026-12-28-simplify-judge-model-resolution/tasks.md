# Tasks

## 1. Simplify Judge Model Resolution

- [x] 1.1 Remove `FALLBACK_JUDGE_MODEL`, `extract_model_family()`, and all cross-family validation/fallback branches from `scripts/evaluate-review.py`, collapse `resolve_judge_model(explicit_judge_model: str | None = None) -> str` (reading `os.environ` directly, no `env` parameter) with `_normalize_judge_model()`, update the `--judge-model` help string and `JudgeConfigError` docstring, remove the `"cross-family"` wording from `FindingVerdict` docstring in `scripts/review_models.py`, and update `tests/test_evaluate_review.py` using `mock.patch.dict(os.environ, ..., clear=True)` to test precedence, blank-value handling, prefix normalization, same-family acceptance, and missing `OPENROUTER_API_KEY`; verify `uv run tests/test_evaluate_review.py` passes

## 2. Clean Up Workflow Configuration & Documentation

- [x] 2.1 Remove `DEFAULT_EVAL_FALLBACK_JUDGE_MODEL` and `EVAL_FALLBACK_JUDGE_MODEL` from `.github/workflows/central-opencode-review.yaml` and update `docs/code-review-skill.md` to document `--judge-model` > `EVAL_JUDGE_MODEL` > `DEFAULT_JUDGE_MODEL` (noting same-family models are allowed), verifying zero stale references to `FALLBACK_JUDGE_MODEL`, `EVAL_FALLBACK_JUDGE_MODEL`, or `cross-family` across active scripts/workflow/docs/tests and `pre-commit run --files` passes

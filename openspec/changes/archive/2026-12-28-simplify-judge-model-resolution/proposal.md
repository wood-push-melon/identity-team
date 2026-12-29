# Proposal

## Why

Judge model resolution in `scripts/evaluate-review.py` carries ~75 lines of provider-family parsing, automatic fallback routing, and fail-fast cross-family validation (`extract_model_family`, `FALLBACK_JUDGE_MODEL`, `EVAL_FALLBACK_JUDGE_MODEL`). Because the team does not require the review model and judge model to belong to different provider families, this complexity adds unnecessary configuration surface and failure modes when a single overrideable judge model setting is sufficient.

## What Changes

- **BREAKING**: Remove cross-family judge model enforcement, automatic fallback routing, and provider-family parsing (`extract_model_family()`, `FALLBACK_JUDGE_MODEL`, `EVAL_FALLBACK_JUDGE_MODEL`, and `DEFAULT_EVAL_FALLBACK_JUDGE_MODEL`).
- Simplify judge model selection in `scripts/evaluate-review.py` to deterministic precedence: explicit `--judge-model` CLI flag > `EVAL_JUDGE_MODEL` environment variable > `DEFAULT_JUDGE_MODEL` (`openrouter:anthropic/claude-sonnet-4.6`), preserving `openrouter/` → `openrouter:` prefix normalization.
- Keep `OPENROUTER_API_KEY` fail-fast validation (`require_openrouter_api_key()`) unchanged.
- Update `.github/workflows/central-opencode-review.yaml`, `scripts/review_models.py` docstring, `docs/code-review-skill.md`, and `tests/test_evaluate_review.py` to drop fallback/cross-family terminology and configuration.

## Capabilities

### New Capabilities
- None.

### Modified Capabilities
- `code-review-evaluation`: Replace cross-family judge selection and fallback requirements with simple precedence (`--judge-model` > `EVAL_JUDGE_MODEL` > `DEFAULT_JUDGE_MODEL`) while keeping the required `OPENROUTER_API_KEY` credential invariant and adversarial disproof rubric.

## Impact

- `scripts/evaluate-review.py`: Deletes `FALLBACK_JUDGE_MODEL`, `extract_model_family()`, and family-matching branches in `resolve_judge_model()`.
- `scripts/review_models.py`: Docstring cleanup on `FindingVerdict` (removes `"cross-family"` wording).
- `.github/workflows/central-opencode-review.yaml`: Removes `DEFAULT_EVAL_FALLBACK_JUDGE_MODEL` and `EVAL_FALLBACK_JUDGE_MODEL`.
- `docs/code-review-skill.md`: Documents the simplified `--judge-model` / `EVAL_JUDGE_MODEL` / `DEFAULT_JUDGE_MODEL` precedence.
- `tests/test_evaluate_review.py`: Replaces cross-family fallback and same-family rejection tests with precedence, prefix-normalization, and missing-key tests.

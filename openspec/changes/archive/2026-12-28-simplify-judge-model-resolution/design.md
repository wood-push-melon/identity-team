# Design

## Context

See `proposal.md` (`Why`) for motivation and `specs/code-review-evaluation/spec.md` for normative requirements. Currently `scripts/evaluate-review.py` enforces cross-family judging via `FALLBACK_JUDGE_MODEL`, `extract_model_family()`, and multi-branch logic inside `resolve_judge_model()`, paired with `DEFAULT_EVAL_FALLBACK_JUDGE_MODEL` / `EVAL_FALLBACK_JUDGE_MODEL` in `.github/workflows/central-opencode-review.yaml`.

## Goals / Non-Goals

**Goals:**
- Resolve the judge model with a single deterministic precedence chain: `--judge-model` > `EVAL_JUDGE_MODEL` > `DEFAULT_JUDGE_MODEL`.
- Keep `--judge-model` CLI flag and `openrouter/` → `openrouter:` prefix normalization for Pydantic AI compatibility.
- Keep `OPENROUTER_API_KEY` fail-fast startup validation untouched.
- Remove every dead fallback/provider-family constant, helper, env var, test, and doc reference.

**Non-Goals:**
- Changing `DEFAULT_JUDGE_MODEL` (`openrouter:anthropic/claude-sonnet-4.6`).
- Changing the adversarial disproof prompt, rubric, or `FindingVerdict` schema.
- Adding new validation on judge model slugs beyond trimming whitespace and normalizing `openrouter/` → `openrouter:`.

## Decisions

### 1. Simplify `resolve_judge_model` Signature & Body

- **Choice**: Collapse `resolve_judge_model()` in `scripts/evaluate-review.py` to:
  ```python
  def resolve_judge_model(explicit_judge_model: str | None = None) -> str:
      """Resolve judge model: `--judge-model` > `$EVAL_JUDGE_MODEL` > `DEFAULT_JUDGE_MODEL`."""
      raw = (
          (explicit_judge_model or "").strip()
          or os.environ.get("EVAL_JUDGE_MODEL", "").strip()
          or DEFAULT_JUDGE_MODEL
      )
      return _normalize_judge_model(raw)
  ```
- **Rationale**: Drops `review_model`, `env`, `FALLBACK_JUDGE_MODEL`, `extract_model_family()`, and all cross-family failure branches (`main()` no longer wraps `resolve_judge_model()` in `try/except JudgeConfigError`). Tests use `mock.patch.dict(os.environ, ..., clear=True)` matching the existing CLI tests in `tests/test_evaluate_review.py`.
- **Alternatives Considered**:
  - *Removing `--judge-model` too*: Rejected by user; CLI flag remains useful for ad-hoc local replays.

### 2. Clean Up Workflow, Docstrings, Docs, and Tests

- Remove `DEFAULT_EVAL_FALLBACK_JUDGE_MODEL` and `EVAL_FALLBACK_JUDGE_MODEL` from `.github/workflows/central-opencode-review.yaml`.
- Remove `"cross-family"` wording from `scripts/review_models.py` (`FindingVerdict` docstring), `scripts/evaluate-review.py` (`--judge-model` help text), and `docs/code-review-skill.md`.
- Update `tests/test_evaluate_review.py` to assert precedence (`--judge-model` > `EVAL_JUDGE_MODEL` > `DEFAULT_JUDGE_MODEL`), blank-string handling, `openrouter/` → `openrouter:` normalization, acceptance of same-family judge models, and `OPENROUTER_API_KEY` fail-fast behavior.

## Risks / Trade-offs

- **[Risk] Mild self-evaluation bias when review and judge share a model family** → Accepted explicitly by the team in exchange for simpler configuration and fewer failure modes; CI still sets `DEFAULT_EVAL_JUDGE_MODEL` (`anthropic`) independently of `DEFAULT_MODEL` (`deepseek`).
- **[Risk] External callers passing `EVAL_FALLBACK_JUDGE_MODEL`** → Harmlessly ignored (no crash), and documented in `docs/code-review-skill.md`.

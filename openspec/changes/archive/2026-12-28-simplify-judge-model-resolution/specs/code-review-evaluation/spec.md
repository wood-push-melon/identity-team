# code-review-evaluation Specification Delta

## ADDED Requirements

### Requirement: Judge grounded findings via adversarial disproof
For every finding that passes `target_exists`, the system SHALL execute a single structured large language model (LLM) judge call using the configured judge model. The judge MUST attempt to falsify the finding against the bounded file window and diff hunk before producing boolean verdicts and reasons for `is_actionable_defect` and `survives_disproof`. On `0`-finding reviews, per-finding judging MUST be skipped.

#### Scenario: Concrete defect survives adversarial disproof
- **WHEN** a finding identifies an unguarded runtime failure supported by the target file window and diff hunk and the judge's falsification attempt cannot disprove it
- **THEN** `is_actionable_defect` and `survives_disproof` both evaluate to `true` with recorded explanations

#### Scenario: Claim falsified by surrounding repository context
- **WHEN** a finding claims an input is unchecked at line `50` but line `38` of the target file window already validates and guards that exact input
- **THEN** `survives_disproof` evaluates to `false` with a reason citing the upstream guard

#### Scenario: Cosmetic nitpick rejected as non-actionable
- **WHEN** a finding proposes a subjective stylistic preference without a concrete defect, security exposure, or maintainability risk
- **THEN** `is_actionable_defect` evaluates to `false`

#### Scenario: Zero-finding clean review incurs zero judge calls
- **WHEN** a review run yields `0` extracted findings
- **THEN** per-finding evaluation is skipped completely and zero LLM judge calls are executed

### Requirement: Configure judge model and enforce required credential invariant
The evaluation runner SHALL require the `OPENROUTER_API_KEY` environment variable (application programming interface key) to be present and SHALL resolve the judge model using deterministic precedence: explicit `--judge-model` CLI option, then `EVAL_JUDGE_MODEL` environment variable, then `DEFAULT_JUDGE_MODEL` (`openrouter:anthropic/claude-sonnet-4.6`), normalizing `openrouter/` prefixes to `openrouter:`. Same-family judge and review models SHALL be accepted without error or automatic fallback.

#### Scenario: Missing OpenRouter credential fails fast
- **WHEN** the evaluation runner starts without `OPENROUTER_API_KEY` set in the environment
- **THEN** it exits non-zero with an explicit configuration error rather than silently skipping judge evaluation

#### Scenario: Judge model precedence selects CLI flag over environment and default
- **WHEN** both `--judge-model` and `EVAL_JUDGE_MODEL` are supplied (including values matching the reviewer's provider family or prefixed with `openrouter/`)
- **THEN** the runner selects the `--judge-model` value with any leading `openrouter/` normalized to `openrouter:`

#### Scenario: Judge model falls back from environment variable to default
- **WHEN** `--judge-model` is omitted and `EVAL_JUDGE_MODEL` is set, or both are omitted or blank
- **THEN** the runner selects `EVAL_JUDGE_MODEL` when non-blank and otherwise selects `DEFAULT_JUDGE_MODEL`

## REMOVED Requirements

### Requirement: Judge grounded findings via cross-family adversarial disproof
**Reason**: Cross-family enforcement is no longer required; replaced by `Judge grounded findings via adversarial disproof`.
**Migration**: Same adversarial disproof rubric runs against the judge model selected by `Configure judge model and enforce required credential invariant`.

### Requirement: Enforce cross-family judge selection and required credential invariant
**Reason**: Provider-family matching, fallback routing, and same-family rejection are removed in favor of simple `--judge-model` > `EVAL_JUDGE_MODEL` > `DEFAULT_JUDGE_MODEL` precedence.
**Migration**: Use `Configure judge model and enforce required credential invariant`.

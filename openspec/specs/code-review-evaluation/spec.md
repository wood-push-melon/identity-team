# code-review-evaluation Specification

## Purpose

Evaluates completed automated pull-request code review runs after trace extraction to verify agent trajectory compliance, skill and progressive-disclosure reference selection, per-finding code grounding, actionability, and resistance to adversarial falsification.

## Requirements

### Requirement: Normalize post-trace review artifacts and extract discrete findings
The evaluation system SHALL ingest extracted trace metadata, run provenance, raw review Markdown, repository checkout state, and pull-request diff inputs into a normalized evaluation artifact containing run-level metadata and zero or more discrete findings. Finding extraction MUST isolate nested fenced code blocks within finding bodies so embedded headings or numbered lines do not split or corrupt findings.

#### Scenario: Extract multiple findings with fenced code blocks
- **WHEN** raw review Markdown contains numbered findings under severity subsections (`🔴 BLOCKING`, `🟠 IMPORTANT`, `🟡 SUGGESTION`) whose fix blocks include fenced code snippets containing `#` headings and numbered lines
- **THEN** the system extracts each finding with its severity, file path, line range, title, and `What`/`Why`/`Fix` content intact without splitting on fenced content

#### Scenario: Clean review with zero findings
- **WHEN** raw review Markdown states `No issues found.` under `### Findings`
- **THEN** the system produces an empty findings list and marks the template as structurally parseable

#### Scenario: Malformed review Markdown
- **WHEN** raw review Markdown omits required structural sections or fails finding block parsing
- **THEN** the system records `template_parseable` as `false` and produces zero findings without aborting run-level trace evaluation

### Requirement: Assemble bounded evidence per extracted finding
For each extracted finding with a valid repository file citation, the system SHALL assemble bounded evaluation context consisting of the surrounding target file window at `HEAD` and the corresponding file diff hunk, rather than passing the entire repository or unbounded full pull-request diff to per-finding evaluation.

#### Scenario: Slice target file window and diff hunk
- **WHEN** an extracted finding cites `src/charm.py` at line `45` against a checked-out target repository and unified pull-request diff
- **THEN** the assembled finding context contains a bounded line-numbered window around line `45` of `src/charm.py` and only the matching diff hunk for `src/charm.py`

### Requirement: Evaluate skill activation and progressive-disclosure reference selection
The system SHALL deterministically evaluate completed trace tool calls to verify that the agent invoked the `code-review` skill, read the review output template, and loaded stack-specific reference checklists matching the pull request's changed file paths and repository layout. The system MUST emit boolean assertions `expected_refs_loaded` and `no_irrelevant_refs` plus the `progressive_disclosure_f1` harmonic-mean score (`0.0` to `1.0`).

#### Scenario: Exact stack reference match
- **WHEN** changed files touch `charmcraft.yaml` and `src/charm.py` in a charm repository and completed trace reads include `references/juju-charm.md` and `references/python.md` with no other stack references
- **THEN** `expected_refs_loaded` is `true`, `no_irrelevant_refs` is `true`, and `progressive_disclosure_f1` is `1.0`

#### Scenario: Missing or extra stack references
- **WHEN** expected references are `references/juju-charm.md` and `references/python.md` but completed trace reads include only `references/python.md`
- **THEN** `expected_refs_loaded` is `false`, `no_irrelevant_refs` is `true`, and `progressive_disclosure_f1` is `0.6667`

#### Scenario: Cross-cutting change requiring zero stack references
- **WHEN** changed files match no stack-specific reference rules and the agent loads zero stack reference files
- **THEN** `expected_refs_loaded` is `true`, `no_irrelevant_refs` is `true`, and `progressive_disclosure_f1` is `1.0`

### Requirement: Evaluate review template compliance and trace execution health
The system SHALL deterministically verify structural compliance of raw review Markdown—including absence of leaked preamble, presence of required sections, consistency between summary table counts and extracted findings, and alignment between finding severities and review verdict—and SHALL verify trace execution health (`clean_exit` and `no_tool_error_loops`) while recording token, step, tool-call, and cost metrics.

#### Scenario: Summary table count or verdict mismatch
- **WHEN** the `Findings Summary` table reports `0` blocking findings or verdict `APPROVE` while one `BLOCKING` finding is extracted
- **THEN** `counts_match_findings` or `verdict_matches_severity` evaluates to `false` with an explanatory reason

#### Scenario: Repeated tool error loop or policy denial detected
- **WHEN** trace metadata contains consecutive repeated failing tool invocations or sandbox policy denials
- **THEN** `no_tool_error_loops` evaluates to `false` while run telemetry metrics (`step_count`, `tool_call_count`, `cost_usd`, `total_tokens`) are still recorded

### Requirement: Gate per-finding evaluation on deterministic target existence
Before invoking any large language model (LLM) judge for an extracted finding, the system SHALL deterministically verify `target_exists`: the cited file path MUST resolve safely within the repository root without path traversal, the file MUST exist at `HEAD`, and cited line bounds MUST fall within `[1, file_line_count]`. When `target_exists` is `false`, the system MUST short-circuit and fail the finding immediately with zero LLM calls.

#### Scenario: Hallucinated path or out-of-bounds line short-circuits judge
- **WHEN** a finding cites a nonexistent repository file, a `../` traversal path outside the repository root, or a line number exceeding the file's total lines
- **THEN** `target_exists`, `is_actionable_defect`, and `survives_disproof` all evaluate to `false` with diagnostic reasons and zero LLM judge calls are made for that finding

### Requirement: Judge grounded findings via cross-family adversarial disproof
For every finding that passes `target_exists`, the system SHALL execute a single structured large language model (LLM) judge call using a model family distinct from the review agent's model family. The judge MUST attempt to falsify the finding against the bounded file window and diff hunk before producing boolean verdicts and reasons for `is_actionable_defect` and `survives_disproof`. On `0`-finding reviews, per-finding judging MUST be skipped.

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

### Requirement: Enforce cross-family judge selection and required credential invariant
The evaluation runner SHALL require the `OPENROUTER_API_KEY` environment variable (application programming interface key) to be present and MUST select or validate a judge model from a different provider family than the review model recorded in run provenance so the reviewer model never grades its own output.

#### Scenario: Missing OpenRouter credential fails fast
- **WHEN** the evaluation runner starts without `OPENROUTER_API_KEY` set in the environment
- **THEN** it exits non-zero with an explicit configuration error rather than silently skipping judge evaluation

#### Scenario: Automatic fallback when reviewer matches default judge family
- **WHEN** the review model belongs to the same provider family as the default judge model and no explicit cross-family override is supplied
- **THEN** the runner automatically selects a configured fallback judge model from a distinct provider family (or fails validation if an explicit override matches the reviewer's provider family)

### Requirement: Emit quality scorecards, structured reports, and non-blocking workflow summaries
The system SHALL compute run-level summary quality metrics—`verified_actionable_rate`, `false_positive_rate`, `nitpick_rate` (each `null` when finding count is `0`), and `progressive_disclosure_f1`—and SHALL write both a Markdown scorecard and a JavaScript Object Notation (JSON) report containing pull-request, commit, and finding correlation metadata. In continuous integration (CI), evaluation MUST execute after trace extraction without blocking review comment publication.

#### Scenario: Multi-finding run produces summary quality metrics and correlation metadata
- **WHEN** evaluation completes on a review with `2` findings where `1` passes all checks and `1` fails `survives_disproof`
- **THEN** the JSON report records `verified_actionable_rate = 0.5`, `false_positive_rate = 0.5`, per-finding verdicts keyed by `finding_id` alongside `{target_repo, pr_number, base_sha, head_sha}`, and the Markdown summary renders both the run-level scorecard and the per-finding breakdown table

#### Scenario: Zero-finding run serializes null finding metric rates
- **WHEN** evaluation completes on a review with `0` findings
- **THEN** `verified_actionable_rate`, `false_positive_rate`, and `nitpick_rate` are `null` in JSON (`"not applicable"` in Markdown) while run-level assertions and `progressive_disclosure_f1` are still reported

#### Scenario: Workflow evaluation failure does not block review comment publication
- **WHEN** the post-trace evaluation step exits non-zero in the GitHub Actions workflow
- **THEN** the workflow continues past the evaluation step and publishes or updates the pull-request review comment as normal

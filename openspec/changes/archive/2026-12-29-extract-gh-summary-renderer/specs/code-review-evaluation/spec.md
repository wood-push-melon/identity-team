# Spec Delta

## REMOVED Requirements

### Requirement: Emit quality scorecards, structured reports, and non-blocking workflow summaries
**Reason**: Markdown scorecard rendering is extracted to the standalone `gh-summary-rendering` capability, and `eval-report.json` no longer carries a `schema_version` field.

## ADDED Requirements

### Requirement: Emit structured evaluation reports and non-blocking workflow results
The evaluation system SHALL compute run-level summary quality metrics (`null` finding rates when finding count is `0`) and emit a schema-validated JSON report with correlation metadata, omitting `schema_version` and Markdown scorecard generation. In continuous integration (CI), evaluation MUST run after trace extraction without blocking review comment publication.

#### Scenario: Multi-finding run produces summary quality metrics and correlation metadata
- **WHEN** evaluation completes on a review with `2` findings where `1` passes all checks and `1` fails `survives_disproof`
- **THEN** the JSON report records `verified_actionable_rate = 0.5`, `false_positive_rate = 0.5`, per-finding verdicts keyed by `finding_id` alongside `{target_repo, pr_number, base_sha, head_sha}`, omits `schema_version`, and omits any Markdown summary output option

#### Scenario: Zero-finding run serializes null finding metric rates
- **WHEN** evaluation completes on a review with `0` findings
- **THEN** `verified_actionable_rate`, `false_positive_rate`, and `nitpick_rate` are `null` in JSON while run-level assertions and `progressive_disclosure_f1` are still reported

#### Scenario: Workflow evaluation failure does not block review comment publication
- **WHEN** the post-trace evaluation step exits non-zero in the GitHub Actions workflow
- **THEN** the workflow continues past the evaluation step and publishes or updates the pull-request review comment as normal

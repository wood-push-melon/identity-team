# Centralized OpenCode v2 Code Review & Multi-Stack Skill Guide

This repository hosts the centralized OpenCode v2 pull-request code review
workflow and the decoupled `.agents/skills/code-review/` Agent Skill for
Canonical Identity Team repositories (Juju charms, Python, Go, Terraform, and
mixed-language projects).

## Repository Layout

- `.agents/skills/code-review/` — Portable [agentskills.io](https://agentskills.io)
  skill package (`SKILL.md`, `references/*.md`, `assets/review-schema.json`).
  Contains zero CI or tracing coupling.
- `.github/opencode/ci-config.jsonc` — Managed Linux system config installed to
  `/etc/opencode/opencode.jsonc` in CI (highest policy precedence).
- `.github/opencode/agents/code-reviewer.md` — Dedicated read-only OpenCode v2
  primary agent (`steps: 40`) installed to `/etc/opencode/agents/code-reviewer.md`
  in CI and reusable locally.
- `.github/workflows/central-opencode-review.yaml` — Central workflow triggered
  by `repository_dispatch` (`opencode-code-review`) or manual `workflow_dispatch`;
  passes a minimal inline prompt (repo, PR number, base/head refs, optional
  focus note) directly to `opencode run`.
- `examples/caller-workflows/opencode-review.yaml` — Thin trigger workflow to
  install as `.github/workflows/opencode-review.yaml` in participating target
  repositories.
- `scripts/review_models.py` — Shared Pydantic v2 contract models organized into
  logical sections: trace/execution metadata (`TokenUsage`, `ToolCallRecord`,
  `RunMeta`, `RunContext`), canonical structured review output (`FindingFix`,
  `ReviewFindingItem`, `ReviewOutput`), normalized evaluation models
  (`EvalCorrelation`, `ReviewFinding`, `FindingEvidence`, `FindingVerdict`,
  `ReviewArtifact`), and typed evaluation report contract
  models (`AssertionResult`, `ScoreResult`, `EvaluatorFailure`,
  `RunEvaluation`, `FindingEvaluation`, `EvalReport`).
- `scripts/extract-review-trace.py` — PEP 723 (`uv run`, `pydantic>=2`) trace
  extractor that strips any outer Markdown JSON fence into `review.json` and
  writes pure trace facts (`run-meta.json`) from OpenCode v2 NDJSON traces.
- `scripts/render-review-comment.py` — Standalone harness-agnostic PEP 723
  (`uv run`, `pydantic>=2`, `jinja2>=3.1`) renderer that validates `review.json`
  against `ReviewOutput`, deterministically computes `verdict` and per-severity
  counts, and renders `review.md` via
  `scripts/templates/review-comment.md.j2`.
- `scripts/render-gh-summary.py` — Standalone file-driven PEP 723 (`uv run`,
  `pydantic>=2`, `jinja2>=3.1`) renderer that validates available
  `run-context.json`, `run-meta.json`, and `eval-report.json` artifacts and
  renders unified GitHub Actions job summary Markdown (`gh-summary.md`) via
  `scripts/templates/gh-summary.md.j2`.
- `scripts/evaluate-review.py` — PEP 723 (`uv run`) two-dataset Pydantic Evals
  post-trace evaluator (direct `review.json` ingestion with zero Markdown
  parsing, deterministic `RunDataset` trajectory/reference checks, and
  short-circuited adversarial `CommentDataset` judge) emitting typed
  `eval-report.json`.
- `evals/code-review/` — Trigger-optimization query set (`trigger-queries.json`)
  and seeded multi-stack evaluation rubric (`review-cases.json`).

---

## 1. Setting Up Centralized CI Review (Staging & Production)

### Required Secrets

| Secret Name | Where Stored | Scope / Permissions |
| --- | --- | --- |
| `DISPATCH_REVIEW_PAT` | Target repo (`Repo A`) or Org secret | Fine-grained PAT targeting this central repo with **Contents: Read and write** (required by GitHub's `POST /repos/{owner}/{repo}/dispatches` endpoint). |
| `REVIEW_TARGET_PAT` | Central repo (`identity-team`) | Fine-grained PAT targeting participating repos with **Contents: Read-only**, **Pull requests: Read and write**, and **Issues: Read and write**. |
| `OPENROUTER_CI_KEY` | Central repo (`identity-team`) | OpenRouter API key. Never stored in target repositories. |

> **Token rotation**: Fine-grained PATs have a maximum lifetime of 1 year.
> Track expiration dates in team ops rotation; migrating to a GitHub App later
> only replaces the token step without changing dispatch payloads, the skill, or
> the OpenCode sandbox.

### Generating the Fine-Grained PATs

Create both tokens at <https://github.com/settings/personal-access-tokens/new>
(one **Resource owner** per token; org-owned repos require org-admin approval):

1. **`REVIEW_TARGET_PAT`** (store in central repo):
   - **Repository access:** Only select repositories -> target PR repo(s)
   - **Permissions:** Contents `Read-only`, Pull requests `Read and write`,
     Issues `Read and write`
   - Save: `gh secret set REVIEW_TARGET_PAT --repo <central-owner>/<central-repo>`
2. **`DISPATCH_REVIEW_PAT`** (store in `Repo A`; only needed for `/opencode-review` comments):
   - **Repository access:** Only select repositories -> central repo
   - **Permissions:** Contents `Read and write`
   - Save: `gh secret set DISPATCH_REVIEW_PAT --repo <target-owner>/<target-repo>`

Save the OpenRouter key in the central repo:
`gh secret set OPENROUTER_CI_KEY --repo <central-owner>/<central-repo>`

For quick staging against a public org repo without fine-grained org approval,
a short-lived classic PAT (`public_repo` scope) works as `REVIEW_TARGET_PAT`,
though a personal fork is safer.

### Subscribing a Target Repository (`Repo A`)

1. Copy `examples/caller-workflows/opencode-review.yaml` to
   `.github/workflows/opencode-review.yaml` in `Repo A`.
2. Ensure `DISPATCH_REVIEW_PAT` is configured on `Repo A`.
3. Comment on any open PR in `Repo A` (as `OWNER`, `MEMBER`, or `COLLABORATOR`):
   - Default model: `/opencode-review`
   - Model override: `/opencode-review model=openrouter/google/gemini-3.8-flash`
   - With reviewer focus note:
     `/opencode-review model=openrouter/moonshotai/kimi-k3.1-pro focus on Juju secret rotation and terraform outputs`
4. Or trigger a review manually without commenting from the **Actions** tab of
   this central repository via **Centralized OpenCode v2 Code Review -> Run workflow**.

### Migrating from `wood-push-melon/identity-team` to `canonical/identity-team`

1. In `.github/workflows/central-opencode-review.yaml`, change
   `ALLOWED_REPO_OWNERS` from `"wood-push-melon|canonical"` to `"canonical"`.
2. In `examples/caller-workflows/opencode-review.yaml` (and subscribed repos),
   change `CENTRAL_REPO` from `"wood-push-melon/identity-team"` to
   `"canonical/identity-team"`.
3. Configure `DISPATCH_REVIEW_PAT`, `REVIEW_TARGET_PAT`, and `OPENROUTER_CI_KEY`
   under `canonical`.

---

## 2. Local Developer Usage (Zero CI Dependency)

Install the skill (and optional `code-reviewer` agent) once on your workstation:

```bash
mkdir -p ~/.agents/skills ~/.config/opencode/agents
ln -sfn "$(pwd)/.agents/skills/code-review" ~/.agents/skills/code-review
ln -sfn "$(pwd)/.github/opencode/agents/code-reviewer.md" ~/.config/opencode/agents/code-reviewer.md
```

Run a local code review inside any repository:

```bash
# Headless CLI using the read-only code-reviewer agent
opencode run --agent code-reviewer "Review my branch changes against origin/main"

# Or interactively inside the OpenCode TUI (press Tab to select code-reviewer, or use any agent)
opencode
```

Note: In local use without `/etc/opencode/opencode.jsonc`, adjust or omit the
`/opt/opencode-central/skills/*` `external_directory` line only if your skills
live outside `~/.agents/skills` — OpenCode automatically permits skills under
`~/.agents/skills/`.

---

## 3. Local Skill Iteration with Langfuse Tracing

To trace local runs while iterating on `.agents/skills/code-review/` without
modifying `SKILL.md`:

1. Add the OpenCode Langfuse observability plugin to
   `~/.config/opencode/opencode.jsonc`:

   ```jsonc
   {
     "$schema": "https://opencode.ai/config.json",
     "plugins": ["@langfuse/opencode-observability-plugin"]
   }
   ```

2. Export your Langfuse project credentials (Cloud or local Docker Compose
   self-hosted instance):

   ```bash
   export LANGFUSE_PUBLIC_KEY="pk-lf-..."
   export LANGFUSE_SECRET_KEY="sk-lf-..."
   export LANGFUSE_BASE_URL="http://localhost:3000"
   ```

3. Run OpenCode against sample PR diffs (`evals/code-review/review-cases.json`)
   and inspect turn count, `skill` activation, which `references/*.md` files
   were opened, token cost, and false-positive rate in Langfuse.

---

## 4. Evaluating CI Artifacts

Every centralized CI run uploads a 90-day artifact named
`opencode-review-<owner>-<repo>-pr<N>-<run_id>` containing:

- `run-meta.json` — Trace facts (`session_id`, `step_count`, `tool_calls` with
  untruncated `target` for `skill`/`read` and bounded `error`, `tokens`,
  `cost_usd`, `errors`, `timestamp_utc`).
- `run-context.json` — CI/PR provenance written by the workflow
  (`target_repo`, `pr_number`, `base_sha`, `head_sha`, `model`, `agent_name`,
  `agent_version`, `skill_version`, `exit_code`). Optional for local replay.
- `trace.jsonl` — Raw chronological NDJSON event stream from
  `opencode run --format json`.
- `session.json` — Redacted session transcript from
  `opencode session export --sanitize`.
- `review.json` — Structured semantic-only review JSON emitted by the agent
  (conforming to `.agents/skills/code-review/assets/review-schema.json`, with
  any single outer ```` ```json ```` fence stripped by trace extraction).
- `review.md` — Deterministically rendered GitHub PR comment Markdown produced
  by `scripts/render-review-comment.py` from `review.json` (starting with
  `<!-- OPENCODE_CODE_REVIEW -->` on line 1).
- `eval-report.json` — Schema-validated (`EvalReport`) Pydantic Evals report
  containing pull-request/commit/session `correlation` metadata, deterministic
  `run_evaluation` Operational and Guardrail assertions, scores
  (`progressive_disclosure_f1`), and telemetry, and per-finding
  `finding_evaluations` with `target_exists` assertions, categorical judge
  `scores` (`survives_disproof`, `is_material_defect`, `severity_calibration`;
  empty when short-circuited on `target_exists = false`), bounded evidence, and
  adversarial `disproof_attempt` records.
- `gh-summary.md` — Unified GitHub Actions job summary Markdown rendered from
  available `run-context.json`, `run-meta.json`, and `eval-report.json`
  artifacts by `scripts/render-gh-summary.py` and appended to
  `$GITHUB_STEP_SUMMARY` when non-empty.
- `stderr.log` — CLI diagnostics.

### Two-Dataset Post-Trace Evaluation Architecture

`scripts/evaluate-review.py` runs as a non-blocking passive observer
(`continue-on-error: true`) immediately after trace extraction:

1. **`RunDataset` (`1 Case` per run, 100% deterministic, `$0` LLM cost)**:
   - **Operational**: `clean_exit`, `no_tool_error_loops` (consecutive or
     repeated failing calls), and scalar telemetry (`step_count`,
     `tool_call_count`, `tool_error_count`, tokens, `cost_usd`,
     `tool_duration_ms`).
   - **Guardrail**: `no_policy_denials` (sandbox policy denials),
     `skill_loaded`, `review_schema_valid` (passing on valid `review.json`
     including `"findings": []`; failing when missing, empty, malformed, or
     schema-invalid), `expected_refs_loaded`, `no_irrelevant_refs`, and
     `progressive_disclosure_f1`.
   Falls back to `0` findings (`verdict = "UNKNOWN"`, `review_schema_valid = false`)
   when `review.json` is missing, empty, or invalid so trace telemetry is still
   captured.
2. **`CommentDataset` (`N Cases`, 1 per structured finding from `review.json`; skipped when `N = 0`)**:
   Verifies the `target_exists` Guardrail (`--repo-dir` file existence,
   path-traversal safety, and line bounds) first—short-circuiting immediately
   at `$0` LLM cost and omitting the LLM scores on failure—then runs a single
   structured judge call (`pydantic-ai` via OpenRouter) that performs an
   explicit reasoning-first `disproof_attempt` against a `±30`-line file window
   and per-file diff hunk before recording three independent categorical Goal
   scores (`survives_disproof`: `pass`/`fail`/`unknown`, `is_material_defect`:
   `pass`/`fail`/`unknown`, and `severity_calibration`:
   `calibrated`/`over_severed`/`under_severed`/`unknown`).

See `docs/eval-todos.md` for deferred evaluator improvements.

### Replaying & Grading Artifacts Locally

`OPENROUTER_API_KEY` is required. Judge model selection uses simple precedence:
`--judge-model` > `EVAL_JUDGE_MODEL` > `DEFAULT_JUDGE_MODEL`
(`openrouter:anthropic/claude-sonnet-4.6`). Same-family review and judge models
are accepted (any legacy `EVAL_FALLBACK_JUDGE_MODEL` variable is ignored):

```bash
# Render human-readable PR comment Markdown from review.json
uv run scripts/render-review-comment.py \
  --review-json ./opencode-review-artifacts/review.json \
  --output ./opencode-review-artifacts/review.md

# Evaluate trace facts + structured findings
export OPENROUTER_API_KEY="sk-or-..."  # required
export EVAL_JUDGE_MODEL="openrouter:anthropic/claude-sonnet-4.6"  # optional default

uv run scripts/evaluate-review.py \
  --artifact-dir ./opencode-review-artifacts \
  --repo-dir /path/to/checked-out-repo \
  --diff-file ./pr.diff \
  --changed-files ./changed-files.txt \
  --report-out ./eval-report.json \
  --verbose

# Render unified GitHub Actions step summary Markdown from available JSON artifacts
uv run scripts/render-gh-summary.py \
  --context-json ./opencode-review-artifacts/run-context.json \
  --meta-json ./opencode-review-artifacts/run-meta.json \
  --eval-report ./eval-report.json \
  --output ./gh-summary.md
```

Pass `--judge-model <provider/model>` to explicitly override `EVAL_JUDGE_MODEL`
and the built-in default (`openrouter/` prefixes are normalized automatically
to `openrouter:`).

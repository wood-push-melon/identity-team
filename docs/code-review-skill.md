# Centralized OpenCode v2 Code Review & Multi-Stack Skill Guide

This repository hosts the centralized OpenCode v2 pull-request code review
workflow and the decoupled `.agents/skills/code-review/` Agent Skill for
Canonical Identity Team repositories (Juju charms, Python, Go, Terraform, and
mixed-language projects).

## Repository Layout

- `.agents/skills/code-review/` — Portable [agentskills.io](https://agentskills.io)
  skill package (`SKILL.md`, `references/*.md`, `assets/review-template.md`).
  Contains zero CI or tracing coupling.
- `.github/opencode/ci-config.jsonc` — Managed Linux system config installed to
  `/etc/opencode/opencode.jsonc` in CI (highest policy precedence).
- `.github/opencode/agents/code-reviewer.md` — Dedicated read-only OpenCode v2
  primary agent (`steps: 25`) installed to `/etc/opencode/agents/code-reviewer.md`
  in CI and reusable locally.
- `.github/workflows/central-opencode-review.yaml` — Central workflow triggered
  by `repository_dispatch` (`opencode-code-review`) or manual `workflow_dispatch`;
  passes a minimal inline prompt (repo, PR number, base/head refs, optional
  focus note) directly to `opencode run`.
- `examples/caller-workflows/opencode-review.yaml` — Thin trigger workflow to
  install as `.github/workflows/opencode-review.yaml` in participating target
  repositories.
- `scripts/extract-review-trace.py` — Stdlib-only Python helper for NDJSON
  trace parsing, session fallback merging, `run-meta.json` generation, and
  review Markdown extraction.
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
     `/opencode-review model=openrouter/deepseek/deepseek-v4-flash focus on Juju secret rotation and terraform outputs`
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

- `run-meta.json` — Structured metrics (`skill_loaded`, `references_read`,
  `template_compliant`, `verdict`, `finding_counts`, `step_count`, `tool_calls`,
  `tokens`, `cost_usd`, `skill_version`, `agent_sha256`).
- `trace.jsonl` — Raw chronological NDJSON event stream from
  `opencode run --format json`.
- `session.json` — Redacted session transcript from
  `opencode session export --sanitize`.
- `review.md` — Extracted Markdown review.
- `stderr.log` — CLI diagnostics.

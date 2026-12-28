#!/usr/bin/env python3
# Copyright 2026 Canonical Ltd.
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "pydantic-evals>=2.84.0,<3",
#   # pydantic-evals depends on bare pydantic-ai-slim without provider SDKs;
#   # the [openrouter] extra adds only the openai client required by openrouter: models.
#   "pydantic-ai-slim[openrouter]>=2.84.0,<3",
# ]
# ///
"""Evaluate OpenCode v2 code-review artifacts using Pydantic Evals."""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, ValidationError
from pydantic_ai import Agent, ModelSettings
from pydantic_evals import Case, Dataset, increment_eval_metric, set_eval_attribute
from pydantic_evals.evaluators import (
    EvaluationReason,
    Evaluator,
    EvaluatorContext,
    EvaluatorOutput,
)
from pydantic_evals.reporting import EvaluationReport
from review_models import (
    EvalCorrelation,
    FindingEvidence,
    FindingSeverity,
    FindingVerdict,
    ReviewArtifact,
    ReviewFinding,
    ReviewOutput,
    RunContext,
    RunMeta,
    SummaryMetrics,
    ToolCallRecord,
    compute_summary_counts,
    compute_verdict,
)

REPORT_SCHEMA_VERSION = "2.0"
DEFAULT_JUDGE_MODEL = "openrouter:anthropic/claude-sonnet-4.6"
FALLBACK_JUDGE_MODEL = "openrouter:google/gemini-2.5-pro"
RUN_DATASET_NAME = "code-review-run-eval"
COMMENT_DATASET_NAME = "code-review-finding-eval"
EXPERIMENT_NAME = "code-review-post-eval"

REVIEW_SKILL_NAME = "code-review"
SCHEMA_SUFFIX = "assets/review-schema.json"
_REFERENCE_MARKERS = ("references/", SCHEMA_SUFFIX)

MAX_FILE_DIFF_CHARS = 12_000
FILE_WINDOW_RADIUS = 30
DEFAULT_COMMENT_CONCURRENCY = 4

_ADVERSARIAL_JUDGE_INSTRUCTIONS = """\
You are a skeptical staff software engineer auditing a single automated pull-request code review finding.

Follow this strict sequence:
1. Adversarial Disproof (`disproof_attempt`): Attempt to falsify the finding using ONLY concrete evidence visible in the provided target file window and file diff hunk (for example: an upstream guard or validation check already handles the case, a safe type or default invariant holds, the code is an intentional test fixture, or the reviewer misread the syntax/API). Do NOT invent unseen external safeguards to excuse a defect that is genuinely unguarded in the provided code.
2. Actionability (`is_actionable_defect`): Set True ONLY if the finding identifies a concrete correctness bug, runtime crash, security exposure, race condition, broken contract, missing error-path test, or tangible maintainability hazard AND supplies a usable fix direction. Set False for purely cosmetic style nitpicks, subjective naming preferences, linter-enforced trivia, praise, or mere diff summaries.
3. Survival (`survives_disproof`): Set True ONLY if your `disproof_attempt` failed to invalidate the finding against the provided file window and diff hunk. Set False if the code or diff disproves the reviewer's claim.
"""

_DIFF_GIT_SPLIT_RE = re.compile(r"(?m)^(?=diff --git )")
_DIFF_TARGET_RE = re.compile(r"(?m)^\+\+\+\s+(?:b/)?(?P<path>[^\t\n]+)$")
_DIFF_GIT_HEADER_RE = re.compile(r"^diff --git a/\S+\s+b/(?P<path>\S+)")

_REFERENCE_FILE_RE = re.compile(r"references/[^/\s]+\.md$")

_JUJU_PREFIXES = ("src/", "templates/", "tests/", "lib/charms/")
_PYTHON_BASENAMES = frozenset({"pyproject.toml", "tox.ini"})
_GOLANG_BASENAMES = frozenset({"go.mod", "go.sum"})
_DENIAL_MARKERS = ("permission denied", "policy")

_EPILOG = """\
Example:
  export OPENROUTER_API_KEY="sk-or-..."
  uv run scripts/evaluate-review.py \\
    --artifact-dir ./review-artifacts \\
    --repo-dir ./target \\
    --diff-file ./pr.diff \\
    --changed-files ./changed-files.txt \\
    --report-out ./review-artifacts/eval-report.json \\
    --summary-out ./review-artifacts/eval-summary.md

Exit codes:
  0  Evaluation completed
  1  Missing OPENROUTER_API_KEY, invalid judge family, or unreadable/invalid artifact files
  2  Invalid command-line arguments
"""

logger = logging.getLogger(__name__)


# --- Dataset Case Models ---


class RunEvalInput(BaseModel):
    """Inputs for the deterministic run-level `RunDataset` pass."""

    correlation: EvalCorrelation
    changed_files: list[str] = Field(default_factory=list)
    has_charmcraft_yaml: bool = False


class RunEvalMetadata(BaseModel):
    """Execution facts and normalized findings metadata for `RunDataset` evaluators."""

    run_meta: RunMeta
    run_context: RunContext = Field(default_factory=RunContext)
    skill_loaded: bool
    references_read: list[str] = Field(default_factory=list)
    denied_tool_calls: list[str] = Field(default_factory=list)
    verdict: str = "UNKNOWN"
    summary_counts: dict[FindingSeverity, int] = Field(default_factory=dict)
    findings: list[ReviewFinding] = Field(default_factory=list)


class FindingEvalInput(BaseModel):
    """Bounded per-finding input passed into `CommentDataset`."""

    finding: ReviewFinding
    evidence: FindingEvidence


class FindingEvalMetadata(BaseModel):
    """Correlation metadata attached to each `CommentDataset` finding case."""

    correlation: EvalCorrelation
    finding_id: str
    severity: FindingSeverity


# --- Entrypoint & CLI ---


def main(
    argv: Sequence[str] | None = None,
    *,
    judge_override: Any = None,
) -> int:
    """Run post-review Pydantic Evals on an artifact directory."""
    logging.basicConfig(
        level=logging.WARNING,
        format="%(levelname)s: %(message)s",
        stream=sys.stderr,
    )
    args = _parse_args(argv)

    try:
        require_openrouter_api_key()
    except JudgeConfigError as err:
        logger.error("%s", err)
        return 1

    # Stage 1: Load and validate trace facts, optional CI provenance, and optional review.json.
    try:
        run_meta, run_context, review_output = _load_artifacts(args.artifact_dir)
    except (FileNotFoundError, OSError, json.JSONDecodeError, ValidationError) as err:
        logger.error("Failed to load review artifacts from %s: %s", args.artifact_dir, err)
        return 1

    try:
        judge_model = resolve_judge_model(
            review_model=run_context.model,
            explicit_judge_model=args.judge_model,
        )
    except JudgeConfigError as err:
        logger.error("%s", err)
        return 1

    changed_files = _load_changed_files(args.changed_files)
    pr_diff = _load_pr_diff(args.diff_file)

    # Stage 2: Normalize structured inputs into harness-agnostic ReviewArtifact + findings.
    artifact = normalize_review_artifact(
        run_meta=run_meta,
        run_context=run_context,
        review_output=review_output,
        repo_dir=args.repo_dir,
        pr_diff=pr_diff,
        changed_files=changed_files,
    )

    # Stage 3: Execute RunDataset (deterministic) and CommentDataset (when findings > 0).
    run_report, comment_report = evaluate_review_artifact(
        artifact=artifact,
        judge_model=judge_override if judge_override is not None else judge_model,
        judge_model_label=judge_model,
    )

    # Stage 4: Aggregate summary quality metrics, serialize JSON v2 report, and write outputs.
    payload = serialize_evaluation_report(
        artifact=artifact,
        run_report=run_report,
        comment_report=comment_report,
        judge_model_label=judge_model,
    )

    if args.report_out:
        args.report_out.parent.mkdir(parents=True, exist_ok=True)
        args.report_out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    if args.summary_out:
        args.summary_out.parent.mkdir(parents=True, exist_ok=True)
        args.summary_out.write_text(format_eval_summary(payload), encoding="utf-8")

    if args.verbose:
        print(run_report.render(include_reasons=True), file=sys.stderr)
        if comment_report is not None:
            print(comment_report.render(include_reasons=True), file=sys.stderr)

    status = {
        "schema_version": payload["schema_version"],
        "case_id": artifact.correlation.case_id,
        "verdict": artifact.verdict,
        "finding_count": len(artifact.findings),
        "judge_model": judge_model,
        "summary_metrics": payload["summary_metrics"],
        "run_assertion_pass_rate": payload["run_evaluation"]["assertion_pass_rate"],
        "evaluator_failures": len(payload["evaluator_failures"]),
    }
    print(json.dumps(status))

    return 0


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse and validate CLI arguments."""
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--artifact-dir",
        type=Path,
        required=True,
        help="Directory containing run-meta.json, optional review.json, and optional run-context.json",
    )
    parser.add_argument(
        "--repo-dir",
        type=Path,
        default=None,
        help="Optional target repo checkout path for citation line checks and charmcraft.yaml detection",
    )
    parser.add_argument(
        "--diff-file",
        type=Path,
        default=None,
        help="Optional unified PR diff file for per-finding evidence slicing",
    )
    parser.add_argument(
        "--changed-files",
        type=Path,
        default=None,
        help="Optional newline-delimited list of changed repo-relative paths",
    )
    parser.add_argument(
        "--judge-model",
        default=None,
        help=(
            "Explicit cross-family OpenRouter judge model override "
            f"(default: $EVAL_JUDGE_MODEL or {DEFAULT_JUDGE_MODEL}; "
            f"auto-fallback: {FALLBACK_JUDGE_MODEL})"
        ),
    )
    parser.add_argument(
        "--report-out",
        type=Path,
        default=None,
        help="Optional output path for structured eval-report.json",
    )
    parser.add_argument(
        "--summary-out",
        type=Path,
        default=None,
        help="Optional output path for Markdown job summary eval-summary.md",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Render full Pydantic Evals tables with reasons to stderr",
    )

    return parser.parse_args(argv)


# --- Stage 1: Load & Validate Review Artifacts ---


def _load_artifacts(artifact_dir: Path) -> tuple[RunMeta, RunContext, ReviewOutput | None]:
    """Load `run-meta.json`, optional `run-context.json`, and optional `review.json`."""
    meta_path = artifact_dir / "run-meta.json"
    context_path = artifact_dir / "run-context.json"
    review_path = artifact_dir / "review.json"

    if not meta_path.is_file():
        raise FileNotFoundError(f"Missing required file: {meta_path}")

    run_meta = RunMeta.model_validate_json(meta_path.read_text(encoding="utf-8"))
    run_context = (
        RunContext.model_validate_json(context_path.read_text(encoding="utf-8"))
        if context_path.is_file()
        else RunContext()
    )

    review_output: ReviewOutput | None = None
    if not review_path.is_file():
        logger.warning("Missing %s; falling back to RunDataset with 0 findings.", review_path)
    else:
        raw_review = review_path.read_text(encoding="utf-8")
        if not raw_review.strip():
            logger.warning("Empty %s; falling back to RunDataset with 0 findings.", review_path)
        else:
            try:
                review_output = ReviewOutput.model_validate_json(raw_review)
            except ValidationError as err:
                logger.warning(
                    "Invalid %s; falling back to RunDataset with 0 findings: %s",
                    review_path,
                    err,
                )

    return run_meta, run_context, review_output


def derive_skill_loaded(run_meta: RunMeta) -> bool:
    """Return whether the agent completed loading the review skill."""
    return any(
        call.tool == "skill"
        and call.status == "completed"
        and call.target == REVIEW_SKILL_NAME
        for call in run_meta.tool_calls
    )


def derive_references_read(run_meta: RunMeta) -> list[str]:
    """Return untruncated skill reference and template paths read by the agent."""
    paths: list[str] = []
    for call in run_meta.tool_calls:
        if call.tool == "read" and call.status == "completed" and call.target:
            if any(marker in call.target for marker in _REFERENCE_MARKERS):
                paths.append(call.target)

    return paths


def derive_denied_tool_calls(run_meta: RunMeta) -> list[str]:
    """Return concise descriptions of tool calls denied by sandbox policy."""
    denied: list[str] = []
    for call in run_meta.tool_calls:
        if call.status != "error" or not call.error:
            continue

        lowered = call.error.lower()
        if not any(marker in lowered for marker in _DENIAL_MARKERS):
            continue

        detail = (call.target or call.args_summary or call.error).strip().replace("\n", " ")[:100]
        denied.append(f"{call.tool}: {detail}")

    return denied


def index_unified_diff(pr_diff: str) -> dict[str, str]:
    """Index a unified git diff by normalized repo-relative target path."""
    if not pr_diff.strip():
        return {}

    chunks = (
        [chunk for chunk in _DIFF_GIT_SPLIT_RE.split(pr_diff) if chunk.strip()]
        if "diff --git " in pr_diff
        else [pr_diff]
    )

    by_file: dict[str, str] = {}
    for chunk in chunks:
        target_path: str | None = None
        if plus_match := _DIFF_TARGET_RE.search(chunk):
            candidate = plus_match.group("path").strip()
            if candidate != "/dev/null":
                target_path = candidate
        if target_path is None and (git_match := _DIFF_GIT_HEADER_RE.match(chunk)):
            target_path = git_match.group("path").strip()
        if not target_path:
            continue

        norm = target_path.replace("\\", "/").lstrip("./")
        bounded = (
            f"{chunk[:MAX_FILE_DIFF_CHARS]}\n... [file diff truncated]"
            if len(chunk) > MAX_FILE_DIFF_CHARS
            else chunk.rstrip()
        )
        by_file[norm] = f"{by_file[norm]}\n{bounded}" if norm in by_file else bounded

    return by_file


def build_finding_evidence(
    finding: ReviewFinding,
    *,
    repo_root: Path | None,
    diff_by_file: Mapping[str, str],
    file_line_cache: dict[Path, list[str]] | None = None,
    window_radius: int = FILE_WINDOW_RADIUS,
) -> FindingEvidence:
    """Verify citation existence and slice bounded `±window_radius` file lines + file diff hunk."""
    norm_path = (
        finding.file_path.replace("\\", "/").lstrip("./")
        if finding.file_path
        else ""
    )
    diff_hunk = diff_by_file.get(norm_path, "")

    if not finding.file_path or finding.line_start is None or finding.line_end is None:
        return FindingEvidence(
            target_exists=False,
            target_reason="Finding lacks a valid file:line citation.",
            diff_hunk=diff_hunk,
        )

    if repo_root is None or not repo_root.is_dir():
        return FindingEvidence(
            target_exists=False,
            target_reason=(
                "Target repository directory (--repo-dir) is unavailable to verify "
                f"citation `{finding.citation}`."
            ),
            diff_hunk=diff_hunk,
        )

    resolved_root = repo_root.resolve()
    resolved_file = (resolved_root / finding.file_path).resolve()
    if not resolved_file.is_relative_to(resolved_root):
        return FindingEvidence(
            target_exists=False,
            target_reason=f"Citation `{finding.citation}` escapes repository root (path traversal).",
            diff_hunk=diff_hunk,
        )

    if not resolved_file.is_file():
        return FindingEvidence(
            target_exists=False,
            target_reason=f"Cited file `{finding.file_path}` does not exist at HEAD.",
            diff_hunk=diff_hunk,
        )

    if file_line_cache is not None and resolved_file in file_line_cache:
        file_lines = file_line_cache[resolved_file]
    else:
        file_lines = resolved_file.read_text(encoding="utf-8", errors="replace").splitlines()
        if file_line_cache is not None:
            file_line_cache[resolved_file] = file_lines

    total_lines = len(file_lines)
    if finding.line_start < 1 or finding.line_end > total_lines:
        return FindingEvidence(
            target_exists=False,
            target_reason=(
                f"Citation `{finding.citation}` is out of bounds "
                f"(file has {total_lines} lines)."
            ),
            diff_hunk=diff_hunk,
        )

    win_start = max(1, finding.line_start - window_radius)
    win_end = min(total_lines, finding.line_end + window_radius)
    file_window = "\n".join(
        f"{line_no:>5d} | {file_lines[line_no - 1]}"
        for line_no in range(win_start, win_end + 1)
    )
    return FindingEvidence(
        target_exists=True,
        target_reason=f"Verified `{finding.citation}` within {total_lines}-line file.",
        file_window=file_window,
        diff_hunk=diff_hunk,
    )


def normalize_review_artifact(
    *,
    run_meta: RunMeta,
    run_context: RunContext,
    review_output: ReviewOutput | None,
    repo_dir: Path | None,
    pr_diff: str,
    changed_files: Sequence[str],
) -> ReviewArtifact:
    """Construct the harness-agnostic `ReviewArtifact` directly from structured inputs."""
    target_repo = run_context.target_repo or "unknown/repo"
    case_id = (
        f"{target_repo}#{run_context.pr_number}"
        if run_context.pr_number is not None
        else (run_meta.session_id or target_repo)
    )
    correlation = EvalCorrelation(
        case_id=case_id,
        target_repo=target_repo,
        pr_number=run_context.pr_number,
        base_sha=run_context.base_sha,
        head_sha=run_context.head_sha,
        session_id=run_meta.session_id,
    )

    if review_output is None:
        findings: list[ReviewFinding] = []
        summary_counts = compute_summary_counts(findings)
        verdict = "UNKNOWN"
    else:
        findings = review_output.to_review_findings()
        summary_counts = review_output.summary_counts()
        verdict = compute_verdict(summary_counts)

    diff_by_file = index_unified_diff(pr_diff)
    line_cache: dict[Path, list[str]] = {}
    evidence_map = {
        finding.finding_id: build_finding_evidence(
            finding,
            repo_root=repo_dir,
            diff_by_file=diff_by_file,
            file_line_cache=line_cache,
        )
        for finding in findings
    }
    has_charmcraft = bool(repo_dir and (repo_dir / "charmcraft.yaml").is_file())

    return ReviewArtifact(
        correlation=correlation,
        run_meta=run_meta,
        run_context=run_context,
        verdict=verdict,
        summary_counts=summary_counts,
        changed_files=list(changed_files),
        has_charmcraft_yaml=has_charmcraft,
        findings=findings,
        evidence=evidence_map,
    )


def _load_changed_files(path: Path | None) -> list[str]:
    """Read newline-delimited changed file paths if supplied."""
    if not path:
        return []

    if not path.is_file():
        logger.warning("Changed-files list not found: %s", path)
        return []

    return [
        line.strip()
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _load_pr_diff(path: Path | None) -> str:
    """Read full unified PR diff text; per-file bounds are enforced by `index_unified_diff`."""
    if not path:
        return ""

    if not path.is_file():
        logger.warning("Diff file not found: %s", path)
        return ""

    return path.read_text(encoding="utf-8", errors="replace").strip()


class JudgeConfigError(ValueError):
    """Raised when judge credentials are missing or model-family constraints fail."""


def require_openrouter_api_key(env: Mapping[str, str] | None = None) -> str:
    """Validate that `OPENROUTER_API_KEY` is present and non-blank."""
    source = os.environ if env is None else env
    api_key = source.get("OPENROUTER_API_KEY", "").strip()
    if not api_key:
        raise JudgeConfigError(
            "OPENROUTER_API_KEY environment variable is required to run evaluation."
        )
    return api_key


def _normalize_judge_model(model_name: str) -> str:
    """Normalize OpenCode's `openrouter/` prefix to Pydantic AI's `openrouter:` prefix."""
    stripped = model_name.strip()
    if stripped.startswith("openrouter/"):
        return f"openrouter:{stripped.removeprefix('openrouter/')}"
    return stripped


def extract_model_family(model_name: str) -> str | None:
    """Extract normalized provider family (`anthropic`, `google`, `openai`, etc.) from a model slug."""
    cleaned = model_name.strip().lower()
    if not cleaned or cleaned == "unknown":
        return None

    for prefix in ("openrouter:", "openrouter/"):
        if cleaned.startswith(prefix):
            rest = cleaned.removeprefix(prefix)
            family, sep, _ = rest.partition("/")
            return family.strip() if sep and family.strip() else None

    if ":" in cleaned:
        family, _, _ = cleaned.partition(":")
        return family.strip() or None

    if "/" in cleaned:
        family, _, _ = cleaned.partition("/")
        return family.strip() or None

    return None


def resolve_judge_model(
    *,
    review_model: str,
    explicit_judge_model: str | None = None,
    env: Mapping[str, str] | None = None,
) -> str:
    """Select and validate a cross-family OpenRouter judge model distinct from `review_model`."""
    source = os.environ if env is None else env
    review_family = extract_model_family(review_model)

    if explicit_judge_model is not None and explicit_judge_model.strip():
        normalized = _normalize_judge_model(explicit_judge_model)
        judge_family = extract_model_family(normalized)
        if not judge_family:
            raise JudgeConfigError(
                f"Cannot determine provider family from --judge-model `{explicit_judge_model}`."
            )
        if review_family and judge_family == review_family:
            raise JudgeConfigError(
                f"Explicit --judge-model `{normalized}` shares provider family "
                f"`{review_family}` with review model `{review_model}`."
            )
        return normalized

    configured_default = _normalize_judge_model(
        source.get("EVAL_JUDGE_MODEL", "").strip() or DEFAULT_JUDGE_MODEL
    )
    default_family = extract_model_family(configured_default)
    if not default_family:
        raise JudgeConfigError(
            f"Cannot determine provider family from default judge `{configured_default}`."
        )

    if review_family and default_family == review_family:
        fallback = _normalize_judge_model(
            source.get("EVAL_FALLBACK_JUDGE_MODEL", "").strip() or FALLBACK_JUDGE_MODEL
        )
        fallback_family = extract_model_family(fallback)
        if not fallback_family or fallback_family == review_family:
            raise JudgeConfigError(
                f"Fallback judge `{fallback}` does not provide a distinct family "
                f"from review model `{review_model}` (`{review_family}`)."
            )
        return fallback

    return configured_default


# --- RunDataset Deterministic Evaluators ---


@dataclass
class SkillAndReferenceEvaluator(Evaluator[RunEvalInput, str, RunEvalMetadata]):
    """Verify `code-review` skill activation, schema read, and stack reference selection."""

    def get_evaluator_version(self) -> str:
        """Return version identifier for deterministic skill/reference checks."""
        return "v2"

    def evaluate(
        self,
        ctx: EvaluatorContext[RunEvalInput, str, RunEvalMetadata],
    ) -> EvaluatorOutput:
        """Emit skill activation, schema read, and progressive-disclosure assertions + F1."""
        skill_loaded = ctx.metadata.skill_loaded
        schema_read = any(
            path.endswith(SCHEMA_SUFFIX) for path in ctx.metadata.references_read
        )

        expected = expected_references_for_files(
            ctx.inputs.changed_files,
            has_charmcraft_yaml=ctx.inputs.has_charmcraft_yaml,
        )
        actual = _extract_loaded_references(ctx.metadata.references_read)
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        f1_score = round(_compute_set_f1(expected, actual), 4)

        return {
            "skill_loaded": EvaluationReason(
                value=skill_loaded,
                reason=(
                    f"Loaded `{REVIEW_SKILL_NAME}` skill."
                    if skill_loaded
                    else f"Did not call `skill` tool with `{REVIEW_SKILL_NAME}`."
                ),
            ),
            "schema_read": EvaluationReason(
                value=schema_read,
                reason=(
                    f"Read `{SCHEMA_SUFFIX}`."
                    if schema_read
                    else f"Did not read `{SCHEMA_SUFFIX}`."
                ),
            ),
            "expected_refs_loaded": EvaluationReason(
                value=not missing,
                reason=(
                    f"Loaded all expected stack references: {sorted(expected) or ['none']}."
                    if not missing
                    else f"Missing expected stack references: {missing}."
                ),
            ),
            "no_irrelevant_refs": EvaluationReason(
                value=not extra,
                reason=(
                    "No irrelevant stack references loaded."
                    if not extra
                    else f"Loaded unnecessary stack references: {extra}."
                ),
            ),
            "progressive_disclosure_f1": EvaluationReason(
                value=f1_score,
                reason=f"expected={sorted(expected)}, actual={sorted(actual)}.",
            ),
        }


@dataclass
class TraceHealthEvaluator(Evaluator[RunEvalInput, str, RunEvalMetadata]):
    """Verify clean agent exit, absence of tool-error loops or policy denials, and telemetry."""

    consecutive_error_limit: int = 3

    def get_evaluator_version(self) -> str:
        """Return version identifier for trace health checks."""
        return "v1"

    def evaluate(
        self,
        ctx: EvaluatorContext[RunEvalInput, str, RunEvalMetadata],
    ) -> EvaluatorOutput:
        """Evaluate execution exit state, tool error loops, and populate run metrics."""
        run_meta = ctx.metadata.run_meta
        exit_code = ctx.metadata.run_context.exit_code
        clean_exit = exit_code == 0 and not run_meta.errors

        loop_reasons = detect_tool_error_loops(
            run_meta.tool_calls,
            ctx.metadata.denied_tool_calls,
            consecutive_error_limit=self.consecutive_error_limit,
        )
        record_run_telemetry(ctx.metrics, run_meta)

        return {
            "clean_exit": EvaluationReason(
                value=clean_exit,
                reason=(
                    "Exit code 0 with zero trace errors."
                    if clean_exit
                    else f"exit_code={exit_code}, trace_errors={run_meta.errors}."
                ),
            ),
            "no_tool_error_loops": EvaluationReason(
                value=not loop_reasons,
                reason=(
                    "Zero policy denials or repeated tool-error loops."
                    if not loop_reasons
                    else "; ".join(loop_reasons) + "."
                ),
            ),
        }


def detect_tool_error_loops(
    tool_calls: Sequence[ToolCallRecord],
    denied_tool_calls: Sequence[str],
    *,
    consecutive_error_limit: int = 3,
) -> list[str]:
    """Identify sandbox policy denials, consecutive tool error streaks, or repeated failing calls."""
    issues: list[str] = []
    if denied_tool_calls:
        issues.append(
            f"{len(denied_tool_calls)} sandbox policy denial(s): {list(denied_tool_calls)}"
        )

    consecutive_errors = 0
    max_streak = 0
    prev_failed_sig: tuple[str, str] | None = None
    repeated_sig: tuple[str, str] | None = None

    for call in tool_calls:
        if call.status == "error":
            consecutive_errors += 1
            max_streak = max(max_streak, consecutive_errors)
            sig = (call.tool, (call.target or call.args_summary).strip())
            if prev_failed_sig == sig and repeated_sig is None:
                repeated_sig = sig
            prev_failed_sig = sig
        else:
            consecutive_errors = 0
            prev_failed_sig = None

    if max_streak >= consecutive_error_limit:
        issues.append(f"{max_streak} consecutive failing tool calls detected")

    if repeated_sig is not None:
        tool_name, target_desc = repeated_sig
        label = f"{tool_name}({target_desc})" if target_desc else tool_name
        issues.append(f"repeated identical failing tool call `{label}`")

    return issues


def compute_run_telemetry(run_meta: RunMeta) -> dict[str, int | float]:
    """Derive deterministic scalar telemetry metrics from `RunMeta`."""
    tokens = run_meta.tokens
    total_tokens = (
        tokens.input
        + tokens.output
        + tokens.reasoning
        + tokens.cache_read
        + tokens.cache_write
    )
    tool_errors = sum(1 for call in run_meta.tool_calls if call.status == "error")
    tool_duration_ms = sum(
        call.duration_ms for call in run_meta.tool_calls if call.duration_ms is not None
    )
    return {
        "step_count": run_meta.step_count,
        "tool_call_count": len(run_meta.tool_calls),
        "tool_error_count": tool_errors,
        "total_tokens": total_tokens,
        "input_tokens": tokens.input,
        "output_tokens": tokens.output,
        "cache_read_tokens": tokens.cache_read,
        "cost_usd": round(run_meta.cost_usd, 6),
        "tool_duration_ms": tool_duration_ms,
    }


def record_run_telemetry(
    metrics_sink: dict[str, int | float],
    run_meta: RunMeta,
) -> None:
    """Populate `metrics_sink` with deterministic telemetry if not already set."""
    for key, value in compute_run_telemetry(run_meta).items():
        metrics_sink.setdefault(key, value)


# --- CommentDataset Short-Circuited Adversarial Evaluator & Dataset Runner ---


@dataclass
class FindingQualityEvaluator(
    Evaluator[FindingEvalInput, ReviewFinding, FindingEvalMetadata]
):
    """Short-circuit on `target_exists`, then run a single cross-family adversarial judge call."""

    judge_model: Any
    _agent: Agent[None, FindingVerdict] | None = field(
        default=None,
        init=False,
        repr=False,
        compare=False,
    )

    def get_evaluator_version(self) -> str:
        """Return version identifier for the adversarial finding rubric."""
        return "v1"

    def _get_agent(self) -> Agent[None, FindingVerdict]:
        """Lazily construct and reuse the structured `pydantic-ai` judge agent."""
        if self._agent is None:
            self._agent = Agent(
                self.judge_model,
                output_type=FindingVerdict,
                instructions=_ADVERSARIAL_JUDGE_INSTRUCTIONS,
                model_settings=ModelSettings(temperature=0.0),
            )
        return self._agent

    async def evaluate(
        self,
        ctx: EvaluatorContext[FindingEvalInput, ReviewFinding, FindingEvalMetadata],
    ) -> EvaluatorOutput:
        """Gate on `target_exists`, then execute single-pass structured disproof."""
        evidence = ctx.inputs.evidence
        if not evidence.target_exists:
            short_reason = f"Short-circuited: {evidence.target_reason}"
            return {
                "target_exists": EvaluationReason(
                    value=False,
                    reason=evidence.target_reason,
                ),
                "is_actionable_defect": EvaluationReason(
                    value=False,
                    reason=short_reason,
                ),
                "survives_disproof": EvaluationReason(
                    value=False,
                    reason=short_reason,
                ),
            }

        prompt = _format_finding_judge_prompt(ctx.inputs.finding, evidence)
        result = await self._get_agent().run(prompt)
        verdict = result.output
        ctx.attributes["disproof_attempt"] = verdict.disproof_attempt

        return {
            "target_exists": EvaluationReason(
                value=True,
                reason=evidence.target_reason,
            ),
            "is_actionable_defect": EvaluationReason(
                value=verdict.is_actionable_defect,
                reason=verdict.actionable_reason,
            ),
            "survives_disproof": EvaluationReason(
                value=verdict.survives_disproof,
                reason=verdict.disproof_reason,
            ),
        }


def _format_finding_judge_prompt(
    finding: ReviewFinding,
    evidence: FindingEvidence,
) -> str:
    """Assemble bounded evidence prompt for a single extracted finding."""
    diff_section = evidence.diff_hunk or "(File has no unified diff hunk in PR diff.)"
    window_section = evidence.file_window or "(No file window available.)"
    return (
        "## Review Finding Under Audit\n"
        f"- **Severity:** {finding.severity}\n"
        f"- **Citation:** `{finding.citation}`\n"
        f"- **Title:** {finding.title}\n"
        f"- **What:** {finding.what}\n"
        f"- **Why:** {finding.why}\n"
        f"- **Proposed Fix:**\n{finding.fix}\n\n"
        "## Target File Window at HEAD (Line-Numbered)\n"
        f"```text\n{window_section}\n```\n\n"
        "## Target File Unified Diff Hunk\n"
        f"```diff\n{diff_section}\n```\n"
    )


def evaluate_review_artifact(
    *,
    artifact: ReviewArtifact,
    judge_model: Any,
    judge_model_label: str,
    max_concurrency: int = DEFAULT_COMMENT_CONCURRENCY,
) -> tuple[
    EvaluationReport[RunEvalInput, str, RunEvalMetadata],
    EvaluationReport[FindingEvalInput, ReviewFinding, FindingEvalMetadata] | None,
]:
    """Execute `RunDataset` (always) and `CommentDataset` (only when findings > 0)."""
    run_meta = artifact.run_meta
    run_context = artifact.run_context
    run_input = RunEvalInput(
        correlation=artifact.correlation,
        changed_files=artifact.changed_files,
        has_charmcraft_yaml=artifact.has_charmcraft_yaml,
    )
    run_eval_meta = RunEvalMetadata(
        run_meta=run_meta,
        run_context=run_context,
        skill_loaded=derive_skill_loaded(run_meta),
        references_read=derive_references_read(run_meta),
        denied_tool_calls=derive_denied_tool_calls(run_meta),
        verdict=artifact.verdict,
        summary_counts=artifact.summary_counts,
        findings=artifact.findings,
    )

    run_dataset: Dataset[RunEvalInput, str, RunEvalMetadata] = Dataset(
        name=RUN_DATASET_NAME,
        cases=[
            Case(
                name=artifact.correlation.case_id,
                inputs=run_input,
                metadata=run_eval_meta,
            )
        ],
        evaluators=[
            SkillAndReferenceEvaluator(),
            TraceHealthEvaluator(),
        ],
    )

    def _replay_run(_inputs: RunEvalInput) -> str:
        for metric_name, metric_val in compute_run_telemetry(run_meta).items():
            increment_eval_metric(metric_name, metric_val)
        set_eval_attribute("model", run_context.model or "unknown")
        set_eval_attribute("judge_model", judge_model_label)
        set_eval_attribute("agent_name", run_context.agent_name or "unknown")
        set_eval_attribute("agent_version", run_context.agent_version or "unknown")
        set_eval_attribute("skill_version", run_context.skill_version or "unknown")
        set_eval_attribute("session_id", run_meta.session_id)
        set_eval_attribute("verdict", artifact.verdict)
        return artifact.verdict

    run_report = run_dataset.evaluate_sync(
        _replay_run,
        name=RUN_DATASET_NAME,
        progress=False,
    )

    if not artifact.findings:
        return run_report, None

    comment_cases = [
        Case(
            name=finding.finding_id,
            inputs=FindingEvalInput(
                finding=finding,
                evidence=artifact.evidence[finding.finding_id],
            ),
            metadata=FindingEvalMetadata(
                correlation=artifact.correlation,
                finding_id=finding.finding_id,
                severity=finding.severity,
            ),
        )
        for finding in artifact.findings
    ]
    comment_dataset: Dataset[
        FindingEvalInput, ReviewFinding, FindingEvalMetadata
    ] = Dataset(
        name=COMMENT_DATASET_NAME,
        cases=comment_cases,
        evaluators=[FindingQualityEvaluator(judge_model=judge_model)],
    )
    comment_report = comment_dataset.evaluate_sync(
        lambda inp: inp.finding,
        name=COMMENT_DATASET_NAME,
        max_concurrency=max_concurrency,
        progress=False,
    )
    return run_report, comment_report


# --- Shared Reference, Template & Summary Metric Helpers ---


def expected_references_for_files(
    changed_files: Sequence[str],
    *,
    has_charmcraft_yaml: bool,
) -> set[str]:
    """Mirror SKILL.md Step 2 rules to determine expected `references/*.md` files."""
    expected: set[str] = set()

    for raw_path in changed_files:
        norm = raw_path.replace("\\", "/").lstrip("./")
        basename = norm.rsplit("/", 1)[-1]

        if has_charmcraft_yaml and (
            norm == "charmcraft.yaml" or norm.startswith(_JUJU_PREFIXES)
        ):
            expected.add("references/juju-charm.md")

        if norm.endswith(".py") or basename in _PYTHON_BASENAMES:
            expected.add("references/python.md")

        if norm.endswith(".go") or basename in _GOLANG_BASENAMES:
            expected.add("references/golang.md")

        if (
            norm.endswith((".tf", ".tfvars"))
            or norm.startswith("terraform/")
            or basename == ".terraform-docs.yaml"
        ):
            expected.add("references/terraform.md")

    return expected


def _extract_loaded_references(refs_read: Sequence[str]) -> set[str]:
    """Normalize absolute/relative read paths into `references/<name>.md` names."""
    matched: set[str] = set()
    for entry in refs_read:
        if match := _REFERENCE_FILE_RE.search(entry):
            matched.add(match.group(0))
    return matched


def _compute_set_f1(expected: set[str], actual: set[str]) -> float:
    """Compute exact harmonic-mean F1 score between expected and actual reference sets."""
    if not expected and not actual:
        return 1.0
    overlap = len(expected & actual)
    if overlap == 0:
        return 0.0
    return (2.0 * overlap) / (len(expected) + len(actual))


def compute_summary_metrics(
    *,
    run_report: EvaluationReport[RunEvalInput, str, RunEvalMetadata],
    comment_report: (
        EvaluationReport[FindingEvalInput, ReviewFinding, FindingEvalMetadata] | None
    ),
) -> SummaryMetrics:
    """Compute run-level summary quality metrics across `RunDataset` and `CommentDataset`."""
    run_case = run_report.cases[0]
    f1_result = run_case.scores.get("progressive_disclosure_f1")
    f1_value = float(f1_result.value) if f1_result is not None else None

    if comment_report is None or not comment_report.cases:
        return SummaryMetrics(
            verified_actionable_rate=None,
            false_positive_rate=None,
            nitpick_rate=None,
            progressive_disclosure_f1=f1_value,
        )

    total = len(comment_report.cases)
    verified_actionable = 0
    false_positives = 0
    nitpicks = 0

    for case in comment_report.cases:
        target_ok = bool(case.assertions["target_exists"].value)
        actionable_ok = bool(case.assertions["is_actionable_defect"].value)
        survives_ok = bool(case.assertions["survives_disproof"].value)

        if target_ok and actionable_ok and survives_ok:
            verified_actionable += 1
        if not target_ok or not survives_ok:
            false_positives += 1
        if target_ok and not actionable_ok:
            nitpicks += 1

    return SummaryMetrics(
        verified_actionable_rate=round(verified_actionable / total, 4),
        false_positive_rate=round(false_positives / total, 4),
        nitpick_rate=round(nitpicks / total, 4),
        progressive_disclosure_f1=f1_value,
    )


def serialize_evaluation_report(
    *,
    artifact: ReviewArtifact,
    run_report: EvaluationReport[RunEvalInput, str, RunEvalMetadata],
    comment_report: (
        EvaluationReport[FindingEvalInput, ReviewFinding, FindingEvalMetadata] | None
    ),
    judge_model_label: str,
) -> dict[str, Any]:
    """Serialize `RunDataset` + `CommentDataset` results into a versioned JSON payload."""
    run_case = run_report.cases[0]
    run_assertions = {
        name: {"value": bool(res.value), "reason": res.reason}
        for name, res in sorted(run_case.assertions.items())
    }
    run_scores = {
        name: {"value": res.value, "reason": res.reason}
        for name, res in sorted(run_case.scores.items())
    }
    run_passed = sum(1 for item in run_assertions.values() if item["value"])
    run_pass_rate = (
        round(run_passed / len(run_assertions), 4) if run_assertions else 1.0
    )

    run_failures = [
        {"dataset": RUN_DATASET_NAME, "case": run_case.name, "name": f.name, "error_message": f.error_message}
        for f in run_case.evaluator_failures
    ]

    extracted_counts = {sev.value.lower(): 0 for sev in FindingSeverity}
    for finding in artifact.findings:
        extracted_counts[finding.severity.value.lower()] += 1

    finding_by_id = {finding.finding_id: finding for finding in artifact.findings}
    finding_evaluations: list[dict[str, Any]] = []
    comment_failures: list[dict[str, str]] = []

    if comment_report is not None:
        for case in comment_report.cases:
            finding = finding_by_id[case.name]
            evidence = artifact.evidence[finding.finding_id]
            case_assertions = {
                name: {"value": bool(res.value), "reason": res.reason}
                for name, res in sorted(case.assertions.items())
            }
            target_ok = bool(case_assertions.get("target_exists", {}).get("value", False))
            actionable_ok = bool(
                case_assertions.get("is_actionable_defect", {}).get("value", False)
            )
            survives_ok = bool(
                case_assertions.get("survives_disproof", {}).get("value", False)
            )
            case_failures = [
                {
                    "dataset": COMMENT_DATASET_NAME,
                    "case": case.name,
                    "name": f.name,
                    "error_message": f.error_message,
                }
                for f in case.evaluator_failures
            ]
            comment_failures.extend(case_failures)

            finding_evaluations.append(
                {
                    "finding_id": finding.finding_id,
                    "severity": finding.severity.value,
                    "citation": finding.citation,
                    "file_path": finding.file_path,
                    "line_start": finding.line_start,
                    "line_end": finding.line_end,
                    "title": finding.title,
                    "verified_actionable": target_ok and actionable_ok and survives_ok,
                    "disproof_attempt": case.attributes.get("disproof_attempt"),
                    "assertions": case_assertions,
                    "finding": finding.model_dump(mode="json"),
                    "evidence": evidence.model_dump(mode="json"),
                    "evaluator_failures": case_failures,
                }
            )

    summary_metrics = compute_summary_metrics(
        run_report=run_report,
        comment_report=comment_report,
    )
    all_failures = [*run_failures, *comment_failures]

    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "experiment_name": EXPERIMENT_NAME,
        "correlation": artifact.correlation.model_dump(mode="json"),
        "judge_model": judge_model_label,
        "verdict": artifact.verdict,
        "finding_counts": extracted_counts,
        "summary_metrics": summary_metrics.model_dump(mode="json"),
        "run_evaluation": {
            "dataset_name": RUN_DATASET_NAME,
            "skill_loaded": bool(
                run_assertions.get("skill_loaded", {}).get("value", False)
            ),
            "references_read": derive_references_read(artifact.run_meta),
            "assertion_pass_rate": run_pass_rate,
            "assertions": run_assertions,
            "scores": run_scores,
            "metrics": dict(sorted(run_case.metrics.items())),
            "attributes": dict(sorted(run_case.attributes.items())),
            "evaluator_failures": run_failures,
        },
        "finding_evaluations": finding_evaluations,
        "evaluator_failures": all_failures,
        "timestamp_utc": datetime.now(UTC).isoformat(),
    }


def _escape_md_cell(value: Any) -> str:
    """Sanitize text for single-line Markdown table cells."""
    return str(value or "").replace("|", "\\|").replace("\n", " ").strip()


def _format_rate_cell(rate: float | None) -> str:
    """Format a `0.0..1.0` rate or `"not applicable"` when `None`."""
    if rate is None:
        return "not applicable"
    return f"`{rate * 100:.1f}%` (`{rate:.4f}`)"


def format_eval_summary(payload: Mapping[str, Any]) -> str:
    """Render a Markdown scorecard suitable for `$GITHUB_STEP_SUMMARY`."""
    correlation = payload["correlation"]
    counts = payload["finding_counts"]
    metrics = payload["summary_metrics"]
    run_eval = payload["run_evaluation"]
    run_assertions = run_eval["assertions"]
    finding_evals = payload["finding_evaluations"]

    reviewer_model = run_eval["attributes"].get("model", "unknown")
    f1_val = metrics.get("progressive_disclosure_f1")
    f1_cell = "not applicable" if f1_val is None else f"`{f1_val:.4f}`"

    lines = [
        "### Code Review Evaluation Scorecard",
        "",
        (
            f"**Case:** `{correlation['case_id']}` · "
            f"**Verdict:** `{payload['verdict']}` "
            f"(🔴 {counts['blocking']} · 🟠 {counts['important']} · 🟡 {counts['suggestion']}) · "
            f"**Reviewer:** `{reviewer_model}` · "
            f"**Judge:** `{payload['judge_model']}`"
        ),
        "",
        "#### Summary Quality Metrics",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Verified Actionable Rate | {_format_rate_cell(metrics['verified_actionable_rate'])} |",
        f"| False-Positive / Disproved Rate | {_format_rate_cell(metrics['false_positive_rate'])} |",
        f"| Nitpick / Noise Rate | {_format_rate_cell(metrics['nitpick_rate'])} |",
        f"| Progressive Disclosure F1 | {f1_cell} |",
        "",
        "#### Run & Trajectory Checks",
        "",
        "| Check | Result | Reason |",
        "| --- | --- | --- |",
    ]

    for name, item in run_assertions.items():
        badge = "✅ PASS" if item["value"] else "❌ FAIL"
        lines.append(f"| `{name}` | {badge} | {_escape_md_cell(item.get('reason'))} |")

    lines.extend(["", "#### Per-Finding Adversarial Audit", ""])
    if not finding_evals:
        lines.append(
            "_not applicable — 0 findings extracted (per-finding judge skipped at $0 cost)._"
        )
    else:
        lines.extend(
            [
                "| Finding | Severity | Citation | Target Exists | Actionable Defect | Survives Disproof | Audit Reason |",
                "| --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        for item in finding_evals:
            assertions = item["assertions"]
            t_ok = assertions.get("target_exists", {}).get("value", False)
            a_ok = assertions.get("is_actionable_defect", {}).get("value", False)
            s_ok = assertions.get("survives_disproof", {}).get("value", False)
            primary_reason = (
                assertions.get("target_exists", {}).get("reason")
                if not t_ok
                else (
                    assertions.get("survives_disproof", {}).get("reason")
                    if not s_ok
                    else assertions.get("is_actionable_defect", {}).get("reason")
                )
            )
            citation_cell = f"`{item['citation']}`" if item["citation"] else "unanchored"
            lines.append(
                f"| `{item['finding_id']}` | `{item['severity']}` | {citation_cell} | "
                f"{'✅' if t_ok else '❌'} | {'✅' if a_ok else '❌'} | {'✅' if s_ok else '❌'} | "
                f"{_escape_md_cell(primary_reason)} |"
            )

    if payload["evaluator_failures"]:
        lines.extend(["", "#### Evaluator Failures", ""])
        for failure in payload["evaluator_failures"]:
            lines.append(
                f"- `{failure['dataset']}` / `{failure['case']}` / `{failure['name']}`: "
                f"{failure['error_message']}"
            )

    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())

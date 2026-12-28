# Copyright 2026 Canonical Ltd.
"""Shared Pydantic v2 models defining the extract -> evaluate artifact contract."""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

_CONSECUTIVE_BACKTICKS_RE = re.compile(r"`+")


def markdown_fence(snippet: str) -> str:
    """Return a backtick fence strictly longer than any consecutive backticks in `snippet`.

    Prevents embedded backtick sequences (for example, Markdown or docstring examples)
    from prematurely closing the surrounding CommonMark fenced code block.
    """
    longest = max((len(match) for match in _CONSECUTIVE_BACKTICKS_RE.findall(snippet)), default=0)
    return "`" * max(3, longest + 1)


class TokenUsage(BaseModel):
    """Aggregated token counts across all model steps in a run."""

    model_config = ConfigDict(extra="forbid")

    input: int = Field(default=0, ge=0)
    output: int = Field(default=0, ge=0)
    reasoning: int = Field(default=0, ge=0)
    cache_read: int = Field(default=0, ge=0)
    cache_write: int = Field(default=0, ge=0)

    def __add__(self, other: TokenUsage) -> TokenUsage:
        """Return the element-wise sum of two token usage records."""
        return TokenUsage(
            input=self.input + other.input,
            output=self.output + other.output,
            reasoning=self.reasoning + other.reasoning,
            cache_read=self.cache_read + other.cache_read,
            cache_write=self.cache_write + other.cache_write,
        )


class ToolCallRecord(BaseModel):
    """Single tool invocation fact captured from an agent trace."""

    model_config = ConfigDict(extra="forbid")

    tool: str
    status: str
    duration_ms: int | None = None
    args_summary: str = ""
    target: str | None = None
    error: str | None = None


class RunMeta(BaseModel):
    """Pure trace-derived execution facts emitted by `extract-review-trace.py`."""

    model_config = ConfigDict(extra="forbid")

    session_id: str = ""
    tool_calls: list[ToolCallRecord] = Field(default_factory=list)
    step_count: int = Field(default=0, ge=0)
    tokens: TokenUsage = Field(default_factory=TokenUsage)
    cost_usd: float = Field(default=0.0, ge=0)
    errors: list[str] = Field(default_factory=list)
    timestamp_utc: str


class RunContext(BaseModel):
    """Optional CI/PR provenance written by the caller into `run-context.json`."""

    model_config = ConfigDict(extra="forbid")

    target_repo: str = ""
    pr_number: int | None = Field(default=None, gt=0)
    base_sha: str = ""
    head_sha: str = ""
    model: str = ""
    agent_name: str = ""
    agent_version: str = ""
    skill_version: str = "unknown"
    exit_code: int = 0


class FindingSeverity(StrEnum):
    """Canonical review finding severity tiers."""

    BLOCKING = "BLOCKING"
    IMPORTANT = "IMPORTANT"
    SUGGESTION = "SUGGESTION"


class EvalCorrelation(BaseModel):
    """Pull-request, commit, and session correlation metadata for evaluation artifacts."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=1)
    target_repo: str = ""
    pr_number: int | None = Field(default=None, gt=0)
    base_sha: str = ""
    head_sha: str = ""
    session_id: str = ""


class FindingFix(BaseModel):
    """Structured remediation guidance for a single code-review finding."""

    model_config = ConfigDict(extra="forbid")

    instruction: str = Field(
        min_length=1,
        description="Concise prose describing how to fix the finding.",
    )
    code_snippet: str | None = Field(
        default=None,
        description="Optional raw replacement or example code without Markdown code fences.",
    )
    code_language: str | None = Field(
        default=None,
        pattern=r"^[A-Za-z0-9_+.#-]+$",
        description="Optional syntax-highlighting language identifier for code_snippet.",
    )

    def format_text(self) -> str:
        """Format remediation prose and optional code snippet for judge prompts."""
        snippet = (self.code_snippet or "").rstrip("\r\n")
        if not snippet.strip():
            return self.instruction
        fence = markdown_fence(snippet)
        lang = self.code_language or ""
        return f"{self.instruction}\n{fence}{lang}\n{snippet}\n{fence}"


class ReviewFindingItem(BaseModel):
    """Model-authored structured finding conforming to `assets/review-schema.json`."""

    model_config = ConfigDict(extra="forbid")

    severity: FindingSeverity
    file_path: str = Field(
        min_length=1,
        description="Repository-relative file path for the finding.",
    )
    line_start: int = Field(
        ge=1,
        description="1-indexed starting line number in file_path.",
    )
    line_end: int | None = Field(
        default=None,
        ge=1,
        description="Optional 1-indexed ending line number (>= line_start); defaults to line_start.",
    )
    title: str = Field(min_length=1, description="Short issue title.")
    what: str = Field(min_length=1, description="Exact defect observed at the citation.")
    why: str = Field(min_length=1, description="Concrete impact or risk.")
    fix: FindingFix

    @model_validator(mode="after")
    def _validate_line_span(self) -> Self:
        if self.line_end is None:
            self.line_end = self.line_start
        if self.line_end < self.line_start:
            raise ValueError(
                f"line_end ({self.line_end}) must be >= line_start ({self.line_start})"
            )
        return self

    @property
    def citation(self) -> str:
        """Format `path:start[-end]` citation string."""
        if self.line_end is None or self.line_end == self.line_start:
            return f"{self.file_path}:{self.line_start}"
        return f"{self.file_path}:{self.line_start}-{self.line_end}"


class ReviewOutput(BaseModel):
    """Canonical semantic-only JSON output emitted by the `code-review` skill."""

    model_config = ConfigDict(extra="forbid")

    summary: str = Field(
        min_length=1,
        description="Concise 2-4 sentence summary of changes, risk, and merge readiness.",
    )
    stacks: list[str] = Field(
        description="Detected technology stacks relevant to the reviewed diff.",
    )
    findings: list[ReviewFindingItem] = Field(
        description="Discrete review findings; empty list when no issues are found.",
    )

    def summary_counts(self) -> dict[FindingSeverity, int]:
        """Compute deterministic finding totals per severity tier."""
        return compute_summary_counts(self.findings)

    def verdict(self) -> str:
        """Compute deterministic review verdict from finding severities."""
        return compute_verdict(self.summary_counts())

    def to_review_findings(self) -> list[ReviewFinding]:
        """Normalize model-authored findings into evaluator `ReviewFinding` records."""
        ordinals: dict[FindingSeverity, int] = {sev: 0 for sev in FindingSeverity}
        normalized: list[ReviewFinding] = []
        for item in self.findings:
            ordinals[item.severity] += 1
            finding_id = (
                f"{item.severity.lower()}-{ordinals[item.severity]}"
                f":{item.file_path}:{item.line_start}"
            )
            normalized.append(
                ReviewFinding(
                    finding_id=finding_id,
                    severity=item.severity,
                    file_path=item.file_path,
                    line_start=item.line_start,
                    line_end=item.line_end,
                    title=item.title,
                    what=item.what,
                    why=item.why,
                    fix=item.fix.format_text(),
                )
            )
        return normalized


def compute_summary_counts(
    findings: list[ReviewFindingItem] | list[ReviewFinding],
) -> dict[FindingSeverity, int]:
    """Return deterministic finding counts keyed by every `FindingSeverity` tier."""
    counts: dict[FindingSeverity, int] = {sev: 0 for sev in FindingSeverity}
    for finding in findings:
        counts[finding.severity] += 1
    return counts


def compute_verdict(counts: dict[FindingSeverity, int]) -> str:
    """Return required verdict (`REQUEST_CHANGES`, `COMMENT`, or `APPROVE`) for severity counts."""
    if counts.get(FindingSeverity.BLOCKING, 0) > 0:
        return "REQUEST_CHANGES"
    if counts.get(FindingSeverity.IMPORTANT, 0) > 0:
        return "COMMENT"
    return "APPROVE"


class ReviewFinding(BaseModel):
    """Discrete normalized code-review finding evaluated by `CommentDataset`."""

    model_config = ConfigDict(extra="forbid")

    finding_id: str = Field(min_length=1)
    severity: FindingSeverity
    file_path: str | None = None
    line_start: int | None = Field(default=None, ge=1)
    line_end: int | None = Field(default=None, ge=1)
    title: str = ""
    what: str = ""
    why: str = ""
    fix: str = ""

    @model_validator(mode="after")
    def _validate_line_span(self) -> Self:
        if self.line_end is not None and self.line_start is None:
            raise ValueError("line_end cannot be set when line_start is None")
        if self.line_start is not None and self.line_end is None:
            self.line_end = self.line_start
        if (
            self.line_start is not None
            and self.line_end is not None
            and self.line_end < self.line_start
        ):
            raise ValueError(
                f"line_end ({self.line_end}) must be >= line_start ({self.line_start})"
            )
        return self

    @property
    def citation(self) -> str | None:
        """Format `path[:start[-end]]` when a file path is present."""
        if not self.file_path:
            return None
        if self.line_start is None:
            return self.file_path
        if self.line_end is None or self.line_end == self.line_start:
            return f"{self.file_path}:{self.line_start}"
        return f"{self.file_path}:{self.line_start}-{self.line_end}"


class FindingEvidence(BaseModel):
    """Bounded target repository slice and diff hunk paired with a single finding."""

    model_config = ConfigDict(extra="forbid")

    target_exists: bool = False
    target_reason: str = ""
    file_window: str | None = None
    diff_hunk: str = ""


class FindingVerdict(BaseModel):
    """Structured output schema returned by the cross-family adversarial judge."""

    model_config = ConfigDict(extra="forbid")

    disproof_attempt: str = Field(
        description=(
            "Concrete attempt to falsify the finding using the provided file window "
            "and diff hunk (for example, identifying an existing guard, type invariant, "
            "test fixture, or misread syntax). State explicitly when the provided code "
            "does not falsify the claim."
        )
    )
    is_actionable_defect: bool = Field(
        description=(
            "True only when the finding identifies a concrete defect, security exposure, "
            "race condition, broken contract, or maintainability/test hazard with a "
            "usable fix direction; False for cosmetic style nitpicks or diff restatements."
        )
    )
    actionable_reason: str = Field(
        description="Concise explanation justifying is_actionable_defect."
    )
    survives_disproof: bool = Field(
        description=(
            "True only when disproof_attempt fails to invalidate the finding against "
            "the provided file window and diff hunk; False when falsified by the code."
        )
    )
    disproof_reason: str = Field(
        description="Concise explanation justifying survives_disproof."
    )


class SummaryMetrics(BaseModel):
    """Run-level summary quality metrics aggregated across findings and trace checks."""

    model_config = ConfigDict(extra="forbid")

    verified_actionable_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    false_positive_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    nitpick_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    progressive_disclosure_f1: float | None = Field(default=None, ge=0.0, le=1.0)


class ReviewArtifact(BaseModel):
    """Harness-agnostic normalized evaluation artifact for a single review run."""

    model_config = ConfigDict(extra="forbid")

    correlation: EvalCorrelation
    run_meta: RunMeta
    run_context: RunContext = Field(default_factory=RunContext)
    verdict: str = "UNKNOWN"
    summary_counts: dict[FindingSeverity, int] = Field(default_factory=dict)
    changed_files: list[str] = Field(default_factory=list)
    has_charmcraft_yaml: bool = False
    findings: list[ReviewFinding] = Field(default_factory=list)
    evidence: dict[str, FindingEvidence] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _validate_evidence_keys(self) -> Self:
        known_ids = {finding.finding_id for finding in self.findings}
        unknown_ids = sorted(set(self.evidence) - known_ids)
        if unknown_ids:
            raise ValueError(
                f"evidence contains unknown finding_id keys: {unknown_ids}"
            )
        return self

#!/usr/bin/env python3
# Copyright 2026 Canonical Ltd.
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "pydantic>=2,<3",
# ]
# ///
"""Extract structured review JSON and trace facts from OpenCode v2 NDJSON traces."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections import Counter, defaultdict
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Discriminator, Field, Tag, TypeAdapter, ValidationError
from review_models import RunMeta, TokenUsage, ToolCallRecord

_MAX_ARG_SUMMARY_LEN = 160
_MAX_ERROR_LEN = 400
_KNOWN_EVENT_TYPES = frozenset({"step_start", "step_finish", "text", "tool_use", "error"})

_EPILOG = """\
Example:
  uv run scripts/extract-review-trace.py \\
    --trace trace.jsonl \\
    --session-json session.json \\
    --review-out review.json \\
    --meta-out run-meta.json

Exit codes:
  0  Extraction completed (warnings, if any, are written to stderr)
  2  Invalid CLI arguments
"""

logger = logging.getLogger(__name__)


# --- Loose OpenCode v2 Input Models (extra="ignore") ---


class _LooseModel(BaseModel):
    """Base model for untrusted external CLI payloads."""

    model_config = ConfigDict(extra="ignore")


class _TokenCache(_LooseModel):
    read: int | None = 0
    write: int | None = 0


class _RawTokens(_LooseModel):
    input: int | None = 0
    output: int | None = 0
    reasoning: int | None = 0
    cache: _TokenCache | None = None

    def to_token_usage(self) -> TokenUsage:
        """Convert nullable OpenCode token fields to strict `TokenUsage`."""
        cache = self.cache or _TokenCache()
        return TokenUsage(
            input=self.input or 0,
            output=self.output or 0,
            reasoning=self.reasoning or 0,
            cache_read=cache.read or 0,
            cache_write=cache.write or 0,
        )


class _ToolTime(_LooseModel):
    start: float | None = None
    end: float | None = None

    @property
    def duration_ms(self) -> int | None:
        if self.start is None or self.end is None:
            return None
        return int(self.end - self.start)


class _ToolState(_LooseModel):
    status: str | None = "unknown"
    input: dict[str, Any] | None = None
    error: str | None = None
    time: _ToolTime | None = None

    @property
    def duration_ms(self) -> int | None:
        return self.time.duration_ms if self.time else None

    def first_input_str(self, *keys: str) -> str | None:
        """Return the first non-blank string value found among `keys` in `input`."""
        tool_input = self.input or {}
        for key in keys:
            value = tool_input.get(key)
            if isinstance(value, str) and (stripped := value.strip()):
                return stripped
        return None

    def args_summary(self, *, tool: str = "") -> str:
        """Return a concise, secret-safe summary of tool arguments."""
        lookup_keys = (
            ("id", "name", "skill")
            if tool == "skill"
            else ("name", "skill", "filePath", "path", "pattern", "command")
        )
        if val := self.first_input_str(*lookup_keys):
            single_line = val.replace("\n", " ")
            if len(single_line) > _MAX_ARG_SUMMARY_LEN:
                return f"{single_line[:_MAX_ARG_SUMMARY_LEN]}…"
            return single_line

        keys = sorted(str(key) for key in (self.input or {}))
        return f"keys={','.join(keys[:6])}" if keys else ""

    def error_summary(self) -> str | None:
        """Return a normalized, bounded error string from `state.error`."""
        if not self.error:
            return None

        cleaned = self.error.strip().replace("\n", " ")
        return cleaned[:_MAX_ERROR_LEN] if cleaned else None


class _StepFinishPart(_LooseModel):
    cost: float | None = None
    tokens: _RawTokens | None = None


class _TextPart(_LooseModel):
    message_id: str | None = Field(default=None, alias="messageID")
    text: str | None = None


class _ToolUsePart(_LooseModel):
    tool: str | None = None
    name: str | None = None
    state: _ToolState | None = None

    def to_tool_call_record(self) -> ToolCallRecord:
        """Convert a parsed `ToolUseEvent` part into a strict `ToolCallRecord`."""
        tool = self.tool or self.name or "unknown"
        state = self.state or _ToolState()
        if tool == "skill":
            target = state.first_input_str("id", "name", "skill")
        elif tool == "read":
            target = state.first_input_str("filePath", "path")
        else:
            target = None

        return ToolCallRecord(
            tool=tool,
            status=state.status or "unknown",
            duration_ms=state.duration_ms,
            args_summary=state.args_summary(tool=tool),
            target=target,
            error=state.error_summary(),
        )


class _ErrorDetail(_LooseModel):
    message: str | None = None


class _EventBase(_LooseModel):
    session_id: str | None = Field(default=None, alias="sessionID")


class StepStartEvent(_EventBase):
    """OpenCode step boundary start event."""

    type: Literal["step_start"]


class StepFinishEvent(_EventBase):
    """OpenCode step completion event carrying cost and token usage."""

    type: Literal["step_finish"]
    part: _StepFinishPart = Field(default_factory=_StepFinishPart)


class TextEvent(_EventBase):
    """OpenCode streamed assistant text chunk."""

    type: Literal["text"]
    part: _TextPart = Field(default_factory=_TextPart)


class ToolUseEvent(_EventBase):
    """OpenCode tool invocation event."""

    type: Literal["tool_use"]
    part: _ToolUsePart = Field(default_factory=_ToolUsePart)


class ErrorEvent(_EventBase):
    """OpenCode trace-level error event."""

    type: Literal["error"]
    error: str | _ErrorDetail | None = None

    @property
    def message(self) -> str | None:
        if isinstance(self.error, str):
            return self.error
        return self.error.message if self.error else None


class UnknownEvent(_EventBase):
    """Fallback for unrecognized event types so future CLI additions never fail."""

    type: str | None = None


def _event_tag(raw: Any) -> str:
    if isinstance(raw, Mapping):
        event_type = raw.get("type")
        if isinstance(event_type, str) and event_type in _KNOWN_EVENT_TYPES:
            return event_type
    return "unknown"


TraceEvent = Annotated[
    Annotated[StepStartEvent, Tag("step_start")]
    | Annotated[StepFinishEvent, Tag("step_finish")]
    | Annotated[TextEvent, Tag("text")]
    | Annotated[ToolUseEvent, Tag("tool_use")]
    | Annotated[ErrorEvent, Tag("error")]
    | Annotated[UnknownEvent, Tag("unknown")],
    Discriminator(_event_tag),
]
_EVENT_ADAPTER: TypeAdapter[TraceEvent] = TypeAdapter(TraceEvent)


class _SessionInfo(_LooseModel):
    id: str | None = None
    cost: float | None = None
    tokens: _RawTokens | None = None


class _SessionContentItem(_LooseModel):
    type: str | None = None
    text: str | None = None


class _SessionMessage(_LooseModel):
    type: str | None = None
    content: list[_SessionContentItem] | None = None


class _SessionExport(_LooseModel):
    info: _SessionInfo | None = None
    messages: list[_SessionMessage] | None = None


# --- Internal Trace State ---


@dataclass(slots=True)
class TraceSummary:
    """Intermediate execution facts accumulated while parsing an OpenCode trace."""

    session_id: str = ""
    review_text: str = ""
    step_count: int = 0
    cost_usd: float = 0.0
    tokens: TokenUsage = field(default_factory=TokenUsage)
    tool_calls: list[ToolCallRecord] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


# --- Entrypoint & CLI ---


def main(argv: Sequence[str] | None = None) -> int:
    """Run trace extraction, write artifacts, and print a JSON status line to stdout."""
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s", stream=sys.stderr)
    args = _parse_args(argv)

    if args.trace.is_file():
        trace_text = args.trace.read_text(encoding="utf-8")
    else:
        logger.warning("Trace file not found: %s (producing empty summary)", args.trace)
        trace_text = ""

    # Stage 1: Parse primary live NDJSON trace stream.
    summary = parse_ndjson_trace(trace_text)

    # Stage 2: Backfill any empty/zero fields from optional redacted session export.
    if session_export := _load_session_export(args.session_json):
        apply_session_fallback(summary, session_export)

    # Stage 3: Strip a single outer Markdown JSON fence if present without mutating payload content.
    stripped_text = strip_json_fence(summary.review_text)
    review_body = f"{stripped_text}\n" if stripped_text else ""

    # Stage 4: Validate trace-only facts using the shared Pydantic model.
    meta = RunMeta(
        session_id=summary.session_id,
        tool_calls=summary.tool_calls,
        step_count=summary.step_count,
        tokens=summary.tokens,
        cost_usd=summary.cost_usd,
        errors=summary.errors,
        timestamp_utc=datetime.now(UTC).isoformat(),
    )

    # Stage 5: Write output artifacts and emit a single status JSON line on stdout.
    args.review_out.parent.mkdir(parents=True, exist_ok=True)
    args.review_out.write_text(review_body, encoding="utf-8")
    args.meta_out.parent.mkdir(parents=True, exist_ok=True)
    args.meta_out.write_text(meta.model_dump_json(indent=2) + "\n", encoding="utf-8")

    if args.summary_out:
        args.summary_out.parent.mkdir(parents=True, exist_ok=True)
        args.summary_out.write_text(format_step_summary(meta), encoding="utf-8")

    status = {
        "session_id": meta.session_id,
        "step_count": meta.step_count,
        "tool_call_count": len(meta.tool_calls),
    }
    print(json.dumps(status))

    return 0


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--trace", type=Path, required=True, help="Input trace.jsonl path")
    parser.add_argument(
        "--session-json",
        type=Path,
        default=None,
        help="Optional `opencode session export --sanitize` JSON for fallback enrichment",
    )
    parser.add_argument("--review-out", type=Path, required=True, help="Output review.json path")
    parser.add_argument("--meta-out", type=Path, required=True, help="Output run-meta.json path")
    parser.add_argument("--summary-out", type=Path, default=None, help="Optional summary MD path")

    return parser.parse_args(argv)


# --- Stage 1: Parse NDJSON Trace ---


def parse_ndjson_trace(trace_text: str) -> TraceSummary:
    """Parse OpenCode v2 `opencode run --format json` NDJSON events.

    Args:
      trace_text: Raw NDJSON text emitted by `opencode run --format json`.

    Returns:
      Populated TraceSummary with final text, usage stats, tool calls, and errors.
    """
    summary = TraceSummary()
    messages: defaultdict[str, list[str]] = defaultdict(list)

    for event in _iter_events(trace_text):
        if not summary.session_id and event.session_id:
            summary.session_id = event.session_id

        match event:
            case StepStartEvent():
                summary.step_count += 1
            case StepFinishEvent(part=part):
                if part.cost is not None:
                    summary.cost_usd += part.cost
                if part.tokens is not None:
                    summary.tokens += part.tokens.to_token_usage()
            case TextEvent(part=part) if part.text is not None:
                messages[part.message_id or "_default"].append(part.text)
            case ToolUseEvent(part=part):
                summary.tool_calls.append(part.to_tool_call_record())
            case ErrorEvent() if event.message:
                summary.errors.append(event.message)
            case UnknownEvent():
                continue

    summary.cost_usd = round(summary.cost_usd, 6)
    summary.review_text = _last_trace_text(messages)

    return summary


def _iter_events(trace_text: str) -> Iterator[TraceEvent]:
    """Yield typed trace events from an NDJSON stream, warning on invalid lines."""
    for line_no, raw_line in enumerate(trace_text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue

        try:
            raw = json.loads(line)
        except json.JSONDecodeError:
            logger.warning("Skipping malformed JSON on trace line %d", line_no)
            continue

        if not isinstance(raw, Mapping):
            continue

        try:
            yield _EVENT_ADAPTER.validate_python(raw)
        except ValidationError as err:
            logger.warning("Skipping unexpected event payload on trace line %d: %s", line_no, err)


def _last_trace_text(messages: Mapping[str, list[str]]) -> str:
    """Return the last non-empty assembled assistant message from the trace."""
    for chunks in reversed(messages.values()):
        text = "".join(chunks).strip()
        if text:
            return text

    return ""


# --- Stage 2: Session Export Fallback ---


def _load_session_export(session_path: Path | None) -> Mapping[str, Any] | None:
    """Load optional session export JSON, warning on stderr if unreadable/corrupt."""
    if not session_path or not session_path.is_file():
        return None

    try:
        data = json.loads(session_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as err:
        logger.warning("Ignoring unreadable session export %s: %s", session_path, err)
        return None

    if not isinstance(data, Mapping):
        logger.warning("Ignoring non-object session export %s", session_path)
        return None

    return data


def apply_session_fallback(
    summary: TraceSummary,
    session_export: Mapping[str, Any],
) -> None:
    """Backfill missing trace fields in place from `opencode session export` JSON."""
    try:
        exported = _SessionExport.model_validate(session_export)
    except ValidationError as err:
        logger.warning("Ignoring malformed session export payload: %s", err)
        return

    if info := exported.info:
        if not summary.session_id and info.id:
            summary.session_id = info.id

        if summary.cost_usd == 0.0 and info.cost is not None:
            summary.cost_usd = round(info.cost, 6)

        if summary.tokens.input == 0 and info.tokens is not None:
            summary.tokens = info.tokens.to_token_usage()

    if not summary.review_text and exported.messages:
        if text := _last_exported_text(exported.messages):
            summary.review_text = text


def _last_exported_text(messages: Sequence[_SessionMessage]) -> str:
    """Extract the last non-redacted assistant text from exported session messages."""
    for message in reversed(messages):
        if message.type != "assistant" or not message.content:
            continue

        chunks = [
            item.text
            for item in message.content
            if item.type == "text"
            and item.text is not None
            and not item.text.startswith("[redacted:")
        ]

        if text := "".join(chunks).strip():
            return text

    return ""


def strip_json_fence(text: str) -> str:
    """Unwrap a single outer ```json or ``` Markdown code fence when present."""
    stripped = text.strip()
    lines = stripped.splitlines()
    if len(lines) >= 2 and lines[0].strip().lower() in {"```json", "```"} and lines[-1].strip() == "```":
        return "\n".join(lines[1:-1]).strip()
    return stripped


# --- Stage 3: Render Operational Telemetry Summary & Write Files ---


def format_step_summary(meta: RunMeta) -> str:
    """Render a concise GitHub Actions job summary table of trace telemetry."""
    tool_counts = Counter(call.tool for call in meta.tool_calls)
    tool_breakdown = (
        ", ".join(f"`{name}`×{count}" for name, count in sorted(tool_counts.items()))
        or "none"
    )
    tokens = meta.tokens

    lines = [
        "### Agent Trace Telemetry",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| **Session ID** | `{meta.session_id or 'n/a'}` |",
        (
            f"| **Steps / Tool Calls** | `{meta.step_count}` steps · "
            f"{len(meta.tool_calls)} calls ({tool_breakdown}) |"
        ),
        (
            "| **Tokens (in / out / reasoning / cache)** | "
            f"{tokens.input} / {tokens.output} / {tokens.reasoning} / {tokens.cache_read} |"
        ),
        f"| **Estimated Cost (USD)** | `${meta.cost_usd:.6f}` |",
    ]

    if meta.errors:
        lines.extend(["", "**Errors observed in trace:**", ""])
        lines.extend(f"- `{err}`" for err in meta.errors)

    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())

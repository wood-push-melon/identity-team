#!/usr/bin/env python3
# Copyright 2026 Canonical Ltd.
"""Extract review Markdown, session ID, and evaluation metadata from OpenCode v2 NDJSON traces."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REVIEW_MARKER = "<!-- OPENCODE_CODE_REVIEW -->"

_VERDICT_RE = re.compile(
    r"\*\*Verdict:\*\*\s*`?(APPROVE|COMMENT|REQUEST_CHANGES)`?",
    re.IGNORECASE,
)
_BLOCKING_ROW_RE = re.compile(r"\|\s*🔴\s*BLOCKING\s*\|\s*`?(\d+)`?\s*\|")
_IMPORTANT_ROW_RE = re.compile(r"\|\s*🟠\s*IMPORTANT\s*\|\s*`?(\d+)`?\s*\|")
_SUGGESTION_ROW_RE = re.compile(r"\|\s*🟡\s*SUGGESTION\s*\|\s*`?(\d+)`?\s*\|")
_SKILL_VERSION_RE = re.compile(r'^\s*version:\s*["\']?([^"\'\n]+)["\']?\s*$', re.MULTILINE)


def _summarize_tool_args(tool_name: str, tool_input: Any) -> str:
    """Return a concise, secret-safe summary of tool arguments for run-meta.json."""
    if not isinstance(tool_input, dict):
        return ""
    for key in ("name", "skill", "filePath", "path", "pattern", "command"):
        val = tool_input.get(key)
        if isinstance(val, str) and val:
            trimmed = val.strip().replace("\n", " ")
            return trimmed[:160] + ("…" if len(trimmed) > 160 else "")
    keys = sorted(str(k) for k in tool_input)
    return f"keys={','.join(keys[:6])}" if keys else ""


def _read_skill_version(skill_md: Path | None) -> str:
    """Extract metadata.version from SKILL.md frontmatter."""
    if not skill_md or not skill_md.is_file():
        return "unknown"
    text = skill_md.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return "unknown"
    end = text.find("\n---", 3)
    frontmatter = text[3:end] if end != -1 else text
    match = _SKILL_VERSION_RE.search(frontmatter)
    return match.group(1).strip() if match else "unknown"


def _sha256_file(path: Path | None) -> str:
    """Compute SHA-256 hex digest of a file if present."""
    if not path or not path.is_file():
        return ""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parse_review_verdict_and_counts(review_md: str) -> tuple[str, dict[str, int]]:
    """Parse verdict and severity counts from the rendered review Markdown."""
    verdict_match = _VERDICT_RE.search(review_md)
    verdict = verdict_match.group(1).upper() if verdict_match else "UNKNOWN"

    def _extract_count(pattern: re.Pattern[str]) -> int:
        m = pattern.search(review_md)
        return int(m.group(1)) if m else 0

    counts = {
        "blocking": _extract_count(_BLOCKING_ROW_RE),
        "important": _extract_count(_IMPORTANT_ROW_RE),
        "suggestion": _extract_count(_SUGGESTION_ROW_RE),
    }
    return verdict, counts


def _accumulate_step_finish(part: dict[str, Any], tokens: dict[str, int]) -> float:
    """Update token counters from a step_finish part and return step cost."""
    step_cost = part.get("cost")
    added_cost = float(step_cost) if isinstance(step_cost, (int, float)) else 0.0
    step_tokens = part.get("tokens")
    if isinstance(step_tokens, dict):
        tokens["input"] += int(step_tokens.get("input", 0) or 0)
        tokens["output"] += int(step_tokens.get("output", 0) or 0)
        tokens["reasoning"] += int(step_tokens.get("reasoning", 0) or 0)
        cache = step_tokens.get("cache")
        if isinstance(cache, dict):
            tokens["cache_read"] += int(cache.get("read", 0) or 0)
            tokens["cache_write"] += int(cache.get("write", 0) or 0)
    return added_cost


def _record_text_part(
    part: dict[str, Any],
    message_texts: dict[str, list[str]],
    message_order: list[str],
) -> None:
    """Append streamed text chunk to its ordered assistant message bucket."""
    msg_id = str(part.get("messageID") or "_default")
    chunk = part.get("text")
    if not isinstance(chunk, str):
        return
    if msg_id not in message_texts:
        message_texts[msg_id] = []
        message_order.append(msg_id)
    message_texts[msg_id].append(chunk)


def _parse_tool_use_part(part: dict[str, Any]) -> tuple[dict[str, Any], bool, str | None]:
    """Extract tool call entry, whether code-review skill loaded, and any read reference."""
    tool_name = str(part.get("tool") or part.get("name") or "unknown")
    state = part.get("state") if isinstance(part.get("state"), dict) else {}
    status = str(state.get("status") or "unknown")
    tool_input = state.get("input")
    time_obj = state.get("time") if isinstance(state.get("time"), dict) else {}
    start_ms = time_obj.get("start")
    end_ms = time_obj.get("end")
    duration_ms = (
        int(end_ms - start_ms)
        if isinstance(start_ms, (int, float)) and isinstance(end_ms, (int, float))
        else None
    )
    args_summary = _summarize_tool_args(tool_name, tool_input)
    call_record = {
        "tool": tool_name,
        "args_summary": args_summary,
        "status": status,
        "duration_ms": duration_ms,
    }
    loaded_skill = (
        tool_name == "skill"
        and status == "completed"
        and (
            "code-review" in args_summary
            or (isinstance(tool_input, dict) and "code-review" in json.dumps(tool_input))
        )
    )
    ref_read = (
        args_summary
        if tool_name == "read"
        and status == "completed"
        and ("references/" in args_summary or "assets/review-template.md" in args_summary)
        else None
    )
    return call_record, loaded_skill, ref_read


def _extract_error_message(event: dict[str, Any]) -> str | None:
    """Extract error string from an NDJSON error event."""
    err_obj = event.get("error")
    if isinstance(err_obj, dict) and isinstance(err_obj.get("message"), str):
        return err_obj["message"]
    if isinstance(err_obj, str):
        return err_obj
    return None


def _iter_ndjson_events(trace_text: str) -> list[dict[str, Any]]:
    """Decode valid JSON object lines from an NDJSON stream."""
    events: list[dict[str, Any]] = []
    for raw_line in trace_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events


def parse_ndjson_trace(trace_text: str) -> dict[str, Any]:
    """Parse OpenCode v2 `opencode run --format json` NDJSON event lines."""
    session_id = ""
    step_count = 0
    cost_usd = 0.0
    tokens = {"input": 0, "output": 0, "reasoning": 0, "cache_read": 0, "cache_write": 0}
    tool_calls: list[dict[str, Any]] = []
    skill_loaded = False
    references_read: list[str] = []
    message_texts: dict[str, list[str]] = {}
    message_order: list[str] = []
    errors: list[str] = []

    for event in _iter_ndjson_events(trace_text):
        ev_session = event.get("sessionID")
        if isinstance(ev_session, str) and ev_session and not session_id:
            session_id = ev_session

        ev_type = event.get("type")
        part = event.get("part") if isinstance(event.get("part"), dict) else {}

        if ev_type == "step_start":
            step_count += 1
        elif ev_type == "step_finish":
            cost_usd += _accumulate_step_finish(part, tokens)
        elif ev_type == "text":
            _record_text_part(part, message_texts, message_order)
        elif ev_type == "tool_use":
            call_rec, loaded, ref = _parse_tool_use_part(part)
            tool_calls.append(call_rec)
            skill_loaded = skill_loaded or loaded
            if ref:
                references_read.append(ref)
        elif ev_type == "error":
            err_msg = _extract_error_message(event)
            if err_msg:
                errors.append(err_msg)

    final_text = next(
        (
            "".join(message_texts[mid]).strip()
            for mid in reversed(message_order)
            if "".join(message_texts[mid]).strip()
        ),
        "",
    )

    return {
        "session_id": session_id,
        "final_text": final_text,
        "step_count": step_count,
        "cost_usd": round(cost_usd, 6),
        "tokens": tokens,
        "tool_calls": tool_calls,
        "skill_loaded": skill_loaded,
        "references_read": references_read,
        "errors": errors,
    }


def merge_session_export_fallback(
    parsed: dict[str, Any],
    session_export: dict[str, Any],
) -> dict[str, Any]:
    """Backfill session stats or final text from `opencode session export` if needed."""
    info = session_export.get("info")
    if isinstance(info, dict):
        if not parsed["session_id"] and isinstance(info.get("id"), str):
            parsed["session_id"] = info["id"]
        if parsed["cost_usd"] == 0.0 and isinstance(info.get("cost"), (int, float)):
            parsed["cost_usd"] = round(float(info["cost"]), 6)
        tok = info.get("tokens")
        if parsed["tokens"]["input"] == 0 and isinstance(tok, dict):
            cache = tok.get("cache") if isinstance(tok.get("cache"), dict) else {}
            parsed["tokens"] = {
                "input": int(tok.get("input", 0) or 0),
                "output": int(tok.get("output", 0) or 0),
                "reasoning": int(tok.get("reasoning", 0) or 0),
                "cache_read": int(cache.get("read", 0) or 0),
                "cache_write": int(cache.get("write", 0) or 0),
            }

    messages = session_export.get("messages")
    if not parsed["final_text"] and isinstance(messages, list):
        for msg in reversed(messages):
            if not isinstance(msg, dict) or msg.get("type") != "assistant":
                continue
            content = msg.get("content")
            if not isinstance(content, list):
                continue
            texts = [
                part["text"]
                for part in content
                if isinstance(part, dict)
                and part.get("type") == "text"
                and isinstance(part.get("text"), str)
                and not part["text"].startswith("[redacted:")
            ]
            joined = "".join(texts).strip()
            if joined:
                parsed["final_text"] = joined
                break

    return parsed


def format_step_summary(meta: dict[str, Any]) -> str:
    """Render a concise GitHub Actions job summary Markdown table."""
    counts = meta["finding_counts"]
    tool_counts: dict[str, int] = {}
    for call in meta["tool_calls"]:
        t = call["tool"]
        tool_counts[t] = tool_counts.get(t, 0) + 1
    tool_breakdown = (
        ", ".join(f"`{k}`×{v}" for k, v in sorted(tool_counts.items())) or "none"
    )
    tok = meta["tokens"]

    lines = [
        "### OpenCode v2 Centralized Code Review Summary",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| **Target PR** | `{meta['target_repo']}#{meta['pr_number']}` (`{meta['head_sha'][:7]}`) |",
        f"| **Model** | `{meta['model']}` |",
        f"| **OpenCode / Skill** | `{meta['opencode_version']}` / `code-review@{meta['skill_version']}` |",
        f"| **Session ID** | `{meta['session_id'] or 'n/a'}` |",
        f"| **Skill Loaded** | `{meta['skill_loaded']}` |",
        f"| **Template Compliant** | `{meta['template_compliant']}` |",
        f"| **Verdict** | `{meta['verdict']}` (🔴 {counts['blocking']} · 🟠 {counts['important']} · 🟡 {counts['suggestion']}) |",
        f"| **Steps / Tool Calls** | `{meta['step_count']}` steps · {len(meta['tool_calls'])} calls ({tool_breakdown}) |",
        f"| **Tokens (in / out / reasoning / cache)** | {tok['input']} / {tok['output']} / {tok['reasoning']} / {tok['cache_read']} |",
        f"| **Estimated Cost (USD)** | `${meta['cost_usd']:.6f}` |",
        f"| **CLI Exit Code** | `{meta['exit_code']}` |",
    ]
    if meta.get("errors"):
        lines.extend(["", "**Errors observed in trace:**", ""])
        lines.extend(f"- `{err}`" for err in meta["errors"])
    return "\n".join(lines) + "\n"


def main() -> int:
    """CLI entrypoint for trace extraction and run-meta generation."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trace", type=Path, required=True, help="Input trace.jsonl")
    parser.add_argument(
        "--session-json",
        type=Path,
        default=None,
        help="Optional opencode session export JSON for fallback enrichment",
    )
    parser.add_argument("--review-out", type=Path, required=True, help="Output review.md")
    parser.add_argument("--meta-out", type=Path, required=True, help="Output run-meta.json")
    parser.add_argument("--summary-out", type=Path, default=None, help="Optional summary MD")
    parser.add_argument("--github-output", type=Path, default=None, help="Optional GITHUB_OUTPUT")
    parser.add_argument("--target-repo", default="", help="Target owner/repo")
    parser.add_argument("--pr-number", type=int, default=0, help="Pull request number")
    parser.add_argument("--base-sha", default="", help="Base commit SHA")
    parser.add_argument("--head-sha", default="", help="Head commit SHA")
    parser.add_argument("--model", default="", help="Model identifier")
    parser.add_argument("--opencode-version", default="", help="OpenCode CLI version")
    parser.add_argument("--skill-md", type=Path, default=None, help="Path to SKILL.md")
    parser.add_argument("--agent-md", type=Path, default=None, help="Path to code-reviewer.md")
    parser.add_argument("--exit-code", type=int, default=0, help="OpenCode CLI exit code")
    args = parser.parse_args()

    trace_text = args.trace.read_text(encoding="utf-8") if args.trace.is_file() else ""
    parsed = parse_ndjson_trace(trace_text)

    if args.session_json and args.session_json.is_file():
        try:
            session_export = json.loads(args.session_json.read_text(encoding="utf-8"))
            if isinstance(session_export, dict):
                parsed = merge_session_export_fallback(parsed, session_export)
        except json.JSONDecodeError:
            pass

    raw_review = parsed["final_text"].strip()
    template_compliant = raw_review.startswith(REVIEW_MARKER)

    if raw_review and not template_compliant:
        review_body = f"{REVIEW_MARKER}\n{raw_review}\n"
    elif raw_review:
        review_body = f"{raw_review}\n"
    else:
        review_body = ""

    verdict, finding_counts = parse_review_verdict_and_counts(review_body)

    args.review_out.parent.mkdir(parents=True, exist_ok=True)
    args.review_out.write_text(review_body, encoding="utf-8")

    meta: dict[str, Any] = {
        "target_repo": args.target_repo,
        "pr_number": args.pr_number,
        "base_sha": args.base_sha,
        "head_sha": args.head_sha,
        "model": args.model,
        "opencode_version": args.opencode_version,
        "skill_version": _read_skill_version(args.skill_md),
        "agent_sha256": _sha256_file(args.agent_md),
        "session_id": parsed["session_id"],
        "skill_loaded": parsed["skill_loaded"],
        "references_read": parsed["references_read"],
        "template_compliant": template_compliant,
        "tool_calls": parsed["tool_calls"],
        "step_count": parsed["step_count"],
        "tokens": parsed["tokens"],
        "cost_usd": parsed["cost_usd"],
        "verdict": verdict,
        "finding_counts": finding_counts,
        "has_review_output": bool(review_body.strip()),
        "errors": parsed["errors"],
        "exit_code": args.exit_code,
        "timestamp_utc": datetime.now(UTC).isoformat(),
    }

    args.meta_out.parent.mkdir(parents=True, exist_ok=True)
    args.meta_out.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    if args.summary_out:
        args.summary_out.parent.mkdir(parents=True, exist_ok=True)
        args.summary_out.write_text(format_step_summary(meta), encoding="utf-8")

    if args.github_output:
        with args.github_output.open("a", encoding="utf-8") as fh:
            fh.write(f"session_id={parsed['session_id']}\n")
            fh.write(f"has_review_output={'true' if review_body.strip() else 'false'}\n")
            fh.write(f"verdict={verdict}\n")
            fh.write(f"skill_loaded={'true' if parsed['skill_loaded'] else 'false'}\n")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

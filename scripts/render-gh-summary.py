#!/usr/bin/env python3
# Copyright 2026 Canonical Ltd.
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "jinja2>=3.1,<4",
#   "pydantic>=2,<3",
# ]
# ///
"""Render a unified GitHub Actions job step summary (`gh-summary.md`) from JSON artifacts."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any, TypeVar

from jinja2 import Environment, FileSystemLoader
from pydantic import BaseModel, ValidationError
from review_models import EvalReport, RunContext, RunMeta

_TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"
_TEMPLATE_NAME = "gh-summary.md.j2"

_ModelT = TypeVar("_ModelT", bound=BaseModel)

_EPILOG = """\
Example:
  uv run scripts/render-gh-summary.py \\
    --context-json run-context.json \\
    --meta-json run-meta.json \\
    --eval-report eval-report.json \\
    --output gh-summary.md

Exit codes:
  0  Summary rendered successfully (writes empty file when no inputs exist)
  1  An existing input file is empty, malformed JSON, or fails schema validation
  2  Invalid command-line arguments
"""

logger = logging.getLogger(__name__)


def escape_md_cell(value: Any) -> str:
    """Escape pipe characters and collapse newlines for single-line Markdown cells."""
    return str(value or "").replace("|", "\\|").replace("\r\n", " ").replace("\n", " ").replace("\r", " ").strip()


def format_rate_cell(rate: float | None) -> str:
    """Format a `[0.0, 1.0]` quality rate or `'not applicable'` when `None`."""
    if rate is None:
        return "not applicable"
    return f"`{rate * 100:.1f}%` (`{rate:.4f}`)"


def format_tool_breakdown(meta: RunMeta) -> str:
    """Summarize tool invocation counts in sorted `` `tool`×count `` form."""
    counts = Counter(call.tool for call in meta.tool_calls)
    return ", ".join(f"`{name}`×{count}" for name, count in sorted(counts.items())) or "none"


def _build_finding_rows(report: EvalReport) -> list[dict[str, Any]]:
    """Precompute flat display rows for the per-finding adversarial audit table."""
    rows: list[dict[str, Any]] = []
    for item in report.finding_evaluations:
        target = item.assertions.get("target_exists")
        actionable = item.assertions.get("is_actionable_defect")
        survives = item.assertions.get("survives_disproof")

        target_ok = target.value if target is not None else False
        actionable_ok = actionable.value if actionable is not None else False
        survives_ok = survives.value if survives is not None else False

        if not target_ok:
            primary_reason = target.reason if target is not None else None
        elif not survives_ok:
            primary_reason = survives.reason if survives is not None else None
        else:
            primary_reason = actionable.reason if actionable is not None else None

        rows.append(
            {
                "finding_id": item.finding_id,
                "severity": item.severity.value,
                "citation_cell": f"`{item.citation}`" if item.citation else "unanchored",
                "target_ok": target_ok,
                "actionable_ok": actionable_ok,
                "survives_ok": survives_ok,
                "reason": primary_reason,
            }
        )
    return rows


def render_gh_summary(
    *,
    context: RunContext | None = None,
    meta: RunMeta | None = None,
    eval_report: EvalReport | None = None,
) -> str:
    """Render unified GitHub Actions step summary Markdown for the provided artifacts."""
    if context is None and meta is None and eval_report is None:
        return ""

    env = Environment(
        loader=FileSystemLoader(_TEMPLATE_DIR),
        autoescape=False,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )
    env.filters["md_cell"] = escape_md_cell
    env.filters["rate_cell"] = format_rate_cell
    template = env.get_template(_TEMPLATE_NAME)

    rendered = template.render(
        context=context,
        meta=meta,
        eval_report=eval_report,
        tool_breakdown=format_tool_breakdown(meta) if meta is not None else "none",
        finding_rows=_build_finding_rows(eval_report) if eval_report is not None else [],
    )
    stripped = rendered.strip()
    return f"{stripped}\n" if stripped else ""


def _load_optional_artifact(path: Path | None, model: type[_ModelT]) -> _ModelT | None:
    """Load and validate an optional JSON artifact file if it exists on disk.

    Returns `None` when `path` is omitted or does not exist. Raises `ValueError`
    when the file exists but is empty, unreadable, malformed JSON, or invalid.
    """
    if path is None or not path.is_file():
        return None

    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as err:
        raise ValueError(f"Failed to read {path}: {err}") from err

    if not raw.strip():
        raise ValueError(f"Artifact file is empty: {path}")

    try:
        return model.model_validate_json(raw)
    except ValidationError as err:
        raise ValueError(f"Invalid {model.__name__} JSON in {path}: {err}") from err


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--context-json",
        type=Path,
        default=None,
        help="Optional run-context.json path (RunContext)",
    )
    parser.add_argument(
        "--meta-json",
        type=Path,
        default=None,
        help="Optional run-meta.json path (RunMeta)",
    )
    parser.add_argument(
        "--eval-report",
        type=Path,
        default=None,
        help="Optional eval-report.json path (EvalReport)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Output rendered gh-summary.md path",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Validate available JSON artifacts and write rendered `gh-summary.md`."""
    logging.basicConfig(
        level=logging.WARNING,
        format="%(levelname)s: %(message)s",
        stream=sys.stderr,
    )
    args = _parse_args(argv)

    try:
        context = _load_optional_artifact(args.context_json, RunContext)
        meta = _load_optional_artifact(args.meta_json, RunMeta)
        eval_report = _load_optional_artifact(args.eval_report, EvalReport)
    except ValueError as err:
        logger.error("%s", err)
        return 1

    rendered = render_gh_summary(context=context, meta=meta, eval_report=eval_report)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(rendered, encoding="utf-8")

    sections = [
        name
        for name, present in (
            ("context", context is not None),
            ("meta", meta is not None),
            ("eval_report", eval_report is not None),
        )
        if present
    ]
    print(json.dumps({"sections": sections, "output": str(args.output)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

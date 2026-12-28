#!/usr/bin/env python3
# Copyright 2026 Canonical Ltd.
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "jinja2>=3.1,<4",
#   "pydantic>=2,<3",
# ]
# ///
"""Validate structured `review.json` and render `review.md` via Jinja2."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader
from pydantic import ValidationError
from review_models import (
    FindingSeverity,
    ReviewFindingItem,
    ReviewOutput,
    compute_verdict,
    markdown_fence,
)

_TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"
_TEMPLATE_NAME = "review-comment.md.j2"

_SEVERITY_LABELS: tuple[tuple[FindingSeverity, str], ...] = (
    (FindingSeverity.BLOCKING, "🔴 BLOCKING"),
    (FindingSeverity.IMPORTANT, "🟠 IMPORTANT"),
    (FindingSeverity.SUGGESTION, "🟡 SUGGESTION"),
)

_EPILOG = """\
Example:
  uv run scripts/render-review-comment.py \\
    --review-json review.json \\
    --output review.md

Exit codes:
  0  Review comment rendered successfully
  1  Missing, empty, malformed, or schema-invalid review.json
  2  Invalid command-line arguments
"""

logger = logging.getLogger(__name__)


def render_review_comment(review: ReviewOutput) -> str:
    """Render validated `ReviewOutput` into GitHub pull-request comment Markdown."""
    counts = review.summary_counts()
    verdict = compute_verdict(counts)

    grouped: dict[FindingSeverity, list[ReviewFindingItem]] = {
        sev: [] for sev in FindingSeverity
    }
    for item in review.findings:
        grouped[item.severity].append(item)

    severity_groups: list[dict[str, Any]] = [
        {"severity": sev, "label": label, "findings": grouped[sev]}
        for sev, label in _SEVERITY_LABELS
        if grouped[sev]
    ]

    env = Environment(
        loader=FileSystemLoader(_TEMPLATE_DIR),
        autoescape=False,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )
    env.filters["markdown_fence"] = markdown_fence
    template = env.get_template(_TEMPLATE_NAME)
    rendered = template.render(
        verdict=verdict,
        stacks=review.stacks,
        summary=review.summary,
        counts={sev.value: counts[sev] for sev in FindingSeverity},
        has_findings=bool(review.findings),
        severity_groups=severity_groups,
    )
    return rendered.rstrip() + "\n"


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--review-json",
        type=Path,
        required=True,
        help="Input structured review.json path",
    )
    parser.add_argument(
        "--output",
        type=Path,
        required=True,
        help="Output rendered review.md path",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Validate `review.json` and write rendered `review.md`."""
    logging.basicConfig(
        level=logging.WARNING,
        format="%(levelname)s: %(message)s",
        stream=sys.stderr,
    )
    args = _parse_args(argv)

    if not args.review_json.is_file():
        logger.error("Missing review JSON file: %s", args.review_json)
        return 1

    raw = args.review_json.read_text(encoding="utf-8")
    if not raw.strip():
        logger.error("Review JSON file is empty: %s", args.review_json)
        return 1

    try:
        review = ReviewOutput.model_validate_json(raw)
    except ValidationError as err:
        logger.error("Invalid review JSON in %s: %s", args.review_json, err)
        return 1

    rendered = render_review_comment(review)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(rendered, encoding="utf-8")

    status = {
        "verdict": review.verdict(),
        "finding_count": len(review.findings),
        "output": str(args.output),
    }
    print(json.dumps(status))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

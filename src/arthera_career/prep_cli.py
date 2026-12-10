"""Print an applicant's local evidence checklist as Markdown."""

from __future__ import annotations

import argparse
import json
import re
import sys
from typing import Any

from .career_ops import resolve_workspace_path
from .role_review import review_role_shortlist

MAX_MANIFEST_BYTES = 512 * 1024
UNPRINTABLE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Manifest contains a duplicate JSON field.")
        result[key] = value
    return result


def _load_manifest(path: str) -> dict[str, Any]:
    manifest = resolve_workspace_path(path, must_exist=True)
    if manifest.suffix.lower() != ".json" or not manifest.is_file():
        raise ValueError("Provide a regular .json manifest inside the workspace.")
    with manifest.open("rb") as stream:
        raw = stream.read(MAX_MANIFEST_BYTES + 1)
    if len(raw) > MAX_MANIFEST_BYTES:
        raise ValueError("Manifest exceeds the 512 KiB size limit.")
    try:
        payload = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_object)
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        raise ValueError("Manifest must be a UTF-8 JSON object.") from None
    if not isinstance(payload, dict) or set(payload) != {"resume_text", "postings"}:
        raise ValueError("Manifest must contain only resume_text and postings.")
    return payload


def _literal(lines: list[str], text: str) -> None:
    if UNPRINTABLE.search(text):
        raise ValueError("A selected excerpt or label contains nonprinting characters.")
    # Preserve whitespace and Unicode while neutralizing Markdown and HTML.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    longest = max((len(m[0]) for m in re.finditer(r"~+", text)), default=0)
    fence = "~" * max(3, longest + 1)
    lines.extend([f"{fence}text", text, fence, ""])


def format_checklist(review: dict[str, Any]) -> str:
    lines = [
        "# Application preparation checklist",
        "",
        "Private draft for manual review. Roles are listed in your selected order, not ranked.",
        "Citations are unverified: check context before making any claim.",
        "",
        "Resume SHA-256: " + review["resume_sha256"],
        "",
    ]
    for role in review["postings"]:
        lines.extend([f"## Role {role['input_order']}", "", "Selected role label:", ""])
        _literal(lines, role["label_as_provided"])
        lines.extend(["Posting SHA-256: " + role["posting_sha256"], ""])
        if role["review_state"] == "not_reviewed":
            lines.extend(["- [ ] Not reviewed: select the posting requirements you want to check.", ""])
            continue
        for number, row in enumerate(role["requirements"], start=1):
            requirement = row["requirement"]
            lines.extend([
                f"### Requirement {number} ({row['kind_as_selected']})",
                "",
                f"Posting line {requirement['line']}:",
                "",
            ])
            _literal(lines, requirement["quote"])
            if row["citations"]:
                lines.extend(["- [ ] Citation needs review: check whether each source supports your claim.", ""])
                for citation in row["citations"]:
                    lines.extend([f"Resume line {citation['line']}:", ""])
                    _literal(lines, citation["quote"])
            else:
                lines.extend([
                    "- [ ] No evidence selected: find a real source or leave the claim out.",
                    "",
                ])
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Read a local shortlist JSON manifest and print a private Markdown preparation checklist.",
        epilog="The command writes only to stdout. It does not submit applications or use a model.",
    )
    parser.add_argument("manifest", help="UTF-8 .json input inside CAREER_WORKSPACE (default: current directory)")
    args = parser.parse_args(argv)
    try:
        reviewed = review_role_shortlist(**_load_manifest(args.manifest))
        report = format_checklist(reviewed)
    except OSError:
        parser.error("Could not read a regular manifest inside the current workspace.")
    except ValueError as exc:
        parser.error(str(exc))
    sys.stdout.buffer.write(report.encode("utf-8"))


if __name__ == "__main__":
    main()

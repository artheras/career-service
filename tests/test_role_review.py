import asyncio
import hashlib
import json
from pathlib import Path
import shutil
import sys

import pytest

from arthera_career.role_review import (
    ROLE_REVIEW_TOOL,
    ROLE_SHORTLIST_TOOL,
    review_role_evidence,
    review_role_shortlist,
)
from arthera_career.server import create_fastmcp_server, handle_jsonrpc_message


POSTING = "Data analyst\r\n\r\nRequired: automate reports in Python\r\nPreferred: warehouse logistics"
RESUME = "Sample Applicant\nprivate-contact@example.test\n  用 Python 自动生成周报  \nNo logistics experience yet"
REQUIREMENTS = [
    {"posting_line": 3, "kind": "required", "resume_lines": [3]},
    {"posting_line": 4, "kind": "preferred"},
]
ARGS = {"posting_text": POSTING, "resume_text": RESUME, "requirements": REQUIREMENTS}


def test_selects_exact_source_lines_and_only_reports_requested_evidence() -> None:
    got = review_role_evidence(**ARGS)
    appropriate, unknown = got["requirements"]
    assert appropriate["requirement"] == {"line": 3, "quote": "Required: automate reports in Python"}
    assert appropriate["citations"] == [{"line": 3, "quote": "  用 Python 自动生成周报  "}]
    assert appropriate["review_state"] == "citation_needs_review"
    assert unknown["review_state"] == "no_evidence_selected"
    assert unknown["citations"] == []
    assert got["resume_sha256"] == hashlib.sha256(RESUME.encode("utf-8")).hexdigest()
    assert got["posting_sha256"] == hashlib.sha256(POSTING.encode("utf-8")).hexdigest()
    encoded = json.dumps(got)
    assert "private-contact" not in encoded
    assert "Sample Applicant" not in encoded
    assert "match_score" not in got
    assert "not establish" in got["limitation"]


def test_counterevidence_is_not_promoted_to_a_match_or_claim() -> None:
    got = review_role_evidence(**{**ARGS, "requirements": [{"posting_line": 4, "resume_lines": [4]}]})
    row = got["requirements"][0]
    assert row["kind_as_selected"] == "unspecified"
    assert row["citations"][0]["quote"] == "No logistics experience yet"
    assert row["review_state"] == "citation_needs_review"


@pytest.mark.parametrize("requirements", [
    [],
    [{"posting_line": True}],
    [{"posting_line": 2}],
    [{"posting_line": 200}],
    [{"posting_line": 4, "kind": "must"}],
    [{"posting_line": 4, "resume_lines": [False]}],
    [{"posting_line": 4, "resume_lines": [1, 1]}],
    [{"posting_line": 4, "resume_lines": "3"}],
    [{"posting_line": 4}, {"posting_line": 4}],
    [{"posting_line": 4, "quote": "invented"}],
])
def test_invalid_citations_fail_closed(requirements) -> None:
    with pytest.raises(ValueError):
        review_role_evidence(**{**ARGS, "requirements": requirements})


def test_size_limits_for_unicode_inputs() -> None:
    with pytest.raises(ValueError, match="64 KiB"):
        review_role_evidence(**{**ARGS, "resume_text": "语" * 22000})
    with pytest.raises(ValueError, match="1,200"):
        review_role_evidence(**{**ARGS, "resume_text": "\n\n" + "A" * 1201})


def test_tool_is_not_registered_for_http_by_default() -> None:
    names = {tool.name for tool in asyncio.run(create_fastmcp_server().list_tools())}
    assert {ROLE_REVIEW_TOOL, ROLE_SHORTLIST_TOOL}.isdisjoint(names)
    assert {"career_match_jd", "career_track_application"} <= names


def test_stdio_fallback_shares_the_same_review_implementation() -> None:
    response = handle_jsonrpc_message({"id": 1, "method": "tools/call", "params": {
        "name": ROLE_REVIEW_TOOL,
        "arguments": ARGS,
    }})
    assert response is not None
    assert json.loads(response["result"]["content"][0]["text"]) == review_role_evidence(**ARGS)


def test_installed_stdio_console_script_returns_only_selected_quotes(tmp_path: Path) -> None:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    executable = shutil.which("arthera-career", path=str(Path(sys.executable).parent))
    assert executable, "Install the career package before running the test suite."

    async def call() -> None:
        args = StdioServerParameters(command=executable, cwd=str(tmp_path),
                                     env={"CAREER_WORKSPACE": str(tmp_path), "CAREER_NETWORK": "0"})
        async with stdio_client(args) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                tools = await session.list_tools()
                match = next(tool for tool in tools.tools if tool.name == ROLE_REVIEW_TOOL)
                assert match.annotations.readOnlyHint and match.annotations.openWorldHint is False
                result = await session.call_tool(ROLE_REVIEW_TOOL, ARGS)
                assert not result.isError
                assert result.structuredContent == review_role_evidence(**ARGS)
                shortlist = next(tool for tool in tools.tools if tool.name == ROLE_SHORTLIST_TOOL)
                assert shortlist.annotations.readOnlyHint and shortlist.annotations.openWorldHint is False
                result = await session.call_tool(ROLE_SHORTLIST_TOOL, SHORTLIST_ARGS)
                assert not result.isError
                assert result.structuredContent == review_role_shortlist(**SHORTLIST_ARGS)


    asyncio.run(asyncio.wait_for(call(), timeout=15))
    assert not list(tmp_path.iterdir())


SHORTLIST_ARGS = {
    "resume_text": RESUME,
    "postings": [
        {"label": "C: not reviewed", "posting_text": "Team C\nSkill C"},
        {"label": "B: selected", "posting_text": "Team B\r\nSkill B\r\nSkill D",
         "requirements": [{"posting_line": 2, "resume_lines": [3]}, {"posting_line": 3}]},
        {"label": "A: selected", "posting_text": "Team A\nSkill A",
         "requirements": [{"posting_line": 2, "resume_lines": [4]}]},
    ],
}


def test_shortlist_preserves_order_and_separates_unreviewed_from_no_citation() -> None:
    result = review_role_shortlist(**SHORTLIST_ARGS)
    first, second, third = result["postings"]
    assert [row["input_order"] for row in result["postings"]] == [1, 2, 3]
    assert [row["label_as_provided"][0] for row in result["postings"]] == ["C", "B", "A"]
    assert first["review_state"] == "not_reviewed" and first["requirements"] == []
    assert second["review_state"] == "requirements_selected"
    assert second["requirements"][1]["review_state"] == "no_evidence_selected"
    assert second["requirements"][0]["citations"] == [{"line": 3, "quote": "  用 Python 自动生成周报  "}]
    assert third["requirements"][0]["requirement"]["quote"] == "Skill A"
    assert third["requirements"][0]["citations"] == [{"line": 4, "quote": "No logistics experience yet"}]
    assert second["posting_sha256"] == hashlib.sha256(b"Team B\r\nSkill B\r\nSkill D").hexdigest()
    assert "private-contact" not in json.dumps(result)
    assert "match_score" not in json.dumps(result)
    assert "Skill C" not in json.dumps(result)


@pytest.mark.parametrize("postings", [
    [],
    SHORTLIST_ARGS["postings"][:1],
    SHORTLIST_ARGS["postings"] * 2,
    [SHORTLIST_ARGS["postings"][0], {"label": "B", "posting_text": ""}],
    [SHORTLIST_ARGS["postings"][0], {"label": "B", "posting_text": "Text", "requirements": None}],
    [SHORTLIST_ARGS["postings"][0], {"label": "B", "source_url": "https://example.test/jobs/1"}],
    [SHORTLIST_ARGS["postings"][0], {"label": "B", "posting_text": "Text",
                                    "requirements": [{"posting_line": 2}]}],
    [SHORTLIST_ARGS["postings"][0], {"label": "B", "posting_text": "Text",
                                    "requirements": [{"posting_line": 1, "resume_lines": [99]}]}],
])
def test_shortlist_invalid_shape_or_citation_fails_without_partial_review(postings) -> None:
    with pytest.raises(ValueError):
        review_role_shortlist(postings=postings, resume_text=RESUME)


def test_shortlist_fallback_matches_direct_result() -> None:
    response = handle_jsonrpc_message({"id": 2, "method": "tools/call", "params": {
        "name": ROLE_SHORTLIST_TOOL,
        "arguments": SHORTLIST_ARGS,
    }})
    assert response is not None
    assert json.loads(response["result"]["content"][0]["text"]) == review_role_shortlist(**SHORTLIST_ARGS)

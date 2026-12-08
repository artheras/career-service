from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import pytest
from docx import Document

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from arthera_career.career_ops import (  # noqa: E402
    fetch_ats_jobs,
    ingest_job_postings,
    match_job_description,
    parse_resume,
    prepare_application_pack,
    resolve_workspace_path,
    track_application,
)
from arthera_career.server import (  # noqa: E402
    _wrap_bearer_auth,
    handle_jsonrpc_message,
    main as server_main,
)


def test_workspace_confinement(tmp_path: Path) -> None:
    ok = resolve_workspace_path("packs/resume.docx", workspace_root=tmp_path)
    assert ok == (tmp_path / "packs" / "resume.docx").resolve()
    with pytest.raises(PermissionError):
        resolve_workspace_path("../outside.docx", workspace_root=tmp_path)


def test_parse_resume_text_and_docx(tmp_path: Path) -> None:
    sample = (
        "# Alice Zhang\n"
        "alice@example.com | +1 415 555 0199\n"
        "Summary\n"
        "6 years of experience building Python, Rust, PostgreSQL, and Docker systems.\n"
        "Skills\n"
        "Python, Rust, FastAPI, Docker, SQL\n"
    )
    parsed = parse_resume(resume_text=sample, workspace_root=tmp_path)
    assert parsed["candidate_name"] == "Alice Zhang"
    assert parsed["email"] == "alice@example.com"
    assert parsed["experience_years_hint"] == 6
    assert {"python", "rust", "postgresql", "docker", "fastapi", "sql"}.issubset(
        set(parsed["skills"])
    )
    assert "Summary" in parsed["sections_detected"]

    docx_path = tmp_path / "resume.docx"
    doc = Document()
    doc.add_paragraph("Alice Zhang")
    doc.add_paragraph("Experienced in Python, Kubernetes, and MCP.")
    doc.save(docx_path)
    parsed_docx = parse_resume(resume_path="resume.docx", workspace_root=tmp_path)
    assert "kubernetes" in parsed_docx["skills"]
    assert "mcp" in parsed_docx["skills"]


def test_match_job_description() -> None:
    resume = "Bob Lee\n5 years of experience in Python, FastAPI, PostgreSQL, Docker."
    jd = "Looking for a Backend Engineer with 4+ years of experience in Python, FastAPI, Docker, and Kubernetes."
    res = match_job_description(
        jd_text=jd,
        resume_text=resume,
        job_title="Senior Backend Engineer",
        company="Acme AI",
    )
    assert res["ok"] is True
    assert res["match_score"] == 75.0
    assert res["matched_skills"] == ["python", "fastapi", "docker"]
    assert res["missing_skills"] == ["kubernetes"]
    assert res["recommendations"]


def test_prepare_application_pack_and_template(tmp_path: Path) -> None:
    pack = prepare_application_pack(
        output_dir="applications/acme",
        candidate_name="Alice Zhang",
        job_title="Staff Backend Engineer",
        company="Acme AI",
        summary="Built low-latency Python and Rust distributed services.",
        tailored_bullets=["Cut p99 API latency by 42%", "Led MCP platform rollout"],
        skills=["Python", "Rust", "Docker"],
        workspace_root=tmp_path,
    )
    assert pack["ok"] is True
    assert Path(pack["resume_path"]).is_file()
    assert Path(pack["cover_letter_path"]).is_file()

    tpl = tmp_path / "tpl.docx"
    tdoc = Document()
    tdoc.add_paragraph("{{candidate_name}} - {{job_title}} at {{company}}")
    tdoc.save(tpl)
    filled = prepare_application_pack(
        output_dir="applications/acme_tpl",
        candidate_name="Alice Zhang",
        job_title="Staff Engineer",
        company="Beta Corp",
        summary="Summary text",
        tailored_bullets=["Bullet 1"],
        template_path="tpl.docx",
        workspace_root=tmp_path,
    )
    assert filled["template_placeholders_replaced"] == 3
    out_doc = Document(filled["resume_path"])
    assert out_doc.paragraphs[0].text == "Alice Zhang - Staff Engineer at Beta Corp"


def test_track_application_sqlite_lifecycle(tmp_path: Path) -> None:
    added = track_application(
        action="add",
        company="Acme AI",
        job_title="Backend Engineer",
        status="saved",
        match_score=85.0,
        workspace_root=tmp_path,
    )
    app_id = added["id"]
    assert added["ok"] is True

    updated = track_application(
        action="update_status",
        application_id=app_id,
        status="interviewing",
        notes="Phone screen scheduled",
        workspace_root=tmp_path,
    )
    assert updated["ok"] is True

    listed = track_application(action="list", workspace_root=tmp_path)
    assert listed["count"] == 1
    assert listed["applications"][0]["status"] == "interviewing"

    stats = track_application(action="stats", workspace_root=tmp_path)
    assert stats["total"] == 1
    assert stats["by_status"]["interviewing"] == 1


def test_bearer_auth_and_jsonrpc_dispatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(SystemExit):
        server_main(["--transport", "streamable-http", "--host", "0.0.0.0"])

    async def dummy_app(_scope: Any, _receive: Any, send: Any) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    wrapped = _wrap_bearer_auth(dummy_app, "career-secret")

    async def _call(auth_header: str | None) -> int:
        statuses: list[int] = []

        async def receive() -> dict[str, Any]:
            return {"type": "http.request", "body": b""}

        async def send(msg: dict[str, Any]) -> None:
            if msg["type"] == "http.response.start":
                statuses.append(msg["status"])

        headers = [(b"authorization", auth_header.encode())] if auth_header else []
        await wrapped({"type": "http", "headers": headers}, receive, send)
        return statuses[0]

    assert asyncio.run(_call(None)) == 401
    assert asyncio.run(_call("Bearer career-secret")) == 200

    monkeypatch.setenv("CAREER_WORKSPACE", str(tmp_path))
    resp = handle_jsonrpc_message({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert resp is not None
    names = {t["name"] for t in resp["result"]["tools"]}
    assert "career_match_jd" in names
    assert "career_track_application" in names
    assert "career_ingest_jobs" in names


def test_ingest_job_postings_rss_json_and_offline_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CAREER_NETWORK", raising=False)
    blocked = ingest_job_postings(source_url="https://example.com/jobs.rss", workspace_root=tmp_path)
    assert blocked["ok"] is False
    assert blocked["error"] == "network_disabled"

    rss = """<?xml version="1.0"?>
    <rss><channel><item>
      <title>Staff Rust Engineer</title>
      <link>https://example.com/jobs/1</link>
      <author>Arthera</author>
      <description>Build distributed systems in Rust, Python, and Docker.</description>
    </item></channel></rss>"""
    rss_file = tmp_path / "jobs.xml"
    rss_file.write_text(rss, encoding="utf-8")
    rss_res = ingest_job_postings(source_path="jobs.xml", workspace_root=tmp_path)
    assert rss_res["ok"] is True
    assert rss_res["count"] == 1
    assert rss_res["jobs"][0]["title"] == "Staff Rust Engineer"
    assert {"rust", "python", "docker"}.issubset(set(rss_res["jobs"][0]["skills"]))

    json_res = ingest_job_postings(
        raw_content=json.dumps([
            {"title": "AI Engineer", "company": "Beta", "description": "Python, FastAPI, MCP"}
        ])
    )
    assert json_res["ok"] is True
    assert json_res["jobs"][0]["company"] == "Beta"
    assert "mcp" in json_res["jobs"][0]["skills"]


def test_fetch_ats_jobs_greenhouse_lever_and_offline_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CAREER_NETWORK", raising=False)
    blocked = fetch_ats_jobs(provider="greenhouse", board_token="anthropic")
    assert blocked["ok"] is False
    assert blocked["error"] == "network_disabled"

    gh_payload = json.dumps({
        "jobs": [
            {
                "title": "Distributed Systems Engineer",
                "location": {"name": "San Francisco"},
                "absolute_url": "https://boards.greenhouse.io/acme/jobs/1",
                "content": "<p>Build services in Rust, Go, and Kubernetes.</p>",
            },
            {
                "title": "Account Executive",
                "location": {"name": "New York"},
                "absolute_url": "https://boards.greenhouse.io/acme/jobs/2",
                "content": "<p>Enterprise sales.</p>",
            },
        ]
    })
    gh_res = fetch_ats_jobs(
        provider="greenhouse",
        board_token="acme",
        query="rust",
        raw_payload=gh_payload,
    )
    assert gh_res["ok"] is True
    assert gh_res["count"] == 1
    assert {"rust", "go", "kubernetes"}.issubset(set(gh_res["jobs"][0]["skills"]))

    lever_payload = json.dumps([
        {
            "text": "ML Platform Engineer",
            "categories": {"location": "Remote"},
            "hostedUrl": "https://jobs.lever.co/beta/123",
            "descriptionPlain": "Python, PyTorch, Docker, and FastAPI.",
        }
    ])
    lever_res = fetch_ats_jobs(provider="lever", board_token="beta", raw_payload=lever_payload)
    assert lever_res["ok"] is True
    assert lever_res["jobs"][0]["location"] == "Remote"
    assert {"python", "pytorch", "docker", "fastapi"}.issubset(set(lever_res["jobs"][0]["skills"]))

    ashby_payload = json.dumps({
        "jobs": [
            {
                "title": "Staff Backend Engineer",
                "location": "New York",
                "jobUrl": "https://jobs.ashbyhq.com/gamma/1",
                "descriptionPlain": "Python, Go, PostgreSQL, and MCP.",
            }
        ]
    })
    ashby_res = fetch_ats_jobs(provider="ashby", board_token="gamma", raw_payload=ashby_payload)
    assert ashby_res["ok"] is True
    assert ashby_res["jobs"][0]["title"] == "Staff Backend Engineer"
    assert {"python", "go", "postgresql", "mcp"}.issubset(set(ashby_res["jobs"][0]["skills"]))

    alert_html = """
    <html><body>
      <p>New LinkedIn Job Alerts</p>
      <a href="https://www.linkedin.com/jobs/view/12345">Senior Rust Systems Engineer</a>
      <span>Acme Cloud - San Francisco - Rust, Go, Docker</span><br/>
      <a href="https://www.linkedin.com/unsubscribe">Unsubscribe</a>
    </body></html>
    """
    html_res = ingest_job_postings(raw_content=alert_html)
    assert html_res["ok"] is True
    assert html_res["count"] == 1
    assert html_res["jobs"][0]["title"] == "Senior Rust Systems Engineer"
    assert {"rust", "go", "docker"}.issubset(set(html_res["jobs"][0]["skills"]))


@pytest.mark.parametrize("envelope", ["jobs", "items"])
def test_ingest_preserves_empty_json_feeds(envelope: str) -> None:
    result = ingest_job_postings(raw_content=json.dumps({envelope: []}))
    assert result["count"] == 0
    assert result["jobs"] == []


def test_ingest_json_limit_counts_only_normalized_postings() -> None:
    result = ingest_job_postings(
        raw_content=json.dumps({"jobs": [None, {"title": "  "}, {"title": " Engineer "}, {"title": "Later"}]}),
        limit=1,
    )
    assert [job["title"] for job in result["jobs"]] == ["Engineer"]


def test_ingest_atom_uses_alternate_posting_link_and_author_name() -> None:
    result = ingest_job_postings(raw_content="""
      <feed xmlns="http://www.w3.org/2005/Atom"><entry>
        <title>Research Engineer</title>
        <link rel="self" href="https://example.com/feed/1"/>
        <link rel="alternate" href="https://example.com/jobs/1"/>
        <author><name>Example Lab</name></author>
        <summary>Research with Python.</summary>
      </entry></feed>
    """)
    assert result["count"] == 1
    assert result["jobs"][0]["url"] == "https://example.com/jobs/1"
    assert result["jobs"][0]["company"] == "Example Lab"


def test_sdk_can_build_streamable_http_app() -> None:
    from arthera_career.server import create_fastmcp_server

    assert callable(create_fastmcp_server().streamable_http_app())


@pytest.mark.parametrize("raw", ['{"jobs":[]}', {"jobs": []}, []])
def test_mcp_accepts_inline_json_feeds(raw: str | dict[str, Any] | list[Any]) -> None:
    from arthera_career.server import create_fastmcp_server

    client = create_fastmcp_server()
    result = asyncio.run(client.call_tool("career_ingest_jobs", {"raw_content": raw}))
    assert result[1]["count"] == 0
    assert result[1]["jobs"] == []


def test_application_retry_keeps_original_status_and_notes(tmp_path: Path) -> None:
    args = {
        "action": "add", "company": "Example Lab", "job_title": "Research Engineer",
        "job_url": "https://example.com/jobs/7?locale=en#details",
        "workspace_root": tmp_path,
    }
    first = track_application(**args)
    assert first["deduplicated"] is False
    track_application(
        action="update_status", application_id=first["id"], status="interviewing",
        notes="Second round", workspace_root=tmp_path,
    )
    retry = track_application(**{**args, "job_url": " " + args["job_url"] + " ", "notes": "Retry"})
    different = track_application(**{**args, "job_url": "https://example.com/jobs/8"})
    assert retry["id"] == first["id"]
    assert retry["deduplicated"] is True
    assert different["id"] != first["id"]
    applications = track_application(action="list", workspace_root=tmp_path)["applications"]
    original = next(application for application in applications if application["id"] == first["id"])
    assert len(applications) == 2
    assert original["status"] == "interviewing"
    assert original["notes"] == "Second round"
    assert original["job_url"] == args["job_url"]


def test_application_url_migration_and_unkeyed_entries(tmp_path: Path) -> None:
    import sqlite3

    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as conn:
        conn.execute("""CREATE TABLE applications (
            id INTEGER PRIMARY KEY AUTOINCREMENT, company TEXT NOT NULL,
            job_title TEXT NOT NULL, status TEXT NOT NULL, match_score REAL,
            resume_path TEXT, notes TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        )""")
        conn.execute("""INSERT INTO applications (company, job_title, status, created_at, updated_at)
                     VALUES ('Example Lab', 'Analyst', 'saved', '2020-01-01', '2020-01-01')""")
    common = {"db_path": path, "workspace_root": tmp_path}
    first = track_application(action="add", company="Example Lab", job_title="Analyst", **common)
    second = track_application(action="add", company="Example Lab", job_title="Analyst", **common)
    assert first["id"] != second["id"]
    applications = track_application(action="list", **common)["applications"]
    assert len(applications) == 3
    assert all(application["job_url"] is None for application in applications)
    assert next(a for a in applications if a["id"] == 1)["created_at"] == "2020-01-01"


def test_mcp_application_url_is_idempotent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from arthera_career.server import create_fastmcp_server

    monkeypatch.setenv("CAREER_WORKSPACE", str(tmp_path))
    mcp = create_fastmcp_server()
    payload = {"action": "add", "company": "Example Lab", "job_title": "Analyst", "job_url": "https://example.com/jobs/51"}
    first = asyncio.run(mcp.call_tool("career_track_application", payload))[1]
    again = asyncio.run(mcp.call_tool("career_track_application", payload))[1]
    assert first["id"] == again["id"]
    assert again["deduplicated"] is True



def test_parallel_application_retries_return_one_row(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    def add(_: int) -> dict[str, Any]:
        return track_application(
            action="add", company="Example Lab", job_title="Analyst",
            job_url="https://example.com/jobs/9", workspace_root=tmp_path,
        )

    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(add, range(8)))
    assert len({result["id"] for result in results}) == 1
    assert sum(not result["deduplicated"] for result in results) == 1
    assert track_application(action="list", workspace_root=tmp_path)["count"] == 1

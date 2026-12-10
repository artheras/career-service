from __future__ import annotations

import argparse
import hmac
import json
import os
import sys
from typing import Any

from .career_ops import (
    fetch_ats_jobs,
    ingest_job_postings,
    match_job_description,
    parse_resume,
    prepare_application_pack,
    track_application,
)
from .role_review import (
    ROLE_REVIEW_DESCRIPTION,
    ROLE_REVIEW_TOOL,
    ROLE_SHORTLIST_DESCRIPTION,
    ROLE_SHORTLIST_TOOL,
    review_role_evidence,
    review_role_shortlist,
)


def _is_loopback_host(host: str) -> bool:
    return host.strip().lower() in {"127.0.0.1", "localhost", "::1"}


def _wrap_bearer_auth(app: Any, token: str) -> Any:
    async def middleware(scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") == "http":
            headers = {
                k.decode("latin-1").lower(): v.decode("latin-1")
                for k, v in scope.get("headers") or []
            }
            auth = headers.get("authorization", "")
            prefix = "Bearer "
            provided = auth[len(prefix) :] if auth.startswith(prefix) else ""
            if not provided or not hmac.compare_digest(provided, token):
                body = json.dumps({"error": "unauthorized"}).encode("utf-8")
                await send(
                    {
                        "type": "http.response.start",
                        "status": 401,
                        "headers": [
                            (b"content-type", b"application/json"),
                            (b"www-authenticate", b"Bearer"),
                            (b"content-length", str(len(body)).encode("ascii")),
                        ],
                    }
                )
                await send({"type": "http.response.body", "body": body})
                return
        await app(scope, receive, send)

    return middleware


TOOL_DISPATCHERS: dict[str, Any] = {
    "career_parse_resume": lambda args: parse_resume(
        resume_text=args.get("resume_text"),
        resume_path=args.get("resume_path"),
        workspace_root=args.get("workspace_root"),
    ),
    "career_match_jd": lambda args: match_job_description(
        jd_text=args["jd_text"],
        resume_text=args.get("resume_text"),
        resume_path=args.get("resume_path"),
        job_title=args.get("job_title"),
        company=args.get("company"),
        workspace_root=args.get("workspace_root"),
    ),
    ROLE_REVIEW_TOOL: lambda args: review_role_evidence(**args),
    ROLE_SHORTLIST_TOOL: lambda args: review_role_shortlist(**args),
    "career_prepare_application_pack": lambda args: prepare_application_pack(
        output_dir=args["output_dir"],
        candidate_name=args["candidate_name"],
        job_title=args["job_title"],
        company=args["company"],
        summary=args["summary"],
        tailored_bullets=args["tailored_bullets"],
        skills=args.get("skills"),
        cover_letter_body=args.get("cover_letter_body"),
        template_path=args.get("template_path"),
        workspace_root=args.get("workspace_root"),
    ),
    "career_track_application": lambda args: track_application(
        action=args["action"],
        company=args.get("company"),
        job_title=args.get("job_title"),
        status=str(args.get("status") or "saved"),
        application_id=args.get("application_id"),
        match_score=args.get("match_score"),
        resume_path=args.get("resume_path"),
        notes=args.get("notes"),
        job_url=args.get("job_url"),
        db_path=args.get("db_path"),
        workspace_root=args.get("workspace_root"),
    ),
    "career_ingest_jobs": lambda args: ingest_job_postings(
        source_path=args.get("source_path"),
        source_url=args.get("source_url"),
        raw_content=args.get("raw_content"),
        limit=int(args.get("limit", 20)),
        workspace_root=args.get("workspace_root"),
    ),
    "career_fetch_ats_jobs": lambda args: fetch_ats_jobs(
        provider=args["provider"],
        board_token=args["board_token"],
        query=args.get("query"),
        limit=int(args.get("limit", 20)),
        raw_payload=args.get("raw_payload"),
    ),
}


def create_fastmcp_server(*, local_stdio: bool = False) -> Any:
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations

    mcp = FastMCP("arthera-career")

    @mcp.tool(
        name="career_parse_resume",
        description="Parse a plain-text, Markdown, or DOCX resume into structured fields and detected skills.",
        annotations=ToolAnnotations(readOnlyHint=True, idempotentHint=True),
    )
    def career_parse_resume_tool(
        resume_text: str | None = None,
        resume_path: str | None = None,
    ) -> dict[str, Any]:
        return parse_resume(resume_text=resume_text, resume_path=resume_path)

    @mcp.tool(
        name="career_match_jd",
        description="Deterministically score resume alignment against a job description and list matched/missing skills.",
        annotations=ToolAnnotations(readOnlyHint=True, idempotentHint=True),
    )
    def career_match_jd_tool(
        jd_text: str,
        resume_text: str | None = None,
        resume_path: str | None = None,
        job_title: str | None = None,
        company: str | None = None,
    ) -> dict[str, Any]:
        return match_job_description(
            jd_text=jd_text,
            resume_text=resume_text,
            resume_path=resume_path,
            job_title=job_title,
            company=company,
        )

    if local_stdio:

        @mcp.tool(
            name=ROLE_REVIEW_TOOL,
            description=ROLE_REVIEW_DESCRIPTION,
            annotations=ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False),
        )
        def career_review_role_evidence_tool(
            posting_text: str, resume_text: str, requirements: list[dict[str, Any]],
        ) -> dict[str, Any]:
            return review_role_evidence(
                posting_text=posting_text, resume_text=resume_text, requirements=requirements,
            )

        @mcp.tool(
            name=ROLE_SHORTLIST_TOOL,
            description=ROLE_SHORTLIST_DESCRIPTION,
            annotations=ToolAnnotations(readOnlyHint=True, idempotentHint=True, openWorldHint=False),
        )
        def career_review_role_shortlist_tool(
            postings: list[dict[str, Any]], resume_text: str,
        ) -> dict[str, Any]:
            return review_role_shortlist(postings=postings, resume_text=resume_text)

    @mcp.tool(
        name="career_prepare_application_pack",
        description="Generate a tailored resume DOCX (from scratch or {{placeholder}} template) and cover letter DOCX inside the workspace.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False),
    )
    def career_prepare_application_pack_tool(
        output_dir: str,
        candidate_name: str,
        job_title: str,
        company: str,
        summary: str,
        tailored_bullets: list[str],
        skills: list[str] | None = None,
        cover_letter_body: str | None = None,
        template_path: str | None = None,
    ) -> dict[str, Any]:
        return prepare_application_pack(
            output_dir=output_dir,
            candidate_name=candidate_name,
            job_title=job_title,
            company=company,
            summary=summary,
            tailored_bullets=tailored_bullets,
            skills=skills,
            cover_letter_body=cover_letter_body,
            template_path=template_path,
        )

    @mcp.tool(
        name="career_track_application",
        description="Track job applications in local SQLite. For add, pass the posting job_url to make retries reuse its existing record.",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False),
    )
    def career_track_application_tool(
        action: str,
        company: str | None = None,
        job_title: str | None = None,
        status: str = "saved",
        application_id: int | None = None,
        match_score: float | None = None,
        resume_path: str | None = None,
        notes: str | None = None,
        job_url: str | None = None,
    ) -> dict[str, Any]:
        return track_application(
            action=action,
            company=company,
            job_title=job_title,
            status=status,
            application_id=application_id,
            match_score=match_score,
            resume_path=resume_path,
            notes=notes,
            job_url=job_url,
        )

    @mcp.tool(
        name="career_ingest_jobs",
        description="Ingest and normalize job postings from local RSS/Atom XML, JSON, or text feeds (and remote URLs when CAREER_NETWORK=1).",
        annotations=ToolAnnotations(readOnlyHint=True, idempotentHint=True),
    )
    def career_ingest_jobs_tool(
        source_path: str | None = None,
        source_url: str | None = None,
        raw_content: str | dict[str, Any] | list[Any] | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        return ingest_job_postings(
            source_path=source_path,
            source_url=source_url,
            raw_content=raw_content,
            limit=limit,
        )

    @mcp.tool(
        name="career_fetch_ats_jobs",
        description="Fetch and normalize public Greenhouse or Lever job boards (requires CAREER_NETWORK=1 for live HTTP).",
        annotations=ToolAnnotations(readOnlyHint=True, idempotentHint=True),
    )
    def career_fetch_ats_jobs_tool(
        provider: str,
        board_token: str,
        query: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        return fetch_ats_jobs(
            provider=provider,
            board_token=board_token,
            query=query,
            limit=limit,
        )

    return mcp


def handle_jsonrpc_message(payload: dict[str, Any]) -> dict[str, Any] | None:
    req_id = payload.get("id")
    method = payload.get("method")
    params = payload.get("params") or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "serverInfo": {"name": "arthera-career", "version": "0.1.0"},
                "capabilities": {"tools": {}},
            },
        }
    if method == "notifications/initialized":
        return None
    if method == "tools/list":
        tools = [
            {
                "name": name,
                "description": {
                    ROLE_REVIEW_TOOL: ROLE_REVIEW_DESCRIPTION,
                    ROLE_SHORTLIST_TOOL: ROLE_SHORTLIST_DESCRIPTION,
                }.get(name, name),
                "inputSchema": {"type": "object"},
            }
            for name in TOOL_DISPATCHERS
        ]
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": tools}}
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        fn = TOOL_DISPATCHERS.get(str(name))
        if fn is None:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Unknown tool: {name}"},
            }
        try:
            result = fn(args)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(result)}],
                    "isError": False,
                },
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": str(exc)}],
                    "isError": True,
                },
            }
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Method not found: {method}"},
    }


def _run_stdio_fallback() -> None:
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        resp = handle_jsonrpc_message(json.loads(raw))
        if resp is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Arthera Career Copilot MCP Server")
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http"],
        default="stdio",
    )
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8081)
    parser.add_argument("--auth-token", default=None)
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_arg_parser().parse_args(argv)
    if args.transport == "stdio":
        try:
            mcp = create_fastmcp_server(local_stdio=True)
            mcp.run(transport="stdio")
        except ImportError:
            _run_stdio_fallback()
        return

    token = args.auth_token or os.environ.get("CAREER_BEARER_TOKEN", "")
    if not _is_loopback_host(args.host) and not token:
        raise SystemExit(
            "Refusing to bind streamable-http on non-loopback host without --auth-token or CAREER_BEARER_TOKEN."
        )

    import uvicorn

    mcp = create_fastmcp_server()
    app = mcp.streamable_http_app()
    if token:
        app = _wrap_bearer_auth(app, token)
    uvicorn.run(app, host=args.host, port=args.port)


if __name__ == "__main__":
    main()

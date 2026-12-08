from __future__ import annotations

import json
import os
import re
import sqlite3
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

VALID_STATUSES = ("saved", "applied", "interviewing", "offer", "rejected")

KNOWN_SKILLS = (
    "python",
    "rust",
    "go",
    "golang",
    "typescript",
    "javascript",
    "react",
    "next.js",
    "fastapi",
    "django",
    "sql",
    "postgresql",
    "sqlite",
    "redis",
    "docker",
    "kubernetes",
    "aws",
    "gcp",
    "azure",
    "terraform",
    "mcp",
    "llm",
    "rag",
    "pytorch",
    "tensorflow",
    "graphql",
    "grpc",
    "ci/cd",
    "git",
    "linux",
    "microservices",
    "distributed systems",
)

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"(?:\+?\d[\d\s\-()]{7,}\d)")
_YEARS_RE = re.compile(r"(\d{1,2})\+?\s*(?:years?|yrs?)\s+(?:of\s+)?experience", re.IGNORECASE)


def get_workspace_root(workspace_root: str | Path | None = None) -> Path:
    raw = workspace_root or os.environ.get("CAREER_WORKSPACE") or os.getcwd()
    return Path(raw).expanduser().resolve()


def resolve_workspace_path(
    raw_path: str | Path,
    *,
    workspace_root: str | Path | None = None,
    must_exist: bool = False,
) -> Path:
    if not str(raw_path).strip():
        raise ValueError("Path must not be empty.")
    root = get_workspace_root(workspace_root)
    candidate = Path(raw_path).expanduser()
    if not candidate.is_absolute():
        candidate = root / candidate
    resolved = candidate.resolve()
    if not resolved.is_relative_to(root):
        raise PermissionError(f"Path '{resolved}' escapes workspace root '{root}'.")
    if must_exist and not resolved.exists():
        raise FileNotFoundError(f"Path does not exist: {resolved}")
    return resolved


def _load_text_or_docx(
    text: str | None = None,
    file_path: str | Path | None = None,
    *,
    workspace_root: str | Path | None = None,
) -> str:
    if text and text.strip():
        return text.strip()
    if not file_path:
        raise ValueError("Either text or file_path must be provided.")
    resolved = resolve_workspace_path(
        file_path, workspace_root=workspace_root, must_exist=True
    )
    if resolved.suffix.lower() == ".docx":
        from docx import Document

        doc = Document(str(resolved))
        parts = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                row_txt = " | ".join(c.text.strip() for c in row.cells if c.text.strip())
                if row_txt:
                    parts.append(row_txt)
        return "\n".join(parts)
    return resolved.read_text(encoding="utf-8", errors="replace").strip()


def _extract_skills(text: str) -> list[str]:
    lowered = text.lower()
    found: list[str] = []
    for skill in KNOWN_SKILLS:
        pattern = rf"(?<![a-z0-9]){re.escape(skill)}(?![a-z0-9])"
        if re.search(pattern, lowered):
            found.append(skill)
    return found


def parse_resume(
    *,
    resume_text: str | None = None,
    resume_path: str | Path | None = None,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Parse a resume (text/Markdown/DOCX) into structured fields and detected skills."""
    content = _load_text_or_docx(
        resume_text, resume_path, workspace_root=workspace_root
    )
    lines = [ln.strip() for ln in content.splitlines() if ln.strip()]
    candidate_name = lines[0].lstrip("#").strip() if lines else ""
    email_match = _EMAIL_RE.search(content)
    phone_match = _PHONE_RE.search(content)
    years_match = _YEARS_RE.search(content)
    skills = _extract_skills(content)

    sections: list[str] = []
    for ln in lines:
        cleaned = ln.lstrip("#").strip().rstrip(":")
        if cleaned.lower() in {
            "summary",
            "experience",
            "work experience",
            "education",
            "skills",
            "projects",
            "certifications",
        }:
            sections.append(cleaned)

    return {
        "ok": True,
        "candidate_name": candidate_name,
        "email": email_match.group(0) if email_match else None,
        "phone": phone_match.group(0).strip() if phone_match else None,
        "experience_years_hint": int(years_match.group(1)) if years_match else None,
        "skills": skills,
        "sections_detected": sections,
        "word_count": len(content.split()),
    }


def match_job_description(
    *,
    jd_text: str,
    resume_text: str | None = None,
    resume_path: str | Path | None = None,
    job_title: str | None = None,
    company: str | None = None,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Deterministically score resume alignment against a job description."""
    if not jd_text.strip():
        raise ValueError("jd_text must not be empty.")
    parsed = parse_resume(
        resume_text=resume_text,
        resume_path=resume_path,
        workspace_root=workspace_root,
    )
    resume_skills = set(parsed["skills"])
    jd_skills = _extract_skills(jd_text)

    if jd_skills:
        matched = [s for s in jd_skills if s in resume_skills]
        missing = [s for s in jd_skills if s not in resume_skills]
        skill_score = round((len(matched) / len(jd_skills)) * 100, 1)
    else:
        matched = sorted(resume_skills)
        missing = []
        resume_words = set(
            re.findall(
                r"[a-z0-9]{4,}",
                _load_text_or_docx(
                    resume_text, resume_path, workspace_root=workspace_root
                ).lower(),
            )
        )
        jd_words = set(re.findall(r"[a-z0-9]{4,}", jd_text.lower()))
        overlap = resume_words & jd_words
        skill_score = round((len(overlap) / max(len(jd_words), 1)) * 100, 1)

    jd_years_match = _YEARS_RE.search(jd_text)
    required_years = int(jd_years_match.group(1)) if jd_years_match else None
    candidate_years = parsed["experience_years_hint"]

    recommendations: list[str] = []
    if missing:
        recommendations.append(
            f"Highlight genuine experience with {', '.join(missing[:6])} if applicable; do not fabricate missing skills."
        )
    if required_years and candidate_years is not None and candidate_years < required_years:
        recommendations.append(
            f"JD asks for {required_years}+ years while resume hints {candidate_years} years; emphasize high-impact ownership and scope."
        )
    if not parsed["sections_detected"]:
        recommendations.append(
            "Add clear section headings (Summary, Experience, Skills, Education) for ATS parsers."
        )

    return {
        "ok": True,
        "job_title": job_title,
        "company": company,
        "match_score": skill_score,
        "jd_skills": jd_skills,
        "matched_skills": matched,
        "missing_skills": missing,
        "required_years_hint": required_years,
        "candidate_years_hint": candidate_years,
        "recommendations": recommendations,
    }


def _replace_docx_placeholders(doc: Any, replacements: dict[str, str]) -> int:
    count = 0
    for p in doc.paragraphs:
        updated = p.text
        local = 0
        for k, v in replacements.items():
            tok = "{{" + k + "}}"
            if tok in updated:
                local += updated.count(tok)
                updated = updated.replace(tok, str(v))
        if local > 0:
            count += local
            if p.runs:
                p.runs[0].text = updated
                for run in p.runs[1:]:
                    run.text = ""
            else:
                p.text = updated
    return count


def prepare_application_pack(
    *,
    output_dir: str | Path,
    candidate_name: str,
    job_title: str,
    company: str,
    summary: str,
    tailored_bullets: list[str],
    skills: list[str] | None = None,
    cover_letter_body: str | None = None,
    template_path: str | Path | None = None,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Generate tailored resume and cover letter DOCX deliverables inside the workspace."""
    from docx import Document
    from docx.shared import Pt, RGBColor

    out_dir = resolve_workspace_path(output_dir, workspace_root=workspace_root)
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "_", f"{company}_{job_title}".lower()).strip("_") or "role"

    resume_out = out_dir / f"resume_{slug}.docx"
    replaced = 0
    if template_path:
        tpl = resolve_workspace_path(
            template_path, workspace_root=workspace_root, must_exist=True
        )
        rdoc = Document(str(tpl))
        replaced = _replace_docx_placeholders(
            rdoc,
            {
                "candidate_name": candidate_name,
                "job_title": job_title,
                "company": company,
                "summary": summary,
                "skills": ", ".join(skills or []),
                "highlights": "\n".join(f"• {b}" for b in tailored_bullets),
            },
        )
    else:
        rdoc = Document()
        h = rdoc.add_heading(candidate_name, level=0)
        for run in h.runs:
            run.font.color.rgb = RGBColor(27, 54, 93)
        sub = rdoc.add_paragraph(f"Target Role: {job_title} — {company}")
        for run in sub.runs:
            run.font.size = Pt(11)
            run.font.color.rgb = RGBColor(71, 85, 105)

        rdoc.add_heading("Professional Summary", level=1)
        rdoc.add_paragraph(summary)

        if skills:
            rdoc.add_heading("Core Skills", level=1)
            rdoc.add_paragraph(", ".join(skills))

        rdoc.add_heading("Relevant Highlights", level=1)
        for bullet in tailored_bullets:
            rdoc.add_paragraph(str(bullet), style="List Bullet")
    rdoc.save(resume_out)

    cover_out = out_dir / f"cover_letter_{slug}.docx"
    cdoc = Document()
    cdoc.add_heading(candidate_name, level=0)
    cdoc.add_paragraph(f"Application for {job_title} at {company}")
    cdoc.add_paragraph(
        f"Date: {datetime.now(timezone.utc).strftime('%Y-%m-%d')}"
    )
    cdoc.add_paragraph("Dear Hiring Team,")
    cdoc.add_paragraph(
        cover_letter_body
        or f"I am excited to apply for the {job_title} role at {company}. {summary}"
    )
    for bullet in tailored_bullets[:3]:
        cdoc.add_paragraph(str(bullet), style="List Bullet")
    cdoc.add_paragraph(f"Sincerely,\n{candidate_name}")
    cdoc.save(cover_out)

    return {
        "ok": True,
        "resume_path": str(resume_out),
        "cover_letter_path": str(cover_out),
        "template_placeholders_replaced": replaced,
        "next_step": "Optionally inspect both DOCX files via arthera-doc-studio (doc_render_visual_qa).",
    }


def _get_db_path(db_path: str | Path | None, workspace_root: str | Path | None) -> Path:
    raw = db_path or os.environ.get("CAREER_DB_PATH") or ".arthera-career/applications.db"
    resolved = resolve_workspace_path(raw, workspace_root=workspace_root)
    resolved.parent.mkdir(parents=True, exist_ok=True)
    return resolved


def _open_db(db_file: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_file))
    conn.row_factory = sqlite3.Row
    try:
        # Serialize schema changes so two processes can safely open a legacy DB.
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS applications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    company TEXT NOT NULL,
                    job_title TEXT NOT NULL,
                    status TEXT NOT NULL,
                    match_score REAL,
                    resume_path TEXT,
                    notes TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    job_url TEXT
                )
                """
            )
            if not any(row["name"] == "job_url" for row in conn.execute("PRAGMA table_info(applications)")):
                conn.execute("ALTER TABLE applications ADD COLUMN job_url TEXT")
            conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS applications_job_url_idx ON applications(job_url)")
    except BaseException:
        conn.close()
        raise
    return conn


def track_application(
    *,
    action: str,
    company: str | None = None,
    job_title: str | None = None,
    status: str = "saved",
    application_id: int | None = None,
    match_score: float | None = None,
    resume_path: str | None = None,
    notes: str | None = None,
    job_url: str | None = None,
    db_path: str | Path | None = None,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Manage job application records in a local SQLite tracker."""
    if status not in VALID_STATUSES:
        raise ValueError(f"Invalid status '{status}'. Expected one of: {', '.join(VALID_STATUSES)}.")

    if action == "add" and (not company or not job_title):
        raise ValueError("company and job_title are required for action='add'.")
    posting_url = (job_url or "").strip() or None
    if posting_url is not None:
        if action != "add":
            raise ValueError("job_url is only accepted for action='add'.")
        parsed = urlsplit(posting_url)
        if parsed.scheme not in {"https", "http"} or not parsed.hostname or parsed.username is not None:
            raise ValueError("job_url must be an absolute HTTP(S) URL without credentials.")

    db_file = _get_db_path(db_path, workspace_root)
    now = datetime.now(timezone.utc).isoformat()
    conn = _open_db(db_file)
    try:
        if action == "add":
            with conn:
                cur = conn.execute(
                    """
                    INSERT INTO applications (
                        company, job_title, status, match_score, resume_path, notes,
                        created_at, updated_at, job_url
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(job_url) DO NOTHING
                    """,
                    (company, job_title, status, match_score, resume_path, notes, now, now, posting_url),
                )
                deduplicated = cur.rowcount == 0
                if deduplicated:
                    application_id = conn.execute(
                        "SELECT id FROM applications WHERE job_url = ?", (posting_url,)
                    ).fetchone()["id"]
                else:
                    application_id = cur.lastrowid
            return {
                "ok": True, "action": "add", "id": application_id,
                "db_path": str(db_file), "deduplicated": deduplicated,
            }

        if action == "update_status":
            if application_id is None:
                raise ValueError("application_id is required for action='update_status'.")
            cur = conn.execute(
                "UPDATE applications SET status = ?, notes = COALESCE(?, notes), updated_at = ? WHERE id = ?",
                (status, notes, now, application_id),
            )
            conn.commit()
            if cur.rowcount == 0:
                return {"ok": False, "error": f"Application id {application_id} not found."}
            return {"ok": True, "action": "update_status", "id": application_id, "status": status}

        if action == "list":
            rows = conn.execute(
                "SELECT * FROM applications ORDER BY updated_at DESC, id DESC"
            ).fetchall()
            return {
                "ok": True,
                "count": len(rows),
                "applications": [dict(r) for r in rows],
            }

        if action == "stats":
            rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM applications GROUP BY status"
            ).fetchall()
            counts = {r["status"]: r["cnt"] for r in rows}
            return {
                "ok": True,
                "total": sum(counts.values()),
                "by_status": counts,
            }

        raise ValueError("Unknown action. Expected one of: add, update_status, list, stats.")
    finally:
        conn.close()


def ingest_job_postings(
    *,
    source_path: str | Path | None = None,
    source_url: str | None = None,
    raw_content: str | dict[str, Any] | list[Any] | None = None,
    limit: int = 20,
    workspace_root: str | Path | None = None,
) -> dict[str, Any]:
    """Ingest and normalize job postings from RSS/Atom XML, JSON, or text feeds."""
    # FastMCP may pre-decode inline JSON before it invokes the tool.
    if isinstance(raw_content, (dict, list)):
        content = json.dumps(raw_content)
    else:
        content = (raw_content or "").strip()
    origin = "inline"

    if not content and source_path:
        resolved = resolve_workspace_path(
            source_path, workspace_root=workspace_root, must_exist=True
        )
        content = resolved.read_text(encoding="utf-8", errors="replace").strip()
        origin = str(resolved)
    elif not content and source_url:
        if os.environ.get("CAREER_NETWORK", "0") != "1":
            return {
                "ok": False,
                "error": "network_disabled",
                "message": "Set CAREER_NETWORK=1 to fetch remote job feeds, or pass a local source_path / raw_content.",
            }
        if not source_url.startswith(("http://", "https://")):
            raise ValueError("source_url must start with http:// or https://.")
        with urllib.request.urlopen(source_url, timeout=15) as resp:  # noqa: S310
            content = resp.read().decode("utf-8", errors="replace").strip()
        origin = source_url

    if not content:
        raise ValueError("Provide raw_content, source_path, or source_url.")

    jobs: list[dict[str, Any]] = []
    max_items = max(1, min(int(limit), 100))

    if content.startswith("[") or content.startswith("{"):
        parsed = json.loads(content)
        if isinstance(parsed, list):
            items = parsed
        elif "jobs" in parsed:
            items = parsed["jobs"]
        elif "items" in parsed:
            items = parsed["items"]
        else:
            items = [parsed]
        if not isinstance(items, list):
            raise ValueError("JSON feed 'jobs' or 'items' must be an array.")
        for item in items:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            desc = str(item.get("description") or item.get("summary") or "")
            jobs.append(
                {
                    "title": title,
                    "company": str(item.get("company") or "").strip(),
                    "location": str(item.get("location") or "").strip(),
                    "url": str(item.get("url") or item.get("link") or "").strip(),
                    "skills": _extract_skills(f"{title}\n{desc}"),
                    "summary": desc[:400],
                }
            )
            if len(jobs) >= max_items:
                break
    elif content.startswith("<") and ("<html" in content[:400].lower() or "<a " in content.lower()) and "<rss" not in content[:400].lower() and "<feed" not in content[:400].lower():
        seen_urls: set[str] = set()
        link_re = re.compile(
            r'<a\b[^>]*href=["\'](https?://[^"\']+)["\'][^>]*>(.*?)</a>',
            re.IGNORECASE | re.DOTALL,
        )
        for m in link_re.finditer(content):
            url = m.group(1).strip()
            title = " ".join(re.sub(r"<[^>]+>", " ", m.group(2)).split()).strip()
            if not title or len(title) < 4 or url in seen_urls:
                continue
            if any(skip in title.lower() for skip in ("unsubscribe", "privacy", "manage alerts", "view all", "help")):
                continue
            seen_urls.add(url)
            window = re.sub(r"<[^>]+>", " ", content[m.end() : m.end() + 260])
            snippet = " ".join(window.split())[:300]
            jobs.append(
                {
                    "title": title[:160],
                    "company": "",
                    "location": "",
                    "url": url,
                    "skills": _extract_skills(f"{title}\n{snippet}"),
                    "summary": snippet,
                }
            )
            if len(jobs) >= max_items:
                break
    elif content.startswith("<"):
        root = ET.fromstring(content)
        entries = root.findall(".//item") or root.findall(".//{http://www.w3.org/2005/Atom}entry")
        for entry in entries[:max_items]:
            def _child(tag: str) -> str:
                el = entry.find(tag)
                if el is None:
                    el = entry.find(f"{{http://www.w3.org/2005/Atom}}{tag}")
                return (el.text or "").strip() if el is not None and el.text else ""

            title = _child("title")
            desc = re.sub(r"<[^>]+>", " ", _child("description") or _child("summary") or _child("content"))
            atom = "{http://www.w3.org/2005/Atom}"
            links = entry.findall("link") + entry.findall(f"{atom}link")
            link = ""
            for candidate in links:
                if candidate.get("rel", "alternate") != "alternate":
                    continue
                link = (candidate.get("href") or candidate.text or "").strip()
                if link:
                    break
            company = (
                (entry.findtext(f"{atom}author/{atom}name") or "").strip()
                or _child("author")
                or _child("company")
            )
            jobs.append(
                {
                    "title": title,
                    "company": company,
                    "location": "",
                    "url": link,
                    "skills": _extract_skills(f"{title}\n{desc}"),
                    "summary": " ".join(desc.split())[:400],
                }
            )
    else:
        jobs.append(
            {
                "title": content.splitlines()[0].strip()[:120],
                "company": "",
                "location": "",
                "url": "",
                "skills": _extract_skills(content),
                "summary": " ".join(content.split())[:400],
            }
        )

    return {
        "ok": True,
        "origin": origin,
        "count": len(jobs),
        "jobs": jobs,
    }


def fetch_ats_jobs(
    *,
    provider: str,
    board_token: str,
    query: str | None = None,
    limit: int = 20,
    raw_payload: str | None = None,
) -> dict[str, Any]:
    """Fetch and normalize public ATS job boards (Greenhouse, Lever, or Ashby)."""
    prov = provider.strip().lower()
    if prov not in {"greenhouse", "lever", "ashby"}:
        raise ValueError("provider must be 'greenhouse', 'lever', or 'ashby'.")
    token = re.sub(r"[^A-Za-z0-9._-]", "", board_token.strip())
    if not token:
        raise ValueError("board_token must not be empty.")

    if prov == "greenhouse":
        endpoint = f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true"
    elif prov == "lever":
        endpoint = f"https://api.lever.co/v0/postings/{token}?mode=json"
    else:
        endpoint = f"https://api.ashbyhq.com/posting-api/job-board/{token}"

    payload_text = (raw_payload or "").strip()
    if not payload_text:
        if os.environ.get("CAREER_NETWORK", "0") != "1":
            return {
                "ok": False,
                "error": "network_disabled",
                "provider": prov,
                "endpoint": endpoint,
                "message": "Set CAREER_NETWORK=1 to query live Greenhouse/Lever/Ashby boards, or pass raw_payload.",
            }
        with urllib.request.urlopen(endpoint, timeout=15) as resp:  # noqa: S310
            payload_text = resp.read().decode("utf-8", errors="replace").strip()

    parsed = json.loads(payload_text)
    if prov == "greenhouse":
        raw_items = parsed.get("jobs", [])
    elif prov == "ashby":
        raw_items = parsed.get("jobs", [])
    else:
        raw_items = parsed
    if not isinstance(raw_items, list):
        raw_items = []

    q_lc = (query or "").strip().lower()
    max_items = max(1, min(int(limit), 100))
    jobs: list[dict[str, Any]] = []

    for item in raw_items:
        if not isinstance(item, dict):
            continue
        if prov == "greenhouse":
            title = str(item.get("title") or "").strip()
            loc_obj = item.get("location") or {}
            location = str(loc_obj.get("name") or "").strip() if isinstance(loc_obj, dict) else ""
            url = str(item.get("absolute_url") or "").strip()
            body = re.sub(r"<[^>]+>", " ", str(item.get("content") or ""))
        elif prov == "ashby":
            title = str(item.get("title") or "").strip()
            location = str(item.get("location") or "").strip()
            url = str(item.get("jobUrl") or item.get("applyUrl") or "").strip()
            body = re.sub(
                r"<[^>]+>",
                " ",
                str(item.get("descriptionPlain") or item.get("descriptionHtml") or ""),
            )
        else:
            title = str(item.get("text") or "").strip()
            cats = item.get("categories") or {}
            location = str(cats.get("location") or "").strip() if isinstance(cats, dict) else ""
            url = str(item.get("hostedUrl") or "").strip()
            body = re.sub(r"<[^>]+>", " ", str(item.get("descriptionPlain") or item.get("description") or ""))

        searchable = f"{title}\n{location}\n{body}".lower()
        if q_lc and q_lc not in searchable:
            continue
        jobs.append(
            {
                "title": title,
                "company": token,
                "location": location,
                "url": url,
                "skills": _extract_skills(f"{title}\n{body}"),
                "summary": " ".join(body.split())[:400],
            }
        )
        if len(jobs) >= max_items:
            break

    return {
        "ok": True,
        "provider": prov,
        "board_token": token,
        "endpoint": endpoint,
        "count": len(jobs),
        "jobs": jobs,
    }

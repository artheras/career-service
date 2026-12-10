# Arthera Career Copilot (`career-service`)

Standalone Career Copilot MCP server for **honest resume parsing**, **deterministic JD matching**, **tailored DOCX application pack generation**, **job feed ingestion**, and **SQLite application tracking**.

Designed to work seamlessly alongside [`artheras/arthera-doc-studio`](https://github.com/artheras/arthera-doc-studio) (for LibreOffice + Poppler visual layout QA of generated resumes) and `aria-code` / Claude / ChatGPT:

```mermaid
flowchart LR
    A[Ingest Job Feeds<br/>RSS / JSON / Text] --> B[Parse Resume &<br/>Match JD]
    B --> C[Generate Tailored<br/>Resume & Cover Letter DOCX]
    C --> D[Visual QA via<br/>arthera-doc-studio]
    D --> E[Track Applications<br/>SQLite Lifecycle]
```

---

## MCP Tools Reference

Inline JSON feeds can be sent as text, objects, or arrays. Empty JSON job
arrays return no jobs. The JSON ingest limit counts valid
postings rather than raw feed rows; entries without a title are skipped. For
Atom feeds the job link is the alternate link, not the feed's self link.


| Tool | Purpose | Key Inputs | Security / Offline Behavior |
| :--- | :--- | :--- | :--- |
| `career_ingest_jobs` | Parse RSS/Atom XML, JSON, or text job postings into normalized records + extracted skills | `source_path`, `source_url`, `raw_content`, `limit` | Remote URLs disabled unless `CAREER_NETWORK=1` |
| `career_parse_resume` | Parse plain-text, Markdown, or `.docx` resumes into structured fields & skills | `resume_text`, `resume_path` | File paths confined to `CAREER_WORKSPACE` |
| `career_match_jd` | Deterministically score resume-to-JD skill overlap & surface honest gap advice | `jd_text`, `resume_text` / `resume_path`, `job_title`, `company` | Pure local computation (`readOnlyHint`) |
| `career_prepare_application_pack` | Generate `resume_*.docx` (from scratch or `{{placeholder}}` template) and `cover_letter_*.docx` | `output_dir`, `candidate_name`, `job_title`, `company`, `summary`, `tailored_bullets` | Output paths confined to `CAREER_WORKSPACE` |
| `career_track_application` | Track job applications (`saved`, `applied`, `interviewing`, `offer`, `rejected`) in SQLite | `action` (`add`/`update_status`/`list`/`stats`), `company`, `job_title`, `status` | Stored at `CAREER_DB_PATH` inside workspace |

---

## Compare a role with resume evidence locally

Use the local stdio tool `career_review_role_evidence` to prepare a manual
application review. Paste only selected text you are comfortable passing to
your MCP client, then reference the exact lines (1-based, including blank
lines). Example input:

```json
{
  "posting_text": "Data analyst\nRequired: Automate weekly reports\nPreferred: Warehouse logistics",
  "resume_text": "Built weekly reports in Python for a student project.",
  "requirements": [
    {"posting_line": 2, "kind": "required", "resume_lines": [1]},
    {"posting_line": 3, "kind": "preferred"}
  ]
}
```

The first item returns the citation for you to verify, not a finding that the
requirement is met. The second returns `no_evidence_selected`, not an
eligibility judgment. Review the original span before adapting a resume;
nothing is written, published, scored, or submitted. The result includes
fingerprints of both texts. The tool is not exposed over streamable HTTP.
No model or provider is called by the service; use a local MCP client with a
local model if your sources must stay on-device.

To review a shortlist rather than one role, use `career_review_role_shortlist`
over local stdio. Pass one `resume_text` and a `postings` array of
2–5 objects. Every posting has a `label`, `posting_text` and an optional
`requirements` array using the same line-reference fields as above.
The result preserves your input order and keeps each posting's selected
evidence separate. Omit requirements (or pass `[]`) for a role you haven't
reviewed yet; this is distinct from selecting a requirement but citing no
resume evidence. There are no scores, rankings, or applications sent.

### Print a reusable application-preparation checklist

From a local checkout with the package installed, run:

```sh
arthera-career-prep examples/application-prep.json
```

One manifest keeps a single resume and your selected requirements for 2–5
postings. One run prints a Markdown checklist with exact posting and resume
quotes, line numbers, and source fingerprints. Reuse the manifest instead of
rebuilding each checklist when you update evidence. The synthetic example
has two reviewed roles and one unreviewed role; one reviewed requirement has
no evidence selected, and nothing ranks those roles or judges eligibility.
The command reads only the specified UTF-8 JSON inside `CAREER_WORKSPACE`
(default: current directory), and prints to stdout without creating or
overwriting a report. The output contains selected resume excerpts: review
it before sharing.

## Save a posting from an imported feed

Pass the posting's public URL from `career_ingest_jobs` or
`career_fetch_ats_jobs` into `career_track_application`:

```json
{
  "action": "add",
  "company": "Example Lab",
  "job_title": "Research Engineer",
  "job_url": "https://example.com/jobs/51"
}
```

Re-saving the same URL returns the existing application ID with
`deduplicated: true`; it does not reset its status, score, or notes. Use that
ID with `action: "update_status"` when the application advances. URLs are
matched exactly after trimming surrounding whitespace, and are stored locally,
not fetched. Entries without a URL keep their prior behavior, and existing
tracker databases are upgraded without changing stored applications.

## Client Setup

### 1. Local `stdio` (Claude Desktop, Claude Code, Codex CLI, `aria-code`)

```bash
pip install -e .
```

```json
{
  "mcpServers": {
    "arthera-career": {
      "command": "arthera-career",
      "args": ["--transport", "stdio"],
      "env": {
        "CAREER_WORKSPACE": "/path/to/your/workspace"
      }
    }
  }
}
```

> **Note for `aria-code` users**: Cloning this repository alongside `aria-code` as `../career-service` (with a `.venv`) enables automatic MCP discovery by `aria-native`.

### 2. Remote `streamable-http` (ChatGPT Connectors / Cloud Run)

Non-loopback binds (`0.0.0.0`, etc.) **refuse to start** unless `--auth-token` or `CAREER_BEARER_TOKEN` is set:

```bash
CAREER_BEARER_TOKEN="replace-with-strong-secret" \
CAREER_WORKSPACE="/workspace" \
arthera-career --transport streamable-http --host 0.0.0.0 --port 8081
```

---

## Environment & Security Model

| Variable | Default | Behavior |
| :--- | :--- | :--- |
| `CAREER_WORKSPACE` | Current working directory | Confines all resume, template, feed, and output paths (`PermissionError` on traversal). |
| `CAREER_DB_PATH` | `.arthera-career/applications.db` | SQLite application tracker path (also confined to `CAREER_WORKSPACE`). |
| `CAREER_NETWORK` | `0` | Set to `1` to allow `career_ingest_jobs` to fetch remote `http(s)://` feeds. |
| `CAREER_BEARER_TOKEN` | Unset | Required for non-loopback `streamable-http`; validated with `hmac.compare_digest`. |

---

## Development

```bash
pip install -e ".[dev]"
pytest -q
```

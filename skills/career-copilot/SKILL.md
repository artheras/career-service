---
name: career-copilot
description: Honest, structured job-search workflow using arthera-career, arthera-doc-studio, and aria-computer-use.
---

# Career Copilot Workflow

1. **Parse & Ground**: Call `career_parse_resume` on the user's actual resume. Never invent skills, titles, metrics, or employment dates.
2. **Match & Gap Analysis**: Call `career_match_jd` against the target job description to identify matched skills, genuine gaps, and honest framing improvements.
3. **Generate Application Pack**: Call `career_prepare_application_pack` to create tailored `resume_*.docx` and `cover_letter_*.docx` files.
4. **Visual QA (if `arthera-doc-studio` is connected)**: Call `doc_render_visual_qa` on the generated `.docx` files to verify page layout and zero clipping before sharing with the user.
5. **Track & Follow Up**: Record the target role in `career_track_application` (`add` / `update_status` / `stats`). Pass the posting’s public `job_url` when first saving a role so repeated imports reuse the record. Use the returned ID to update status explicitly, and require explicit user confirmation before any browser submission via `aria-computer-use`.

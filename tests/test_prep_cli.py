import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from arthera_career.prep_cli import MAX_MANIFEST_BYTES


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "application-prep.json"


@pytest.fixture
def workspace(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    shutil.copyfile(EXAMPLE, root / "shortlist.json")
    return root


def run(workspace, manifest="shortlist.json"):
    console = shutil.which("arthera-career-prep", path=str(Path(sys.executable).parent))
    assert console, "Install the career package before testing the CLI."
    return subprocess.run(
        [console, manifest], cwd=workspace, capture_output=True, encoding="utf-8", timeout=15,
        env={**os.environ, "CAREER_WORKSPACE": str(workspace), "PYTHONIOENCODING": "cp1252"},
    )


def test_installed_console_prints_reusable_checklist_without_creating_files(workspace):
    first = run(workspace)
    assert first.returncode == 0, first.stderr
    assert first.stdout == run(workspace).stdout
    text = first.stdout
    assert text.count("## Role ") == 3
    assert text.count("Resume SHA-256: ") == 1
    assert text.count("Posting SHA-256: ") == 3
    assert "Posting line 2:" in text and "Resume line 2:" in text and "Resume line 3:" in text
    assert "Automated weekly reports in Python for a student project." in text
    assert "No evidence selected" in text and "Not reviewed" in text
    assert "Synthetic applicant" not in text and "Prepare a project handover." not in text
    assert sorted(p.name for p in workspace.iterdir()) == ["shortlist.json"]


def test_markup_and_embedded_fence_are_literal_and_unicode_survives(workspace):
    source = workspace / "shortlist.json"
    payload = json.loads(source.read_text(encoding="utf-8"))
    payload["postings"][0]["label"] = "标签\n~~~\n# [unsafe](https://example.test)"
    payload["resume_text"] = "Name\n<img src=https://example.test/x> 学习 Python。\nThird"
    source.write_text(json.dumps(payload), encoding="utf-8")
    result = run(workspace)
    assert result.returncode == 0, result.stderr
    assert "~~~~text\n标签\n~~~\n# [unsafe](https://example.test)\n~~~~" in result.stdout
    assert "~~~text\n<img src=https://example.test/x> 学习 Python。\n~~~" in result.stdout


@pytest.mark.parametrize("content, error", [
    (b'{"postings": [], "resume_text": "A", "resume_text": "B"}', "duplicate JSON field"),
    (b'{"postings": [], "resume_path": "../resume.txt"}', "only resume_text and postings"),
    (b"\xff", "UTF-8"),
    (b" " * (MAX_MANIFEST_BYTES + 1), "512 KiB"),
])
def test_rejects_invalid_manifest_without_partial_report(workspace, content, error):
    (workspace / "shortlist.json").write_bytes(content)
    result = run(workspace)
    assert result.returncode == 2
    assert result.stdout == "" and error in result.stderr


def test_refuses_manifest_outside_workspace(workspace):
    outside = workspace.parent / "private.json"
    shutil.copyfile(EXAMPLE, outside)
    result = run(workspace, "../private.json")
    assert result.returncode == 2 and result.stdout == ""
    assert "inside the current workspace" in result.stderr

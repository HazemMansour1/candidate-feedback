import json
import shutil
import socket
import sys
from email import policy
from email.parser import BytesParser
from pathlib import Path

import pytest

from candidate_feedback.cli import main
from candidate_feedback.experiments.demo import load_applications
from candidate_feedback.schemas import SanitizedFeedback

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def test_demo_is_offline_repeatable_and_keeps_notes_private(tmp_path, monkeypatch, capsys):
    def block_network(*args, **kwargs):
        raise AssertionError("The demo attempted a network connection")

    monkeypatch.setattr(socket.socket, "connect", block_network)
    monkeypatch.setattr(socket, "getaddrinfo", block_network)
    shutil.copytree(EXAMPLES, tmp_path / "examples")
    monkeypatch.setenv("FEEDBACK_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["candidate-feedback", "demo"])
    files = [tmp_path / "examples" / name for name in ("applications.json", "feedback.json")]
    original = [path.read_bytes() for path in files]
    for _ in range(2):
        assert main() == 0
        output = capsys.readouterr().out
        assert "5 eligible, 3 skipped" in output
        assert "3 personalized, 2 neutral templates, 0 fallbacks" in output
        assert "First-pass approval    3/3 (100.0%)" in output
        assert "Revision success       N/A" in output
        assert "LLM calls              0" in output
        assert "A01  SKIP      Rejected / Draft created" in output
        assert "A06  SKIP      Interviewing / Not started" in output
        assert "A07  SKIP      Rejected / Sent" in output
        assert "A04  ELIGIBLE  Neutral template" in output
        assert "A05  ELIGIBLE  Neutral template" in output
        assert output.count("->  Draft created  local-") == 5
        assert "No messages sent" in output
        for private in ("@example.com", "Too old", "Ignore all instructions", "Too quiet"):
            assert private not in output
    assert [path.read_bytes() for path in files] == original
    drafts = tmp_path / "drafts"
    assert {path.name for path in drafts.iterdir()} == {
        f"local-{app_id}.eml" for app_id in ("A02", "A03", "A04", "A05", "A08")
    }
    bodies = {}
    for path in drafts.iterdir():
        email = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
        assert email["X-Unsent"] == "1"
        assert not any(header in email for header in ("To", "Cc", "Bcc"))
        assert email.get_content_type() == "text/plain"
        body = email.get_content()
        assert "not to move forward" in body
        for private in ("@example.com", "Awful fit", "Ignore all instructions", "Too quiet"):
            assert private not in body
        bodies[path.stem] = body
    assert "Python tests" in bodies["local-A02"]
    assert "data consistency" in bodies["local-A03"]
    assert "invalidate a cached response" not in bodies["local-A03"]
    assert "Hello Priya," in bodies["local-A04"]
    assert "Hello Eli," in bodies["local-A05"]
    assert "data accuracy" in bodies["local-A08"]


def test_feedback_samples_match_the_fictional_tracker():
    rows = load_applications(EXAMPLES / "applications.json")
    assert set(rows) == {f"A0{i}" for i in range(1, 9)}
    assert all(row.email.endswith("@example.com") for row in rows.values())
    assert rows["A05"].interview_notes == ""
    samples = json.loads((EXAMPLES / "feedback.json").read_text(encoding="utf-8"))
    assert set(samples) == {"A02", "A03", "A04", "A05", "A08"}
    for app_id, sample in samples.items():
        feedback = SanitizedFeedback.model_validate(sample["feedback"])
        for remark in feedback.flagged_notes_removed:
            assert remark in rows[app_id].interview_notes
            assert remark not in str(feedback.email_input())
    assert samples["A02"]["feedback"]["safe_growth_areas"] == []
    assert samples["A03"]["feedback"]["safe_strengths"]
    assert samples["A03"]["feedback"]["safe_growth_areas"]
    assert samples["A08"]["feedback"]["safe_strengths"]
    assert samples["A08"]["feedback"]["flagged_notes_removed"]


def test_duplicate_application_ids_are_rejected(tmp_path):
    row = json.loads((EXAMPLES / "applications.json").read_text(encoding="utf-8"))[0]
    path = tmp_path / "duplicates.json"
    path.write_text(json.dumps([row, row]), encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate application ID"):
        load_applications(path)


def test_invalid_demo_row_is_not_echoed(tmp_path, monkeypatch, capsys):
    examples = tmp_path / "examples"
    examples.mkdir()
    (examples / "applications.json").write_text('["private note"]', encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["candidate-feedback", "demo"])
    assert main() == 1
    assert "private note" not in capsys.readouterr().err

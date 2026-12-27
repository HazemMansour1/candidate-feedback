"""Keep the test suite independent of local credentials and runtime files."""

import os

import pytest


@pytest.fixture(autouse=True)
def isolated_environment(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    for key in list(os.environ):
        if key.startswith("FEEDBACK_") or key == "GEMINI_API_KEY":
            monkeypatch.delenv(key)

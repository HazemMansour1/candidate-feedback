import json
from pathlib import Path

import pytest

from candidate_feedback.experiments.samples import load_applications

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


def test_duplicate_application_ids_are_rejected(tmp_path):
    row = json.loads((EXAMPLES / "applications.json").read_text(encoding="utf-8"))[0]
    path = tmp_path / "duplicates.json"
    path.write_text(json.dumps([row, row]), encoding="utf-8")
    with pytest.raises(ValueError, match="Duplicate application ID"):
        load_applications(path)

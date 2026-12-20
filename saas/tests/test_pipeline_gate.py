"""Temporary D4 demo. This test is intentionally wrong and must never be merged."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import app as notes  # noqa: E402


def test_d4_pipeline_rejects_wrong_team_slug():
    # Notes uses hyphens. Expect an underscore to demonstrate a failing CI check.
    assert notes.slugify("Cloud Team") == "cloud_team"

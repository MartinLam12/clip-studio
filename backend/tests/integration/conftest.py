import json
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
FIXTURE_SCRIPT = REPO / "scripts" / "make_fixtures.sh"

HAVE_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


@pytest.fixture(scope="session")
def fixtures(tmp_path_factory) -> tuple[Path, dict]:
    """Generate the W1-F1 fixtures once per test session."""
    if not HAVE_FFMPEG:
        pytest.skip("ffmpeg/ffprobe not installed")
    out = tmp_path_factory.mktemp("fixtures")
    res = subprocess.run(["bash", str(FIXTURE_SCRIPT), str(out)], timeout=600, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    return out, json.loads((out / "fixtures.json").read_text())

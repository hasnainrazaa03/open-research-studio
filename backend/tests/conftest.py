import os
import sys
import tempfile
from pathlib import Path

# Isolated data directory and no sample seeding for every test session (set before the app is imported).
_TMP = tempfile.mkdtemp(prefix="ors-test-")
os.environ["ORS_DATA_DIR"] = _TMP
os.environ["ORS_SEED_SAMPLES"] = "false"
os.environ["ORS_LLM_PROVIDER"] = "mock"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

ASSETS = Path(__file__).resolve().parents[1] / "app" / "samples" / "assets"


@pytest.fixture(scope="session")
def assets() -> Path:
    return ASSETS


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    # A browser on this computer: the app answers only local requests unless it has a password (app/access.py).
    with TestClient(app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)) as c:
        yield c

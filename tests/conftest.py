import os
import sys
from pathlib import Path

import pytest

# Make the app importable however pytest is started.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Keep tests independent of the deployment .env (load_dotenv never overrides
# variables that are already set).
os.environ["LLMREADER_URL_PREFIX"] = ""
os.environ.setdefault("LLMREADER_PASSWORD", "test-password")
os.environ.setdefault("LLMREADER_SECRET_KEY", "test-secret-key")
os.environ["LLMREADER_COVER_LOOKUP"] = "0"  # no network


@pytest.fixture(autouse=True)
def isolated_user_data(monkeypatch, tmp_path):
    """Never read or write the library in the working directory, whatever a test requests."""
    import server

    monkeypatch.setattr(server, "HIGHLIGHTS_FILE", str(tmp_path / "highlights.json"))
    monkeypatch.setattr(server, "PROGRESS_FILE", str(tmp_path / "reading_progress.json"))

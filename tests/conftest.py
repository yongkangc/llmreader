import os
import sys
from pathlib import Path

# Make the app importable however pytest is started.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Keep tests independent of the deployment .env (load_dotenv never overrides
# variables that are already set).
os.environ["LLMREADER_URL_PREFIX"] = ""
os.environ.setdefault("LLMREADER_PASSWORD", "test-password")
os.environ.setdefault("LLMREADER_SECRET_KEY", "test-secret-key")
os.environ["LLMREADER_COVER_LOOKUP"] = "0"  # no network

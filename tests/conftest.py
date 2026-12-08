"""Test configuration: an isolated data directory, no LLM, no network.

SOCMINT_DATA_DIR must be set before `socmint.config` is imported (settings are read at import).
"""
import os
import tempfile

os.environ["SOCMINT_DATA_DIR"] = tempfile.mkdtemp(prefix="socmint_test_")
os.environ["NEWS_CORROBORATION"] = "off"   # tests never query Google News / Bing News / GDELT
os.environ["NVIDIA_API_KEY"] = ""          # no real key: tests never call NVIDIA
os.environ["READ_ARTICLES"] = "false"        # tests never fetch news articles

import pytest  # noqa: E402


@pytest.fixture(scope="session")
def demo_investigation():
    """Synthetic demo, analysed deterministically (reproducible, offline)."""
    from socmint import investigations, pipeline
    from socmint.db import connect, one

    inv = investigations.create_demo(use_llm=False)
    pipeline._run(inv, True)
    row = one(connect(), "SELECT status, error FROM investigations WHERE id=?", (inv,))
    assert row["status"] == "completed", row["error"]
    return inv

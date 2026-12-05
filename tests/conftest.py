import pytest


@pytest.fixture(autouse=True)
def _offline_model(monkeypatch):
    """Tests never call a live model: replay recorded responses and do not sleep between retries."""
    monkeypatch.setenv("MODEL_MODE", "replay")
    monkeypatch.setenv("RECOGNITION_BACKOFF_S", "0")

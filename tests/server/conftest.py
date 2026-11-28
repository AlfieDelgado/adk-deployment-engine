"""Shared fixtures for the xolo.server runtime tests.

Needs google-adk[gcp,a2a] (installed with the server extra). Run from the engine
root: `uv run pytest -q`.
"""

import pytest
from google.adk.sessions.vertex_ai_session_service import VertexAiSessionService

from xolo.server import sessions, telemetry

URI = "agentengine://projects/my-project/locations/us-central1/reasoningEngines/123456"
ENV_VARS = (
    "SESSION_TTL_DAYS",
    "AGENT_ENGINE_ID",
    "GOOGLE_GENAI_USE_ENTERPRISE",
    "GOOGLE_GENAI_USE_VERTEXAI",
    "GOOGLE_CLOUD_PROJECT",
    "GOOGLE_CLOUD_LOCATION",
    "GOOGLE_CLOUD_LOCATION_DEPLOY",
    "ARTIFACT_BUCKET",
    "OTEL_TO_CLOUD",
    "K_SERVICE",
    "A2A_TASK_STORE_URI",
    telemetry.CONTENT_IN_SPANS_VAR,
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def restore_session_services():
    """Puts xolo.server's retrying factory back after a test that replaced it in ADK's registry."""
    yield
    sessions.register_session_services()


@pytest.fixture
def created(monkeypatch):
    """Keyword arguments each create_session call passes to ADK's service."""
    calls = []

    async def record(self, **kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(VertexAiSessionService, "create_session", record)
    return calls

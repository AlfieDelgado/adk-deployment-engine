"""Session and artifact services for deployed ADK apps.

Agent Engine sessions use `AgentEngineSessionService`: its API client retries transient
errors (408, 429, 5xx), and, when `SESSION_TTL_DAYS` is set, new sessions expire that many
days after creation. `register_session_services()` makes ADK's "agentengine" scheme
build it, so `get_fast_api_app` and any `Runner` built from the service registry use it.

Environment:
- `GOOGLE_GENAI_USE_ENTERPRISE` (or the legacy `GOOGLE_GENAI_USE_VERTEXAI`) and
- `AGENT_ENGINE_ID`: Agent Engine sessions; otherwise SQLite.
- `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION_DEPLOY` (or `GOOGLE_CLOUD_LOCATION`).
- `SESSION_TTL_DAYS`: optional, a positive whole number of days.
- `ARTIFACT_BUCKET`: optional GCS bucket for artifacts.

Retry trade-offs. Each session call is tried up to 5 times, sleeping about 1, 2, 4 and 8 seconds
between attempts (plus up to 1 second of jitter each, google-genai's defaults), so a call that keeps
failing stalls for up to 19 seconds before its error surfaces: check that the service's request
timeout (`--timeout`) leaves room for it. `sessions.create` and `sessions.events.append` are POSTs
that are retried too: when the server applied the write but the response was lost (500, 502), the
retry can leave an orphan session or a duplicate event. Set `SESSION_TTL_DAYS` so orphan sessions
expire.

URIs. `agentengine://projects/P/locations/L/reasoningEngines/ID` is the form `session_service_uri()`
builds. The short `agentengine://ID` is accepted too, as in ADK: it takes the project and location from
the environment and needs `agents_dir`, so ADK can load the agent's `.env`.
"""

import logging
import os
import re
from typing import Any

from google.adk.cli.service_registry import get_service_registry
from google.adk.sessions.vertex_ai_session_service import VertexAiSessionService
from google.genai import types

from . import env

logger = logging.getLogger(__name__)

SESSION_RETRY_OPTIONS = types.HttpRetryOptions(
    attempts=5,
    http_status_codes=[408, 429, 500, 502, 503, 504],
)
AGENT_ENGINE_URI_PATTERN = re.compile(
    r"^agentengine://projects/([^/]+)/locations/([^/]+)/reasoningEngines/([^/]+)$"
)
SQLITE_SESSION_URI = "sqlite:///./sessions.db"
EXPIRY_KEYS = ("ttl", "expire_time", "expireTime")


def session_ttl() -> str | None:
    """`SESSION_TTL_DAYS`, as an Agent Engine TTL (e.g. "2592000s"), or None when unset."""
    raw = os.getenv("SESSION_TTL_DAYS", "").strip()
    if not raw:
        return None
    if not raw.isdecimal() or int(raw) < 1:
        raise ValueError(f"SESSION_TTL_DAYS must be a positive whole number of days, got {raw!r}")
    return f"{int(raw) * 24 * 60 * 60}s"


class AgentEngineSessionService(VertexAiSessionService):
    """VertexAiSessionService whose API client retries transient errors.

    With `ttl` set, new sessions expire `ttl` after creation unless the caller sets
    `ttl` or `expire_time`.
    """

    def __init__(self, *args: Any, ttl: str | None = None, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self.ttl = ttl

    def _api_client_http_options_override(self) -> types.HttpOptions:
        return types.HttpOptions(retry_options=SESSION_RETRY_OPTIONS)

    async def create_session(self, *, app_name, user_id, state=None, session_id=None, **kwargs):
        if self.ttl and not any(kwargs.get(key) is not None for key in EXPIRY_KEYS):
            kwargs["ttl"] = self.ttl
        return await super().create_session(
            app_name=app_name, user_id=user_id, state=state, session_id=session_id, **kwargs
        )


def agentengine_session_factory(uri: str, **kwargs: Any) -> AgentEngineSessionService:
    """Service registry factory for `agentengine://projects/P/locations/L/reasoningEngines/ID`.

    Also takes the short `agentengine://ID`, parsed by ADK's own factory helper: the project and
    location then come from the environment, and `agents_dir` must be among `kwargs`.
    """
    from urllib.parse import urlparse

    match = AGENT_ENGINE_URI_PATTERN.match(uri)
    if match:
        params = dict(zip(("project", "location", "agent_engine_id"), match.groups()))
    else:
        from google.adk.cli.service_registry import _parse_agent_engine_kwargs

        parsed = urlparse(uri)
        try:
            params = _parse_agent_engine_kwargs(parsed.netloc + parsed.path, kwargs.get("agents_dir"))
        except ValueError as error:
            raise ValueError(f"Unsupported Agent Engine session URI: {uri} ({error})") from error
    return AgentEngineSessionService(**params, ttl=session_ttl())


def register_session_services() -> None:
    """Replaces ADK's "agentengine" session factory with `agentengine_session_factory`."""
    get_service_registry().register_session_service("agentengine", agentengine_session_factory)


def enterprise_mode() -> bool:
    """`GOOGLE_GENAI_USE_ENTERPRISE`, falling back to the legacy `GOOGLE_GENAI_USE_VERTEXAI`.

    Both follow google-adk's rule: `true` or `1` is on, anything else is off.
    """
    if "GOOGLE_GENAI_USE_ENTERPRISE" in os.environ:
        return env.enabled("GOOGLE_GENAI_USE_ENTERPRISE")
    if os.environ.get("GOOGLE_GENAI_USE_VERTEXAI"):
        logger.warning(
            "GOOGLE_GENAI_USE_VERTEXAI is deprecated; set GOOGLE_GENAI_USE_ENTERPRISE instead "
            "(legacy variable is still honored)"
        )
    return env.enabled("GOOGLE_GENAI_USE_VERTEXAI")


def session_service_uri() -> str:
    """Agent Engine sessions when `AGENT_ENGINE_ID` is set in enterprise mode, SQLite otherwise."""
    agent_engine_id = os.getenv("AGENT_ENGINE_ID")
    is_enterprise = enterprise_mode()
    if agent_engine_id and is_enterprise:
        location = os.getenv("GOOGLE_CLOUD_LOCATION_DEPLOY") or os.getenv("GOOGLE_CLOUD_LOCATION", "")
        logger.info(f"Using Vertex AI Agent Engine for sessions: {agent_engine_id}")
        logger.info(f"Agent Engine location: {location}")
        if ttl := session_ttl():
            logger.info(f"New sessions expire after {ttl}")
        return (
            f"agentengine://projects/{os.getenv('GOOGLE_CLOUD_PROJECT', '')}"
            f"/locations/{location}/reasoningEngines/{agent_engine_id}"
        )
    if agent_engine_id:
        logger.warning("AGENT_ENGINE_ID is set but enterprise mode is off (GOOGLE_GENAI_USE_ENTERPRISE is not true or 1)")
        logger.warning("Using SQLite sessions (ephemeral) on Cloud Run.")
        logger.warning(
            "Set GOOGLE_GENAI_USE_ENTERPRISE=true to use Vertex AI Agent Engine for persistent sessions."
        )
    return SQLITE_SESSION_URI


def artifact_service_uri() -> str | None:
    """`gs://<ARTIFACT_BUCKET>`, or None when the bucket is unset."""
    bucket = os.getenv("ARTIFACT_BUCKET")
    return f"gs://{bucket}" if bucket else None

"""`create_app()`: the FastAPI app every deployed ADK agent serves.

It replaces the body of the deployment engine's template `main.py`:
- sessions from `xolo.server.sessions` (Agent Engine with retries and optional
  `SESSION_TTL_DAYS`, or SQLite) and artifacts from `ARTIFACT_BUCKET`;
- telemetry to Google Cloud when `OTEL_TO_CLOUD=true` (`xolo.server.telemetry`);
- the A2A entry point when the agent package has an `a2a_agent.py` (`xolo.server.a2a`).
"""

import logging
import os
from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager, AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Any, Callable

from fastapi import FastAPI

from . import a2a, sessions, telemetry

Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]

logger = logging.getLogger(__name__)

DEFAULT_ALLOWED_ORIGINS = ("*",)

TASK_STORE_URI_VAR = "A2A_TASK_STORE_URI"


def build_app(**fast_api_kwargs: Any) -> tuple[FastAPI, Any]:
    """`get_fast_api_app` and the `ApiServer` it builds.

    The server, which owns the app's runners, is a local of ADK's `get_fast_api_app`, so its
    constructor is hooked for the duration of the call. The server is None when ADK built none.
    """
    from google.adk.cli import fast_api
    from google.adk.cli.api_server import ApiServer

    servers = []
    original_init = ApiServer.__init__

    def recording_init(self, *args: Any, **kwargs: Any) -> None:
        original_init(self, *args, **kwargs)
        servers.append(self)

    ApiServer.__init__ = recording_init
    try:
        app = fast_api.get_fast_api_app(**fast_api_kwargs)
    finally:
        ApiServer.__init__ = original_init
    return app, servers[0] if servers else None


def warn_if_session_service_replaced(session_service_uri: str) -> None:
    """Logs a warning when the agent's `services.py` or `services.yaml` replaced the retrying `agentengine` factory.

    ADK loads them while it builds the app, after `register_session_services()` ran.
    """
    if not session_service_uri.startswith("agentengine://"):
        return
    from google.adk.cli.service_registry import get_service_registry

    factory = getattr(get_service_registry(), "_session_factories", {}).get("agentengine")
    if factory is not None and factory is not sessions.agentengine_session_factory:
        logger.warning(
            "The agent's services.py or services.yaml replaced the 'agentengine' session service: "
            "Agent Engine sessions no longer get xolo.server's retries and SESSION_TTL_DAYS"
        )


def create_app(
    agents_dir: Path | str,
    *,
    a2a_agent: str | None = None,
    a2a_task_store_uri: str | None = None,
    allow_origins: Sequence[str] = DEFAULT_ALLOWED_ORIGINS,
    web: bool = True,
    lifespan: Lifespan | None = None,
    **fast_api_kwargs: Any,
) -> FastAPI:
    """The ADK FastAPI app for the agents in `agents_dir`.

    Args:
        agents_dir: folder holding the agent package(s), or the agent package itself.
        a2a_agent: agent package to serve over A2A. Defaults to the one package in
            `agents_dir` with an `a2a_agent.py`; none means no A2A routes.
        a2a_task_store_uri: where A2A tasks are kept (`a2a.a2a_lifespan`); defaults to the
            `A2A_TASK_STORE_URI` environment variable, then to memory.
        allow_origins: CORS origins.
        web: serve the ADK web UI.
        lifespan: extra lifespan, entered after the A2A routes are mounted.
        **fast_api_kwargs: passed to `get_fast_api_app`.

    The ADK server behind the app is available as `app.state.adk_api_server`.
    """
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    agents_dir = Path(agents_dir)
    sessions.register_session_services()
    session_service_uri = sessions.session_service_uri()
    artifact_service_uri = sessions.artifact_service_uri()
    a2a_agent = a2a_agent or a2a.find_a2a_agent(agents_dir)
    task_store_uri = a2a_task_store_uri or os.getenv(TASK_STORE_URI_VAR)

    @asynccontextmanager
    async def app_lifespan(app: FastAPI):
        async with AsyncExitStack() as stack:
            if a2a_agent:
                await stack.enter_async_context(
                    a2a.a2a_lifespan(
                        app,
                        agents_dir,
                        a2a_agent,
                        session_service_uri,
                        artifact_service_uri,
                        task_store_uri=task_store_uri,
                        api_server=getattr(app.state, "adk_api_server", None),
                    )
                )
            if lifespan:
                await stack.enter_async_context(lifespan(app))
            yield

    app, api_server = build_app(
        agents_dir=str(agents_dir),
        session_service_uri=session_service_uri,
        artifact_service_uri=artifact_service_uri,
        allow_origins=list(allow_origins),
        web=web,
        otel_to_cloud=telemetry.otel_to_cloud(),
        lifespan=app_lifespan,
        **fast_api_kwargs,
    )
    app.state.adk_api_server = api_server
    warn_if_session_service_replaced(session_service_uri)
    return app

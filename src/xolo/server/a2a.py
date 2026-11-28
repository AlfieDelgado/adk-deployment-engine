"""A2A entry point for deployed ADK apps, mounted at `/a2a/<agent>`.

An agent opts in with an `a2a_agent.py` module in its package that exports:
- `a2a_app`: the ADK `App` served over A2A;
- `build_agent_card(rpc_url) -> AgentCard` (async): the card, with `rpc_url` as a path;
- `token_request_converter(request, part_converter=None)`: the A2A request converter.

The agent package is the one package inside `agents_dir` that has an `a2a_agent.py`, or
`agents_dir` itself (as when `python main.py` runs inside the agent's folder).

The card is served at `/a2a/<agent>/.well-known/agent-card.json` on GET and HEAD with an
`ETag`, like the a2a-sdk's own card route, with this entry point's address built from each
request's `X-Forwarded-Proto` and `Host`. Interfaces on another address, such as a GRPC
binding, are served as the card declares them.

The A2A runner comes from ADK's `ApiServer.get_runner_async`, on a copy of the app's server
whose loader answers with a copy of `a2a_app`, so it gets the server's plugins (`extra_plugins`,
`plugins.yaml`) and services as the HTTP runner does.

Tasks are kept in memory unless a task-store URI is given (see `create_task_stores`). In
memory suits a single instance: with several Cloud Run instances, `tasks/get` and
`tasks/cancel` can reach an instance that does not hold the task.
"""

import asyncio
import copy
import hashlib
import importlib
import json
import logging
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import ModuleType
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

logger = logging.getLogger(__name__)

A2A_MODULE = "a2a_agent"
REQUIRED_EXPORTS = ("a2a_app", "build_agent_card", "token_request_converter")
IN_MEMORY_TASK_STORE = "memory"
# SQLAlchemy async URLs ADK registers for A2A task stores, with the a2a-sdk extra that provides the driver
TASK_STORE_SCHEMES = {
    "postgresql+asyncpg": "postgresql",
    "mysql+aiomysql": "mysql",
    "sqlite+aiosqlite": "sqlite",
}


def a2a_path(agent_name: str) -> str:
    return f"/a2a/{agent_name}"


def find_a2a_agent(agents_dir: Path) -> str | None:
    """The agent package with an `a2a_agent.py`: `agents_dir` itself, or the one package inside it.

    None when there is none; ValueError when several packages inside `agents_dir` have one.
    """
    agents_dir = Path(agents_dir)
    if (agents_dir / f"{A2A_MODULE}.py").is_file() and (agents_dir / "agent.py").is_file():
        return agents_dir.resolve().name
    names = sorted(
        path.parent.name for path in agents_dir.glob(f"*/{A2A_MODULE}.py") if (path.parent / "agent.py").exists()
    )
    if len(names) > 1:
        raise ValueError(f"Several agents in {agents_dir} have {A2A_MODULE}.py ({', '.join(names)}); pass a2a_agent")
    return names[0] if names else None


def agent_package_dir(agents_dir: Path, agent_name: str) -> Path:
    """The folder `<agent_name>` is imported from: `agents_dir`, or its parent when it is the agent package."""
    agents_dir = Path(agents_dir)
    return agents_dir if (agents_dir / agent_name).is_dir() else agents_dir.parent


def load_a2a_module(agents_dir: Path, agent_name: str) -> ModuleType:
    """`<agent_name>.a2a_agent`, imported with `agents_dir` on `sys.path`; checked for the exports listed above."""
    if str(agents_dir) not in sys.path:
        sys.path.insert(0, str(agents_dir))
    module = importlib.import_module(f"{agent_name}.{A2A_MODULE}")
    missing = [name for name in REQUIRED_EXPORTS if not hasattr(module, name)]
    if missing:
        raise AttributeError(f"{agent_name}.{A2A_MODULE} is missing: {', '.join(missing)}")
    return module


def request_base_url(headers: dict[str, str], scheme: str, netloc: str) -> str:
    """Scheme and host the client used: Cloud Run's `X-Forwarded-Proto` and `Host` when present."""
    forwarded_proto = headers.get("x-forwarded-proto", "").split(",")[0].strip()
    return f"{forwarded_proto or scheme}://{headers.get('host') or netloc}"


def is_own_address(url: str, path: str) -> bool:
    """Whether an interface URL is this entry point's own address: the path alone, or an http(s) URL at that path."""
    parsed = urlparse(url)
    if not parsed.scheme and not parsed.netloc:
        return url == path
    return parsed.scheme in ("http", "https") and parsed.path == path


def card_with_base_url(card, base_url: str, path: str):
    """A copy of `card` whose own interface points at `base_url` + `path`; other addresses are left as declared."""
    from a2a.types import AgentCard

    served = AgentCard()
    served.CopyFrom(card)
    for interface in served.supported_interfaces:
        if is_own_address(interface.url, path):
            interface.url = f"{base_url.rstrip('/')}{path}"
    return served


def card_etag(card_dict: dict) -> str:
    """The a2a-sdk's weak ETag for a card: a hash of the card without its signatures."""
    unsigned = {key: value for key, value in card_dict.items() if key != "signatures"}
    body = json.dumps(unsigned, sort_keys=True, separators=(",", ":"))
    return f'W/"{hashlib.sha256(body.encode("utf-8")).hexdigest()}"'


def not_modified(if_none_match: str, etag: str) -> bool:
    """Whether `If-None-Match` selects this entity (weak comparison), as the a2a-sdk's card route does."""
    candidates = [candidate.strip() for candidate in if_none_match.split(",")]
    return "*" in candidates or any(
        candidate.removeprefix("W/") == etag.removeprefix("W/") for candidate in candidates
    )


def create_task_stores(task_store_uri: str | None) -> tuple[Any, Any, Any | None]:
    """The A2A task store and push-configuration store for `task_store_uri`, and the engine to dispose of.

    In memory for None or `memory`; otherwise a SQLAlchemy async URL with a scheme from `TASK_STORE_SCHEMES`.
    """
    from a2a.server.tasks import InMemoryPushNotificationConfigStore, InMemoryTaskStore

    uri = (task_store_uri or IN_MEMORY_TASK_STORE).strip()
    scheme = urlparse(uri).scheme
    if scheme in ("", IN_MEMORY_TASK_STORE) and uri.rstrip(":/") == IN_MEMORY_TASK_STORE:
        return InMemoryTaskStore(), InMemoryPushNotificationConfigStore(), None
    if scheme not in TASK_STORE_SCHEMES:
        raise ValueError(
            f"Unsupported A2A task store URI {uri!r}: use {IN_MEMORY_TASK_STORE} or a URL starting with "
            + ", ".join(f"{candidate}://" for candidate in TASK_STORE_SCHEMES)
        )
    try:
        from a2a.server.tasks import DatabasePushNotificationConfigStore, DatabaseTaskStore
        from sqlalchemy.ext.asyncio import create_async_engine

        engine = create_async_engine(uri)
        stores = (DatabaseTaskStore(engine), DatabasePushNotificationConfigStore(engine))
    except ImportError as error:
        extra = TASK_STORE_SCHEMES[scheme]
        raise ImportError(
            f"A2A task store {scheme} needs the '{extra}' extra of a2a-sdk: pip install 'a2a-sdk[{extra}]'"
        ) from error
    return stores[0], stores[1], engine


class ServesA2AApp:
    """An agent loader for the A2A copy of ADK's server.

    It answers with a copy of `a2a_app` carrying the plugins the agent declared when the A2A entry
    point was mounted, because ADK's `get_runner_async` appends the server's plugins to the App it
    is given and the agent's own object must stay out of its hands.
    """

    def __init__(self, agent_name: str, a2a_app: Any, loader: Any, declared_plugins: Any) -> None:
        self.agent_name = agent_name
        self.a2a_app = a2a_app
        self.loader = loader
        self.declared_plugins = declared_plugins

    def load_agent(self, app_name: str) -> Any:
        if app_name != self.agent_name:
            return self.loader.load_agent(app_name)
        if not hasattr(self.a2a_app, "model_copy"):
            return self.a2a_app
        # A copy with the plugins the agent declared: ADK's get_runner_async appends the server's
        # plugins to the App it is given, and the agent's own object may already carry those added
        # by the HTTP path when both serve the same App.
        served = self.a2a_app.model_copy()
        served.plugins = list(self.declared_plugins)
        return served

    def __getattr__(self, name: str) -> Any:
        return getattr(self.loader, name)


class A2ARunner:
    """Builds the A2A runner on first use and closes it at shutdown.

    With ADK's server for the app, the runner comes from `ApiServer.get_runner_async` on a shallow
    copy of that server whose loader answers with a copy of `a2a_app`, so the plugins ADK adds never
    pile up on the agent's own object: it gets the server's plugins and services, and it stays out of
    the app server's own runner cache, which ADK's lifespan closes and which the HTTP endpoints
    share. The copy carries the plugins the agent declared at mount time. Without a server, the
    runner is built here from the service registry. Concurrent first requests wait for one build.
    """

    def __init__(
        self,
        api_server: Any,
        module: ModuleType,
        agent_name: str,
        session_service_uri: str,
        artifact_service_uri: str | None,
    ) -> None:
        self.api_server = api_server
        self.module = module
        self.agent_name = agent_name
        self.session_service_uri = session_service_uri
        self.artifact_service_uri = artifact_service_uri
        # Taken at mount time, before any request built a runner; see ServesA2AApp
        self.declared_plugins = list(getattr(module.a2a_app, "plugins", []))
        self.server: Any = None
        self.runner: Any = None
        self.closed = False
        self.lock: asyncio.Lock | None = None

    async def __call__(self) -> Any:
        # Created in the running loop: the source is also used from short-lived loops in tests
        if self.lock is None:
            self.lock = asyncio.Lock()
        async with self.lock:  # concurrent first requests must not build two runners
            if self.runner is not None:
                return self.runner
            if self.api_server is None:
                from google.adk.cli.service_registry import get_service_registry
                from google.adk.runners import Runner

                registry = get_service_registry()
                self.runner = Runner(
                    app=self.module.a2a_app,
                    session_service=registry.create_session_service(self.session_service_uri),
                    artifact_service=(
                        registry.create_artifact_service(self.artifact_service_uri) if self.artifact_service_uri else None
                    ),
                )
                return self.runner
            if self.server is None:
                self.server = copy.copy(self.api_server)
                self.server.agent_loader = ServesA2AApp(
                    self.agent_name, self.module.a2a_app, self.api_server.agent_loader, self.declared_plugins
                )
                self.server.runner_dict = {}
                self.server.runners_to_clean = set()
            return await self.server.get_runner_async(self.agent_name)

    async def close(self) -> None:
        """Closes the runners built here; ADK's lifespan closes the app server's own."""
        self.closed = True
        if self.runner is not None:
            runners = [self.runner]
        else:
            runners = list(self.server.runner_dict.values()) if self.server is not None else []
        if runners:
            from google.adk.cli.utils import cleanup

            await cleanup.close_runners(runners)


@asynccontextmanager
async def a2a_lifespan(
    app: FastAPI,
    agents_dir: Path,
    agent_name: str,
    session_service_uri: str,
    artifact_service_uri: str | None,
    *,
    task_store_uri: str | None = None,
    api_server: Any = None,
):
    """Mounts `<agent_name>.a2a_agent` on `app` at `a2a_path(agent_name)` for the lifetime of the block.

    On exit it closes the A2A runner and disposes the task store's database engine, if any.
    """
    from a2a.server.request_handlers.response_helpers import agent_card_to_dict
    from a2a.utils.constants import AGENT_CARD_WELL_KNOWN_PATH
    from google.adk.a2a import _compat
    from google.adk.a2a.executor.a2a_agent_executor import A2aAgentExecutor
    from google.adk.a2a.executor.config import A2aAgentExecutorConfig

    module = load_a2a_module(agent_package_dir(agents_dir, agent_name), agent_name)
    path = a2a_path(agent_name)
    card_path = f"{path}{AGENT_CARD_WELL_KNOWN_PATH}"
    agent_card = await module.build_agent_card(path)
    task_store, push_config_store, engine = create_task_stores(task_store_uri)
    if engine is None and os.getenv("K_SERVICE"):
        logger.warning(
            "A2A tasks are kept in memory: they are lost on restart and not shared between instances. "
            "Set A2A_TASK_STORE_URI to persist them."
        )

    async def serve_agent_card(request: Request) -> Response:
        base_url = request_base_url(dict(request.headers), request.url.scheme, request.url.netloc)
        card_dict = agent_card_to_dict(card_with_base_url(agent_card, base_url, path))
        etag = card_etag(card_dict)
        if_none_match = request.headers.get("if-none-match")
        if if_none_match and not_modified(if_none_match, etag):
            return Response(status_code=304, headers={"ETag": etag})
        return JSONResponse(card_dict, headers={"ETag": etag})

    runner = A2ARunner(api_server, module, agent_name, session_service_uri, artifact_service_uri)

    # Registered before the SDK's static card route, so it answers first
    app.add_api_route(card_path, serve_agent_card, methods=["GET", "HEAD"], include_in_schema=False)
    _compat.attach_a2a_routes_to_app(
        app,
        agent_card=agent_card,
        agent_executor=A2aAgentExecutor(
            runner=runner,
            config=A2aAgentExecutorConfig(request_converter=module.token_request_converter),
        ),
        task_store=task_store,
        push_config_store=push_config_store,
        prefix=path,
    )
    logger.info(f"A2A agent mounted at {path}")
    try:
        yield runner
    finally:
        await runner.close()
        if engine is not None:
            await engine.dispose()

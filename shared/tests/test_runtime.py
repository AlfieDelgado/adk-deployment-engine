"""Offline tests for the app runtime's A2A entry point and `create_app`.

Needs google-adk[gcp,a2a] (not part of the engine's own test job). Run from the
engine root: `python -m pytest shared/tests -q`.
"""

import asyncio
import logging
import re
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from adk_shared import a2a, app as app_module, sessions  # noqa: E402


# --- A2A ---------------------------------------------------------------------------------


def _agent(root: Path, name: str, a2a_module: bool = True) -> None:
    (root / name).mkdir()
    (root / name / "agent.py").write_text("")
    if a2a_module:
        (root / name / "a2a_agent.py").write_text("")


def test_find_a2a_agent(tmp_path):
    assert a2a.find_a2a_agent(tmp_path) is None
    _agent(tmp_path, "plain", a2a_module=False)
    (tmp_path / "not_an_agent").mkdir()
    (tmp_path / "not_an_agent" / "a2a_agent.py").write_text("")
    assert a2a.find_a2a_agent(tmp_path) is None
    _agent(tmp_path, "ga_agent")
    assert a2a.find_a2a_agent(tmp_path) == "ga_agent"


def test_find_a2a_agent_refuses_several(tmp_path):
    _agent(tmp_path, "ga_agent")
    _agent(tmp_path, "stape_gtm")
    with pytest.raises(ValueError, match="ga_agent, stape_gtm"):
        a2a.find_a2a_agent(tmp_path)


def test_find_a2a_agent_when_agents_dir_is_the_agent_package(tmp_path):
    solo = tmp_path / "solo_a2a_agent"
    solo.mkdir()
    (solo / "agent.py").write_text("")
    (solo / "a2a_agent.py").write_text("")
    assert a2a.find_a2a_agent(solo) == "solo_a2a_agent"
    assert a2a.agent_package_dir(solo, "solo_a2a_agent") == tmp_path
    assert a2a.agent_package_dir(tmp_path, "solo_a2a_agent") == tmp_path


def test_a2a_module_must_export_the_contract(tmp_path, monkeypatch):
    (tmp_path / "half_agent").mkdir()
    (tmp_path / "half_agent" / "__init__.py").write_text("")
    (tmp_path / "half_agent" / "a2a_agent.py").write_text("a2a_app = object()\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    with pytest.raises(AttributeError, match="build_agent_card, token_request_converter"):
        a2a.load_a2a_module(tmp_path, "half_agent")


def test_a2a_module_imports_when_agents_dir_is_the_agent_package(tmp_path, monkeypatch):
    solo = tmp_path / "solo_a2a_agent"
    solo.mkdir()
    (solo / "__init__.py").write_text("")
    (solo / "agent.py").write_text("")
    (solo / "a2a_agent.py").write_text(
        "a2a_app = object()\n"
        "async def build_agent_card(rpc_url):\n"
        "    raise NotImplementedError\n"
        "def token_request_converter(request, part_converter=None):\n"
        "    raise NotImplementedError\n"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    module = a2a.load_a2a_module(a2a.agent_package_dir(solo, "solo_a2a_agent"), "solo_a2a_agent")
    assert module.__name__ == "solo_a2a_agent.a2a_agent"


def test_base_url_from_forwarded_headers():
    headers = {"x-forwarded-proto": "https", "host": "dev.run.app"}
    assert a2a.request_base_url(headers, "http", "10.0.0.1:8080") == "https://dev.run.app"
    assert a2a.request_base_url({}, "http", "localhost:8765") == "http://localhost:8765"


INTERFACE_URLS = [
    ("/a2a/x", "/a2a/x", True),
    ("https://old.example.com/a2a/x", "/a2a/x", True),
    ("http://localhost:8080/a2a/x", "/a2a/x", True),
    ("grpc://other-host:8081/a2a/x", "/a2a/x", False),
    ("https://other.example.com/other", "/a2a/x", False),
    ("/a2a/x/legacy", "/a2a/x", False),
]


@pytest.mark.parametrize(("url", "path", "own"), INTERFACE_URLS)
def test_is_own_address(url, path, own):
    assert a2a.is_own_address(url, path) is own


def test_card_with_base_url_leaves_the_original():
    from a2a.types import AgentCard, AgentInterface

    card = AgentCard(name="x", supported_interfaces=[AgentInterface(url="/a2a/x")])
    served = a2a.card_with_base_url(card, "https://dev.run.app/", "/a2a/x")
    assert [i.url for i in served.supported_interfaces] == ["https://dev.run.app/a2a/x"]
    assert card.supported_interfaces[0].url == "/a2a/x"


def test_card_with_base_url_keeps_interfaces_on_another_address():
    from a2a.types import AgentCard, AgentInterface

    urls = [url for url, _, _ in INTERFACE_URLS[:5]]
    card = AgentCard(name="x", supported_interfaces=[AgentInterface(url=url) for url in urls])
    served = a2a.card_with_base_url(card, "https://dev.run.app", "/a2a/x")
    assert [i.url for i in served.supported_interfaces] == [
        "https://dev.run.app/a2a/x",
        "https://dev.run.app/a2a/x",
        "https://dev.run.app/a2a/x",
        "grpc://other-host:8081/a2a/x",
        "https://other.example.com/other",
    ]
    assert [i.url for i in card.supported_interfaces] == urls


def test_card_etag_and_not_modified():
    card_dict = {"name": "x", "url": "/a2a/x"}
    etag = a2a.card_etag(card_dict)
    assert etag
    assert re.fullmatch(r'W/"[0-9a-f]{64}"', etag)
    assert a2a.card_etag(card_dict) == etag
    assert a2a.card_etag({**card_dict, "url": "/a2a/y"}) != etag
    assert a2a.card_etag({**card_dict, "signatures": [{"sig": "z"}]}) == etag
    assert a2a.not_modified(etag, etag)
    assert a2a.not_modified(etag.removeprefix("W/"), etag)
    assert a2a.not_modified(f'W/"other", {etag}', etag)
    assert a2a.not_modified("*", etag)
    assert not a2a.not_modified('W/"another"', etag)
    assert not a2a.not_modified('"nope"', etag)


# --- A2A lifespan and runner -------------------------------------------------------------


def _fake_a2a_module(card):
    async def build_agent_card(rpc_url):
        return card

    return SimpleNamespace(
        a2a_app=object(),
        build_agent_card=build_agent_card,
        token_request_converter=lambda request, part_converter=None: None,
    )


def _patch_a2a_mount(monkeypatch, attach_recorded):
    import google.adk.a2a._compat as compat
    from google.adk.a2a._compat import build_agent_card as _card

    card = _card(name="x", description="d", version="1.0", url="/a2a/ga_agent", protocol_binding="JSONRPC", skills=())

    def fake_attach(app, **kwargs):
        attach_recorded.update(kwargs)

    monkeypatch.setattr(compat, "attach_a2a_routes_to_app", fake_attach)
    monkeypatch.setattr(a2a, "load_a2a_module", lambda agents_dir, agent_name: _fake_a2a_module(card))
    return card


def _run_lifespan_block(block):
    asyncio.run(block)


def test_a2a_lifespan_mounts_card_route_and_executor(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from google.adk.a2a.executor.a2a_agent_executor import A2aAgentExecutor

    attach_recorded = {}
    card = _patch_a2a_mount(monkeypatch, attach_recorded)
    app = FastAPI()
    card_path = "/a2a/ga_agent/.well-known/agent-card.json"

    async def block():
        async with a2a.a2a_lifespan(app, tmp_path, "ga_agent", sessions.SQLITE_SESSION_URI, None) as runner:
            (route,) = [r for r in app.routes if r.path == card_path]
            assert {"GET", "HEAD"} <= route.methods
            assert attach_recorded["prefix"] == "/a2a/ga_agent"
            assert attach_recorded["agent_card"] is card
            executor = attach_recorded["agent_executor"]
            assert isinstance(executor, A2aAgentExecutor)
            assert isinstance(executor._runner, a2a.A2ARunner)
            assert executor._runner.agent_name == "ga_agent"

    _run_lifespan_block(block())


def test_a2a_lifespan_closes_its_runner(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from google.adk.agents import LlmAgent
    from google.adk.apps import App
    from google.adk.cli.utils import cleanup
    from google.adk.runners import Runner
    from google.adk.sessions import InMemorySessionService

    _patch_a2a_mount(monkeypatch, {})
    import google.adk.cli.service_registry as service_registry

    class FakeRegistry:
        def create_session_service(self, uri):
            return InMemorySessionService()

        def create_artifact_service(self, uri):
            return None

    monkeypatch.setattr(service_registry, "get_service_registry", lambda: FakeRegistry())

    async def build_agent_card(rpc_url):
        from google.adk.a2a._compat import build_agent_card as _card

        return _card(name="ga", description="d", version="1.0", url=rpc_url, protocol_binding="JSONRPC", skills=())

    module = SimpleNamespace(
        a2a_app=App(name="ga", root_agent=LlmAgent(name="ga", model="m")),
        build_agent_card=build_agent_card,
        token_request_converter=lambda request, part_converter=None: None,
    )
    monkeypatch.setattr(a2a, "load_a2a_module", lambda agents_dir, agent_name: module)
    closed = []
    resolved = []

    async def fake_close(runners):
        closed.append(list(runners))

    monkeypatch.setattr(cleanup, "close_runners", fake_close)
    app = FastAPI()

    async def block():
        async with a2a.a2a_lifespan(app, tmp_path, "ga_agent", sessions.SQLITE_SESSION_URI, None) as source:
            runner = await source()
            assert isinstance(runner, Runner)
            assert source.closed is False
            resolved.append(runner)
        assert source.closed is True

    _run_lifespan_block(block())
    assert closed == [resolved]


def test_create_task_stores(tmp_path, monkeypatch):
    from a2a.server.tasks import DatabasePushNotificationConfigStore, DatabaseTaskStore
    from a2a.server.tasks import InMemoryPushNotificationConfigStore, InMemoryTaskStore

    for uri in [None, "memory", "memory://", " memory "]:
        task_store, push_store, engine = a2a.create_task_stores(uri)
        assert isinstance(task_store, InMemoryTaskStore)
        assert isinstance(push_store, InMemoryPushNotificationConfigStore)
        assert engine is None

    with pytest.raises(ValueError, match=r"Unsupported A2A task store URI .*postgresql\+asyncpg://"):
        a2a.create_task_stores("redis://localhost:6379/0")

    class FakeEngine:
        def __init__(self, url):
            self.url = url
            self.disposed = 0

        async def dispose(self):
            self.disposed += 1

    engines = []

    def fake_create_async_engine(url):
        engines.append(FakeEngine(url))
        return engines[-1]

    monkeypatch.setattr("sqlalchemy.ext.asyncio.create_async_engine", fake_create_async_engine)
    task_store, push_store, engine = a2a.create_task_stores("postgresql+asyncpg://u:p@h:5432/db")
    assert isinstance(task_store, DatabaseTaskStore)
    assert isinstance(push_store, DatabasePushNotificationConfigStore)
    assert engine is engines[0]
    assert task_store.engine is engine
    assert push_store.engine is engine

    def missing_driver(url):
        raise ModuleNotFoundError("asyncpg")

    monkeypatch.setattr("sqlalchemy.ext.asyncio.create_async_engine", missing_driver)
    with pytest.raises(ImportError, match=r"a2a-sdk\[postgresql\]"):
        a2a.create_task_stores("postgresql+asyncpg://u:p@h:5432/db")
    with pytest.raises(ImportError, match=r"a2a-sdk\[sqlite\]"):
        a2a.create_task_stores("sqlite+aiosqlite:////tmp/a2a-tasks.db")


def test_a2a_lifespan_disposes_the_task_store_engine(tmp_path, monkeypatch):
    from fastapi import FastAPI

    _patch_a2a_mount(monkeypatch, {})

    class FakeEngine:
        def __init__(self):
            self.disposed = 0

        async def dispose(self):
            self.disposed += 1

    engines = []

    def fake_create_async_engine(url):
        engines.append(FakeEngine())
        return engines[-1]

    monkeypatch.setattr("sqlalchemy.ext.asyncio.create_async_engine", fake_create_async_engine)
    app = FastAPI()

    async def block():
        async with a2a.a2a_lifespan(
            app, tmp_path, "ga_agent", sessions.SQLITE_SESSION_URI, None, task_store_uri="postgresql+asyncpg://u:p@h/db"
        ):
            pass

    _run_lifespan_block(block())
    assert engines[0].disposed == 1


def test_a2a_lifespan_warns_about_in_memory_tasks_on_cloud_run(tmp_path, monkeypatch, caplog):
    from fastapi import FastAPI

    _patch_a2a_mount(monkeypatch, {})
    app = FastAPI()

    async def serve():
        async with a2a.a2a_lifespan(app, tmp_path, "ga_agent", sessions.SQLITE_SESSION_URI, None):
            pass

    monkeypatch.setenv("K_SERVICE", "svc")
    with caplog.at_level(logging.WARNING):
        _run_lifespan_block(serve())
    assert "A2A tasks are kept in memory" in caplog.text

    monkeypatch.delenv("K_SERVICE")
    caplog.clear()
    _run_lifespan_block(serve())
    assert "A2A tasks are kept in memory" not in caplog.text


def test_a2a_runner_uses_a_copy_of_the_server():
    loaded = []

    class FakeLoader:
        def load_agent(self, app_name):
            loaded.append(app_name)
            return sentinel_agent

    class FakeRunner:
        def __init__(self, app):
            self.app = app
            self.closed = False

        async def close(self):
            self.closed = True

    class FakeServer:
        def __init__(self):
            self.agent_loader = FakeLoader()
            self.runner_dict = {}
            self.runners_to_clean = set()

        async def get_runner_async(self, app_name):
            if app_name in self.runner_dict:
                return self.runner_dict[app_name]
            app = self.agent_loader.load_agent(app_name)
            runner = FakeRunner(app)
            self.runner_dict[app_name] = runner
            return runner

    from google.adk.cli.utils import cleanup

    sentinel_agent = object()
    sentinel_app = object()
    module = SimpleNamespace(a2a_app=sentinel_app)
    server = FakeServer()
    source = a2a.A2ARunner(server, module, "ga_agent", sessions.SQLITE_SESSION_URI, None)

    runner = asyncio.run(source())
    assert runner.app is sentinel_app
    assert server.runner_dict == {}
    assert source.server.runner_dict == {"ga_agent": runner}
    assert asyncio.run(source()) is runner
    assert loaded == []  # the copy's loader answers with a2a_app; the second call hits its cache

    closed = []

    async def fake_close(runners):
        closed.append(list(runners))

    source.closed = False
    original_close_runners = cleanup.close_runners
    cleanup.close_runners = fake_close
    try:
        asyncio.run(source.close())
    finally:
        cleanup.close_runners = original_close_runners
    assert closed == [[runner]]
    assert source.closed is True


def test_a2a_runner_builds_one_runner_under_concurrent_first_calls():
    loaded = []

    class FakeLoader:
        def load_agent(self, app_name):
            loaded.append(app_name)
            return sentinel_agent

    class FakeRunner:
        def __init__(self, app):
            self.app = app
            self.closed = False

        async def close(self):
            self.closed = True

    class FakeServer:
        def __init__(self):
            self.agent_loader = FakeLoader()
            self.runner_dict = {}
            self.runners_to_clean = set()
            self.built = []

        async def get_runner_async(self, app_name):
            if app_name in self.runner_dict:
                return self.runner_dict[app_name]
            app = self.agent_loader.load_agent(app_name)
            await asyncio.sleep(0)  # the callers interleave between the check and the write
            runner = FakeRunner(app)
            self.built.append(runner)
            self.runner_dict[app_name] = runner
            return runner

    sentinel_agent = object()
    sentinel_app = object()
    module = SimpleNamespace(a2a_app=sentinel_app)
    server = FakeServer()
    source = a2a.A2ARunner(server, module, "ga_agent", sessions.SQLITE_SESSION_URI, None)

    async def first_calls():
        return await asyncio.gather(source(), source(), source())

    runners = asyncio.run(first_calls())
    assert runners == [runners[0]] * 3
    assert source.server.built == [runners[0]]
    assert source.server.runner_dict == {"ga_agent": runners[0]}
    assert loaded == []  # the copy's loader answers with a2a_app

    assert asyncio.run(source()) is runners[0]  # still the same runner on a second loop


def test_serves_a2a_app_hands_out_a_copy():
    from google.adk.agents import LlmAgent
    from google.adk.apps import App
    from google.adk.plugins.base_plugin import BasePlugin

    class Marker(BasePlugin):
        pass

    loaded = []

    class Loader:
        def load_agent(self, app_name):
            loaded.append(app_name)
            return sentinel

    sentinel = object()
    app = App(name="ga", root_agent=LlmAgent(name="ga", model="m"), plugins=[])
    served = a2a.ServesA2AApp("ga_agent", app, Loader(), declared_plugins=list(app.plugins))

    handed = served.load_agent("ga_agent")
    assert handed is not app
    assert handed.root_agent is app.root_agent
    assert handed.name == app.name

    # ADK's HTTP path grows the shared App after the A2A entry point was mounted
    app.plugins.append(Marker(name="added-by-http"))
    assert [p.name for p in app.plugins] == ["added-by-http"]
    assert handed.plugins == []
    assert [p.name for p in served.load_agent("ga_agent").plugins] == []

    assert a2a.ServesA2AApp("ga_agent", sentinel, Loader(), declared_plugins=[]).load_agent("ga_agent") is sentinel
    assert served.load_agent("other") is sentinel
    assert loaded == ["other"]  # only the non-matching name reaches the loader


# --- create_app --------------------------------------------------------------------------


@pytest.fixture
def fast_api_calls(monkeypatch):
    """Arguments create_app passes to get_fast_api_app; returns a bare FastAPI app."""
    from fastapi import FastAPI
    from google.adk.cli import fast_api

    calls = []

    def fake_get_fast_api_app(**kwargs):
        calls.append(kwargs)
        return FastAPI(lifespan=kwargs["lifespan"])

    monkeypatch.setattr(fast_api, "get_fast_api_app", fake_get_fast_api_app)
    return calls


def _run_lifespan(app) -> None:
    async def run():
        async with app.router.lifespan_context(app):
            pass

    asyncio.run(run())


def test_create_app_wires_sessions_artifacts_and_telemetry(tmp_path, monkeypatch, fast_api_calls):
    monkeypatch.setenv("ARTIFACT_BUCKET", "bucket")
    monkeypatch.setenv("OTEL_TO_CLOUD", "true")
    monkeypatch.setenv("K_SERVICE", "svc")

    app_module.create_app(tmp_path, allow_origins=["https://ui"], web=False)

    (call,) = fast_api_calls
    assert call["agents_dir"] == str(tmp_path)
    assert call["session_service_uri"] == sessions.SQLITE_SESSION_URI
    assert call["artifact_service_uri"] == "gs://bucket"
    assert call["allow_origins"] == ["https://ui"]
    assert call["web"] is False
    assert call["otel_to_cloud"] is True


def _fake_a2a_lifespan(events):
    @asynccontextmanager
    async def fake(app, agents_dir, agent_name, session_uri, artifact_uri, *, task_store_uri=None, api_server=None):
        events.append(
            ("mount", agent_name, session_uri, artifact_uri, {"task_store_uri": task_store_uri, "api_server": api_server})
        )
        yield
        events.append(("unmount",))

    return fake


def test_create_app_mounts_a2a_then_enters_the_extra_lifespan(tmp_path, monkeypatch, fast_api_calls):
    from contextlib import asynccontextmanager

    _agent(tmp_path, "ga_agent")
    events = []

    @asynccontextmanager
    async def extra(app):
        events.append(("extra",))
        yield
        events.append(("extra-exit",))

    monkeypatch.setattr(a2a, "a2a_lifespan", _fake_a2a_lifespan(events))
    _run_lifespan(app_module.create_app(tmp_path, lifespan=extra))

    assert events == [
        ("mount", "ga_agent", sessions.SQLITE_SESSION_URI, None, {"task_store_uri": None, "api_server": None}),
        ("extra",),
        ("extra-exit",),
        ("unmount",),
    ]


def test_create_app_without_a2a_agent_mounts_nothing(tmp_path, monkeypatch, fast_api_calls):
    _agent(tmp_path, "plain", a2a_module=False)
    events = []
    monkeypatch.setattr(a2a, "a2a_lifespan", _fake_a2a_lifespan(events))
    _run_lifespan(app_module.create_app(tmp_path))

    assert events == []


def test_create_app_task_store_uri_comes_from_the_environment_or_the_argument(
    tmp_path, monkeypatch, fast_api_calls
):
    _agent(tmp_path, "ga_agent")
    recorded = []
    events = []

    @asynccontextmanager
    async def recorder(app, agents_dir, agent_name, session_uri, artifact_uri, *, task_store_uri=None, api_server=None):
        recorded.append({"task_store_uri": task_store_uri, "api_server": api_server})
        events.extend([("mount",), ("unmount",)])
        yield

    monkeypatch.setattr(a2a, "a2a_lifespan", recorder)
    monkeypatch.setenv("A2A_TASK_STORE_URI", "postgresql+asyncpg://h/db")
    _run_lifespan(app_module.create_app(tmp_path))
    assert recorded[-1]["task_store_uri"] == "postgresql+asyncpg://h/db"
    assert recorded[-1]["api_server"] is None

    _run_lifespan(app_module.create_app(tmp_path, a2a_task_store_uri="memory"))
    assert recorded[-1]["task_store_uri"] == "memory"
    assert events == [("mount",), ("unmount",), ("mount",), ("unmount",)]


def test_create_app_warns_when_the_agent_replaces_the_agentengine_service(tmp_path, monkeypatch, caplog):
    from fastapi import FastAPI
    from google.adk.cli import fast_api
    from google.adk.cli.service_registry import get_service_registry

    monkeypatch.setenv("GOOGLE_GENAI_USE_ENTERPRISE", "true")
    monkeypatch.setenv("AGENT_ENGINE_ID", "123456")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "my-project")
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "us-central1")

    def replacing_fake(**kwargs):
        get_service_registry().register_session_service("agentengine", lambda uri, **kwargs: None)
        return FastAPI(lifespan=kwargs["lifespan"])

    def plain_fake(**kwargs):
        return FastAPI(lifespan=kwargs["lifespan"])

    monkeypatch.setattr(fast_api, "get_fast_api_app", replacing_fake)
    with caplog.at_level(logging.WARNING):
        app_module.create_app(tmp_path)
    assert "replaced the 'agentengine' session service" in caplog.text

    monkeypatch.setattr(fast_api, "get_fast_api_app", plain_fake)
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        app_module.create_app(tmp_path)
    assert "replaced the 'agentengine' session service" not in caplog.text

    monkeypatch.delenv("AGENT_ENGINE_ID")
    monkeypatch.setattr(fast_api, "get_fast_api_app", replacing_fake)
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        app_module.create_app(tmp_path)
    assert "replaced the 'agentengine' session service" not in caplog.text


def test_build_app_without_a_server_reports_none(tmp_path, fast_api_calls):
    app = app_module.create_app(tmp_path)
    assert app.state.adk_api_server is None

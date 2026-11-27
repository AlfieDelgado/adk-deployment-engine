"""Real-wiring tests for `create_app`: the real `get_fast_api_app`, the real service
registry and the real A2A routes, as the review's hand-run checks B.1 and B.3.

No network: the apps are built and their lifespans run, but no agent is ever run.
"""

import asyncio
import importlib
import logging
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from adk_shared import a2a, app as app_module, sessions  # noqa: E402

A2A_AGENT = """\
from google.adk.a2a.converters.request_converter import convert_a2a_request_to_agent_run_request
from google.adk.a2a._compat import build_agent_card as _card
from google.adk.apps import App

from .agent import root_agent
from .plugins import Marker

a2a_app = App(name="wired_agent", root_agent=root_agent, plugins=[Marker(name="own")])


async def build_agent_card(rpc_url):
    return _card(name="ga_agent", description="d", version="1.0", url=rpc_url, protocol_binding="JSONRPC", skills=())


def token_request_converter(request, part_converter=None):
    return convert_a2a_request_to_agent_run_request(request, part_converter)
"""


def _write_wired_agent(tmp_path, monkeypatch):
    """Writes the `wired_agent` package and the Agent Engine environment; returns a cleanup."""
    agent = tmp_path / "wired_agent"
    agent.mkdir()
    (agent / "__init__.py").write_text("")
    (agent / "agent.py").write_text(
        "from google.adk.agents import LlmAgent\n"
        'root_agent = LlmAgent(name="ga", model="gemini-2.0-flash")\n'
    )
    (agent / "plugins.py").write_text(
        "from google.adk.plugins.base_plugin import BasePlugin\n\n\n"
        "class Marker(BasePlugin):\n"
        "    pass\n"
    )
    (agent / "a2a_agent.py").write_text(A2A_AGENT)
    monkeypatch.setenv("GOOGLE_GENAI_USE_ENTERPRISE", "true")
    monkeypatch.setenv("AGENT_ENGINE_ID", "123456")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "my-project")
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "us-central1")
    monkeypatch.setenv("SESSION_TTL_DAYS", "30")
    saved_path = list(sys.path)
    saved_modules = {name for name in sys.modules if name.startswith("wired_agent")}

    def cleanup():
        sys.path[:] = saved_path
        for name in [n for n in sys.modules if n.startswith("wired_agent") and n not in saved_modules]:
            del sys.modules[name]

    return cleanup


@pytest.fixture
def wired(tmp_path, monkeypatch):
    cleanup = _write_wired_agent(tmp_path, monkeypatch)
    app = app_module.create_app(tmp_path, web=False, extra_plugins=["wired_agent.plugins.Marker"])
    yield app
    cleanup()


def test_get_fast_api_app_builds_the_retrying_session_service(tmp_path, monkeypatch, caplog):
    cleanup = _write_wired_agent(tmp_path, monkeypatch)
    built = []
    original_init = sessions.AgentEngineSessionService.__init__

    def recording_init(self, *args, **kwargs):
        built.append(self)
        original_init(self, *args, **kwargs)

    monkeypatch.setattr(sessions.AgentEngineSessionService, "__init__", recording_init)
    with caplog.at_level(logging.WARNING):
        app_module.create_app(tmp_path, web=False, extra_plugins=["wired_agent.plugins.Marker"])
    cleanup()

    (service,) = built
    assert service._agent_engine_id == "123456"
    assert service.ttl == "2592000s"
    assert service._api_client_http_options_override().retry_options.attempts == 5
    assert "replaced the 'agentengine' session service" not in caplog.text


def test_create_app_keeps_adks_server_on_the_app(wired):
    from fastapi.testclient import TestClient
    from google.adk.cli.api_server import ApiServer

    app = wired
    assert isinstance(app.state.adk_api_server, ApiServer)
    client = TestClient(app)
    response = client.get("/list-apps")
    assert response.status_code == 200
    assert "wired_agent" in response.text
    assert app.state.adk_api_server.agent_loader.list_agents() == ["wired_agent"]


def test_card_route_answers_get_head_and_revalidation(wired):
    from fastapi.testclient import TestClient

    app = wired
    card_path = "/a2a/wired_agent/.well-known/agent-card.json"
    headers = {"host": "dev.run.app", "x-forwarded-proto": "https"}
    with TestClient(app) as client:
        (route, *_rest) = [r for r in app.routes if r.path == card_path]
        assert {"GET", "HEAD"} <= route.methods

        response = client.get(card_path, headers=headers)
        assert response.status_code == 200
        etag = response.headers["etag"]
        assert re.fullmatch(r'W/"[0-9a-f]{64}"', etag)
        assert response.json()["supportedInterfaces"][0]["url"] == "https://dev.run.app/a2a/wired_agent"

        head = client.head(card_path, headers=headers)
        assert head.status_code == 200
        assert head.headers["etag"] == etag
        assert head.content == b""

        cached = client.get(card_path, headers={**headers, "if-none-match": etag})
        assert cached.status_code == 304
        assert cached.headers["etag"] == etag
        assert cached.content == b""

        missed = client.get(card_path, headers={**headers, "if-none-match": '"nope"'})
        assert missed.status_code == 200

        plain = client.get(card_path)
        assert plain.json()["supportedInterfaces"][0]["url"].startswith("http://testserver")


def test_jsonrpc_route_answers(wired):
    from fastapi.testclient import TestClient

    with TestClient(wired) as client:
        response = client.post(
            "/a2a/wired_agent", json={"jsonrpc": "2.0", "method": "message/send", "id": "1", "params": {}}
        )
    assert response.status_code == 200
    assert response.json()["error"]["code"] == -32602


def test_a2a_runner_gets_the_servers_plugins_and_stays_out_of_its_cache(wired, tmp_path, monkeypatch):
    from google.adk.cli.utils import cleanup
    from wired_agent.plugins import Marker

    app = wired
    if str(tmp_path) not in sys.path:
        sys.path.insert(0, str(tmp_path))
    module = importlib.import_module("wired_agent.a2a_agent")
    source = a2a.A2ARunner(app.state.adk_api_server, module, "wired_agent", sessions.SQLITE_SESSION_URI, None)

    runner = asyncio.run(source())
    assert runner.app is not module.a2a_app
    assert runner.app.root_agent is module.a2a_app.root_agent
    assert runner.app.name == module.a2a_app.name
    assert [p.name for p in module.a2a_app.plugins] == ["own"]  # the agent's own object is left alone
    assert any(isinstance(p, Marker) for p in runner.app.plugins)
    assert any(type(p).__name__ == "Marker" and getattr(p, "name", None) != "own" for p in runner.app.plugins)
    assert app.state.adk_api_server.runner_dict == {}

    closed = []

    async def fake_close(runners):
        closed.append(list(runners))

    monkeypatch.setattr(cleanup, "close_runners", fake_close)
    asyncio.run(source.close())
    assert closed == [[runner]]


def test_a2a_runner_can_be_built_again_for_the_same_agent_app(wired, tmp_path, monkeypatch):
    from google.adk.cli.utils import cleanup

    app = wired
    if str(tmp_path) not in sys.path:
        sys.path.insert(0, str(tmp_path))
    module = importlib.import_module("wired_agent.a2a_agent")

    first = a2a.A2ARunner(app.state.adk_api_server, module, "wired_agent", sessions.SQLITE_SESSION_URI, None)
    first_runner = asyncio.run(first())
    second = a2a.A2ARunner(app.state.adk_api_server, module, "wired_agent", sessions.SQLITE_SESSION_URI, None)
    second_runner = asyncio.run(second())

    assert [p.name for p in first_runner.app.plugins] == ["own", "wired_agent.plugins.Marker"]
    assert [p.name for p in second_runner.app.plugins] == ["own", "wired_agent.plugins.Marker"]
    assert first_runner.app.plugins[1] is not second_runner.app.plugins[1]
    assert [p.name for p in module.a2a_app.plugins] == ["own"]

    closed = []

    async def fake_close(runners):
        closed.append(list(runners))

    monkeypatch.setattr(cleanup, "close_runners", fake_close)
    asyncio.run(first.close())
    asyncio.run(second.close())
    assert closed == [[first_runner], [second_runner]]


def test_a2a_runner_survives_the_http_path_adding_plugins_to_the_same_app(tmp_path, monkeypatch):
    from google.adk.cli.utils import cleanup

    agent = tmp_path / "shared_agent"
    agent.mkdir()
    (agent / "__init__.py").write_text("")
    (agent / "plugins.py").write_text(
        "from google.adk.plugins.base_plugin import BasePlugin\n\n\n"
        "class Marker(BasePlugin):\n"
        "    pass\n"
    )
    (agent / "agent.py").write_text(
        "from google.adk.agents import LlmAgent\n"
        "from google.adk.apps import App\n"
        "from .plugins import Marker\n\n"
        'root_agent = LlmAgent(name="sa", model="gemini-2.0-flash")\n'
        'app = App(name="shared_agent", root_agent=root_agent, plugins=[Marker(name="own")])\n'
    )
    (agent / "a2a_agent.py").write_text(
        "from google.adk.a2a._compat import build_agent_card as _card\n"
        "from .agent import app as a2a_app\n\n\n"
        "async def build_agent_card(rpc_url):\n"
        '    return _card(name="sa", description="d", version="1.0", url=rpc_url, protocol_binding="JSONRPC", skills=())\n\n\n'
        "def token_request_converter(request, part_converter=None):\n"
        "    raise NotImplementedError\n"
    )
    saved_path = list(sys.path)
    saved_modules = {name for name in sys.modules if name.startswith("shared_agent")}
    try:
        app = app_module.create_app(tmp_path, web=False, extra_plugins=["shared_agent.plugins.Marker"])
        if str(tmp_path) not in sys.path:
            sys.path.insert(0, str(tmp_path))
        module = importlib.import_module("shared_agent.a2a_agent")
        source = a2a.A2ARunner(app.state.adk_api_server, module, "shared_agent", sessions.SQLITE_SESSION_URI, None)

        # First HTTP request: ADK appends its extra plugin to the shared App in place
        http_runner = asyncio.run(app.state.adk_api_server.get_runner_async("shared_agent"))
        assert [p.name for p in http_runner.app.plugins] == ["own", "shared_agent.plugins.Marker"]
        assert [p.name for p in module.a2a_app.plugins] == ["own", "shared_agent.plugins.Marker"]

        closed = []

        async def fake_close(runners):
            closed.append(list(runners))

        monkeypatch.setattr(cleanup, "close_runners", fake_close)

        a2a_runner = asyncio.run(source())
        assert [p.name for p in a2a_runner.app.plugins] == ["own", "shared_agent.plugins.Marker"]
        assert a2a_runner is not http_runner
        asyncio.run(source.close())
        assert closed == [[a2a_runner]]
    finally:
        sys.path[:] = saved_path
        for name in [n for n in sys.modules if n.startswith("shared_agent") and n not in saved_modules]:
            del sys.modules[name]


def test_agent_services_can_replace_the_agentengine_service_with_a_warning(tmp_path, monkeypatch, caplog):
    plain = tmp_path / "plain_agent"
    plain.mkdir()
    (plain / "__init__.py").write_text("")
    (plain / "agent.py").write_text(
        "from google.adk.agents import LlmAgent\n"
        'root_agent = LlmAgent(name="plain", model="gemini-2.0-flash")\n'
    )
    (tmp_path / "services.py").write_text(
        "from google.adk.cli.service_registry import get_service_registry\n"
        "from google.adk.sessions import InMemorySessionService\n\n"
        "get_service_registry().register_session_service('agentengine', lambda uri, **kwargs: InMemorySessionService())\n"
    )
    monkeypatch.setenv("GOOGLE_GENAI_USE_ENTERPRISE", "true")
    monkeypatch.setenv("AGENT_ENGINE_ID", "123456")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "my-project")
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "us-central1")
    saved_path = list(sys.path)
    saved_modules = {name for name in sys.modules if name.startswith(("plain_agent", "services"))}

    def cleanup():
        sys.path[:] = saved_path
        for name in [n for n in sys.modules if n.startswith(("plain_agent", "services")) and n not in saved_modules]:
            del sys.modules[name]

    try:
        with caplog.at_level(logging.WARNING):
            app_module.create_app(tmp_path, web=False)
        assert "replaced the 'agentengine' session service" in caplog.text
    finally:
        cleanup()

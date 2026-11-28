"""Test agent_engine_manager: agentplatform SDK port for Agent Engine management."""

import json
import os
import subprocess
import sys
import urllib.parse
from pathlib import Path
from types import SimpleNamespace

import pytest

# Add utils directory to path for imports
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "utils"))

import agent_engine_manager as aem

PROJECT = "test-project"
LOCATION = "us-central1"
LOCATION_DEPLOY = "us-east4"
ENGINE_NAME = "my-engine"
ENGINE_ID = "123"
ENGINE_RESOURCE = f"projects/{PROJECT}/locations/{LOCATION}/reasoningEngines/{ENGINE_ID}"
CREATE_OP = f"{ENGINE_RESOURCE}/operations/create-op"
DELETE_OP = f"{ENGINE_RESOURCE}/operations/delete-op"
CREATE_DESCRIPTION = "Agent Engine instance for session management only"

ENV_VARS = {
    "GOOGLE_CLOUD_PROJECT": PROJECT,
    "GOOGLE_CLOUD_LOCATION": LOCATION,
    "AGENT_ENGINE_NAME": ENGINE_NAME,
}


class FakeOperation:
    def __init__(self, name, done=True, error=None):
        self.name = name
        self.done = done
        self.error = error


def make_engine_resource(name=ENGINE_RESOURCE, display_name=ENGINE_NAME,
                         description=CREATE_DESCRIPTION, create_time="2026-01-01T00:00:00Z"):
    """A ReasoningEngine-like resource; `state` deliberately absent like the real SDK."""
    return SimpleNamespace(
        name=name,
        display_name=display_name,
        description=description,
        create_time=create_time,
    )


class FakeRuntime:
    def __init__(self, resource):
        self.api_resource = resource


class FakeClient:
    """Stands in for agentplatform.Client and records every call."""

    def __init__(self, recorder):
        self.recorder = recorder

    def __call__(self, project=None, location=None, **kwargs):
        self.recorder["clients"].append({"project": project, "location": location})
        return SimpleNamespace(runtimes=self._FakeRuntimes(self.recorder))

    class _FakeRuntimes:
        def __init__(self, recorder):
            self._recorder = recorder

        def list(self, config=None):
            self._recorder["calls"].append(("list", config))
            if self._recorder.get("list_error"):
                raise self._recorder["list_error"]
            return iter(FakeRuntime(resource) for resource in self._recorder.get("engines", []))

        def create(self, agent=None, config=None):
            self._recorder["calls"].append(("create", agent, config))
            if self._recorder.get("create_error"):
                raise self._recorder["create_error"]
            engines = self._recorder.get("engines", [])
            resource = engines[0] if engines else make_engine_resource()
            return FakeRuntime(resource)

        def delete(self, name, force=None, config=None):
            self._recorder["calls"].append(("delete", name, force))
            if self._recorder.get("delete_error"):
                raise self._recorder["delete_error"]
            return FakeOperation(name=f"{name}/operations/op1")

        def _get_agent_operation(self, *, operation_name, config=None):
            op = self._recorder.get("completed_operation") or FakeOperation(name=operation_name)
            self._recorder["calls"].append(("get_operation", operation_name))
            return op


@pytest.fixture
def recorder(monkeypatch):
    """Patch aem.agentplatform with a recording fake and control the environment."""
    rec = {"clients": [], "calls": []}
    monkeypatch.setattr(aem, "agentplatform", SimpleNamespace(Client=FakeClient(rec)))
    monkeypatch.setattr(aem, "load_environment_files", lambda agent_name=None: dict(ENV_VARS))
    for key, value in ENV_VARS.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("GOOGLE_CLOUD_LOCATION_DEPLOY", raising=False)
    return rec


# --- Arguments passed to the SDK -------------------------------------------


def test_client_gets_project_and_location_from_env(recorder):
    engine = make_engine_resource()
    recorder["engines"] = [engine]
    assert aem.create_agent_engine() == ENGINE_ID
    assert recorder["clients"] == [{"project": PROJECT, "location": LOCATION}]


def test_client_uses_location_deploy_override(recorder, monkeypatch):
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION_DEPLOY", LOCATION_DEPLOY)
    monkeypatch.setattr(aem, "load_environment_files",
                        lambda agent_name=None: {**ENV_VARS, "GOOGLE_CLOUD_LOCATION_DEPLOY": LOCATION_DEPLOY})
    recorder["engines"] = [make_engine_resource(name=f"projects/{PROJECT}/locations/{LOCATION_DEPLOY}/reasoningEngines/{ENGINE_ID}")]
    assert aem.create_agent_engine() == ENGINE_ID
    assert recorder["clients"][0] == {"project": PROJECT, "location": LOCATION_DEPLOY}


def test_list_passes_filter(recorder):
    recorder["engines"] = [make_engine_resource()]
    result = aem.list_agent_engines(PROJECT, LOCATION, ENGINE_NAME)
    assert recorder["calls"][0] == ("list", {"filter": f'display_name="{ENGINE_NAME}"'})
    assert [e["id"] for e in result] == [ENGINE_ID]


def test_list_without_filter_passes_none(recorder):
    result = aem.list_agent_engines(PROJECT, LOCATION)
    assert recorder["calls"][0] == ("list", None)
    assert result == []


def test_existing_engine_returns_id_and_skips_create(recorder, capsys):
    recorder["engines"] = [make_engine_resource()]
    engine_id = aem.check_existing_agent_engine(PROJECT, LOCATION, ENGINE_NAME)
    assert engine_id == ENGINE_ID
    assert recorder["calls"] == [("list", {"filter": f'display_name="{ENGINE_NAME}"'})]
    assert "Found existing agent engine:" in capsys.readouterr().out

    recorder["calls"].clear()
    assert aem.create_agent_engine() == ENGINE_ID
    assert not any(call[0] == "create" for call in recorder["calls"])


def test_create_passes_display_name_and_description(recorder):
    recorder["engines"] = []
    engine_id = aem.create_agent_engine()
    assert engine_id == ENGINE_ID
    creates = [call for call in recorder["calls"] if call[0] == "create"]
    assert creates == [("create", None, {"display_name": ENGINE_NAME, "description": CREATE_DESCRIPTION})]


def test_force_flag_skips_the_prompt_and_is_not_sent_to_the_api(recorder, monkeypatch):
    recorder["engines"] = [make_engine_resource()]

    def no_prompt(prompt=""):
        raise AssertionError("no prompt expected")

    monkeypatch.setattr("builtins.input", no_prompt)
    assert aem.delete_agent_engine(PROJECT, LOCATION, ENGINE_NAME, force=True) is True
    assert ("delete", ENGINE_RESOURCE, None) in recorder["calls"]
    assert not any(call[0] == "delete" and call[2] is True for call in recorder["calls"])


def test_delete_confirmed_by_y_answer(recorder, monkeypatch):
    recorder["engines"] = [make_engine_resource()]
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    assert aem.delete_agent_engine(PROJECT, LOCATION, ENGINE_NAME, force=False) is True
    assert [call for call in recorder["calls"] if call[0] == "delete"] == [
        ("delete", ENGINE_RESOURCE, None)]


def test_delete_refuses_when_no_engine_matches(recorder):
    recorder["engines"] = []
    assert aem.delete_agent_engine(PROJECT, LOCATION, ENGINE_NAME, force=True) is False
    assert not any(call[0] == "delete" for call in recorder["calls"])


def test_delete_refuses_when_multiple_engines_match(recorder):
    recorder["engines"] = [make_engine_resource(), make_engine_resource(name=ENGINE_RESOURCE + "-2")]
    assert aem.delete_agent_engine(PROJECT, LOCATION, ENGINE_NAME, force=True) is False
    assert not any(call[0] == "delete" for call in recorder["calls"])


def test_list_sdk_error_returns_empty_list(recorder, capsys):
    recorder["list_error"] = RuntimeError("boom")
    assert aem.list_agent_engines(PROJECT, LOCATION) == []
    assert "Error listing agent engines: boom" in capsys.readouterr().out


def test_check_existing_sdk_error_returns_none(recorder, capsys):
    recorder["list_error"] = RuntimeError("boom")
    assert aem.check_existing_agent_engine(PROJECT, LOCATION, ENGINE_NAME) is None
    assert "Error checking existing agent engines: boom" in capsys.readouterr().out


def test_delete_sdk_error_returns_false(recorder, capsys):
    recorder["engines"] = [make_engine_resource()]
    recorder["delete_error"] = RuntimeError("boom")
    assert aem.delete_agent_engine(PROJECT, LOCATION, ENGINE_NAME, force=True) is False
    assert "Error deleting agent engine: boom" in capsys.readouterr().out


def test_delete_failed_operation_returns_false(recorder, capsys):
    recorder["engines"] = [make_engine_resource()]
    recorder["completed_operation"] = FakeOperation(
        name=DELETE_OP, done=True, error={"code": 404, "message": "not found"})
    assert aem.delete_agent_engine(PROJECT, LOCATION, ENGINE_NAME, force=True) is False
    out = capsys.readouterr().out
    assert "Error deleting agent engine:" in out
    assert "404" in out
    assert "not found" in out


def test_failed_create_exits_1(recorder, capsys):
    recorder["engines"] = []
    recorder["create_error"] = RuntimeError("boom")
    with pytest.raises(SystemExit) as excinfo:
        aem.create_agent_engine()
    assert excinfo.value.code == 1
    assert "❌ Error creating agent engine: boom" in capsys.readouterr().out


def test_main_delete_exit_codes(recorder):
    recorder["engines"] = [make_engine_resource()]
    with pytest.raises(SystemExit) as excinfo:
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(sys, "argv", ["agent_engine_manager.py", "--delete", "--force"])
            aem.main()
    assert excinfo.value.code == 0

    recorder["engines"] = []
    with pytest.raises(SystemExit) as excinfo:
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(sys, "argv", ["agent_engine_manager.py", "--delete", "--force"])
            aem.main()
    assert excinfo.value.code == 1


# --- Requests the real SDK sends -------------------------------------------


def _capture_requests(client, delete_operation=None):
    """Patch the API client's lowest-level request function to record requests."""
    captured = []
    delete_operation = delete_operation or {"name": DELETE_OP, "done": True}

    def fake_request(http_method, path, request_dict, http_options=None):
        path_part, _, query_part = path.partition("?")
        captured.append({
            "method": http_method,
            "path": path_part,
            "query": {k: v for k, v in urllib.parse.parse_qs(query_part).items()},
            "body": {k: v for k, v in request_dict.items() if not k.startswith("_")},
        })
        if http_method == "get" and "/operations/" in path:
            if path.endswith("create-op"):
                body = {"name": CREATE_OP, "done": True,
                        "response": {"name": ENGINE_RESOURCE, "displayName": ENGINE_NAME}}
            else:
                body = delete_operation
        elif http_method == "get":
            body = {"reasoningEngines": [{"name": ENGINE_RESOURCE, "displayName": ENGINE_NAME,
                                          "description": CREATE_DESCRIPTION,
                                          "createTime": "2026-01-01T00:00:00Z"}]}
        elif http_method == "post":
            body = {"name": CREATE_OP, "done": True,
                    "response": {"name": ENGINE_RESOURCE, "displayName": ENGINE_NAME}}
        elif http_method == "delete":
            body = {"name": DELETE_OP, "done": True}
        else:
            raise AssertionError(f"Unexpected method: {http_method}")
        from google.genai.types import HttpResponse
        return HttpResponse(headers={}, body=json.dumps(body))

    client._api_client.request = fake_request
    return captured


@pytest.fixture
def real_client():
    from google.auth.credentials import AnonymousCredentials
    import agentplatform
    return agentplatform.Client(project="p", location="l", credentials=AnonymousCredentials())


def _use_real_client(monkeypatch, real_client):
    """Make the module return the real SDK client, on the fake transport."""
    monkeypatch.setattr(aem, "agentplatform", SimpleNamespace(
        Client=lambda project=None, location=None: real_client))


def test_real_list_sends_filter_query(real_client):
    captured = _capture_requests(real_client)
    runtimes = list(real_client.runtimes.list(config={"filter": f'display_name="{ENGINE_NAME}"'}))
    assert len(captured) == 1
    request = captured[0]
    assert request["method"] == "get"
    assert request["path"] == "reasoningEngines"
    assert request["query"] == {"filter": [f'display_name="{ENGINE_NAME}"']}
    assert request["body"] == {}
    assert runtimes[0].api_resource.name == ENGINE_RESOURCE
    assert runtimes[0].api_resource.display_name == ENGINE_NAME
    assert runtimes[0].api_resource.create_time
    assert getattr(runtimes[0].api_resource, "state", None) is None


def test_real_delete_sends_only_the_resource_name_and_waits(real_client, monkeypatch, capsys):
    captured = _capture_requests(real_client)
    _use_real_client(monkeypatch, real_client)
    assert aem.delete_agent_engine(PROJECT, LOCATION, ENGINE_NAME, force=True) is True
    assert [(request["method"], request["path"]) for request in captured] == [
        ("get", "reasoningEngines"),
        ("delete", ENGINE_RESOURCE),
        ("get", DELETE_OP),
    ]
    assert captured[0]["query"] == {"filter": [f'display_name="{ENGINE_NAME}"']}
    assert captured[1]["query"] == {}
    assert "force" not in captured[1]["body"]
    assert "Successfully deleted agent engine" in capsys.readouterr().out


def test_real_delete_failed_operation_reports_the_api_error(real_client, monkeypatch, capsys):
    _capture_requests(real_client, delete_operation={
        "name": DELETE_OP, "done": True,
        "error": {"code": 400, "message": "Agent engine has undeleted child resources.",
                  "status": "FAILED_PRECONDITION"}})
    _use_real_client(monkeypatch, real_client)
    assert aem.delete_agent_engine(PROJECT, LOCATION, ENGINE_NAME, force=True) is False
    out = capsys.readouterr().out
    assert "Error deleting agent engine: 400 FAILED_PRECONDITION" in out
    assert "Agent engine has undeleted child resources." in out
    assert "Successfully deleted" not in out


@pytest.mark.parametrize("missing", [
    "_await_operation", "_raise_for_operation_error", "_get_agent_operation"])
def test_real_delete_refuses_when_the_sdk_renamed_a_name(real_client, monkeypatch, capsys, missing):
    captured = _capture_requests(real_client)
    _use_real_client(monkeypatch, real_client)
    # Two are functions in the SDK's private runtimes utils; the third is a method on Runtimes.
    owner = type(real_client.runtimes) if missing == "_get_agent_operation" else aem._runtimes_utils
    monkeypatch.delattr(owner, missing)
    prompts = []
    monkeypatch.setattr("builtins.input", lambda prompt="": prompts.append(prompt) or "y")
    assert aem.delete_agent_engine(PROJECT, LOCATION, ENGINE_NAME, force=False) is False
    assert prompts == []
    assert [request["method"] for request in captured] == ["get"]
    out = capsys.readouterr().out
    assert "Nothing was deleted" in out
    assert missing in out


def test_real_create_sends_display_name_and_description(real_client):
    captured = _capture_requests(real_client)
    runtime = real_client.runtimes.create(
        config={"display_name": ENGINE_NAME, "description": CREATE_DESCRIPTION})
    assert captured[0]["method"] == "post"
    assert captured[0]["path"] == "reasoningEngines"
    assert captured[0]["body"] == {"displayName": ENGINE_NAME, "description": CREATE_DESCRIPTION}
    assert runtime.api_resource.name == ENGINE_RESOURCE
    assert runtime.api_resource.name.split("/")[-1] == ENGINE_ID


# --- Missing SDK ------------------------------------------------------------


def test_missing_sdk_exits_with_install_message():
    utils_dir = Path(__file__).resolve().parent.parent / "utils"
    code = (
        "import sys\n"
        f"sys.path.insert(0, {str(utils_dir)!r})\n"
        "sys.modules['agentplatform'] = None\n"
        "import agent_engine_manager\n"
    )
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.setdefault("AGENTS_DIR", "agents-examples")
    result = subprocess.run(
        [sys.executable, "-B", "-c", code],
        capture_output=True, text=True, env=env, check=False,
    )
    assert result.returncode != 0
    assert "pip install -r requirements.txt" in result.stdout
    assert result.stdout.count("\n") <= 2
    assert "Traceback" not in result.stdout
    assert "Traceback" not in result.stderr

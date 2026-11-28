"""Offline tests for adk_shared.sessions."""

import asyncio
import logging
import sys
from pathlib import Path

import pytest
import tenacity
import agentplatform
from google.adk.cli.service_registry import get_service_registry
from google.adk.utils.env_utils import is_enterprise_mode_enabled
from google.auth.credentials import AnonymousCredentials
from google.genai import _api_client, errors

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from adk_shared import sessions  # noqa: E402
from conftest import URI  # noqa: E402


# --- sessions ----------------------------------------------------------------------------


@pytest.mark.parametrize("raw, ttl", [("", None), ("30", "2592000s"), ("1", "86400s"), (" 7 ", "604800s")])
def test_session_ttl_from_env(monkeypatch, raw, ttl):
    monkeypatch.setenv("SESSION_TTL_DAYS", raw)
    assert sessions.session_ttl() == ttl


@pytest.mark.parametrize("raw", ["0", "-1", "30d", "1.5", "²"])
def test_invalid_session_ttl_stops_startup(monkeypatch, raw):
    monkeypatch.setenv("SESSION_TTL_DAYS", raw)
    with pytest.raises(ValueError, match="SESSION_TTL_DAYS must be a positive whole number"):
        sessions.session_ttl()


def test_registered_scheme_builds_the_service_with_ttl(monkeypatch):
    monkeypatch.setenv("SESSION_TTL_DAYS", "30")
    sessions.register_session_services()

    service = get_service_registry().create_session_service(URI, agents_dir=".")

    assert isinstance(service, sessions.AgentEngineSessionService)
    assert (service._project, service._location, service._agent_engine_id) == ("my-project", "us-central1", "123456")
    assert service.ttl == "2592000s"


@pytest.mark.parametrize(
    "uri", ["agentengine://projects/p/locations", "agentengine://", "agentengine://123456"]
)
def test_malformed_uri_is_rejected(uri):
    with pytest.raises(ValueError, match="Unsupported Agent Engine session URI"):
        sessions.agentengine_session_factory(uri)


def test_short_agent_engine_uri_reads_project_and_location_from_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "my-project")
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "us-central1")
    monkeypatch.setenv("SESSION_TTL_DAYS", "30")
    service = sessions.agentengine_session_factory("agentengine://123456", agents_dir=str(tmp_path))
    assert isinstance(service, sessions.AgentEngineSessionService)
    assert (service._project, service._location, service._agent_engine_id) == ("my-project", "us-central1", "123456")
    assert service.ttl == "2592000s"


def test_new_session_gets_the_ttl(created):
    service = sessions.AgentEngineSessionService(project="p", location="l", agent_engine_id="1", ttl="2592000s")
    asyncio.run(service.create_session(app_name="a", user_id="u", state={"k": "v"}, session_id="s1"))
    assert created == [{"app_name": "a", "user_id": "u", "state": {"k": "v"}, "session_id": "s1", "ttl": "2592000s"}]


@pytest.mark.parametrize(
    "expiry", [{"ttl": "3600s"}, {"expire_time": "2026-12-01T00:00:00Z"}, {"expireTime": "2026-12-01T00:00:00Z"}]
)
def test_caller_expiry_is_kept(created, expiry):
    service = sessions.AgentEngineSessionService(project="p", location="l", agent_engine_id="1", ttl="2592000s")
    asyncio.run(service.create_session(app_name="a", user_id="u", **expiry))
    assert created == [{"app_name": "a", "user_id": "u", "state": None, "session_id": None, **expiry}]


def test_no_ttl_when_unset(created):
    service = sessions.AgentEngineSessionService(project="p", location="l", agent_engine_id="1")
    asyncio.run(service.create_session(app_name="a", user_id="u"))
    assert "ttl" not in created[0]


def test_client_retries_transient_errors_only():
    retry_options = sessions.AgentEngineSessionService(
        project="p", location="l", agent_engine_id="1"
    )._api_client_http_options_override().retry_options
    retry_kwargs = _api_client.retry_args(retry_options)
    retry_kwargs["wait"] = tenacity.wait_none()
    calls = []

    async def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise errors.ServerError(503, {"error": {"code": 503, "status": "UNAVAILABLE"}})
        return "ok"

    async def denied():
        calls.append(1)
        raise errors.ClientError(403, {"error": {"code": 403, "status": "PERMISSION_DENIED"}})

    assert asyncio.run(tenacity.AsyncRetrying(**retry_kwargs)(flaky)) == "ok"
    assert len(calls) == 3
    calls.clear()
    with pytest.raises(errors.ClientError):
        asyncio.run(tenacity.AsyncRetrying(**retry_kwargs)(denied))
    assert len(calls) == 1


def _retried(policy, status, error_class):
    error = error_class(status, {"error": {"code": status}})
    state = tenacity.RetryCallState(None, None, (), {})
    state.set_exception((type(error), error, None))
    return bool(policy.retry(state))


def test_client_carries_the_retry_policy():
    service = sessions.AgentEngineSessionService(project="p", location="l", agent_engine_id="1")
    http_options = service._api_client_http_options_override()
    clients = {
        "default": agentplatform.Client(project="p", location="l", credentials=AnonymousCredentials()).aio,
        "override": agentplatform.Client(
            project="p", location="l", credentials=AnonymousCredentials(), http_options=http_options
        ).aio,
    }

    policies = {label: client._api_client._async_retry for label, client in clients.items()}
    assert policies["default"].stop.max_attempt_number == 1
    assert policies["override"].stop.max_attempt_number == 5
    assert [_retried(policies["override"], code, errors.ServerError) for code in (500, 502, 503, 504)] == [True] * 4
    assert [_retried(policies["override"], code, errors.ClientError) for code in (400, 403)] == [False, False]
    assert _retried(policies["override"], 429, errors.ClientError) is True


def test_adk_builds_the_service_client_with_the_retry_policy(monkeypatch):
    """The override reaches the client ADK builds for the service (`_build_api_client`, one per event loop)."""
    real_client = agentplatform.Client
    received = {}

    def client(**kwargs):
        received.update(kwargs)
        return real_client(**kwargs, credentials=AnonymousCredentials())

    monkeypatch.setattr(agentplatform, "Client", client)
    service = sessions.AgentEngineSessionService(project="p", location="l", agent_engine_id="1")
    api_client = service._get_api_client()

    retry_options = received["http_options"].retry_options
    assert retry_options.attempts == 5
    assert retry_options.http_status_codes == [408, 429, 500, 502, 503, 504]
    policy = api_client._api_client._async_retry
    assert policy.stop.max_attempt_number == 5
    assert [_retried(policy, code, errors.ServerError) for code in (500, 502, 503, 504)] == [True] * 4
    assert [_retried(policy, code, errors.ClientError) for code in (400, 403)] == [False, False]
    assert _retried(policy, 429, errors.ClientError) is True


def test_retry_backoff_matches_the_documented_budget():
    wait = _api_client.retry_args(sessions.SESSION_RETRY_OPTIONS)["wait"]

    class Attempt:
        def __init__(self, number):
            self.attempt_number = number

    delays = [wait(Attempt(number)) for number in range(1, 5)]
    assert [int(delay) for delay in delays] == [1, 2, 4, 8]  # the jitter never reaches a full second
    assert sum(delays) < 19  # 1 + 2 + 4 + 8 = 15 seconds of backoff, plus under 4 of jitter: the documented 19 seconds at most


def test_session_uri_uses_agent_engine_in_enterprise_mode(monkeypatch):
    monkeypatch.setenv("GOOGLE_GENAI_USE_ENTERPRISE", "true")
    monkeypatch.setenv("AGENT_ENGINE_ID", "123456")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "my-project")
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "global")
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION_DEPLOY", "us-central1")
    assert sessions.session_service_uri() == URI


def test_session_uri_honours_the_legacy_vertexai_variable(monkeypatch):
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "true")
    monkeypatch.setenv("AGENT_ENGINE_ID", "123456")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "my-project")
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "us-central1")
    assert sessions.session_service_uri() == URI


@pytest.mark.parametrize("value", ["true", "TRUE", "1", "false", "0", "yes", "on", "", " true"])
def test_enterprise_flag_follows_google_adk(monkeypatch, value):
    monkeypatch.setenv("GOOGLE_GENAI_USE_ENTERPRISE", value)
    assert sessions.enterprise_mode() == is_enterprise_mode_enabled()


def test_enterprise_flag_one_selects_agent_engine_sessions(monkeypatch):
    monkeypatch.setenv("GOOGLE_GENAI_USE_ENTERPRISE", "1")
    monkeypatch.setenv("AGENT_ENGINE_ID", "123456")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "my-project")
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "us-central1")
    assert sessions.session_service_uri() == URI


def test_legacy_enterprise_flag_one_selects_agent_engine_sessions(monkeypatch):
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "1")
    monkeypatch.setenv("AGENT_ENGINE_ID", "123456")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "my-project")
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "us-central1")
    assert sessions.session_service_uri() == URI


def test_unrecognized_enterprise_flag_warns(monkeypatch, caplog):
    monkeypatch.setenv("GOOGLE_GENAI_USE_ENTERPRISE", "yes")
    with caplog.at_level(logging.WARNING):
        assert sessions.enterprise_mode() is False
    assert "GOOGLE_GENAI_USE_ENTERPRISE='yes' is not recognized" in caplog.text
    caplog.clear()
    monkeypatch.setenv("GOOGLE_GENAI_USE_ENTERPRISE", "1")
    sessions.enterprise_mode()
    assert "not recognized" not in caplog.text


@pytest.mark.parametrize("enterprise, engine_id", [("true", None), ("false", "123456"), (None, None)])
def test_session_uri_falls_back_to_sqlite(monkeypatch, enterprise, engine_id):
    if enterprise:
        monkeypatch.setenv("GOOGLE_GENAI_USE_ENTERPRISE", enterprise)
    if engine_id:
        monkeypatch.setenv("AGENT_ENGINE_ID", engine_id)
    assert sessions.session_service_uri() == sessions.SQLITE_SESSION_URI


def test_artifact_uri(monkeypatch):
    assert sessions.artifact_service_uri() is None
    monkeypatch.setenv("ARTIFACT_BUCKET", "bucket")
    assert sessions.artifact_service_uri() == "gs://bucket"

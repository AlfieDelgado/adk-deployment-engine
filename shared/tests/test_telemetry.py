"""Offline tests for adk_shared.telemetry."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from adk_shared import telemetry  # noqa: E402


# --- telemetry ---------------------------------------------------------------------------


def test_telemetry_off_by_default(monkeypatch):
    monkeypatch.setenv("K_SERVICE", "svc")
    assert telemetry.otel_to_cloud() is False


def test_telemetry_off_outside_cloud_run(monkeypatch):
    monkeypatch.setenv("OTEL_TO_CLOUD", "true")
    assert telemetry.otel_to_cloud() is False


def test_telemetry_on_cloud_run_defaults_content_off(monkeypatch):
    monkeypatch.setenv("OTEL_TO_CLOUD", "true")
    monkeypatch.setenv("K_SERVICE", "svc")
    assert telemetry.otel_to_cloud() is True
    assert telemetry.os.environ[telemetry.CONTENT_IN_SPANS_VAR] == "false"


def test_telemetry_keeps_an_explicit_content_setting(monkeypatch):
    monkeypatch.setenv("OTEL_TO_CLOUD", "true")
    monkeypatch.setenv("K_SERVICE", "svc")
    monkeypatch.setenv(telemetry.CONTENT_IN_SPANS_VAR, "true")
    assert telemetry.otel_to_cloud() is True
    assert telemetry.os.environ[telemetry.CONTENT_IN_SPANS_VAR] == "true"


@pytest.mark.parametrize(
    "value, expected",
    [("1", True), ("TRUE", True), ("true", True), ("false", False), ("0", False), ("yes", False), ("on", False)],
)
def test_telemetry_flag_shares_the_enterprise_rule(monkeypatch, value, expected):
    monkeypatch.setenv("OTEL_TO_CLOUD", value)
    monkeypatch.setenv("K_SERVICE", "svc")
    assert telemetry.otel_to_cloud() is expected


def test_telemetry_stops_without_the_gcp_extra(monkeypatch):
    monkeypatch.setattr(
        telemetry,
        "missing_exporters",
        lambda: ["opentelemetry-exporter-gcp-logging", "opentelemetry-exporter-otlp-proto-http"],
    )
    monkeypatch.setenv("OTEL_TO_CLOUD", "true")
    monkeypatch.setenv("K_SERVICE", "svc")
    with pytest.raises(ImportError, match=r"google-adk\[gcp\]") as exc_info:
        telemetry.otel_to_cloud()
    message = str(exc_info.value)
    assert "opentelemetry-exporter-gcp-logging" in message
    assert "opentelemetry-exporter-otlp-proto-http" in message


def test_cloud_exporters_are_installed_here():
    assert telemetry.missing_exporters() == []


def test_missing_exporters_reports_by_package(monkeypatch):
    real_find_spec = telemetry.importlib.util.find_spec

    def fake_find_spec(module):
        if module == "opentelemetry.exporter.cloud_logging":
            return None
        if module == "opentelemetry.resourcedetector.gcp_resource_detector":
            raise ModuleNotFoundError(module)
        return real_find_spec(module)

    monkeypatch.setattr(telemetry.importlib.util, "find_spec", fake_find_spec)
    assert telemetry.missing_exporters() == [
        "opentelemetry-exporter-gcp-logging",
        "opentelemetry-resourcedetector-gcp",
    ]

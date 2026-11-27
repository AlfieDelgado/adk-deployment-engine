"""Telemetry opt-in for deployed ADK apps.

`OTEL_TO_CLOUD=true` exports ADK traces, metrics and logs to Cloud Trace, Cloud
Monitoring and Cloud Logging, on Cloud Run only (`K_SERVICE` set). When it is on,
`ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS` defaults to "false" (spans then hold no prompts,
model answers, tool arguments or tool results); set it explicitly to override.

Exporting needs google-adk's `gcp` extra. When it is missing the app stops at startup
with an `ImportError` instead of running without telemetry.
"""

import importlib.util
import logging
import os

from . import env

logger = logging.getLogger(__name__)

CONTENT_IN_SPANS_VAR = "ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS"
# What google.adk.telemetry.google_cloud imports to export to Google Cloud, with the pip package of each
CLOUD_EXPORT_MODULES = {
    "opentelemetry.exporter.otlp.proto.http.trace_exporter": "opentelemetry-exporter-otlp-proto-http",
    "opentelemetry.exporter.cloud_logging": "opentelemetry-exporter-gcp-logging",
    "opentelemetry.resourcedetector.gcp_resource_detector": "opentelemetry-resourcedetector-gcp",
}


def missing_exporters() -> list[str]:
    """The pip packages of the cloud exporters that are not installed."""
    missing = []
    for module, package in CLOUD_EXPORT_MODULES.items():
        try:
            installed = importlib.util.find_spec(module) is not None
        except ModuleNotFoundError:  # a parent package such as opentelemetry.exporter is absent
            installed = False
        if not installed:
            missing.append(package)
    return missing


def otel_to_cloud() -> bool:
    """Whether to export telemetry to Google Cloud; sets the content default when it does."""
    if not env.enabled("OTEL_TO_CLOUD"):
        return False
    if not os.getenv("K_SERVICE"):
        logger.info("OTEL_TO_CLOUD is set but this is not Cloud Run: telemetry is not exported")
        return False
    missing = missing_exporters()
    if missing:
        raise ImportError(
            "OTEL_TO_CLOUD=true needs google-adk's 'gcp' extra (pip install 'google-adk[gcp]'); "
            "missing: " + ", ".join(missing)
        )
    os.environ.setdefault(CONTENT_IN_SPANS_VAR, "false")
    logger.info(
        f"Exporting telemetry to Google Cloud ({CONTENT_IN_SPANS_VAR}={os.environ[CONTENT_IN_SPANS_VAR]})"
    )
    return True

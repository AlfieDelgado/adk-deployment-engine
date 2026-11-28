"""How the runtime reads feature flags from the environment."""

import logging
import os

# The values google-adk and google-genai accept for GOOGLE_GENAI_USE_ENTERPRISE and
# GOOGLE_GENAI_USE_VERTEXAI: `true` or `1`, in any letter case, turn the feature on.
TRUTHY = ("true", "1")
FALSEY = ("false", "0", "")

logger = logging.getLogger(__name__)


def is_enabled(value: str | None) -> bool:
    """Whether a flag value turns a feature on."""
    return value is not None and value.lower() in TRUTHY


def enabled(name: str) -> bool:
    """Whether environment variable `name` turns a feature on.

    A value that is neither truthy nor falsey is off, and logged as a warning: google-adk reads
    GOOGLE_GENAI_USE_ENTERPRISE with this same rule, so another spelling would quietly split an
    app's sessions from its model calls.
    """
    value = os.environ.get(name)
    if value is None:
        return False
    if value.lower() not in TRUTHY + FALSEY:
        logger.warning(f"{name}={value!r} is not recognized: only 'true' or '1' turn it on")
    return is_enabled(value)

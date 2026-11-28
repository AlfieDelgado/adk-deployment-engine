"""The google-adk range is written in several places that must move together."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def google_adk_requirement(text):
    """The `google-adk[...]<spec>` line at the start of a line in `text`."""
    return re.search(r"^google-adk\[[^\]]+\]\S+", text, re.MULTILINE).group(0)


def pyproject_server_requirement():
    """The quoted `google-adk[...]<spec>` in the `server` extra of `pyproject.toml`."""
    return re.search(r'"(google-adk\[[^\]]+\][^"]+)"', (ROOT / "pyproject.toml").read_text()).group(1)


def test_the_two_pins_carry_the_same_range():
    server = pyproject_server_requirement()
    quickstart = google_adk_requirement((ROOT / "agents-examples/quickstart/requirements.txt").read_text())
    assert quickstart == server


def test_ci_pins_the_floor_of_that_range():
    floor = re.search(r">=(\d+\.\d+\.\d+)", pyproject_server_requirement()).group(1)
    job = yaml.safe_load((ROOT / ".github/workflows/test.yml").read_text())["jobs"]["test"]
    assert job["strategy"]["matrix"]["adk"] == [f"=={floor}", "locked"]
    pin = next(step for step in job["steps"] if step.get("name") == "Pin google-adk floor")["run"]
    assert "uv pip install" in pin
    assert '"google-adk[gcp,a2a]${{ matrix.adk }}"' in pin

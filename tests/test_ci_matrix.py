"""The google-adk range is written in several places that must move together."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def google_adk_requirement(text):
    """The `google-adk[...]<spec>` line at the start of a line in `text`."""
    return re.search(r"^google-adk\[[^\]]+\]\S+", text, re.MULTILINE).group(0)


def test_the_three_pins_carry_the_same_range():
    root = google_adk_requirement((ROOT / "requirements.txt").read_text())
    quickstart = google_adk_requirement((ROOT / "agents-examples/quickstart/requirements.txt").read_text())
    setup = re.search(r'"(google-adk\[[^\]]+\][^"]+)"', (ROOT / "shared/setup.py").read_text()).group(1)
    assert quickstart == root
    assert setup == root


def test_ci_pins_the_floor_of_that_range():
    floor = re.search(r">=(\d+\.\d+\.\d+)", google_adk_requirement((ROOT / "requirements.txt").read_text())).group(1)
    job = yaml.safe_load((ROOT / ".github/workflows/test.yml").read_text())["jobs"]["test"]
    assert job["strategy"]["matrix"]["adk"] == [f"=={floor}", ""]
    install = next(step for step in job["steps"] if step.get("name") == "Install dependencies")["run"]
    assert 'pip install "google-adk[gcp,a2a]${{ matrix.adk }}"' in install

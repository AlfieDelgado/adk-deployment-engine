"""Test docker_builder: v0.4.0 build behavior with requirements copied untouched."""

import shutil
import sys
from pathlib import Path

import pytest

# Add utils directory to path for imports
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "utils"))

import docker_builder

GIT_URL = "adk-shared @ git+https://github.com/AlfieDelgado/adk-deployment-engine.git@v0.6.0#subdirectory=shared"
TEMPLATE_MAIN = "from adk_shared.app import create_app\napp = create_app()\n"


def make_engine(root):
    """Create a fake deployment engine directory with main.py and Dockerfile.template."""
    engine = root / "adk-deployment-engine"
    engine.mkdir(parents=True)
    (engine / "main.py").write_text(TEMPLATE_MAIN)
    (engine / "Dockerfile.template").write_text(
        "COPY requirements.txt .\nRUN pip install --no-cache-dir -r requirements.txt\nCOPY . .\n"
    )
    return engine


def make_agent(root, name, files):
    """Create a fake agent directory with the given files (str written as text, bytes as-is)."""
    agent = root / "agents-examples" / name
    agent.mkdir(parents=True)
    (agent / "__init__.py").write_text("")
    for filename, content in files.items():
        if isinstance(content, bytes):
            (agent / filename).write_bytes(content)
        else:
            (agent / filename).write_text(content)
    return agent


@pytest.fixture
def fake_engine(tmp_path, monkeypatch):
    """A fake engine inside a fake parent project, selected via DEPLOYMENT_ENGINE_DIR."""
    engine = make_engine(tmp_path)
    monkeypatch.setenv("DEPLOYMENT_ENGINE_DIR", "adk-deployment-engine")
    monkeypatch.setattr(docker_builder, "engine_dir", lambda: engine)
    return engine


@pytest.fixture
def build(fake_engine, tmp_path):
    """Create a fake agent and return its build directory, cleaning it up afterwards."""
    build_dirs = []

    def _build(name, files):
        make_agent(tmp_path, name, files)
        build_dir = docker_builder.create_build_directory(name, {})
        assert build_dir is not None, "create_build_directory failed"
        build_dirs.append(build_dir)
        return build_dir

    yield _build
    for build_dir in build_dirs:
        shutil.rmtree(build_dir, ignore_errors=True)


def test_requirements_are_copied_untouched(build):
    """The agent's requirements.txt lands in the build directory byte for byte, with no vendored copy."""
    requirements = f"google-adk[gcp,a2a]>=2.12.0,<3\n{GIT_URL}"
    build_dir = build("quickstart1", {"requirements.txt": requirements})
    assert (build_dir / "requirements.txt").read_text() == requirements
    assert not (build_dir / "adk-shared").exists()


def test_agent_without_requirements_gets_an_empty_file(build):
    """An agent without requirements.txt gets an empty requirements.txt in the build directory."""
    build_dir = build("empty1", {})
    assert (build_dir / "requirements.txt").exists()
    assert (build_dir / "requirements.txt").read_text() == ""


def test_system_packages_are_installed_without_recommends():
    """System packages are installed with --no-install-recommends, then the apt lists cache is removed."""
    content = docker_builder.modify_dockerfile_template(
        "my-agent", {"docker": {"system_packages": ["git-core"]}}
    )
    apt_line = "RUN apt-get update && apt-get install -y --no-install-recommends \\"
    assert apt_line in content
    assert content.index(apt_line) < content.index("git-core") < content.index("&& rm -rf /var/lib/apt/lists/*")


def test_no_apt_step_without_system_packages():
    """No apt step and no leftover placeholder when there are no system packages."""
    for config in ({"docker": {"system_packages": []}}, {}):
        content = docker_builder.modify_dockerfile_template("my-agent", config)
        assert "apt-get" not in content
        assert "SYSTEM_PACKAGES_PLACEHOLDER" not in content


def test_dockerfile_has_no_vendored_copy():
    """The real template installs requirements straight from pip, with no vendored adk-shared copy."""
    content = docker_builder.modify_dockerfile_template("my-agent", {})
    assert "COPY adk-shared" not in content
    assert content.index("COPY requirements.txt .") < content.index("RUN pip install") < content.index("COPY . .")

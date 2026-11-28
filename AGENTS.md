# AGENTS.md

This file provides guidance to AI coding agents when working with code in this repository.

## Project Overview

ADK Agents Deployment Engine is a dynamic deployment system for Google ADK (Agent Development Kit) agents. It provides per-agent configuration via YAML, automated Google Cloud Run deployment, and comprehensive secret management through Google Secret Manager.

**Core Runtime**: `main.py` - FastAPI app using Google ADK CLI, supports Vertex AI Agent Engine or SQLite for sessions.

## Commands

### Setup
```bash
# Install uv (standalone installer) and the Python dependencies
curl -LsSf https://astral.sh/uv/install.sh | sh
uv sync --all-extras

# Enable required Google Cloud APIs
make enable-services

# List available agents
make list-agents
```

### Deployment
```bash
# Full deployment (sets env vars/secrets from .env files)
make deploy <agent>              # Production (no prefix)
make deploy <agent> dev          # Dev environment (dev-{service} prefix)
make deploy <agent> stag         # Staging environment (stag-{service} prefix)

# Code-only deployment (preserves existing env vars/secrets - for CI/CD)
make deploy-code-only <agent>
make deploy-code-only <agent> dev
make deploy-code-only <agent> stag
```

### Testing & Debugging
```bash
# Dry-run deployments (simulate without executing)
make deploy-dry <agent>
make deploy-code-only-dry <agent>

# Test individual components
make test-build <agent>          # Test build directory structure
make test-dockerfile <agent>     # Test Dockerfile generation
uv run pytest                    # Engine and runtime tests (what CI runs; here: AGENTS_DIR=agents-examples)
# The make targets run their scripts through `uv run` (the standalone uv)
```

### Agent Engine Management
```bash
make create-agent-engine <agent>   # Create Vertex AI Agent Engine (requires AGENT_ENGINE_NAME env var)
make list-agent-engines <agent>    # List agent engines for specific agent
make delete-agent-engine <agent>   # Delete agent engine
```

### Utility
```bash
make delete <agent>  # Delete Cloud Run service (reads service_name from config.yaml)
```

### Python CLI (Alternative to Make)
```bash
python utils/deploy_agent.py --deploy <agent> [--dev|--stag] [--dry-run] [--preserve-env] [--verbose]
python utils/deploy_agent.py --list
python utils/deploy_agent.py test build <agent>
python utils/deploy_agent.py test dockerfile <agent>
python utils/agent_engine_manager.py <agent> [--list|--delete]
```

## Architecture

### Directory Structure
```
adk-deployment-engine/
├── main.py                      # FastAPI agent runtime (uses Google ADK)
├── makefile                     # CLI deployment interface
├── Dockerfile.template          # Image template
├── pyproject.toml               # The one package (xolo); extras: server, cli
├── uv.lock                      # Committed uv lockfile
├── .python-version              # 3.13
├── agents-examples/             # Example agents
│   └── quickstart/
├── src/xolo/                    # Installable package
│   └── server/                  # Runtime the deployed agents serve (import xolo.server)
│       ├── helpers.py           # .env loading
│       ├── env.py               # Flag parsing (true/1)
│       ├── telemetry.py         # OTEL_TO_CLOUD opt-in
│       ├── sessions.py          # Agent Engine sessions with retries, or SQLite
│       ├── app.py               # create_app(): the template main.py's runtime
│       └── a2a.py               # A2A entry point (/a2a/<agent>)
├── tests/                       # Engine tests (conftest.py sets AGENTS_DIR)
│   └── server/                  # Runtime tests
└── utils/                       # Deployment utilities
    ├── deploy_agent.py          # Main orchestrator
    ├── cloud_deployer.py        # Google Cloud Run deployment
    ├── docker_builder.py        # Dockerfile generation
    ├── env_manager.py           # Environment variable handling
    ├── run_hooks.py             # Pre/post-deploy hooks
    ├── agent_engine_manager.py  # Vertex AI Agent Engine ops
    ├── makefile_helper.py       # Makefile utilities
    └── testing_utils.py         # Testing helpers
```

### Deployment Flow

1. **Config Loading**: `config.yaml` loaded from `agents/{agent}/`
2. **Environment Variables**: 3-tier priority system (Secret Manager → `.env.secrets` → global `.env`)
3. **Build Preparation**: Create isolated build directory with generated Dockerfile
4. **Cloud Run Deploy**: Execute `gcloud run deploy` with flags from config

### Environment Variable Priority

| Priority | Source | Location |
|----------|--------|----------|
| 1 (Highest) | Google Secret Manager | `agents/{agent}/config.yaml` `--update-secrets` flags |
| 2 (Medium) | Agent-specific secrets | `agents/{agent}/.env.secrets` |
| 3 (Lowest) | Global environment | Project root `.env` |

### Variable Syntax

Use shell-style `${VAR_NAME}` syntax in `config.yaml` for substitution:
```yaml
cloud_run:
  additional_flags:
    - --service-account=${SERVICE_ACCOUNT}
    - --update-secrets=API_KEY=${SECRET_NAME}:latest
```

## Submodule Usage

This project can be used as a git submodule. Two key environment variables control module resolution:

- **`AGENTS_DIR`**: Override agents directory (default: `agents`)
- **`DEPLOYMENT_ENGINE_DIR`**: Path to deployment engine (default: `.`)

Pin the `adk-shared` line in each agent's `requirements.txt` to the same version as the submodule (see [SUBMODULE.md](SUBMODULE.md)).

When using as submodule, create a wrapper makefile:
```makefile
AGENTS_DIR := agents
DEPLOYMENT_ENGINE_DIR := adk-deployment-engine
include adk-deployment-engine/makefile
```

## Agent Configuration

Each agent has a `config.yaml` with per-agent settings:

```yaml
description: Agent description
tags: [production, customer-support]

docker:
  base_image: python:3.13-slim
  system_packages: [git]  # Optional; needed when requirements.txt installs from git

cloud_run:
  service_name: my-agent
  gcp_project: my-project-id     # Required for GitHub Actions
  gcp_location: us-central1      # Required for GitHub Actions
  additional_flags:
    - --memory=2Gi
    - --cpu=1
    - --timeout=600s
    - --min-instances=0
    - --max-instances=10
    - --service-account=${SERVICE_ACCOUNT}
    - --update-secrets=API_KEY=${SECRET_NAME}:latest
```

## GitHub Actions CI/CD

The deployment engine includes reusable workflows:
- `detect-changes.yml` - Detects which agents changed
- `deploy.yml` - Reusable deployment workflow

Users create a caller workflow (see `.github/workflows/CI_CD.md`) that:
1. Runs on push/PR merge to `dev`, `stag`, `main`
2. Uses `--code-only` deployment to preserve env vars
3. Requires `GCP_SA_KEY` secret with proper IAM roles

**Note**: CI/CD is disabled in this repo by default (controlled by `ENABLE_CI_CD` variable).

## Git Workflow

| Branch | Purpose | Environment |
|--------|---------|-------------|
| `main` | Production-ready code | Production |
| `dev` | Integration testing | Development |
| `stag` | Pre-production staging | Staging |
| `feat/*` | Feature development | - |
| `fix/*` | Bug fixes | - |

**Merging**: Rebase and merge only (enforced via branch protection)

**PR Approval**: Required for `main`, `dev`, `stag` (see `.github/CODEOWNERS`)

**Conventional Commits**: Use `feat:`, `fix:`, `docs:`, `chore:`, etc.

## Key Environment Variables

### Global (.env)
- `GOOGLE_CLOUD_PROJECT` - Google Cloud project ID (required)
- `GOOGLE_CLOUD_LOCATION` - Default GCP region (required)
- `GOOGLE_CLOUD_LOCATION_DEPLOY` - Deployment region (optional, falls back to `GOOGLE_CLOUD_LOCATION`)
- `GOOGLE_GENAI_USE_ENTERPRISE` - Auth mode: `true` for enterprise (Vertex AI), `false` for Gemini API (legacy alias `GOOGLE_GENAI_USE_VERTEXAI` still honored as fallback)
- `GOOGLE_API_KEY` - API key (used when enterprise mode is false)
- `ARTIFACT_BUCKET` - GCS bucket for artifacts (optional)

### Agent-Specific (.env.secrets)
- `AGENT_ENGINE_ID` - Vertex AI Agent Engine ID (for session management)
- `SERVICE_ACCOUNT` - Cloud Run service account email
- `SECRET_NAME` - Google Secret Manager secret name
- `SESSION_TTL_DAYS` - Days before new Agent Engine sessions expire (optional, positive whole number)
- `OTEL_TO_CLOUD` - `true` exports ADK telemetry to Google Cloud (Cloud Run only)
- `A2A_TASK_STORE_URI` - Where A2A tasks are kept: `memory` (default) or a SQLAlchemy async URL, for agents with an `a2a_agent.py`

### Agent Engine Creation
- `AGENT_ENGINE_NAME` - Display name for the Agent Engine (required when running `make create-agent-engine`)

## Important Notes

1. **Never log environment variable values** - Use variable names only in logs
2. **Docker base image**: Defaults to `python:3.13-slim`
3. **Service naming**: `{prefix}{service_name}` where prefix is `dev-`, `stag-`, or empty
4. **First deployment**: Must be done manually with `make deploy <agent>` before CI/CD can use `--code-only`
5. **Secret Manager format**: `ENV_VAR=SECRET_NAME:VERSION` in `--update-secrets` flags
6. **Flag variables** take `true` or `1`; `false`, `0` or empty turn them off and other values log a warning, as google-adk does for `GOOGLE_GENAI_USE_ENTERPRISE`
7. **google-adk is constrained in two places that move together**: the `server` extra of `pyproject.toml` and the quickstart's `requirements.txt`. CI tests the floor of that range (the pin in `.github/workflows/test.yml`) and the locked version. From 2.12.0 the `gcp` extra installs `google-cloud-agentplatform` and no longer `google-cloud-aiplatform`, so nothing installs `vertexai`: do not import it. `utils/agent_engine_manager.py` imports `agentplatform`, which the `cli` extra of `pyproject.toml` lists directly
8. **`adk-shared` comes from GitHub (interim)**: each agent's `requirements.txt` installs it (`adk-shared @ git+https://github.com/AlfieDelgado/adk-deployment-engine.git@<tag>#subdirectory=shared`). Every agent that uses the template `main.py` needs that line, the image needs git (`docker.system_packages`), and the line's version must match the engine submodule — until the server ships from the package itself
9. **Release tags** are `vX.Y.Z` and match the version in `pyproject.toml`
10. **`make delete-agent-engine` waits through three private names of the `agentplatform` SDK**: `_runtimes_utils._await_operation`, `_runtimes_utils._raise_for_operation_error` and `Runtimes._get_agent_operation`, because its delete returns an operation with no public way to wait. They are resolved before anything is deleted, and `tests/test_agent_engine_manager.py` runs the delete against the real SDK, so a rename fails in CI. `--force` skips the confirmation prompt only: the API's `force`, which also deletes child resources such as sessions, is never sent.

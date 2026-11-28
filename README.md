# ADK Agents Deployment Engine

Dynamic deployment system for ADK agents with per-agent configuration, Google Cloud Run integration, and comprehensive secret management.

## 📑 Table of Contents

- [🚀 Quick Start](#-quick-start)
- [🔗 As Git Sub-module](#-as-git-sub-module)
- [🤖 GitHub Actions](#-github-actions)
- [⚙️ Core Concepts](#️-core-concepts)
- [📦 Shared Utilities Package](#-shared-utilities-package)
  - [App runtime](#app-runtime)
  - [Installing a specific version of adk-shared](#installing-a-specific-version-of-adk-shared)
- [🔧 Agent Configuration](#-agent-configuration)
- [🚀 Deployment Commands](#-deployment-commands)
  - [Deployment Hooks](#deployment-hooks)
- [📋 Configuration Examples](#-configuration-examples)
- [🔐 Environment Setup](#-environment-setup)
- [🐛 Troubleshooting](#-troubleshooting)
- [🤝 Contributing](#-contributing)
- [📄 License](#-license)

---

## 🚀 Quick Start

```bash
# 1. Install uv (standalone installer) and the Python dependencies
curl -LsSf https://astral.sh/uv/install.sh | sh
uv sync --all-extras

# 2. Run the tests
uv run pytest

# 3. Set up global configuration
cp .env.example .env
# Edit .env with your Google Cloud project settings

# 4. Configure your agent
cd agents-examples/quickstart/
# Edit config.yaml and .env.secrets

# 5. Deploy your agent
make deploy quickstart
```

## 🔗 As Git Sub-module

Use this deployment engine as a sub-module in your own projects while keeping your agents private.

### Quick Setup

```bash
# 1. Add this repository as a sub-module
git submodule add https://github.com/AlfieDelgado/adk-deployment-engine.git

# 2. Create your makefile
cat > makefile << 'EOF'
AGENTS_DIR := agents
DEPLOYMENT_ENGINE_DIR := adk-deployment-engine
include adk-deployment-engine/makefile
EOF

# 3. Create your agents directory and set up environment
mkdir agents
cp adk-deployment-engine/.env.example .env
```

**All make commands work identically to standalone usage**:

```bash
make deploy your-agent
make list-agents
make delete your-agent
```

> **📚 Complete sub-module guide**: See [SUBMODULE.md](SUBMODULE.md) for detailed setup instructions and advanced usage.

## 🤖 GitHub Actions

Automatically deploy agents to Cloud Run when code merges to `dev`, `stag`, or `main` branches.

### Quick Setup

1. **Add GitHub Secret** (`GCP_SA_KEY`) with your service account JSON
2. **Configure each agent** with `gcp_project` and `gcp_location` in `config.yaml`
3. **Create caller workflow** - see [.github/workflows/CI_CD.md](.github/workflows/CI_CD.md)

### How It Works

| Branch | Service Name | Example |
|--------|-------------|---------|
| `dev` | `dev-{service}` | `dev-my-agent` |
| `stag` | `stag-{service}` | `stag-my-agent` |
| `main` | `{service}` | `my-agent` |

Each agent defines its own project/location in `config.yaml`:

```yaml
cloud_run:
  service_name: my-agent
  gcp_project: my-project-id
  gcp_location: us-central1
```

> **📚 Setup guide**: [.github/workflows/CI_CD.md](.github/workflows/CI_CD.md)

## ⚙️ Core Concepts

### Environment Variable Priority

| Priority | Source | Location | Use Case |
|----------|--------|----------|----------|
| 1 (Highest) | Google Secret Manager | `agents/{agent_name}/config.yaml` flags | Production secrets |
| 2 (Medium) | Agent-specific secrets | `agents/{agent_name}/.env.secrets` | Agent-specific configuration |
| 3 (Lowest) | Global environment | Project `.env` | Shared defaults |

### Variable Syntax

Use shell-style `${VAR_NAME}` syntax in `config.yaml`:

```yaml
cloud_run:
  additional_flags:
    - --service-account=${SERVICE_ACCOUNT}
    - --update-secrets=API_KEY=${SECRET_NAME}:latest
```

## 📦 Shared Utilities Package

The runtime package lives in this repository at `src/xolo/server` (import `xolo.server`); it is installed with the `server` extra of the project's package (`uv sync --all-extras`, or `pip install "xolo[server]"`). Agents still install it as `adk-shared` from GitHub through the line in their own `requirements.txt` — an interim until the server ships from the package itself (see [Installing a specific version of adk-shared](#installing-a-specific-version-of-adk-shared)).

### Quick Start

Every agent installs `adk-shared` from GitHub through its own `requirements.txt`. Pin it to the release your submodule is on:

```bash
# Add to requirements.txt
adk-shared @ git+https://github.com/AlfieDelgado/adk-deployment-engine.git@v0.6.0#subdirectory=shared
```

The engine does not add this line for you, and an agent without it fails at startup. The line clones with git, so the agent's `config.yaml` needs `docker.system_packages: [git]`. See [Installing a specific version of adk-shared](#installing-a-specific-version-of-adk-shared).

```python
# Import in your agent
from adk_shared.helpers import load_env_vars

# Load environment variables
load_env_vars()
```

`load_env_vars()` loads environment variables from the project root `.env` (defaults) and the agent directory's `.env.secrets` (overrides):

```
your-project/
├── .env                    # Project defaults
├── agents/
│   └── your-agent/
│       ├── .env.secrets    # Agent overrides
│       └── agent.py
```

### App runtime

Agents without their own `main.py` get the engine's `main.py`, which builds the app with `create_app()` from `adk_shared.app`. It wires the agent's sessions (Vertex AI Agent Engine with retries, or SQLite), telemetry export to Google Cloud, and the A2A entry point for agents that have an `a2a_agent.py`.

| Variable | What it does | Default |
|----------|--------------|---------|
| `AGENT_ENGINE_ID` | Agent Engine ID; with enterprise mode on, sessions are stored in Vertex AI Agent Engine | Unset: SQLite (`sqlite:///./sessions.db`) |
| `GOOGLE_GENAI_USE_ENTERPRISE` | Enterprise auth mode (needed for Agent Engine sessions) | Unset: off |
| `SESSION_TTL_DAYS` | Positive whole number of days; new Agent Engine sessions expire after that | Unset: no expiry |
| `ARTIFACT_BUCKET` | GCS bucket for artifacts | Unset: no artifact service |
| `OTEL_TO_CLOUD` | Export ADK traces, metrics and logs to Google Cloud (Cloud Run only) | Off |
| `ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS` | Whether spans hold prompts and answers; defaults to `false` while `OTEL_TO_CLOUD=true` (set it explicitly to override) | On (ADK's default) |
| `A2A_TASK_STORE_URI` | Where A2A tasks are kept: `memory`, or a SQLAlchemy async URL such as `postgresql+asyncpg://user:pass@host/db`, `mysql+aiomysql://...`, `sqlite+aiosqlite:////tmp/a2a-tasks.db` | `memory` |

**Flag values**: `true` or `1` turn a flag on; `false`, `0` or an empty value turn it off; anything else is off and logs a warning. This is the rule google-adk applies to `GOOGLE_GENAI_USE_ENTERPRISE` (the legacy alias `GOOGLE_GENAI_USE_VERTEXAI` is still honored).

**A2A**: an agent opts in with an `a2a_agent.py` in its package exporting `a2a_app` (the ADK `App` served over A2A), `build_agent_card(rpc_url)` and `token_request_converter(request, part_converter=None)`. The entry point is mounted at `/a2a/<agent>` and the agent card is served at `/a2a/<agent>/.well-known/agent-card.json`. Tasks are kept in memory unless `A2A_TASK_STORE_URI` names a database; the matching a2a-sdk extra (`postgresql`, `mysql`, `sqlite`) must then be in the agent's `requirements.txt`. In memory suits a single instance: with several Cloud Run instances, `tasks/get` and `tasks/cancel` can reach an instance that does not hold the task.

**Session retries and their cost**: Agent Engine session calls are tried up to 5 times, sleeping about 1, 2, 4 and 8 seconds between attempts (plus up to 1 second of jitter each), so a call that keeps failing stalls for up to 19 seconds. Check that the service's `--timeout` leaves room for it. `sessions.create` and `sessions.events.append` are POSTs that are retried too, so a lost response can leave an orphan session or a duplicate event. `SESSION_TTL_DAYS` makes orphan sessions expire.

### Installing a specific version of adk-shared

Every agent installs `adk-shared` from GitHub through its own `requirements.txt`. The engine does not add the line. Pick one:

| You want | Put this in `requirements.txt` |
|----------|---------------------------------|
| A release (recommended) | `adk-shared @ git+https://github.com/AlfieDelgado/adk-deployment-engine.git@v0.6.0#subdirectory=shared` |
| An exact commit | `adk-shared @ git+https://github.com/AlfieDelgado/adk-deployment-engine.git@<commit-sha>#subdirectory=shared` |
| A branch, for testing | `adk-shared @ git+https://github.com/AlfieDelgado/adk-deployment-engine.git@dev#subdirectory=shared` |
| The latest on `main` (experiments only) | `adk-shared @ git+https://github.com/AlfieDelgado/adk-deployment-engine.git@main#subdirectory=shared` |

Rules:

1. Keep `#subdirectory=shared`: the package lives in `shared/` in the repository. This pin is interim until the server ships from the package itself.
2. The image needs git. These lines clone with git, so the agent's `config.yaml` needs `docker.system_packages: [git]` (`git-core` works too).
3. Keep the line on the same version as the submodule. The engine's template `main.py` comes from the submodule and must match the package. To upgrade, move the submodule to the tag and change the line to the same tag in one commit.
4. The agent's `google-adk` pin must satisfy the package: `adk-shared` 0.6.0 requires `google-adk[gcp,a2a]>=2.12.0,<3`; 0.5.0 requires `>=2.8.0,<2.12`; 0.4.0 requires nothing.

Security notes:

- A tag or a branch can be re-pointed by anyone with push access, and pip does not hash-check a git clone. Pin a full commit SHA when the install must be exact, or protect the tags with a GitHub ruleset (free on public repositories).
- `pip install` runs the package's build on the build machine, as it does for any source package.
- Keep the repository public. A private repository needs a token inside the image build.
- For a least-privilege build, set `--build-service-account=…` under `cloud_run.additional_flags`.

`adk-shared` 0.6.0 requires `google-adk[gcp,a2a]>=2.12.0,<3` and `a2a-sdk>=1,<2`; the `server` extra of this repository's `pyproject.toml` and the quickstart's `requirements.txt` constrain google-adk the same way, and the two move together. From 2.12.0, google-adk's `gcp` extra installs `google-cloud-agentplatform` instead of `google-cloud-aiplatform`: Agent Engine sessions go through it, and nothing installs `vertexai` any more.

## 🔧 Agent Configuration

### Basic `config.yaml` Example

```yaml
description: Customer service agent with search capabilities
tags:
  - customer-support
  - production

docker:
  base_image: python:3.13-slim
  system_packages: [git]  # Optional; needed when requirements.txt installs from git

cloud_run:
  service_name: customer-service-agent
  additional_flags:
    # Resources
    - --memory=2Gi
    - --cpu=1
    - --timeout=600s

    # Scaling
    - --min-instances=0
    - --max-instances=10
    - --concurrency=10

    # Environment variables with substitution
    - --service-account=${SERVICE_ACCOUNT}
    - --update-secrets=GOOGLE_API_KEY=${SECRET_NAME}:latest
```

### Secret Manager Integration

Configure secrets in `config.yaml`:

```yaml
cloud_run:
  additional_flags:
    - --update-secrets=API_KEY=${SECRET_NAME}:latest
```

**Format**: `ENV_VAR=SECRET_NAME:VERSION`
- `ENV_VAR`: Container environment variable name
- `SECRET_NAME`: Secret Manager secret name
- `VERSION`: `latest` or version number

### Agent Engine Management (Optional)

For agents requiring session management, create a Vertex AI Agent Engine:

```bash
# Create Agent Engine (requires AGENT_ENGINE_NAME env var)
make create-agent-engine <agent-name>

# Add the returned AGENT_ENGINE_ID to your .env file
```

## 🚀 Deployment Commands

### Deployment Hooks

Automatically run custom scripts during deployment. Configure hooks in `config.yaml`:

```yaml
hooks:
  pre_deploy:
    - scripts/pre-deploy.sh    # Runs before deployment
  post_deploy:
    - scripts/post-deploy.sh   # Runs after successful deployment
```

**Usage:**
```bash
make deploy <agent>              # Runs pre → deploy → post hooks
make deploy <agent> --skip-hooks # Skip hooks
make run-hook <agent> <script-path>  # Run hook manually
```

**Common hook use cases:**
- MCP operations (sync, verify)
- Environment validation
- Health checks after deployment
- Sending notifications
- Running tests

> **Note**: Hook scripts contain inline comments with usage examples.

### Essential Commands

```bash
# Agent Management
make list-agents                  # List available agents
make deploy <agent_name>         # Deploy to Cloud Run (full deployment)
make deploy <agent_name> dev     # Deploy to dev environment
make deploy <agent_name> stag    # Deploy to staging environment
make delete <agent_name>         # Delete service

# Code-Only Deployment (for CI/CD or selective updates)
make deploy-code-only <agent_name>        # Deploy code only (preserves env vars/secrets)
make deploy-code-only <agent_name> dev    # Deploy to dev (code-only)
make deploy-code-only <agent_name> stag   # Deploy to staging (code-only)

# Testing & Validation
make deploy-dry <agent_name>     # Test deployment (dry run)
make deploy-code-only-dry <agent_name>  # Test code-only deployment (dry run)
make test-build <agent_name>     # Test build structure
make test-dockerfile <agent_name> # Test Dockerfile generation
uv run pytest                    # Engine and runtime tests (what CI runs; here: AGENTS_DIR=agents-examples)
# CI runs the tests twice: with google-adk pinned to 2.12.0, the lowest version the server extra allows, and with the locked version

# Agent Engine (for session management)
make create-agent-engine <agent>  # Create Vertex AI Agent Engine
make list-agent-engines <agent>   # List agent engines for agent
make delete-agent-engine <agent>  # Delete agent engine

# Project Setup
make enable-services              # Enable required Google Cloud APIs
```

### Verbose Deployment

```bash
# Deploy with detailed logging
python utils/deploy_agent.py --deploy <agent_name> --verbose
```

## 📋 Configuration Examples

### Simple Agent

```yaml
description: Basic test agent
tags: [simple, testing]

docker:
  base_image: python:3.13-slim

cloud_run:
  service_name: simple-agent
  additional_flags:
    - --memory=512Mi
    - --cpu=0.5
    - --timeout=60s
```

### Production Agent

```yaml
description: Production customer service agent
tags: [production, customer-support]

docker:
  base_image: python:3.13-slim
  system_packages: [curl]

cloud_run:
  service_name: prod-customer-service
  additional_flags:
    - --memory=4Gi
    - --cpu=2
    - --min-instances=1
    - --max-instances=100
    - --concurrency=20
    - --timeout=1800s
    - --service-account=${SERVICE_ACCOUNT}
    - --update-secrets=API_KEY=${SECRET_NAME}:latest
```

### Data Processing Agent

```yaml
description: Heavy data processing pipeline
tags: [data-processing, internal]

docker:
  base_image: python:3.13-slim
  system_packages: [postgresql-client, redis-tools]

cloud_run:
  service_name: data-processor
  additional_flags:
    - --memory=8Gi
    - --cpu=4
    - --timeout=3600s
    - --max-instances=5
```

## 🔐 Environment Setup

### Global `.env` (Project Root)

```bash
# Google Cloud configuration
GOOGLE_CLOUD_PROJECT="your-project-id"
GOOGLE_CLOUD_LOCATION="us-central1"

# API configuration (choose one)
# Option 1: Enterprise auth mode (set GOOGLE_GENAI_USE_ENTERPRISE=true)
# Option 2: Gemini Developer API mode (set GOOGLE_GENAI_USE_ENTERPRISE=false and provide GOOGLE_API_KEY)
# Note: GOOGLE_GENAI_USE_VERTEXAI is a deprecated alias that is still honored as a fallback
GOOGLE_GENAI_USE_ENTERPRISE="false"
GOOGLE_API_KEY="your-api-key-here"

# Optional settings
ARTIFACT_BUCKET="your-bucket-name"
```

### Agent-Specific `.env.secrets`

```bash
# agents/customer_service/.env.secrets
SERVICE_ACCOUNT="customer-service-sa@project.iam.gserviceaccount.com"
SECRET_NAME="customer-service-api-key"
AGENT_ENGINE_ID="123456789"
SESSION_TTL_DAYS="30"
OTEL_TO_CLOUD="true"
A2A_TASK_STORE_URI="memory"
```

### Recommended Tags

```yaml
tags:
  - development       # Development/testing agents
  - production        # Production-ready agents
  - customer-support
  - data-processing
  - internal-tool
```

## 🐛 Troubleshooting

| Problem | Solution |
|---------|----------|
| **Environment variable not found** | Check `.env` and `.env.secrets` files |
| **Secret Manager errors** | Verify secret exists and service account has access |
| **Docker build failures** | Check `requirements.txt` and base image |
| **Deployment timeouts** | Increase `--timeout` in `config.yaml` |
| **Agent Engine creation fails** | Verify Google Cloud APIs are enabled |

### Debug Commands

```bash
# Verbose deployment output
python utils/deploy_agent.py --deploy agent --verbose

# Test agent build
make test-build agent-name

# Verify Google Cloud setup
gcloud config list
```

> **🔧 Sub-module troubleshooting**: See [SUBMODULE.md](SUBMODULE.md#troubleshooting) for sub-module specific issues.

## 🤝 Contributing

We welcome contributions! Please follow our git workflow:

1. **Choose your base branch:**
   - `dev` → for new features (standard workflow)
   - `main` → for hotfixes or production-ready changes
   - `stag` → for pre-production validation

2. **Create a feature branch:** `git checkout -b feat/your-feature`

3. **Make changes** with conventional commits (`feat:`, `fix:`, `docs:`, etc.)

4. **Test locally**

5. **Submit a pull request** to your target branch (uses **rebase and merge**)

**Branch protection rules apply:** `main`, `dev`, and `stag` require PRs with code owner approval.

> **📚 Git workflow & branching strategy**: See [CONTRIBUTING.md](CONTRIBUTING.md) for detailed git workflow, merging best practices, and branch strategy.

## 🚧 Next Steps

Planned enhancements for future releases:

- Add workflow status badge to README
- Improve error messages in deploy.yml for better debugging
- Add deployment URL to workflow summary for quick access

## 📄 License

Licensed under the [MIT License](LICENSE).

Copyright (c) 2025 Alfredo Delgado
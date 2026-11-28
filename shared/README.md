# ADK Shared Utilities

Common utilities for ADK agents.

## 📦 Installation

Add to your agent's `requirements.txt`:

```bash
adk-shared @ git+https://github.com/AlfieDelgado/adk-deployment-engine.git@v0.6.0#subdirectory=shared
```

Add this line to every agent's `requirements.txt`; the deployment engine does not add it. Pin it to the release of the engine you deploy with, and keep the submodule on that same release (see [README.md](../README.md#installing-a-specific-version-of-adk-shared)). The line clones with git, so the agent's `config.yaml` needs `docker.system_packages: [git]`.

## 🚀 Usage

```python
# Import in your agent
from adk_shared.helpers import load_env_vars

# Load environment variables
load_env_vars()
```

## 🚀 App runtime

`adk_shared.app.create_app()` builds the FastAPI app that deployed agents serve; the engine's template `main.py` calls it. It wires the agent's sessions (Vertex AI Agent Engine with retries, or SQLite), telemetry export to Google Cloud, and the A2A entry point for agents that have an `a2a_agent.py`.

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

**A2A**: an agent opts in with an `a2a_agent.py` in its package exporting `a2a_app` (the ADK `App` served over A2A), `build_agent_card(rpc_url)` and `token_request_converter(request, part_converter=None)`. The entry point is mounted at `/a2a/<agent>` and the agent card is served at `/a2a/<agent>/.well-known/agent-card.json`. Tasks are kept in memory unless `A2A_TASK_STORE_URI` names a database; the matching a2a-sdk extra (`postgresql`, `mysql`, `sqlite`) must then be in the agent's `requirements.txt`.

**Session retries and their cost**: Agent Engine session calls are tried up to 5 times, sleeping about 1, 2, 4 and 8 seconds between attempts (plus up to 1 second of jitter each), so a call that keeps failing stalls for up to 19 seconds. Check that the service's `--timeout` leaves room for it. `sessions.create` and `sessions.events.append` are POSTs that are retried too, so a lost response can leave an orphan session or a duplicate event. `SESSION_TTL_DAYS` makes orphan sessions expire.

## 📋 Functions

### `load_env_vars()`

Loads environment variables from:
1. **Project root `.env`** (defaults)
2. **Agent directory `.env.secrets`** (overrides defaults)

**Example**:
```
your-project/
├── .env                    # Project defaults
├── agents/
│   └── your-agent/
│       ├── .env.secrets    # Agent overrides
│       └── agent.py
```

```python
# agents/your-agent/agent.py
from adk_shared.helpers import load_env_vars
import os

load_env_vars()
api_key = os.getenv('API_KEY')
```

## ✅ Dependencies

`setup.py` requires `python-dotenv>=1.1.1`, `setuptools>=80.9.0`, `google-adk[gcp,a2a]>=2.12.0,<3` and `a2a-sdk>=1,<2` (Python >= 3.13). The google-adk constraint moves together with the root `requirements.txt` and the quickstart's `requirements.txt`, which use the same range.

## 🧪 Tests

```bash
pytest tests/ shared/tests -v   # from the engine root; here: AGENTS_DIR=agents-examples
```

CI installs `./shared` first and runs that command twice: with google-adk pinned to 2.12.0, the lowest version the requirements allow, and with the newest it allows.

## 🎯 Benefits

- ✅ Installed from the git URL in the agent's `requirements.txt`
- ✅ Clean Python imports
- ✅ Works in development and production
- ✅ No deployment engine dependency required

## 📁 Structure

```
shared/
├── README.md
├── setup.py
├── adk_shared/
│   ├── __init__.py
│   ├── helpers.py
│   ├── env.py
│   ├── sessions.py
│   ├── telemetry.py
│   ├── a2a.py
│   └── app.py
└── tests/
```

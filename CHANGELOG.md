# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- uv project layout: `pyproject.toml` with `server` and `cli` extras, a committed `uv.lock` and `.python-version`
- A `package.yml` workflow that builds the wheel on pull requests and smoke-tests it in an empty virtual environment

### Changed
- The runtime package moved from `shared/adk_shared` to `src/xolo/server`; the import is `xolo.server` instead of `adk_shared`. Agents keep installing it as `adk-shared` from GitHub until the server ships from the package itself
- Development and CI use uv: `uv sync --locked --all-extras` to install and `uv run --no-sync pytest` to test; the make targets invoke their scripts through `uv run`
- Change detection triggers on `src/*` and `uv.lock` instead of `shared/*`, `requirements.txt` and `environment.yml`

### Removed
- The root `requirements.txt`, `environment.yml` and the `shared/` package directory

## [0.6.0] - 2026-11-28

### Changed
- google-adk moves from `>=2.8.0,<2.12` to `>=2.12.0,<3`, in the root and quickstart requirements and in what `adk-shared` requires. From 2.12.0 its `gcp` extra installs `google-cloud-agentplatform` instead of `google-cloud-aiplatform`, and `VertexAiSessionService` builds its client with `agentplatform`. The runtime needed no change: the class kept its name, constructor and the client hook the retries use
- `make create-agent-engine`, `make list-agent-engines` and `make delete-agent-engine` use `agentplatform.Client` instead of the retired `vertexai` SDK. Commands, flags and messages are unchanged. The root `requirements.txt` lists `google-cloud-agentplatform[agent-engines]>=2.2,<3` directly, because `utils/agent_engine_manager.py` imports it. `make list-agent-engines` prints `State: Unknown` for every engine now, because the new SDK's listing carries no state. `make delete-agent-engine` waits for the delete to finish, and deletes nothing if the installed SDK no longer has the private names it waits with
- The CI test job runs twice: with google-adk pinned to the lowest version the requirements allow (2.12.0) and with the newest it allows

### Added
- Tests for `utils/agent_engine_manager.py`: what it passes to the SDK, the requests the SDK sends for that, and its create, list and delete flows
- A test that the service's retry options reach the client ADK builds for it
- Tests that the three google-adk pins carry the same range and that CI pins the floor of it

### Documentation
- README, `SUBMODULE.md`, `shared/README.md` and `AGENTS.md`: the new range, what the `gcp` extra installs, and how CI tests the range

### Upgrade notes

- Agents on google-adk below 2.12.0 must raise their pin before moving to `adk-shared` 0.6.0
- `google-cloud-aiplatform` and its `vertexai` module are no longer installed by google-adk's `gcp` extra. An agent that imports them must list the package in its own `requirements.txt`
- google-adk 2.13.0 changed the default telemetry span schema and dropped the `call_llm` span. With `OTEL_TO_CLOUD=true`, a dashboard built on that span needs `ADK_TELEMETRY_SCHEMA_VERSION_OPT_IN=otel_semconv_1_36` to keep the old schema

## [0.5.0] - 2026-11-27

### Added
- **App runtime in `adk_shared`**: the template `main.py` now calls `create_app()` (`adk_shared.app`): Agent Engine session retries with optional `SESSION_TTL_DAYS`, `OTEL_TO_CLOUD` telemetry export, and an A2A entry point for agents with an `a2a_agent.py`
- Runtime tests in `shared/tests`, run by CI together with `tests/`
- A2A agent card served on GET and HEAD with an `ETag`; `A2A_TASK_STORE_URI` to keep A2A tasks in a database
- Change detection redeploys all agents on changes to `main.py`, `shared/` and `Dockerfile.template`

### Changed
- `GOOGLE_GENAI_USE_ENTERPRISE` replaces `GOOGLE_GENAI_USE_VERTEXAI` as the auth-mode switch; the legacy name is still honored and logs a warning. Flags take `true` or `1`; `false`, `0` or empty turn them off, and other values log a warning
- google-adk moves from `==1.24.1` to `>=2.8.0,<2.12` with the `[gcp,a2a]` extras, in the root and quickstart requirements and in what `adk-shared` requires (with `a2a-sdk>=1,<2`). The cap excludes 2.12, where the `gcp` extra stops installing `google-cloud-aiplatform`
- Agents pin `adk-shared` to a release tag or commit through the line in their own `requirements.txt` instead of `@main` (see README, Installing a specific version of adk-shared)
- Quickstart pins `adk-shared` to `v0.5.0` and adds `git-core` to its image
- The apt step that installs `system_packages` uses `--no-install-recommends`
- With `OTEL_TO_CLOUD=true`, `ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS` defaults to `false`, so spans hold no prompts or answers unless it is set explicitly
- `agentengine://<id>` session URIs are accepted; a warning is logged when the agent's `services.py` or `services.yaml` replaces the `agentengine` session service

### Fixed
- CI test job never ran the runtime tests: the root requirements resolved to google-adk 2.15.1, whose `gcp` extra no longer installs `google-cloud-aiplatform`, so `shared/tests/test_sessions.py` failed at collection on `import vertexai`. google-adk is now capped below 2.12
- Two runtime tests needed SQLAlchemy, which no CI dependency installed; the test job now installs `sqlalchemy[asyncio]`
- `OTEL_TO_CLOUD=true` without google-adk's `gcp` extra now stops at startup with a clear `ImportError` instead of failing later
- A2A agents were not found when `agents_dir` was the agent package itself; HEAD requests and `If-None-Match` on the agent card fell through to the SDK's static route

### Documentation
- README, `SUBMODULE.md` and `shared/README.md`: the app runtime, `GOOGLE_GENAI_USE_ENTERPRISE` and installing a specific version of `adk-shared`; `CLAUDE.md` renamed to `AGENTS.md`

### Upgrade notes

- Every agent needs `adk-shared` in its `requirements.txt`: the engine's template `main.py` imports it
- Every such agent needs git in its image: `docker.system_packages: [git]`
- Move the submodule and the `adk-shared` line to the same version together
- `adk-shared` 0.5.0 requires `google-adk[gcp,a2a]>=2.8.0,<2.12`

## [0.4.0] - 2026-02-08

### Added
- **GitHub Actions CI/CD Validation**: Continuous testing workflow that validates changes before deployment
  - `validate.yml`: Comprehensive validation including dry-run deployments, shell tests, and Python tests
  - Automatic change detection between base and head commits
  - Validates agent configuration and Dockerfile generation
  - Tests deployment scripts with dry-run mode
- **Dry-run results tracking**: Improved output and result tracking for deployment dry-runs
- **Shell testing framework**: Added tests for validate workflow shell scripts

### Changed
- Reordered validate.yml workflow steps for better logical flow
- Use `make deploy-dry` instead of direct Python calls for consistency
- Install requirements.txt in validate.yml for Python test dependencies

### Fixed
- validate.yml GITHUB_OUTPUT format for proper GitHub Actions integration
- jq quoting issues in validate workflow
- Skip flags with env var substitutions in CI/CD preserve mode (from 0.3.0)

## [0.3.0] - 2025-01-27

### Added
- **GitHub Actions CI/CD**: Reusable workflows for automatic deployment to Cloud Run
  - `detect-changes.yml`: Detects which agents changed since last commit
  - `deploy.yml`: Deploys agents with environment-specific configuration
  - `ci-cd.yml`: Caller workflow with ENABLE_CI_CD toggle
- **Per-agent project/location configuration**: Each agent defines its own `gcp_project` and `gcp_location` in `config.yaml`
- **Code-only deployment mode**: `--preserve-env` flag for selective updates without clearing env vars/secrets
- **Environment-specific service naming**: Automatic prefixes (dev-{service}, stag-{service}, {service})
- **AGENTS_DIR auto-detection**: Reads from Makefile when used as submodule
- **make deploy-code-only**: New command for CI/CD-friendly deployments
- **Branch-to-environment mapping**: dev→dev, stag→stag, main→prod

### Changed
- Updated agents-examples/quickstart/config.yaml with required CI/CD fields
- Condensed documentation following KISS/DRY principles
- Fixed API configuration documentation (Vertex AI vs Gemini Developer API mode)

### Documentation
- Added `.github/workflows/CI_CD.md`: User-facing setup guide for GitHub Actions
- Updated `README.md`: GitHub Actions section, Next Steps, deployment commands
- Updated `SUBMODULE.md`: GitHub Actions setup for submodule users
- Updated `utils/README.md`: Core capabilities and testing sections

## [0.2.2]

### Added
- Shared utilities package `adk-shared` v0.2.2

## [0.2.1]

### Added
- Shared utilities package `adk-shared` v0.2.1

## [0.2.0]

### Added
- Shared utilities package `adk-shared` v0.2.0

## [0.1.0] - Initial Release

### Added
- **Dynamic deployment system**: Per-agent configuration with `config.yaml`
- **Google Cloud Run integration**: Automated deployment with configurable resources
- **Secret Manager integration**: 3-tier priority system (Secret Manager → .env.secrets → .env)
- **Docker build system**: Isolated build environments with generated Dockerfiles
- **Make-based commands**: Simple deployment workflow (deploy, delete, test)
- **Agent Engine management**: Vertex AI Agent Engine creation and management
- **Submodule support**: Use deployment engine as git submodule in private projects
- **Environment-specific deployments**: dev, stag, prod with service prefixes
- **Comprehensive examples**: quickstart, minimal, persistent-session agents

[Unreleased]: https://github.com/AlfieDelgado/adk-deployment-engine/compare/v0.6.0...HEAD
[0.6.0]: https://github.com/AlfieDelgado/adk-deployment-engine/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/AlfieDelgado/adk-deployment-engine/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/AlfieDelgado/adk-deployment-engine/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/AlfieDelgado/adk-deployment-engine/compare/v0.2.2...v0.3.0
[0.2.2]: https://github.com/AlfieDelgado/adk-deployment-engine/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/AlfieDelgado/adk-deployment-engine/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/AlfieDelgado/adk-deployment-engine/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/AlfieDelgado/adk-deployment-engine/releases/tag/v0.1.0

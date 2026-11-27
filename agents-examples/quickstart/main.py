"""Serves the agent in this folder with `adk_shared.app.create_app`.

- Agent Engine sessions with retries; `SESSION_TTL_DAYS` sets an expiry.
- `OTEL_TO_CLOUD=true` sends telemetry to Google Cloud (Cloud Run only).
- An `a2a_agent.py` adds the A2A entry point at `/a2a/<agent>`;
  `A2A_TASK_STORE_URI` moves its tasks out of memory.
Set the variables per agent in its `.env.secrets`.
"""

import os
from pathlib import Path

import uvicorn
from adk_shared.app import create_app

app = create_app(Path(__file__).parent)

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
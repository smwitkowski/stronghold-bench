# Agent container: Python, crusader-sdk, /bench/docs. No game, no scorer.
# Build from the repo root: docker build -f images/agent/Dockerfile -t crusader-bench/agent .
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY sdk /tmp/sdk
RUN pip install --no-cache-dir /tmp/sdk && rm -rf /tmp/sdk
# Only the agent-facing reference: the rest of docs/ is project notes (plans, reference strategies, results).
COPY docs/README.md /bench/docs/README.md
WORKDIR /bench

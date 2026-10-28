# Game sidecar: bench-bridge + the stand-in sim. Also the verifier base (score.py).
# Build from the repo root: docker build -f images/game/Dockerfile -t crusader-bench/game .
FROM python:3.12-slim
RUN pip install --no-cache-dir mcp==2.3.0
COPY bridge /opt/bench/bridge
COPY verifier /opt/bench/verifier
WORKDIR /opt/bench/bridge
ENV DATA_DIR=/var/lib/bench
EXPOSE 8000
CMD ["python", "server.py"]

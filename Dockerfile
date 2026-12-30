# syntax=docker/dockerfile:1
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Install only what the CLI needs. Copy metadata first for layer caching.
COPY pyproject.toml README.md LICENSE ./
COPY release_gate ./release_gate
RUN pip install --no-cache-dir . \
    && useradd --create-home --uid 10001 gate

USER gate

# Mount your gate.yaml, cases.yaml and baseline.json at /work and run:
#   docker run --rm -v "$PWD:/work" -w /work \
#     -e AGENT_URL=... -e JUDGE_URL=... -e JUDGE_API_KEY=... \
#     ghcr.io/your-org/agent-release-gate:0.1.0 validate --gate gate.yaml
WORKDIR /work
ENTRYPOINT ["argate"]
CMD ["--help"]

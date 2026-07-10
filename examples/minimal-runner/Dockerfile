# Build from the repository root:
#   docker build -t aisif-minimal-example -f examples/minimal-runner/Dockerfile .
FROM python:3.11-slim

LABEL org.opencontainers.image.source=https://github.com/actarea/aisif

WORKDIR /app

COPY sdk/python /tmp/aisif-sdk
RUN pip install --no-cache-dir /tmp/aisif-sdk && rm -rf /tmp/aisif-sdk

COPY examples/minimal-runner/runner.py /app/runner.py

ENV PYTHONUNBUFFERED=1
ENV AISIF_RUNNER_STATE_DIR=/runner-state

CMD ["python3", "/app/runner.py"]

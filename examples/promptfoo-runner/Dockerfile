# Build from the repository root:
#   docker build -t aisif-promptfoo-example -f examples/promptfoo-runner/Dockerfile .
ARG PROMPTFOO_VERSION=0.120.14
FROM node:22-bookworm-slim
ARG PROMPTFOO_VERSION

LABEL org.opencontainers.image.source=https://github.com/actarea/aisif

WORKDIR /app

RUN apt-get update && \
    apt-get install -y --no-install-recommends python3 python3-pip ca-certificates && \
    rm -rf /var/lib/apt/lists/*

ENV PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1
ENV PUPPETEER_SKIP_DOWNLOAD=1

RUN npm install -g "promptfoo@${PROMPTFOO_VERSION}" && \
    npm cache clean --force

COPY sdk/python /tmp/aisif-sdk
RUN pip install --no-cache-dir --break-system-packages /tmp/aisif-sdk && rm -rf /tmp/aisif-sdk

COPY examples/promptfoo-runner/runner.py /app/runner.py

ENV PYTHONUNBUFFERED=1
ENV AISIF_RUNNER_STATE_DIR=/runner-state

CMD ["python3", "/app/runner.py"]

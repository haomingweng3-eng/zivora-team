FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    GROKBOT_DATA_DIR=/var/lib/grokbot \
    GROKBOT_WORKSPACE_DIR=/var/lib/grokbot/workspace \
    GROKBOT_HOST=0.0.0.0 \
    GROKBOT_PORT=18870 \
    GROKBOT_BROWSER_HEADLESS=true \
    PLAYWRIGHT_BROWSERS_PATH=/opt/pw-browsers

RUN apt-get update -qq && apt-get install -y --no-install-recommends \
    python3 python3-venv python3-pip curl ca-certificates gnupg git \
    bubblewrap ripgrep socat fonts-noto-cjk fonts-wqy-zenhei \
    && rm -rf /var/lib/apt/lists/*

# Install Node 22 + Anthropic Sandbox Runtime (SRT) for bubblewrap command isolation
RUN curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && npm install -g @anthropic-ai/sandbox-runtime@0.0.83 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/grokbot-cloud
COPY requirements.txt .
RUN python3 -m venv .venv \
    && .venv/bin/pip install --no-cache-dir --upgrade pip \
    && .venv/bin/pip install --no-cache-dir -r requirements.txt \
    && .venv/bin/playwright install chromium \
    && .venv/bin/playwright install-deps chromium

COPY app ./app

VOLUME ["/var/lib/grokbot"]
EXPOSE 18870

CMD ["/opt/grokbot-cloud/.venv/bin/uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "18870"]

# Hardened non-root runtime container for Baxx
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    bubblewrap \
    nodejs \
    npm \
    tini \
    && rm -rf /var/lib/apt/lists/*

# Create locked unprivileged container user with empty home
RUN groupadd --gid 1000 baxx \
    && useradd --uid 1000 --gid 1000 --create-home --shell /usr/sbin/nologin baxx

WORKDIR /app

# Create isolated venv owned by root, readable by baxx (CPU PyTorch avoids ~3GB CUDA wheels)
ARG TORCH_INDEX_URL=https://download.pytorch.org/whl/cpu
COPY requirements.txt /app/requirements.txt
RUN python3 -m venv /opt/baxx-venv \
    && /opt/baxx-venv/bin/pip install --upgrade pip \
    && /opt/baxx-venv/bin/pip install --index-url "${TORCH_INDEX_URL}" torch \
    && /opt/baxx-venv/bin/pip install -r /app/requirements.txt

ENV BAXX_TOOL_GATE=enforce \
    BAXX_MCP_SANDBOX=auto \
    BAXX_AGENT_SANDBOX=auto \
    HF_HUB_OFFLINE=1 \
    BAXX_UI_PORT=8765

# Copy Baxx runtime code (no host user files or secrets included)
COPY baxx.py verify_all.py pyproject.toml permissions.json pytest.ini LICENSE README.md /app/
COPY core/ /app/core/
COPY tools/ /app/tools/
COPY scripts/ /app/scripts/
COPY packages/ /app/packages/
COPY prompts/ /app/prompts/
COPY intent/ /app/intent/

RUN mkdir -p /app/data/activation /app/data/integrations /app/data/mcp \
             /app/data/installed_tools /app/data/staging /app/data/vault \
             /app/data/rag /app/data/providers /app/agent-sandbox /app/models \
    && chmod +x /app/scripts/baxx-run /app/scripts/baxx-sandbox 2>/dev/null || true \
    && chown -R baxx:baxx /app/data /app/agent-sandbox /home/baxx \
    && chmod 600 /app/permissions.json \
    && chown baxx:baxx /app/permissions.json

USER baxx

EXPOSE 8765

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["/opt/baxx-venv/bin/python", "baxx.py"]

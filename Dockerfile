FROM python:3.12-slim-bookworm

# The image already contains Python. Download Node with the standard library so
# the build does not depend on apt, which failed against deb.debian.org here.
RUN python -c "import urllib.request; urllib.request.urlretrieve('https://cdn.npmmirror.com/binaries/node/v22.21.0/node-v22.21.0-linux-x64.tar.gz', '/tmp/node.tar.gz')" \
    && tar -xzf /tmp/node.tar.gz -C /usr/local --strip-components=1 \
    && rm /tmp/node.tar.gz \
    && npm config set registry https://registry.npmmirror.com

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && npm install -g @opencode/cli

COPY server ./server
COPY web ./web
COPY scripts ./scripts

ENV WORKBENCH_DATA=/data \
    AGENT_MODE=opencode \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    NPM_CONFIG_REGISTRY=https://registry.npmmirror.com

RUN mkdir -p /data
EXPOSE 8080
CMD ["python", "-m", "uvicorn", "server.app:app", "--host", "0.0.0.0", "--port", "8080"]

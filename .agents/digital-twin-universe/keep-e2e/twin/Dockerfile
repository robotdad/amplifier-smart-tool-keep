FROM python:3.13-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ffmpeg git ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && curl -LsSf https://astral.sh/uv/install.sh | sh \
    && cp /root/.local/bin/uv /root/.local/bin/uvx /usr/local/bin/ \
    && chmod 755 /usr/local/bin/uv /usr/local/bin/uvx \
    && useradd -m -s /bin/bash twin \
    && mkdir -p /workspace /home/twin/.local/bin \
    && chown -R twin:twin /workspace /home/twin

USER twin
ENV PATH="/home/twin/.local/bin:/usr/local/bin:/usr/bin:/bin"
WORKDIR /workspace

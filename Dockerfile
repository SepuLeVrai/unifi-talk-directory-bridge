FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /app/requirements.txt
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY bridge/ /app/bridge/
RUN mkdir -p /data /run/config \
    && chown 10001:10001 /data \
    && chmod 0700 /data
USER 10001:10001
CMD ["python", "-m", "bridge.sync"]

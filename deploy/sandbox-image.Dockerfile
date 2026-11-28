# QuotaPilot v1.0 GA sandbox image (test/build/lint tools, no app source baked in).
# Build:
#   docker build -f deploy/sandbox-image.Dockerfile -t quotapilot-sandbox:1.0 .
# The runtime mounts the task worktree at /workspace and runs as the host UID/GID.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends git make curl ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir pytest coverage

WORKDIR /workspace
# Keep the image read-only at runtime; /workspace is the only writable mount.
CMD ["python", "-V"]

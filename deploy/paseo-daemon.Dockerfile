# DEPRECATED for GA: use deploy/paseo-official.Dockerfile (official Paseo image).
# This Node-based image is kept only as a historical/local experiment.
# Build (Linux/WSL):
#   docker build -f deploy/paseo-daemon.Dockerfile -t quotapilot-paseo:0.18.1-pi-stable .
# Run:
#   docker run -d --name quotapilot-paseo -p 6779:6767 -v qp-paseo-data:/data quotapilot-paseo:0.18.1-pi-stable
FROM node:22-bookworm-slim

RUN apt-get update && apt-get install -y --no-install-recommends lbzip2 && rm -rf /var/lib/apt/lists/*
RUN npm install -g @getpaseo/cli@0.18.1 @earendil-works/pi-coding-agent@1.7.0 @openai/codex@0.172.0

RUN mkdir -p /data
ENV PASEO_HOME=/data

CMD ["sh", "-c", "paseo daemon config set daemon.listen 0.0.0.0:6767 --home /data || true; paseo daemon start --home /data; tail -f /dev/null"]

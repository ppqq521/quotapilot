# Containerized Paseo daemon for QuotaPilot sandbox verification.
# Build (Linux/WSL):
#   docker build -f deploy/paseo-daemon.Dockerfile -t quotapilot-paseo:0.18.0 .
# Run:
#   docker run -d --name quotapilot-paseo -p 6779:6767 -v qp-paseo-data:/data quotapilot-paseo:0.18.0
FROM node:22-bookworm-slim

RUN npm install -g @getpaseo/cli@0.18.0 @earendil-works/pi-coding-agent@1.7.0

RUN mkdir -p /data
ENV PASEO_HOME=/data

CMD ["sh", "-c", "paseo daemon config set daemon.listen 0.0.0.0:6767 --home /data || true; paseo daemon start --home /data; tail -f /dev/null"]

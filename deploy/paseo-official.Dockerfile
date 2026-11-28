# Official Paseo image + Pi CLI as documented at https://paseo.sh/docs/docker
FROM ghcr.io/getpaseo/paseo:latest

USER root
RUN npm install -g @earendil-works/pi-coding-agent@1.7.0

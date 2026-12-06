# OpenAI Secure MCP Tunnel client (https://github.com/openai/tunnel-client), pinned + verified.
# Outbound HTTPS only; forwards queued MCP requests to MCP_SERVER_URL.
# To update: pick a release, take the SHA-256 of tunnel-client-<ver>-linux-amd64.zip from that
# release's SHA256SUMS.txt, and update both build args.
FROM debian:bookworm-slim AS fetch
ARG TUNNEL_CLIENT_VERSION=v0.0.22
ARG TUNNEL_CLIENT_SHA256=6705617905a007c3985e97833d809d451777ad6288d64d5fcbc08295db644f60
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl unzip \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /dl
RUN curl -fsSLo tc.zip "https://github.com/openai/tunnel-client/releases/download/${TUNNEL_CLIENT_VERSION}/tunnel-client-${TUNNEL_CLIENT_VERSION}-linux-amd64.zip" \
 && echo "${TUNNEL_CLIENT_SHA256}  tc.zip" | sha256sum -c - \
 && unzip -j tc.zip tunnel-client LICENSE NOTICE -d out \
 && chmod 0755 out/tunnel-client

FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --uid 10002 --create-home --shell /usr/sbin/nologin tunnel
COPY --from=fetch /dl/out/ /opt/tunnel-client/
USER 10002
WORKDIR /home/tunnel
ENTRYPOINT ["/opt/tunnel-client/tunnel-client"]
CMD ["run", "--log.level=info", "--log.format=struct-text"]

# Lightweight dev container for running coding agents (Claude Code + pi) in repo-mcp.
#
# Base: official Node.js LTS image on Debian trixie (slim). Node is required by pi; Claude Code
# uses its own native binary. The image ships a non-root `node` user (uid 1000), which Claude
# Code needs for --dangerously-skip-permissions (it refuses to run that way as root).
FROM node:lts-trixie-slim

ENV DEBIAN_FRONTEND=noninteractive \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UV_LINK_MODE=copy \
    CLAUDE_CONFIG_DIR=/home/node/.claude

# Python (Debian's python3, currently 3.13) + common CLI tools. Nothing else: no build toolchain,
# no ML libraries. Agents can `sudo apt-get install` or `uv` what a task needs.
RUN apt-get update && apt-get install -y --no-install-recommends \
    bzip2 \
    ca-certificates \
    curl \
    file \
    git \
    gnupg \
    gzip \
    jq \
    less \
    make \
    nano \
    openssh-client \
    procps \
    python3 \
    python3-pip \
    python3-venv \
    ripgrep \
    rsync \
    sudo \
    tar \
    tree \
    unzip \
    wget \
    xz-utils \
    zip \
    && ln -sf /usr/bin/python3 /usr/local/bin/python \
    && echo "node ALL=(ALL) NOPASSWD:ALL" > /etc/sudoers.d/node \
    && chmod 0440 /etc/sudoers.d/node \
    && rm -rf /var/lib/apt/lists/*

# uv: single static binary, for Python projects/scripts the agents create
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /usr/local/bin/

# pi coding agent (global npm package; --engine-strict fails loudly if Node is too old)
RUN npm install -g --ignore-scripts --engine-strict @earendil-works/pi-coding-agent \
    && npm cache clean --force

# Config dirs exist (owned by node) before the named volumes are mounted on them, so the
# volumes inherit node ownership instead of root.
RUN mkdir -p /home/node/.claude /home/node/.pi /home/node/.local/bin \
    && chown -R node:node /home/node

USER node
ENV PATH=/home/node/.local/bin:$PATH

# Claude Code (native installer -> ~/.local/bin/claude)
RUN curl -fsSL https://claude.ai/install.sh | bash

WORKDIR /workspace

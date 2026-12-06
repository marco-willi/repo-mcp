# Connecting repo-mcp to ChatGPT through the OpenAI Secure MCP Tunnel

The tunnel is an optional deployment adapter. repo-mcp itself has no OpenAI dependency and works
with any MCP client that speaks Streamable HTTP.

```text
ChatGPT ── api.openai.com ◄── outbound long-poll ── tunnel-client ──http──► repo-mcp :8000/mcp
```

The tunnel client only makes outbound HTTPS calls to `api.openai.com:443`. Neither the tunnel
client nor repo-mcp needs a public inbound port, router port forwarding or a Windows-native
server.

**One repository = one repo-mcp instance = one tunnel = one ChatGPT plugin.** Instances never
share roots, and each plugin can be enabled independently in ChatGPT.

## Prerequisites (OpenAI account, browser)

1. **Eligibility.** At <https://chatgpt.com/plugins>, check for **+ → Add custom MCP server**
   with connection type **Tunnel**. On personal Pro plans custom MCP servers are read/fetch only.
   That covers all read tools; only the opt-in `submit_review` may be refused.
2. **Tunnel.** Create one per repository at
   <https://platform.openai.com/settings/organization/tunnels> and associate it with the ChatGPT
   workspace/account you use. Note the id (`tunnel_…`).
3. **Runtime key.** Create a restricted key with only **Tunnels: Read + Use**. Never use an admin
   key for the running client.
4. **Role permissions.** *Tunnels: Manage* to create tunnels, *Tunnels: Use* to run the client and
   select the tunnel in ChatGPT. Role changes can take ~30 minutes to apply.

Keep the values out of the repository and out of images. Use an untracked `.env` (listed in
`.gitignore`) or your secret store, with tunnel-client's own variable names:

```bash
CONTROL_PLANE_TUNNEL_ID=tunnel_...
CONTROL_PLANE_API_KEY=sk-...
```

## Mode A: inside an existing devcontainer

Use this for the first integration test, reusing your known-working tunnel client setup.

```bash
# In the devcontainer, in the project's environment
uv add --dev "repo-mcp @ git+https://github.com/marco-willi/repo-mcp@<tag-or-commit>"   # or: pip install -e /path/to/repo-mcp
repo-mcp validate --config repo-mcp.yaml
repo-mcp serve --config repo-mcp.yaml        # http://127.0.0.1:8000/mcp
```

Point the tunnel client at the endpoint **as seen from the tunnel client's network namespace**:

| Where the tunnel client runs | `MCP_SERVER_URL` |
|---|---|
| Same container (devcontainer) | `http://127.0.0.1:8000/mcp` |
| Another container on the same Docker network | `http://<container-or-service-name>:8000/mcp`. repo-mcp must then bind `0.0.0.0` with `allow_non_loopback: true` and list that name in `server.allowed_hosts`. |
| The Docker host | a loopback-published port (`127.0.0.1:<port>:8000`) |

`localhost` always refers to the namespace of the process that resolves it. A tunnel client in a
different container cannot reach a server bound to `127.0.0.1` in the devcontainer.

Verify the exact `tunnel-client` subcommands and flags against the release you installed
(`tunnel-client --help`, `tunnel-client doctor --explain`).

## Mode B: Docker sidecar (persistent)

`deployment/compose.example.yaml` runs repo-mcp and a pinned, checksum-verified tunnel client in
one standalone compose project. Rebuilding a devcontainer does not affect it. Run Docker commands
on the Docker host (a WSL2 shell or Windows terminal), not inside the devcontainer. Mounting the
Docker socket into a devcontainer would make it root-equivalent on the host.

```bash
cd deployment
export PROJECT_DIR=/home/me/src/my-project       # WSL2/Linux path, or C:/Users/... on Windows
docker compose -f compose.example.yaml up -d --build repo-mcp
docker compose -f compose.example.yaml --profile tunnel run --rm tunnel doctor --explain
docker compose -f compose.example.yaml --profile tunnel up -d --build
docker compose -f compose.example.yaml --profile tunnel logs -f
```

Hardening in the template: read-only root filesystem, read-only bind mounts, non-root users,
`cap_drop: [ALL]`, `no-new-privileges`, no Docker socket, no published ports, and credentials
only in the tunnel container's environment (never in the repo-mcp image or container).

The server's health endpoint is `GET /healthz`. Compose waits for it before starting the tunnel
(`depends_on: condition: service_healthy`). `restart: unless-stopped` brings both back after a
Docker restart.

**Mount sources:**

- *WSL2 bind mount:* `/home/<you>/src/project:/repo:ro`. This is the fastest option, with the
  files in the WSL2 filesystem.
- *Windows bind mount:* `C:/Users/<you>/src/project:/repo:ro`. It works, but file access is
  slower.
- *Existing named volume:* declare it as `external: true` and mount it `:ro`. Both containers
  must use the **same Docker engine**: Docker Desktop and a separate WSL2 dockerd have separate
  volumes. You cannot read another container's writable layer. Use a volume or bind mount.

**Project extensions with dependencies:** build a project-specific image `FROM` the generic one
(or from your project image) that installs your project package, then list
`my_project.mcp_tools` under `extensions:`. Pass database credentials only if the extension needs
them, and only to the repo-mcp container. Alternatively, run Mode A in the project's
devcontainer, where those dependencies already exist.

## Register the plugin in ChatGPT

1. <https://chatgpt.com/plugins> → **+** → **Add custom MCP server**.
2. Connection: **Tunnel**, then select this repository's tunnel.
3. Authentication: **No authentication**. Access control comes from the tunnel, which only the
   associated workspace can use, and from repo-mcp's policy. Nothing listens publicly.
4. In a new chat with the plugin enabled, check that it can call `get_repository_info`, list
   files, read a document, search for a symbol and show `git_diff`. Your server log shows one
   `tool=… outcome=…` line per call.
5. If `reviews.enabled`, ask it to answer a review request and check that a file appears
   in `<inbox>/reviews/`. On personal Pro plans ChatGPT may refuse this write tool.
6. After adding tools (e.g. an extension), restart repo-mcp and refresh the plugin's tool list in
   ChatGPT.

## Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| `421 Misdirected Request` | The Host header isn't allowed. Add the hostname the tunnel uses (e.g. the service name) to `server.allowed_hosts`. |
| Image build cannot resolve `ghcr.io`/`pypi.org` | Host DNS is blocked, often by a VPN. Fix DNS for Docker/WSL2. Editing the Dockerfile doesn't help. |
| `doctor`: `control_plane_api_key FAIL` | The variable arrived empty. Use the exact `CONTROL_PLANE_*` names in `.env` and compose. |
| Tunnel missing in ChatGPT | The tunnel isn't associated with that workspace, the role lacks *Use*, or the role change hasn't applied yet. |
| Port already in use on Windows | Choose another loopback port. Check `netstat -ano` and Hyper-V excluded port ranges. |
| Requests time out | The tunnel deadline is about 120 s and messages are capped at about 10 MiB. Keep `limits.timeout_seconds` and `max_response_bytes` small. |

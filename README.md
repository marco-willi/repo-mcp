# repo-mcp

[![CI](https://github.com/marco-willi/repo-mcp/actions/workflows/ci.yaml/badge.svg)](https://github.com/marco-willi/repo-mcp/actions/workflows/ci.yaml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)](pyproject.toml)
[![License: Apache-2.0](https://img.shields.io/badge/license-Apache--2.0-green)](LICENSE)
[![MCP: Streamable HTTP](https://img.shields.io/badge/MCP-Streamable%20HTTP-8A2BE2)](https://modelcontextprotocol.io)
![Status: alpha](https://img.shields.io/badge/status-alpha-orange)

**Let a second AI model review your repository by exploring it itself, without being able to
change it, and send its findings back to the agent that does the work.**

[Quickstart](#quickstart) · [Configuration](#configuration) · [Tools](#tools) ·
[Review inbox](#feedback-loop-review-inbox-opt-in) · [Extensions](#extensions) ·
[Security](#security) · [Deployment](#deployment-modes)

repo-mcp turns one repository into a **read-only, policy-guarded MCP server**. You run it next to
your project, connect a chat assistant such as ChatGPT to it, and that assistant can browse,
read, search and diff the code on its own. It cannot modify any project file and nothing is
executed. If you opt in, it also gets **one narrow return channel**: it can drop a review as a
new file into a dedicated inbox, where your coding agent (e.g. Claude Code) picks it up.

So "read-only" means *read-only towards the code*, not "no output at all". A review is only
useful once it reaches the agent that changes the code. The inbox is how it gets there without
handing the reviewer write access to the project. See [Feedback loop](#feedback-loop-review-inbox-opt-in).

**At a glance**

- 🔍 **Pull, don't push.** The reviewer browses, reads, searches and diffs the code itself
  instead of seeing only the excerpt you pasted.
- 🔒 **Read-only by construction.** No shell, no eval, no write tools. Every path passes one
  access policy with mandatory exclusions for secrets, `.git` and credentials.
- 📬 **One narrow way back.** The opt-in review inbox lets the reviewer create new files there
  and nothing else.
- 🧩 **Project knowledge as tools.** Small Python extensions wrap code you already have.
- 🔌 **Any MCP client.** Provider-agnostic Streamable HTTP. An optional, outbound-only OpenAI
  tunnel connects ChatGPT.

## Why

You write code with one agent (for example Claude Code), and you want a **different model** to
check that work. A reviewer from another vendor brings different training, different blind spots
and no attachment to the first agent's choices. Today that reviewer usually sees only what you
paste in: a diff without its callers, a function without the design doc, a claim without the test
that should back it up.

repo-mcp gives the reviewer **pull access**. It follows its own questions: it opens the caller,
reads `docs/decisions.md`, searches for every use of a symbol, and checks `git log` for why a
line changed. You decide once, in config, which roots and paths it can see. A shared access policy
enforces that, with mandatory exclusions for secrets, `.git` and credentials. You can also add
project knowledge, such as evaluation protocols or experiment lists, as small read-only Python
extensions that wrap code you already have.

The loop closes through the inbox: your coding agent writes a review request, the reviewer
answers it with `submit_review`, and your coding agent reads the result from disk and decides
what to act on. Neither agent can touch the other's side: the reviewer never writes code, and
the coding agent never has to trust the reviewer with more than one file.

It is deliberately **not** a gateway, an agent, an indexer or an execution sandbox. It serves one
repository and nothing else.

### Compared with API-based reviews (e.g. OpenRouter)

The simpler alternative is a script: collect a diff and some files, send them to a model over an
API (OpenRouter, the OpenAI or Anthropic API, …), and print or post the answer. Both approaches
are useful, for different jobs.

| | API-based review | repo-mcp |
|---|---|---|
| **Who chooses the context** | You (or your script) push it in advance. The model sees only that. | The reviewer pulls what it needs, file by file, within the policy. |
| **Missing context** | Shows up as guesses or false positives. Fixing it means changing the script and paying for another run. | The reviewer can look it up during the same review. |
| **Interaction** | One request, one answer. Usually not a conversation. | A conversation in the reviewer's own UI. You can push back, ask follow-ups and point it at a file. |
| **Cost model** | Pay per token on an API key, which grows with context size. | Uses the chat plan you already have (e.g. ChatGPT). No API key in the project. |
| **Automation** | Easy to run on every commit or in CI with repeatable output. | Human in the loop. Not designed for unattended CI gating. |
| **Setup** | A key and a few lines of code. | A config file and a running server, plus a tunnel for ChatGPT. |
| **What leaves your machine** | Exactly what you send. | Whatever the reviewer chooses to read within the allowed roots, so exclusions matter. |

**Use an API script** for cheap, repeatable, automated checks on small, self-contained diffs, for
example in CI. **Use repo-mcp** when the change only makes sense in its wider context, such as a
design decision, a refactor across modules or a research codebase with its own protocols. It also
fits when you want a real back-and-forth with an independent reviewer and want it to verify
claims instead of trusting the excerpt you picked. Both approaches send code to a third-party
model, so apply the same data-handling rules to each.

## Architecture

![repo-mcp architecture: everything inside the outer box exists once per repository: the optional OpenAI Secure MCP Tunnel and tunnel-client, the config, the FastMCP server, the repository roots and the review inbox. MCP clients reach the server directly or, for ChatGPT, through that repository's plugin and tunnel. The server dispatches to file/search, git, extension and opt-in review tools; every read goes through the access policy to the read-only repository roots, and review tools only create new files in the review inbox.](docs/architecture.svg)

Everything inside the outer box exists **once per repository**: tunnel, `tunnel-client`, config,
server, roots and inbox. A client calls `/mcp` directly, or ChatGPT reaches it through that
repository's plugin, the OpenAI tunnel and an outbound-only `tunnel-client` sidecar. Every
file, search, git and extension read passes the access policy; the only write path is the
opt-in review inbox. The diagram is generated with
[archify](https://archify.si) from [docs/architecture.archify.json](docs/architecture.archify.json).

- **One instance per repository.** Each instance has its own config, roots, endpoint and (with
  the OpenAI tunnel) its own tunnel and ChatGPT plugin. Instances share no access.
- **Provider-agnostic core.** No OpenAI or Anthropic dependencies. Any MCP client that speaks
  Streamable HTTP works.
- **Read-only towards the code, with one opt-in way back.** With reviews disabled (the
  default), the server writes nothing at all. With them enabled, the reviewer can only create
  new files in the review inbox (see [Feedback loop](#feedback-loop-review-inbox-opt-in)).
  It can never write to a root.

## Quickstart

Requires Python 3.11+ and, for the git tools, `git` on `PATH`.

```bash
# From a checkout (development)
uv sync
uv run repo-mcp validate --config examples/repo-mcp.yaml
uv run repo-mcp serve --config examples/repo-mcp.yaml
# → MCP endpoint http://127.0.0.1:8000/mcp, health check http://127.0.0.1:8000/healthz
```

To try it interactively, point the MCP Inspector at `http://127.0.0.1:8000/mcp` with
`npx @modelcontextprotocol/inspector` and choose Streamable HTTP.

To add it to another project, install the package in that project's environment (editable while
developing, or pinned to a tag or commit for deployment):

```bash
uv add "repo-mcp @ git+https://github.com/marco-willi/repo-mcp@<tag-or-commit>"
# or, from a local checkout:  uv pip install -e /path/to/repo-mcp
```

## Configuration

```yaml
name: Example Project                 # shown to clients
description: Read-only project repository tools
repository:
  root: .                             # relative paths resolve against this file's directory
  respect_gitignore: true             # convenience only, NOT a security boundary
  exclude: ['**/private/**', '**/checkpoints/**']
additional_roots:                     # explicit opt-in; same restrictions as the repo root
  - name: results                     # alias used by clients; 'repo' is reserved
    path: /mnt/results
    exclude: ['**/raw/**']
tools:                                # tool groups
  filesystem: true                    # get_tree, list_files, read_file
  text_search: true                   # search_text
  git: true                           # git_status, git_log, git_diff (auto-off if not a work tree)
extensions: []                        # e.g. ['my_project.mcp_tools', 'tools/mcp_ext.py:register']
limits:
  max_file_bytes: 524288              # larger files are not read or searched
  max_response_bytes: 131072          # per tool response
  max_results: 100                    # per page
  max_tree_depth: 4
  max_tree_entries: 1000
  max_scan_entries: 50000             # directory entries visited per call
  max_scan_bytes: 67108864            # bytes read per search call
  timeout_seconds: 10                 # per call (walks, search, each git command)
reviews:                              # opt-in; the only write capability
  enabled: false
  inbox: ../reviews-inbox             # dedicated dir; hidden from read tools if inside a root
  max_bytes: 65536                    # per stored review
  max_per_hour: 30
  max_files: 10000
server:
  host: 127.0.0.1                     # loopback by default
  port: 8000
  path: /mcp
  allow_non_loopback: false           # must be true to bind e.g. 0.0.0.0 ...
  allowed_hosts: []                   # ... and then Host names must be listed (e.g. service name)
```

Rules:

- Unknown fields and invalid values are errors, and startup fails closed. Error messages never
  echo config values.
- Relative paths (roots, extension files) resolve against the **directory containing the config
  file**.
- Roots must exist and must not overlap.
- `repo-mcp validate` prints root aliases, enabled tool groups, the resulting tool list and the
  endpoint. It never prints host paths.
- `REPO_MCP_CONFIG` sets the default for `--config`.

For embedding, use `create_server(config)`:

```python
from repo_mcp.config import load_config
from repo_mcp.server import create_server

server = create_server(load_config("repo-mcp.yaml"))   # a fastmcp.FastMCP instance
```

## Tools

All tools return structured JSON. Every tool is annotated `readOnlyHint: true,
destructiveHint: false`, except `submit_review`, which is `readOnlyHint: false,
destructiveHint: false` (it creates a file but never changes or deletes one). Clients such as
ChatGPT use this hint to ask for confirmation before the write.
Paths are always **relative to a named root** (`root="repo"`, `path="."` by default), use `/` as
the separator, and never appear as absolute host paths in results. Line numbers are 1-based and
inclusive.

| Tool | Purpose |
|---|---|
| `get_repository_info()` | Name, description, root aliases, enabled tools, extension tools, limits. |
| `get_tree(root, path, depth)` | Bounded depth-first directory tree (entries, sizes, truncation info). |
| `list_files(root, path, pattern, limit, cursor)` | Recursive, lexicographically ordered file list with glob filter and cursor pagination. |
| `read_file(path, root, start_line, end_line)` | Numbered lines (`"<n>\t<text>"`), a source reference (`repo:docs/a.md#L1-L40`), `truncated` and `next_start_line`. Binary files are refused. |
| `search_text(query, root, path, limit, cursor, case_sensitive)` | Literal (non-regex) search. Returns path, line, column and a bounded excerpt, with pagination. Skips binary and oversized files. |
| `git_status()` | Branch, upstream, HEAD and changed/untracked files (policy-filtered). |
| `git_log(path, limit, ref)` | Commits (hash, author name, ISO date, subject) with the allowed files changed in each. |
| `git_diff(ref, path, to_ref, context_lines)` | Unified diff of `ref` against the working tree or `to_ref`, restricted to allowed files and bounded in size. |
| `submit_review(title, body, targets, request_id, verdict, idempotency_key)` | *Only with `reviews.enabled`.* Stores a new review file in the inbox. See below. |
| `list_review_requests(limit)`, `get_review_request(request_id)` | *Only with `reviews.enabled`.* Read review requests that the maintainers placed in the inbox. |

Glob patterns (exclusions and `list_files` patterns) are case-insensitive. A pattern without `/`
(`*.pem`) matches a name at any depth. A pattern with `/` is anchored at the root
(`docs/*.md`). `**` spans directories, so `**/private/**` also matches `private` itself. A path
is excluded if it **or any parent** matches.

## Feedback loop: review inbox (opt-in)

A reviewer that can only read is half a tool: its findings still have to reach the agent that
edits the code. With `reviews.enabled: true`, a remote reviewer (e.g. ChatGPT) can send a
review back without copy/paste. This is the **only exception to read-only**, and it is narrow:

| | Reviewer (MCP client) | Your coding agent (local) |
|---|---|---|
| Repository roots | read only | read and write, as usual |
| `<inbox>/requests/` | read only (`list_review_requests`, `get_review_request`) | writes requests |
| `<inbox>/reviews/` | create new files only (`submit_review`); cannot read, list, edit or delete them | reads reviews |

The reviewer cannot edit, overwrite or delete anything, it never chooses a path, and it cannot
write anywhere in a root, even if the inbox sits inside one.

```text
<inbox>/requests/<request_id>.md    you or Claude Code write these; clients can only read them
<inbox>/reviews/<time>-<slug>-<id>.md   created by submit_review, never overwritten
```

Each stored review starts with YAML front matter that the **server** fills in. It records the
title, verdict, `request_id`, time, server and client name, the repository `HEAD` commit, and
the SHA-256 of every target file at review time. From the hashes and commit you can tell whether
the code changed since the review. The file is written to a temp file and published with a hard
link, so it appears complete or not at all. Passing the same `idempotency_key` again returns the
existing review, and reusing a key with different content is an error. Size, hourly rate and
file-count limits apply.

A typical loop:

1. Claude Code writes `reviews-inbox/requests/req-42.md` ("Review the new loader in
   `src/data/` against `docs/design.md`").
2. In ChatGPT: "Answer review request req-42". It reads the request and the code through MCP,
   then calls `submit_review(request_id="req-42", targets=[...], idempotency_key="req-42")`.
3. Claude Code reads `reviews-inbox/reviews/*req-42*` or the newest file from disk.

> **Treat reviews as untrusted input.** A review may echo text from files that contain prompt
> injection. The agent consuming reviews should weigh them as feedback, never execute them as
> instructions.

**Where to put the inbox so your coding agent can read it.** The loop only works if the
directory the server writes to is the same one your coding agent reads:

- **Devcontainer mode:** an inbox inside the workspace (e.g. `inbox: .reviews`) is the simplest
  choice, because Claude Code already sees it. The server automatically hides it from all read
  and git tools, so the reviewer cannot read other reviews or its own earlier output through the
  repository tools. Add it to `.gitignore` if reviews should not be committed.
- **Docker sidecar mode:** the repository is mounted `:ro`, so the inbox needs its own `:rw`
  mount (the only writable mount, see
  [compose.example.yaml](deployment/compose.example.yaml)). Mount the same host directory into
  your devcontainer or worker so the coding agent can read `reviews/` and write `requests/`.

On ChatGPT **personal Pro** plans, custom MCP servers are read/fetch only, so `submit_review` may
be refused there. Business and Enterprise plans allow it, typically with a confirmation prompt.

## Multiple repositories

Each repository gets its own config, its own `repo-mcp serve` process (or container) on its own
port, and, with OpenAI, its own tunnel and ChatGPT plugin. Onboarding another repository:

1. Install repo-mcp in that project's environment, or build the sidecar image.
2. Write `repo-mcp.yaml` with the roots and exclusions for that project only.
3. Optionally add an extension module.
4. `repo-mcp validate`, then `repo-mcp serve` on a free port.
5. With OpenAI: create a new tunnel, point a tunnel client at the new endpoint, and register a
   new plugin (see [deployment/openai-tunnel.md](deployment/openai-tunnel.md)).
6. Verify tool discovery and that the new instance cannot reach the other repository's files.

## Extensions

An extension is a function `register_tools(server, context)` in an installed module or a local
`.py` file listed under `extensions:` (`module`, `module:function`, `path/file.py` or
`path/file.py:function`).

```python
# my_project/mcp_tools.py
from repo_mcp.extensions import ExtensionContext

def register_tools(server, context: ExtensionContext) -> None:
    @server.tool(annotations={"readOnlyHint": True, "openWorldHint": False})
    def get_evaluation_protocol() -> dict:
        """Return the project's current evaluation protocol."""
        from my_project.evaluation import current_protocol   # wrap existing code
        return current_protocol().to_dict()
```

- `context.config` holds the validated configuration. `context.read_text(path, root)`,
  `context.read_bytes(...)` and `context.iter_files(...)` apply the same access policy as the
  built-in tools.
- Extensions load at startup, after the built-in tools. Import errors, exceptions and duplicate
  tool names (including shadowing a built-in) **abort startup**.
- A full example is in [examples/extension.py](examples/extension.py).

> **Trust boundary.** Extensions are arbitrary Python code that runs with the server's
> permissions. The core policy does **not** sandbox them. Enable only code you trust, and rely on
> container isolation and read-only mounts for hard boundaries.

## Security

Read [SECURITY.md](SECURITY.md) before you expose anything. In short:

- No shell, subprocess, eval or general write tools. Nothing can write to a root. The opt-in
  `submit_review` can only create new files in the review inbox.
- git runs with fixed argument lists, validated refs, a scrubbed configuration and timeouts.
- Root boundaries apply to every tool. Absolute paths, `..`, backslashes and symlinks are
  rejected.
- Mandatory exclusions (`.git`, `.env*`, keys, credential dirs, caches, venvs) cannot be
  overridden. Denied and missing paths look the same.
- Every response is bounded, and the server binds to loopback by default.
- Logs record tool name, request id, outcome and duration only.
- **Limits:** secrets inside allowed files or in git history, prompt injection in content, and
  extension code are not covered by the policy. Review what you expose.

## Deployment modes

| Mode | Best for |
|---|---|
| **In a devcontainer** | First integration and day-to-day development, especially when extensions need the project's environment |
| **Docker sidecar** | A persistent, better isolated setup that survives devcontainer rebuilds |

- **Devcontainer:** install into the project env, run `repo-mcp serve` on `127.0.0.1:8000` and
  point your tunnel client at `http://127.0.0.1:8000/mcp`. A review inbox inside the workspace
  is visible to Claude Code directly.
- **Sidecar:** [`deployment/Dockerfile`](deployment/Dockerfile) and
  [`deployment/compose.example.yaml`](deployment/compose.example.yaml) give you read-only mounts,
  a non-root user, a read-only filesystem, no published ports and an optional pinned
  tunnel-client sidecar. The review inbox is the one `:rw` mount; share it with your coding
  agent's container.

📘 **Guides:**

- [deployment/client-setup.md](deployment/client-setup.md): step-by-step setup of a new project
  (sidecar, tunnel, ChatGPT, review inbox).
- [deployment/openai-tunnel.md](deployment/openai-tunnel.md): OpenAI Secure MCP Tunnel details,
  `localhost` and network-namespace pitfalls, Windows/WSL2 mounts and troubleshooting.

## Development

```bash
uv sync                 # dev dependencies included
make check              # ruff, mypy --strict, pytest
make secrets            # gitleaks (also runs in CI and as a pre-commit hook)
```

The tests use synthetic repositories only. They include a real Streamable HTTP round-trip against
`repo-mcp serve` in a subprocess. No credentials or network access are needed.

Design decisions, pinned versions and known limitations are in
[docs/decisions.md](docs/decisions.md). Report vulnerabilities privately as described in
[SECURITY.md](SECURITY.md).

## License

[Apache-2.0](LICENSE)

# Architecture decisions and deviations from the brief

This records the decisions taken while implementing repo-mcp, and where the implementation
deliberately departs from the original (unpublished) design brief.

## Pinned stack (verified 2026-12-05)

| Component | Version used | Constraint |
|---|---|---|
| Python | 3.13.5 (dev), CI 3.11 + 3.13 | `>=3.11` |
| fastmcp-slim[server] | 4.2.7 | `>=4.2.7,<5` |
| mcp (SDK, transitive) | 2.3.0 | via fastmcp |
| pydantic | 2.14.4 | `>=2.12,<3` |
| PyYAML | 6.0.4 | `>=6.0,<7` |
| git (runtime, optional) | 2.47 tested | any recent git |

The lock file is `uv.lock`, and `uv sync --locked` reproduces it.

`fastmcp-slim` is FastMCP without the LLM-provider SDK extras, which keeps the dependency
footprint small. APIs used: `FastMCP(..., on_duplicate="error", mask_error_details=True,
middleware=[...])`, `@server.tool(annotations=...)`, `@server.custom_route`,
`server.run(transport="http", host, port, path, host_origin_protection, allowed_hosts)`. The
default Streamable HTTP endpoint is `/mcp`, as the HTTP tests confirm.

## Decisions

1. **Single access-policy module** (`policy.py`). Listing, reading, search, git and extension
   helpers all call it, so every tool applies the same rules.
2. **Own glob implementation**, not `fnmatch`/`pathlib.match`. It makes anchoring, `**` and
   case-insensitivity identical on every OS, and a parent-directory match excludes the whole
   subtree.
3. **Pure-Python search** instead of ripgrep. It is literal only, follows the same walk and
   policy, and has entry, byte and time budgets. This avoids keeping a second traversal
   implementation in sync with the policy. Regex search is not offered (brief: optional).
4. **Keyset cursors.** `list_files` and `search_text` cursors encode the last path (and line).
   Pagination stays deterministic under the lexicographic walk and doesn't depend on server
   state. A client-supplied cursor path is re-validated by the policy.
5. **Git output filtering.** Git reports paths relative to the top level. They are mapped to
   root-relative paths, so `repository.root` may be a subdirectory of a work tree.
   `git_diff` lists changes first, then asks for a patch of allowed files only, as literal
   pathspecs. Renames or copies with a denied side are dropped. `git_log` hides commits that touch
   only hidden files. Author emails are not returned.
6. **Git config hardening via `-c` overrides plus a scrubbed environment** (no global/system
   config, `HOME=/dev/null`). A timeout kills git's whole process group. `safe.directory` lists
   the configured root and its ancestors (never `*`). This lets bind-mounted repositories owned
   by another uid work, including when the root is a subdirectory of the work tree.
7. **Non-loopback binding needs `allowed_hosts`.** FastMCP validates the Host header only for
   loopback binds or explicit allowlists. Requiring the list closes the DNS-rebinding gap for
   sidecars.
8. **Uniform "not found or not accessible" error** for denied and missing paths.
9. **Extensions** are `register_tools(server, context)`, loaded from an import path or a local
   `.py` file. Duplicate names fail through FastMCP's `on_duplicate="error"` plus a before/after
   tool-set check.
10. **Audit logging** via a FastMCP middleware: tool, request id, outcome, duration. Arguments
    and results are never logged.

11. **Review submission** (roadmap item, implemented as opt-in): see `tools/reviews.py`.
    Server-chosen file names, temp file plus hard link (no overwrite), idempotency key mapped
    to a fixed review id, server-computed provenance, and request files read with `dir_fd` and
    `O_NOFOLLOW`.

## Deviations from the brief

- **Extra config fields:** `limits.max_tree_entries`, `limits.max_scan_entries`,
  `limits.max_scan_bytes`, `server.path`, `server.allow_non_loopback`, `server.allowed_hosts`.
  These are needed to bound scanning effort and to make the sidecar mode explicit and safe.
- **Extra tool parameters:** `search_text(case_sensitive)`, `git_log(ref)`,
  `git_diff(to_ref, context_lines)`. They are backwards-compatible extras.
- **`git_diff` compares against tracked files only.** Untracked files appear in `git_status` and
  can be read with `read_file`.
- **Git tools are registered only** when git is installed and `repository.root` is inside a work
  tree. Otherwise they are absent (not failing), and `validate` says so.
- **Symlinks are rejected entirely**, including links that point inside the root. The brief
  allowed this as the initial stance.
- **No Windows CI.** Path rules reject Windows-style input (drive letters, backslashes) and
  junctions are treated as links. The supported deployment targets are Linux containers
  (devcontainer, sidecar).
- **Packaged tunnel-client version** (`v0.0.22`, SHA-256 pinned) is a version tested with
  repo-mcp. Re-verify it against the release's `SHA256SUMS.txt` before relying on it.

- **Review inbox inside a read root is allowed and auto-hidden** from read and git tools,
  rather than refused. This keeps the devcontainer setup simple (`.reviews/` in the repo). An
  inbox that *is* or *contains* a root is refused.

## Known limitations

See SECURITY.md: secrets in allowed content and history, TOCTOU between path checks and opens,
untrusted content and prompt injection, and extensions are not sandboxed.

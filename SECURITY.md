# Security

repo-mcp exposes repository content to remote AI agents. Its job is to make that exposure narrow,
bounded and read-only. This document describes what it enforces, what it does not, and how to
deploy it safely.

## Reporting a vulnerability

Please report vulnerabilities privately through GitHub's
[security advisory form](https://github.com/marco-willi/repo-mcp/security/advisories/new)
rather than in a public issue.

## Threat model

- **Assets:** files and git history under the configured roots, plus anything else reachable
  from the server process.
- **Untrusted:** MCP clients and the agents behind them, every tool argument, and all repository
  *content* (it may contain prompt injection).
- **Trusted:** the local operator who writes the configuration, and any extension code they enable.

## What the core enforces

| Control | Details |
|---|---|
| Read-only tool set | No shell, subprocess, eval, file-editing or network tools. git runs with fixed argument lists. |
| Review inbox (opt-in) | `submit_review` only creates new files in `<inbox>/reviews/` with server-chosen names. It uses a temp file plus `link()` (no overwrite), `O_NOFOLLOW`/`dir_fd`, refuses a symlinked inbox subdir, and applies size, hourly-rate and file-count limits. It is idempotent by key. The inbox must not be or contain a root, and if it lies inside a root it is hidden from all read and git tools. Target hashes and `HEAD` are computed by the server through the policy. |
| Named roots | Clients address `root` + relative path only. Absolute paths, drive letters, `~`, `..`, backslashes and control characters are rejected. Roots must not overlap. |
| Symlinks | Rejected on every path component, skipped while walking, `O_NOFOLLOW` on open, and a `realpath` containment check afterwards. Windows junctions and reparse points are treated as links. |
| Mandatory exclusions | `.git`, `.env*`, keys/certificates, credential files and dirs, caches, virtual envs (see `MANDATORY_EXCLUDES` in `policy.py`). Config cannot remove them and tool arguments cannot bypass them. Matching is case-insensitive and applies to every parent directory. |
| Configured exclusions | Added to the mandatory list and applied identically by listing, search, read and git. |
| Uniform errors | A denied path and a missing path return the same message. |
| Bounds | File size, response bytes, results per page, tree depth/entries, scanned entries/bytes, wall-clock time, and git output size and timeout. |
| git hardening | No shell; `--literal-pathspecs`; validated refs resolved to commit ids; `--end-of-options`; system/global config ignored; pager, external diff, textconv, fsmonitor and hooks disabled; `protocol.allow=never`; a timeout that kills the whole process group. |
| git path filtering | Status, log and diff drop denied paths. Renames or copies where either side is denied are dropped entirely. Commits that touch only hidden files are omitted from the log. |
| Network | Binds to loopback by default. A non-loopback bind needs `allow_non_loopback: true` **and** an explicit `allowed_hosts` list (Host-header / DNS-rebinding protection). |
| Logging | One line per tool call: tool name, request id, outcome, duration. No arguments, paths, queries or content. Client errors contain no absolute paths or tracebacks (`mask_error_details`). |
| Config validation | Unknown fields are rejected and startup fails closed. Error messages never echo config values. |

## What the core does NOT protect against

- **Secrets inside allowed files.** Exclusion patterns only match names. Review what a root
  exposes before you connect it. Run a secret scanner on the repository.
- **Secrets in git history.** If a secret was ever committed to a file that is allowed today, its
  old content is visible through `git_diff` between old revisions. Commit subjects and author
  names are visible for every commit that touches at least one allowed file.
- **`.gitignore` is not a boundary.** It is respected for convenience. Anything that must stay
  hidden belongs in mandatory or configured exclusions, or outside the mounted roots.
- **Extensions are not sandboxed.** They are arbitrary trusted Python with the server's
  permissions. `ExtensionContext` helpers apply the policy, but nothing forces an extension to use
  them. Enable only code you have reviewed.
- **Races.** Path checks and opens are not atomic across the whole path (TOCTOU). `O_NOFOLLOW`
  covers the final component, and a post-resolution `realpath` check covers earlier ones. A local
  attacker who can swap directories for symlinks between those steps could still race them. Use
  read-only mounts so that clients cannot change the tree.
- **Prompt injection.** File contents, commit messages and diffs can carry instructions aimed at
  the consuming agent. The server tells clients to treat them as data, but the consuming agent and
  its user must enforce this. repo-mcp has no destructive tools, which limits the impact.
- **Authentication.** repo-mcp has no built-in auth. The loopback bind, a private Docker network,
  or an authenticated transport such as the OpenAI Secure MCP Tunnel must provide it. Even then,
  the tunnel does not replace repository-level access control.
- **Review content is untrusted.** Reviews are written by a remote agent that has read
  untrusted content. Whoever consumes the inbox (a person or a coding agent) must treat reviews
  as data. The inbox can still fill up with junk within the configured limits. Without
  hard-link support (some network or Windows filesystems) it falls back to exclusive create, so
  a reader may briefly see a partially written file. The rate limit is per process and resets on
  restart.
- **MCP annotations** (`readOnlyHint` etc.) describe tools to clients. They are not an
  authorization mechanism.

## Deployment checklist

- [ ] Expose only roots you have reviewed. Add `exclude` patterns for sensitive subtrees.
- [ ] Run as non-root with a read-only filesystem and **read-only** mounts. Drop all capabilities.
      Do not mount the Docker socket or `$HOME`.
- [ ] Keep tunnel credentials (`CONTROL_PLANE_*`) only in the tunnel container, injected from an
      untracked `.env` or a secret store. Never put them in images, configs or the repository.
- [ ] Enable `reviews` only if needed. Mount only the inbox read-write, never the repository.
- [ ] Run one instance, one tunnel and one plugin per repository, so no instance can read another
      repository.
- [ ] Before publishing anything extracted from a private project, inspect its git history with
      `gitleaks git`.

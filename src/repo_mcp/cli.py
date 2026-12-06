"""Command line interface: ``repo-mcp validate`` and ``repo-mcp serve``."""

from __future__ import annotations

import argparse
import logging
import os
import sys

from . import __version__
from .config import ConfigError, load_config

DEFAULT_CONFIG = "repo-mcp.yaml"


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="repo-mcp",
        description="Expose one repository to AI agents as a read-only MCP server.",
    )
    p.add_argument("--version", action="version", version=f"repo-mcp {__version__}")
    sub = p.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("validate", "check a configuration file and print a summary"),
        ("serve", "run the MCP server over Streamable HTTP"),
    ):
        sp = sub.add_parser(name, help=help_text)
        sp.add_argument(
            "--config",
            "-c",
            default=os.environ.get("REPO_MCP_CONFIG", DEFAULT_CONFIG),
            help=f"YAML config (default: $REPO_MCP_CONFIG or {DEFAULT_CONFIG})",
        )
    sub.choices["serve"].add_argument(
        "--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"]
    )
    return p


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        config = load_config(args.config)
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2

    if args.command == "validate":
        from .policy import Policy
        from .server import create_server, git_enabled

        try:
            policy = Policy(config)
            server = create_server(config, policy=policy)
        except Exception as e:  # extension failures etc.
            print(f"error: {e}", file=sys.stderr)
            return 2
        import asyncio

        tools = sorted(t.name for t in asyncio.run(server.list_tools(run_middleware=False)))
        groups = [k for k, v in config.tools.model_dump().items() if v]
        print(f"configuration OK: {config.name}")
        print(f"  roots: {', '.join(sorted(config.root_paths()))}")
        print(f"  tool groups: {', '.join(groups) or 'none'}")
        if config.tools.git and not git_enabled(config, policy):
            print("  note: git tools disabled (git missing or 'repo' is not a git work tree)")
        print(f"  extensions: {len(config.extensions)}")
        if config.reviews.enabled:
            print("  reviews: ENABLED (submit_review writes new files to the review inbox)")
        print(f"  tools: {', '.join(tools)}")
        s = config.server
        print(f"  endpoint: http://{s.host}:{s.port}{s.path}")
        return 0

    logging.basicConfig(
        level=args.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    from .server import serve

    try:
        serve(config)
    except Exception as e:
        logging.getLogger("repo_mcp").error("startup failed: %s", e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

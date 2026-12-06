"""Validated YAML configuration.

Relative paths in a config file (roots and local extension files) are resolved against the
directory that contains the config file. Unknown fields are rejected everywhere.
"""

from __future__ import annotations

import ipaddress
import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

PRIMARY_ROOT = "repo"
_ROOT_NAME = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")


class ConfigError(Exception):
    """Raised when a configuration cannot be loaded or is invalid."""


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RepositoryConfig(_Strict):
    root: Path
    respect_gitignore: bool = True
    exclude: list[str] = Field(default_factory=list)


class AdditionalRoot(_Strict):
    name: str
    path: Path
    exclude: list[str] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def _valid_name(cls, v: str) -> str:
        if not _ROOT_NAME.match(v):
            raise ValueError("root name must match [a-z][a-z0-9_-]{0,31}")
        if v == PRIMARY_ROOT:
            raise ValueError(f"'{PRIMARY_ROOT}' is reserved for the primary repository")
        return v


class ToolsConfig(_Strict):
    filesystem: bool = True
    text_search: bool = True
    git: bool = True


class LimitsConfig(_Strict):
    max_file_bytes: int = Field(default=524_288, gt=0, le=64 * 1024 * 1024)
    max_response_bytes: int = Field(default=131_072, gt=1024, le=16 * 1024 * 1024)
    max_results: int = Field(default=100, gt=0, le=10_000)
    max_tree_depth: int = Field(default=4, gt=0, le=32)
    max_tree_entries: int = Field(default=1_000, gt=0, le=100_000)
    max_scan_entries: int = Field(default=50_000, gt=0, le=10_000_000)
    max_scan_bytes: int = Field(default=64 * 1024 * 1024, gt=0, le=4 * 1024 * 1024 * 1024)
    timeout_seconds: float = Field(default=10, gt=0, le=600)


class ReviewsConfig(_Strict):
    """Opt-in review submission: the only write capability. See tools/reviews.py."""

    enabled: bool = False
    # Dedicated directory. If it lies inside a read root it is hidden from the read tools.
    inbox: Path | None = None
    max_bytes: int = Field(default=65_536, ge=1024, le=1024 * 1024)
    max_per_hour: int = Field(default=30, ge=1, le=10_000)
    max_files: int = Field(default=10_000, ge=1, le=1_000_000)

    @model_validator(mode="after")
    def _inbox_when_enabled(self) -> ReviewsConfig:
        if self.enabled and self.inbox is None:
            raise ValueError("reviews.inbox is required when reviews.enabled is true")
        return self


class ServerConfig(_Strict):
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    path: str = "/mcp"
    # Binding to a non-loopback address (e.g. 0.0.0.0 inside a sidecar's private Docker network)
    # must be requested explicitly.
    allow_non_loopback: bool = False
    # Extra Host header values accepted by the HTTP endpoint (e.g. a Docker service name).
    allowed_hosts: list[str] = Field(default_factory=list)

    @field_validator("path")
    @classmethod
    def _valid_path(cls, v: str) -> str:
        if not re.match(r"^/[A-Za-z0-9/_-]*$", v):
            raise ValueError("path must start with '/' and contain only [A-Za-z0-9/_-]")
        return v

    @model_validator(mode="after")
    def _loopback_unless_allowed(self) -> ServerConfig:
        if not self.allow_non_loopback and not _is_loopback(self.host):
            raise ValueError(
                f"host {self.host!r} is not a loopback address; set allow_non_loopback: true "
                "only behind a trusted, authenticated transport"
            )
        if not _is_loopback(self.host) and not self.allowed_hosts:
            # Without an explicit list FastMCP does not validate the Host header on
            # non-loopback binds (DNS-rebinding protection).
            raise ValueError(
                "a non-loopback host requires server.allowed_hosts (e.g. the Docker service name)"
            )
        return self


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class Config(_Strict):
    name: str = Field(min_length=1, max_length=100)
    description: str = ""
    repository: RepositoryConfig
    additional_roots: list[AdditionalRoot] = Field(default_factory=list)
    tools: ToolsConfig = Field(default_factory=ToolsConfig)
    extensions: list[str] = Field(default_factory=list)
    limits: LimitsConfig = Field(default_factory=LimitsConfig)
    server: ServerConfig = Field(default_factory=ServerConfig)
    reviews: ReviewsConfig = Field(default_factory=ReviewsConfig)

    @model_validator(mode="after")
    def _unique_roots(self) -> Config:
        names = [r.name for r in self.additional_roots]
        if len(names) != len(set(names)):
            raise ValueError("additional root names must be unique")
        return self

    def root_paths(self) -> dict[str, Path]:
        """Root alias -> configured path (as given or as resolved by load_config)."""
        roots = {PRIMARY_ROOT: self.repository.root}
        roots.update({r.name: r.path for r in self.additional_roots})
        return roots


def _resolve_roots(config: Config, base_dir: Path) -> Config:
    def resolve(p: Path) -> Path:
        p = p.expanduser()
        return (p if p.is_absolute() else base_dir / p).resolve()

    data = config.model_dump()
    data["repository"]["root"] = resolve(config.repository.root)
    for root in data["additional_roots"]:
        root["path"] = resolve(Path(root["path"]))
    data["extensions"] = [_resolve_extension(spec, resolve) for spec in config.extensions]
    if config.reviews.inbox is not None:
        data["reviews"]["inbox"] = resolve(config.reviews.inbox)
    resolved = Config.model_validate(data)

    for name, path in resolved.root_paths().items():
        if not path.is_dir():
            raise ConfigError(f"root '{name}' does not exist or is not a directory: {path}")
    # Roots must not contain each other: a nested root would let one alias bypass the other's
    # exclusions.
    items = list(resolved.root_paths().items())
    for i, (n1, p1) in enumerate(items):
        for n2, p2 in items[i + 1 :]:
            if p1 == p2 or p1 in p2.parents or p2 in p1.parents:
                raise ConfigError(f"roots '{n1}' and '{n2}' overlap")
    inbox = resolved.reviews.inbox
    if resolved.reviews.enabled and inbox is not None:
        if not inbox.is_dir():
            raise ConfigError(f"reviews.inbox does not exist or is not a directory: {inbox}")
        for name, path in items:
            # Inside a root is fine (it is then hidden from the read tools); being a root or
            # containing one would make repository files writable.
            if inbox == path or inbox in path.parents:
                raise ConfigError(f"reviews.inbox must not be or contain root '{name}'")
    return resolved


def split_extension_spec(spec: str) -> tuple[str, str]:
    """Split ``target[:function]``; the function defaults to ``register_tools``.

    ``target`` is either an importable module (``my_project.mcp_tools``) or a local ``.py`` file.
    """
    target, sep, func = spec.rpartition(":")
    # rpartition: no ':' -> ('', '', spec); a Windows drive letter ('C:/x.py') has no valid func
    if not sep or not func.isidentifier():
        return spec, "register_tools"
    return target, func


def is_file_extension(target: str) -> bool:
    return target.endswith(".py")


def _resolve_extension(spec: str, resolve: Any) -> str:
    target, func = split_extension_spec(spec)
    if is_file_extension(target):
        path = resolve(Path(target))
        if not path.is_file():
            raise ConfigError(f"extension file not found: {path}")
        target = str(path)
    elif not re.match(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$", target):
        raise ConfigError(f"invalid extension spec {spec!r}: expected 'module[:func]' or 'file.py'")
    return f"{target}:{func}"


def config_from_dict(data: dict[str, Any], base_dir: Path) -> Config:
    """Validate a config mapping; relative paths resolve against ``base_dir``."""
    try:
        config = Config.model_validate(data)
    except ValidationError as e:
        raise ConfigError(_format_validation_error(e)) from None
    return _resolve_roots(config, base_dir.resolve())


def load_config(path: str | Path) -> Config:
    """Load and validate a YAML config file. Fails closed on any problem."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as e:
        raise ConfigError(f"cannot read config file {path}: {e.strerror}") from None
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise ConfigError(f"invalid YAML in {path}: {e}") from None
    if not isinstance(data, dict):
        raise ConfigError(f"config file {path} must contain a mapping")
    return config_from_dict(data, path.resolve().parent)


def _format_validation_error(e: ValidationError) -> str:
    lines = ["invalid configuration:"]
    for err in e.errors():
        loc = ".".join(str(p) for p in err["loc"]) or "<root>"
        # Never echo input values: they may contain secrets pasted into the wrong field.
        lines.append(f"  {loc}: {err['msg']}")
    return "\n".join(lines)

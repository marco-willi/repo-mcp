"""Generic read-only repository tools."""

from __future__ import annotations

import base64
import json
from typing import Any

from ..policy import RepoError

# MCP behaviour hints for clients. They describe the tools; they are not an authorization control.
READ_ONLY: dict[str, Any] = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}


def encode_cursor(value: Any) -> str:
    raw = json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> Any:
    try:
        pad = "=" * (-len(cursor) % 4)
        return json.loads(base64.urlsafe_b64decode(cursor + pad))
    except (ValueError, TypeError):
        raise RepoError("invalid cursor") from None


def json_size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False).encode())


class SizedList:
    """Accumulates items until a byte budget for the serialized response is reached."""

    def __init__(self, budget: int) -> None:
        self.items: list[Any] = []
        self.remaining = budget
        self.full = False

    def add(self, item: Any) -> bool:
        size = json_size(item) + 2
        if size > self.remaining:
            self.full = True
            return False
        self.items.append(item)
        self.remaining -= size
        return True

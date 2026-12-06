"""Default logs contain tool names and outcomes, but no contents, queries or secrets."""

from __future__ import annotations

import logging

import pytest

from .conftest import Caller


def test_audit_log_has_no_content(call: Caller, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO)  # the CLI default level
    call("read_file", path="README.md")
    call("search_text", query="SECRET_QUERY_TERM")
    call.error("read_file", path=".env")
    call.error("read_file", path="private/plan.md")
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "tool=read_file" in text and "outcome=ok" in text and "outcome=tool_error" in text
    assert "tool=search_text" in text and "duration_ms=" in text
    for forbidden in ("FINDME", "SECRET_QUERY_TERM", "API_KEY", "README.md", "plan.md", ".env"):
        assert forbidden not in text, forbidden

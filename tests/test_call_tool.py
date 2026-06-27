"""Tests for call_tool dispatch/validation and _format_result formatting."""

from unittest.mock import AsyncMock, patch

from antigravity_cli_mcp_slim.server import _format_result, _read_conversation_id, call_tool


async def test_continue_and_conversation_are_mutually_exclusive():
    content, structured = await call_tool(
        "consult_agy",
        {"query": "q", "directory": ".", "continue": True, "conversation": "cid"},
    )
    assert "mutually exclusive" in content[0].text
    # error paths still return well-formed structured output (outputSchema)
    assert structured["content"] == content[0].text
    assert structured["thread_id"] is None


async def test_unknown_tool_name_is_reported():
    content, structured = await call_tool("does_not_exist", {})
    assert "unknown tool" in content[0].text
    assert structured["thread_id"] is None


async def test_call_tool_returns_thread_id_from_run_result():
    fake = {"ok": True, "stdout": "hi\n", "conversation_id": "abc-123"}
    with patch(
        "antigravity_cli_mcp_slim.server._run_agy",
        new=AsyncMock(return_value=fake),
    ):
        content, structured = await call_tool(
            "consult_agy", {"query": "q", "directory": "."}
        )
    assert content[0].text == "hi\n"
    assert structured == {"content": "hi\n", "thread_id": "abc-123"}


def test_read_conversation_id(tmp_path):
    cache = tmp_path / "last_conversations.json"
    cache.write_text('{"/work/dir": "uuid-1"}')
    with patch("antigravity_cli_mcp_slim.server.CONV_CACHE", cache):
        assert _read_conversation_id("/work/dir") == "uuid-1"
        assert _read_conversation_id("/unknown") is None
    # missing file degrades to None, never raises
    with patch("antigravity_cli_mcp_slim.server.CONV_CACHE", tmp_path / "nope.json"):
        assert _read_conversation_id("/work/dir") is None


def test_format_result_ok_returns_stdout_verbatim():
    assert _format_result({"ok": True, "stdout": "hello\n"}) == "hello\n"


def test_format_result_ok_but_empty_output_is_surfaced_as_warning():
    # agy can exit 0 with no output when it swallows a backend error in print
    # mode; this must not be returned as a blank success.
    text = _format_result(
        {"ok": True, "stdout": "   \n", "stderr": "", "argv": ["agy", "--print", "q"]}
    )
    assert "[WARNING]" in text
    assert "no output" in text
    assert "argv:" in text


def test_format_result_error_includes_diagnostics_and_partial_stdout():
    text = _format_result(
        {
            "ok": False,
            "error": "boom",
            "returncode": 2,
            "stderr": "err line",
            "stdout": "partial output",
            "argv": ["agy", "--print", "q"],
            "cwd": "/tmp",
        }
    )
    assert "[ERROR] boom" in text
    assert "returncode=2" in text
    assert "stderr:\nerr line" in text
    assert "stdout:\npartial output" in text
    assert "argv:" in text
    assert "cwd: /tmp" in text

"""antigravity_cli_mcp_slim: Thin, auditable MCP server wrapping the Antigravity CLI (agy).

Design goals:
  * Auditable: a single file with only one third-party dependency (`mcp`),
    readable end-to-end in one sitting. The parameter surface is an explicit,
    closed allow-list of agy flags (no raw arg/env passthrough), so every
    invocation is fully determined by typed, reviewable inputs.
  * Safe: subprocess uses argv-list form (no shell), explicit cwd, hard timeout,
    explicit env merge, and an absolute argv[0] (resolved via $AGY_CMD) so a
    caller-supplied env/PATH cannot redirect which binary runs. Each invocation
    logs the exact argv to stderr, and an exit-0-with-empty-output is surfaced
    as a warning rather than a blank success.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import shutil
from pathlib import Path
from typing import Any

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool

logger = logging.getLogger("antigravity_cli_mcp_slim")


def _resolve_agy_cmd() -> str:
    """Resolve $AGY_CMD (default 'agy') to an absolute path when possible.

    Using an absolute argv[0] means a caller-supplied `env` (e.g. a poisoned
    PATH) cannot redirect which binary we execute. If the binary cannot be
    found we keep the configured value so the module still imports (e.g. in a
    test environment without agy installed); `_run_agy` then surfaces a clear
    OSError including the attempted argv at call time.
    """
    configured = os.environ.get("AGY_CMD", "agy")
    return shutil.which(configured) or configured


AGY_CMD = _resolve_agy_cmd()
DEFAULT_TIMEOUT = int(os.environ.get("ANTIGRAVITY_CLI_MCP_SLIM_TIMEOUT", "660"))

# agy records, per workspace directory, the UUID of the most recent conversation
# in this private cache file. We read it (best-effort) to return a thread_id the
# caller can pass back as `conversation` to resume a specific thread. This is
# undocumented agy-internal state; its path/format may change across agy
# versions, so every read degrades to None rather than raising.
_DEFAULT_CONV_CACHE = (
    Path.home() / ".gemini" / "antigravity-cli" / "cache" / "last_conversations.json"
)
_conv_cache_env = os.environ.get("ANTIGRAVITY_CLI_MCP_SLIM_CONV_CACHE")
CONV_CACHE = Path(_conv_cache_env).expanduser() if _conv_cache_env else _DEFAULT_CONV_CACHE

server: Server = Server("antigravity-cli-mcp-slim")


def _read_conversation_id(cwd: str) -> str | None:
    """Best-effort lookup of agy's most-recent conversation UUID for `cwd`.

    Returns None on any failure (cache missing, unreadable, malformed, or no
    entry for this directory). Note: the cache holds only one "most recent"
    conversation per directory, so this reliably identifies a freshly-created
    thread only when calls in the same directory are not running concurrently.
    """
    try:
        data = json.loads(CONV_CACHE.read_text())
    except (OSError, ValueError):
        return None
    value = data.get(cwd) if isinstance(data, dict) else None
    return value if isinstance(value, str) else None


def _build_argv(
    *,
    query: str,
    add_dir: list[str] | None = None,
    model: str | None = None,
    dangerously_skip_permissions: bool = False,
    sandbox: bool = False,
    continue_: bool = False,
    conversation: str | None = None,
    print_timeout: str | None = None,
) -> list[str]:
    # The prompt must be the token immediately after --print. agy treats
    # --print as a string flag, so anything placed between --print and the
    # prompt would be swallowed as the prompt text. Keep `query` first; every
    # other flag follows it.
    argv: list[str] = [AGY_CMD, "--print", query]
    for d in add_dir or []:
        argv += ["--add-dir", d]  # repeatable flag: one --add-dir per directory
    if model:
        argv += ["--model", model]
    if dangerously_skip_permissions:
        argv.append("--dangerously-skip-permissions")
    if sandbox:
        argv.append("--sandbox")
    if conversation:
        argv += ["--conversation", conversation]
    elif continue_:
        argv.append("--continue")
    if print_timeout:
        argv += ["--print-timeout", print_timeout]
    return argv


async def _run_agy(
    *,
    cwd: str,
    argv: list[str],
    timeout: int,
    stdin_text: str | None = None,
) -> dict[str, Any]:
    cwd_path = Path(cwd).expanduser().resolve()
    if not cwd_path.is_dir():
        return {
            "ok": False,
            "error": f"directory does not exist: {cwd_path}",
            "argv": argv,
        }

    # The child inherits this server's environment (needed for agy's keyring /
    # Google Sign-In auth). We intentionally do NOT accept per-call env
    # overrides: agy needs no env to authenticate, and an arbitrary env is a
    # code-execution vector (e.g. DYLD_INSERT_LIBRARIES / LD_PRELOAD).
    env = os.environ.copy()

    logger.info("exec %s (cwd=%s, timeout=%ss)", argv, cwd_path, timeout)

    # stdin must NOT inherit the parent's stdin: when this server runs over the
    # stdio MCP transport, the parent's stdin is the JSON-RPC channel from the
    # MCP client. A child that reads from (or sets ioctl flags on) a shared
    # stdin file description can corrupt that channel. agy is a Go binary and
    # was not observed to do this, but DEVNULL is the safe default and also
    # stops agy from blocking on an interactive auth/permission prompt that can
    # never be answered in headless --print mode.
    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=str(cwd_path),
            stdin=asyncio.subprocess.PIPE if stdin_text is not None else asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
    except OSError as exc:
        return {
            "ok": False,
            "error": f"failed to launch agy binary: {exc} (check $AGY_CMD)",
            "argv": argv,
        }

    try:
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(stdin_text.encode() if stdin_text else None),
            timeout=timeout,
        )
    except asyncio.TimeoutError:
        # The process may have exited between the timeout firing and this kill;
        # suppress the resulting race rather than crashing the request handler.
        with contextlib.suppress(ProcessLookupError):
            proc.kill()
        await proc.wait()
        return {
            "ok": False,
            "error": f"timeout after {timeout}s",
            "argv": argv,
        }

    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "stdout": stdout.decode("utf-8", errors="replace"),
        "stderr": stderr.decode("utf-8", errors="replace"),
        "argv": argv,
        "cwd": str(cwd_path),
        "conversation_id": _read_conversation_id(str(cwd_path)),
    }


def _format_result(result: dict[str, Any]) -> str:
    if result["ok"]:
        stdout = result.get("stdout", "")
        if stdout.strip():
            return stdout
        # agy can exit 0 yet print nothing when the backend silently fails in
        # print mode (observed: selecting a model the account cannot access
        # returns a 404 that is logged but not written to stdout/stderr). A
        # bare empty "success" would mask that, so surface a diagnostic instead.
        parts = [
            "[WARNING] agy exited 0 but produced no output. In print mode agy can "
            "swallow backend errors (e.g. an inaccessible model, quota, or auth "
            "problem); check agy's own log file for details."
        ]
        if result.get("stderr"):
            parts.append(f"stderr:\n{result['stderr']}")
        parts.append(f"argv: {result.get('argv')}")
        if "cwd" in result:
            parts.append(f"cwd: {result['cwd']}")
        return "\n\n".join(parts)
    parts = [f"[ERROR] {result.get('error', 'agy failed')}"]
    if "returncode" in result:
        parts.append(f"returncode={result['returncode']}")
    if result.get("stderr"):
        parts.append(f"stderr:\n{result['stderr']}")
    if result.get("stdout"):
        parts.append(f"stdout:\n{result['stdout']}")
    parts.append(f"argv: {result.get('argv')}")
    if "cwd" in result:
        parts.append(f"cwd: {result['cwd']}")
    return "\n\n".join(parts)


_TOOL_PROPS: dict[str, Any] = {
    "query": {
        "type": "string",
        "minLength": 1,
        "description": (
            "Prompt sent verbatim to agy via --print. "
            "agy runs its full agentic loop and prints the response to stdout."
        ),
    },
    "directory": {
        "type": "string",
        "description": (
            "Working directory (agy cwd). Defines the default workspace root agy reads from."
        ),
    },
    "add_dir": {
        "type": "array",
        "items": {"type": "string"},
        "description": (
            "Extra workspace directories. Each entry maps to a separate agy --add-dir flag "
            "(repeatable, not comma-joined). Use to analyze multiple repositories in one call."
        ),
    },
    "model": {
        "type": "string",
        "description": (
            "Pass --model <name>: select the agy model for this session "
            "(e.g. 'Gemini 3.1 Pro (High)'). Run `agy models` to list valid names. "
            "Omit to use agy's configured default."
        ),
    },
    "dangerously_skip_permissions": {
        "type": "boolean",
        "description": (
            "Pass --dangerously-skip-permissions: auto-approve ALL tool permission requests "
            "without prompting, letting agy run commands and edit files unattended. "
            "Leave false (the default) unless you fully trust the prompt and workspace."
        ),
    },
    "sandbox": {
        "type": "boolean",
        "description": "Pass --sandbox: run agy with terminal restrictions enabled.",
    },
    "continue": {
        "type": "boolean",
        "description": (
            "Pass --continue: resume the most recent agy conversation. "
            "Mutually exclusive with `conversation`. Concurrent calls that set this race on "
            "the same 'most recent' conversation; prefer `conversation` for reliable resumption."
        ),
    },
    "conversation": {
        "type": "string",
        "description": (
            "Pass --conversation <ID>: resume a specific past conversation by id "
            "(e.g. a `thread_id` returned by a previous call). Mutually exclusive with "
            "`continue`."
        ),
    },
    "print_timeout": {
        "type": "string",
        "description": (
            "Pass --print-timeout: agy's own wait timeout as a Go duration ('5m0s', '300s'). "
            "Keep it shorter than timeout_seconds so agy can exit cleanly before the "
            "wrapper kills it."
        ),
    },
    "timeout_seconds": {
        "type": "integer",
        "minimum": 30,
        "maximum": 3600,
        "description": "Hard wall-clock timeout for the agy subprocess in seconds (default 660).",
    },
}

# Structured result shape (analogous to Codex MCP's {threadId, content}). Every
# call returns both human-readable text content and this structured object.
_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "content": {
            "type": "string",
            "description": "agy's response text, or an error/warning message.",
        },
        "thread_id": {
            "type": ["string", "null"],
            "description": (
                "agy's conversation UUID for this `directory`, read from agy's own state "
                "(null if unavailable). Pass it back as `conversation` to resume this exact "
                "thread. Each call without `continue`/`conversation` starts a new thread, so "
                "retaining distinct thread_ids lets you interleave multiple threads."
            ),
        },
    },
    "required": ["content", "thread_id"],
}


def _structured(text: str, thread_id: str | None) -> tuple[list[TextContent], dict[str, Any]]:
    """Return both unstructured (text) and structured content for a tool result."""
    return [TextContent(type="text", text=text)], {"content": text, "thread_id": thread_id}


@server.list_tools()
async def list_tools() -> list[Tool]:
    return [
        Tool(
            name="consult_agy",
            description=(
                "Run a single agy (Antigravity CLI) invocation in non-interactive print mode. "
                "agy is an agentic coding assistant that autonomously reads files and works inside "
                "`directory` (plus any `add_dir`). The agy binary path is configurable via "
                "$AGY_CMD. Returns structured {content, thread_id}; pass thread_id back as "
                "`conversation` to resume a specific thread."
            ),
            inputSchema={
                "type": "object",
                "properties": _TOOL_PROPS,
                "required": ["query", "directory"],
            },
            outputSchema=_OUTPUT_SCHEMA,
        ),
    ]


@server.call_tool()
async def call_tool(
    name: str, arguments: dict[str, Any]
) -> tuple[list[TextContent], dict[str, Any]]:
    if name != "consult_agy":
        return _structured(f"unknown tool: {name}", None)

    args = dict(arguments)
    continue_ = bool(args.get("continue", False))
    conversation = args.get("conversation")
    if continue_ and conversation:
        return _structured(
            "[ERROR] `continue` and `conversation` are mutually exclusive; pass only one.",
            None,
        )

    argv = _build_argv(
        query=args["query"],
        add_dir=args.get("add_dir"),
        model=args.get("model"),
        dangerously_skip_permissions=bool(args.get("dangerously_skip_permissions", False)),
        sandbox=bool(args.get("sandbox", False)),
        continue_=continue_,
        conversation=conversation,
        print_timeout=args.get("print_timeout"),
    )

    result = await _run_agy(
        cwd=args["directory"],
        argv=argv,
        timeout=int(args.get("timeout_seconds") or DEFAULT_TIMEOUT),
    )
    return _structured(_format_result(result), result.get("conversation_id"))


async def _amain() -> None:
    logging.basicConfig(
        level=os.environ.get("ANTIGRAVITY_CLI_MCP_SLIM_LOG_LEVEL", "INFO"),
        format="[antigravity-cli-mcp-slim] %(levelname)s %(message)s",
    )
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


def main() -> None:
    asyncio.run(_amain())


if __name__ == "__main__":
    main()

# AGENTS.md — antigravity-cli-mcp-slim

This file gives AI coding agents (Claude Code, Codex, Cursor, and other tools
that speak MCP) the project-specific context required to work on this
repository. Claude Code reads it via `CLAUDE.md`, which is a one-line
`@AGENTS.md` import shim.

## What this project is

A **thin bridge** that exposes the Antigravity CLI (`agy`) to MCP clients
(Claude Code, Codex MCP, Cursor MCP, and other MCP-speaking tools).

- **Input**: one MCP tool, `consult_agy`
- **Output**: an argv-list subprocess invocation of the `agy` CLI in
  non-interactive print mode (`agy --print <query> ...`). The binary path is
  configurable via `$AGY_CMD`.

`agy` is an agentic coding assistant: given a workspace it autonomously reads
files and performs the requested task, printing the response to stdout. History
management, caching, and streaming are **deliberately not provided**. The
killer feature is cross-repository analysis via `directory` (cwd) + `add_dir`.

## Architectural decisions (load-bearing principles)

This project starts from "**don't blindly route your prompts and code through
someone else's wrapper**." Recent supply-chain incidents (`xz-utils` backdoor,
`postmark-mcp` typosquat, npm `chalk`/`debug` compromise) inform every design
choice; **default toward auditability**.

- **Auditable**: the core implementation is a single file
  (`src/antigravity_cli_mcp_slim/server.py`) that anyone can read end-to-end in
  one sitting. If a feature would meaningfully grow this size, prefer
  **dropping or omitting** the feature over splitting the file.
- **Minimum dependencies**: `[project].dependencies` in `pyproject.toml` is
  **`mcp>=1.0.0` only**. Adding a direct dependency expands supply-chain
  surface; always check whether the standard library can do the job first.
- **Faithful CLI mapping**: typed parameters mirror the actual `agy` flag names
  one-to-one (`add_dir` → `--add-dir`, `model` → `--model`,
  `dangerously_skip_permissions` → `--dangerously-skip-permissions`,
  `continue` → `--continue`, `conversation` → `--conversation`, `sandbox` →
  `--sandbox`, `print_timeout` → `--print-timeout`). Do **not** soften or rename
  flags: the parameter surface should make it obvious which CLI flags an
  invocation actually sets. The `dangerously_` prefix is kept precisely because
  the danger should be visible.
- **Closed allow-list (no raw passthrough)**: the parameters are an explicit,
  reviewable set. There is intentionally **no** `extra_args` raw flag passthrough
  and **no** per-call `env` override — both were escape hatches (one could
  smuggle `--dangerously-skip-permissions` past the typed parameter; the other
  could inject `DYLD_INSERT_LIBRARIES` / `LD_PRELOAD` into the `agy` process).
  When upstream `agy` grows a flag worth exposing, add a typed parameter for it
  rather than reintroducing a passthrough.
- **Transparent**: every subprocess invocation logs its full argv to stderr
  (`logger.info("exec %s ...")`).
- **No shell**: always use `asyncio.create_subprocess_exec` with an argv list.
  `shell=True` and string-concatenated commands are forbidden.
- **Configurable binary**: keep `$AGY_CMD` working so users can swap or wrap the
  `agy` binary. It is resolved to an absolute path at startup (`shutil.which`)
  so a caller-supplied `PATH` cannot redirect which binary runs.

## Build / test / lint

`uv` is the local development driver (with `.venv/`); Docker is not used. CI
(`.github/workflows/ci.yml`) installs the same `optional-dependencies` groups
via `pip`, so local and CI use the same dependency set.

```bash
uv sync --extra test --extra dev      # local
pip install -e ".[test,dev]"          # mirrors CI
.venv/bin/pytest tests/ -v
.venv/bin/ruff check .
.venv/bin/ruff format .
```

**Required before commit**: `pytest` and `ruff check` both green. A type checker
(`mypy` / `pyright`) is intentionally not configured at this size — if you want
to add one, first verify it does not conflict with the "minimum dependencies"
principle.

## Release flow

The package is published to PyPI via Trusted Publishing
(`.github/workflows/publish.yml`), triggered by pushing a `v*` tag.

- The single source of truth for the version is `pyproject.toml`'s
  `[project].version`. Bump it in the same PR as the change.
- `src/antigravity_cli_mcp_slim/__init__.py` exposes `__version__` via
  `importlib.metadata`, so it follows `pyproject.toml` automatically.
- After merge: `git tag vX.Y.Z && git push origin vX.Y.Z`. The publish workflow
  picks it up.
- `CHANGELOG.md` follows Keep a Changelog; add a new entry per release.

## Common gotchas

### Keep the prompt as the token right after `--print`

`agy` treats `--print` / `--prompt` / `-p` as a string flag that takes the
prompt as its value. If a flag is placed between `--print` and the prompt, that
flag is swallowed as the prompt text. `_build_argv` therefore always emits
`[AGY_CMD, "--print", query, ...]` with `query` first and every other flag
after it. The regression test is in `tests/test_basic.py`.

### `--add-dir` is repeatable, not comma-joined

Each extra directory is passed as its own `--add-dir <dir>`. Do not join paths
with commas. `tests/test_basic.py` guards this.

### Never let the subprocess inherit the parent's stdin

When the server runs over the **MCP stdio transport**, the parent process's
stdin is the **JSON-RPC channel**. A child that reads from or sets ioctl flags
on a shared stdin file description can corrupt that channel and silently kill
the server. `agy` (a Go binary) was not observed to do this, but `_run_agy`
always passes `asyncio.subprocess.DEVNULL` when no stdin payload is provided.
DEVNULL also prevents `agy` from blocking on an interactive auth/permission
prompt that can never be answered in headless `--print` mode. Regression test:
`tests/test_subprocess_stdin_isolation.py`.

### Don't swallow `FileNotFoundError`

If `$AGY_CMD` points to an empty string or a non-existent path, return an error
dict (`ok: False`) that **includes the argv** so users can diagnose what was
attempted. Silently masking the exception removes any signal about why the tool
isn't working.

### `agy` must be authenticated

`agy` runs against an authenticated account. This wrapper does not manage auth;
it surfaces `agy`'s own error output on failure. Ensure `agy` is logged in
before relying on the tool.

### `thread_id` is read from agy's private cache (deliberate, bounded coupling)

`agy` does not let a caller mint a conversation id (`--conversation <new-id>`
warns "not found" and falls back), and `--print` never prints the id it used. To
return a Codex-style `thread_id`, `_read_conversation_id` reads agy's own
`last_conversations.json` (workspace → most-recent UUID). This is the **one**
place the wrapper depends on undocumented agy internals, so it is contained to a
single function that returns `None` on any failure — never raising, never
blocking a result. The cache holds only one id per directory, so a fresh thread's
id is reliable only when same-directory calls are not concurrent; this is
documented in the `thread_id` output-schema description and the README. If a
future agy exposes the conversation id directly (stdout/flag), prefer that and
drop the cache read.

### exit 0 with empty output is not success

`agy` can exit 0 and print nothing when it swallows a backend error in print mode
(observed: a model the account cannot access returns a 404 that is logged but
never written to stdout/stderr). `_format_result` surfaces that as a `[WARNING]`
with the argv rather than returning a blank string. Do not "simplify" this back
to returning `stdout` verbatim. Regression test in `tests/test_call_tool.py`.

### Treat "add a direct dependency" as a re-think trigger

Per the "minimum dependencies" principle above, anything beyond `mcp` should be
weighed against a few dozen lines of standard-library code first.

## References

- Public docs: `README.md`
- License: `LICENSE` (MIT)

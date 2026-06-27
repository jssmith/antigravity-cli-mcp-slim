# antigravity-cli-mcp-slim

A thin, auditable [MCP](https://modelcontextprotocol.io) server wrapping the [Antigravity CLI](https://github.com/google-antigravity/antigravity-cli) (`agy`).

[![PyPI version](https://img.shields.io/pypi/v/antigravity-cli-mcp-slim.svg)](https://pypi.org/project/antigravity-cli-mcp-slim/)
[![Python versions](https://img.shields.io/pypi/pyversions/antigravity-cli-mcp-slim.svg)](https://pypi.org/project/antigravity-cli-mcp-slim/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![CI](https://github.com/tksfjt1024/antigravity-cli-mcp-slim/actions/workflows/ci.yml/badge.svg)](https://github.com/tksfjt1024/antigravity-cli-mcp-slim/actions/workflows/ci.yml)

## Why

When you add an MCP server to your AI coding tool, every prompt and code snippet
you send flows through that wrapper. Most CLI-wrapping MCP servers are small,
individually maintained packages — and recent supply-chain incidents
(`xz-utils`, `postmark-mcp`, the npm `chalk`/`debug` compromise) show that
"small and useful" is not the same as "safe to trust blindly."

This project takes the opposite stance: instead of asking you to trust it, it
tries to be **easy to audit**.

- **Single file** — the whole server is `src/antigravity_cli_mcp_slim/server.py`,
  readable end-to-end in one sitting
- **One third-party dependency** (`mcp`) — minimal supply-chain surface
- **Faithful CLI mapping** — every typed parameter mirrors a real `agy` flag by
  name, so it is obvious which flags an invocation actually sets
- **Closed allow-list** — the parameters are an explicit, reviewable set of agy
  flags. There is no raw flag passthrough and no per-call environment override,
  so an invocation is fully determined by typed inputs (a new agy flag requires
  a small, reviewable server change)
- **Configurable binary path** — `$AGY_CMD` lets you swap or wrap the `agy`
  binary; it is resolved to an absolute path at startup so a poisoned `PATH`
  cannot redirect which binary runs
- **Transparent** — every invocation logs the exact argv to stderr

Read `server.py` before you install. That is the point.

## Prerequisites

- The `agy` CLI installed and on `$PATH` (or pointed to via `$AGY_CMD`). See the
  [official Antigravity CLI repository](https://github.com/google-antigravity/antigravity-cli)
  and [install docs](https://antigravity.google/docs/cli-overview).
- `agy` already **authenticated** — this wrapper does not manage login; it
  surfaces `agy`'s own error output if the CLI is not ready.

## Installation

```bash
# Run directly without installing
uvx antigravity-cli-mcp-slim

# Install from PyPI
pip install antigravity-cli-mcp-slim

# Run from GitHub HEAD
uvx --from git+https://github.com/tksfjt1024/antigravity-cli-mcp-slim antigravity-cli-mcp-slim
```

## Usage as an MCP server

### Claude Code

```bash
claude mcp add antigravity-cli uvx antigravity-cli-mcp-slim
```

Or manually in `~/.claude.json`:

```json
{
  "mcpServers": {
    "antigravity-cli": {
      "type": "stdio",
      "command": "uvx",
      "args": ["antigravity-cli-mcp-slim"]
    }
  }
}
```

If `agy` is not on the launching process's `$PATH`, point `$AGY_CMD` at it:

```json
{
  "mcpServers": {
    "antigravity-cli": {
      "type": "stdio",
      "command": "uvx",
      "args": ["antigravity-cli-mcp-slim"],
      "env": { "AGY_CMD": "/absolute/path/to/agy" }
    }
  }
}
```

### Other MCP clients

Any MCP-compatible client can launch the server via stdio:

```bash
uvx antigravity-cli-mcp-slim
```

## Tool: `consult_agy`

Runs a single `agy` invocation in non-interactive print mode (`agy --print`).
`agy` is an agentic assistant: it autonomously reads files in `directory`
(and any `add_dir`) to fulfill the request, then prints the response.

The tool returns **structured output** `{content, thread_id}` (plus the same
text as plain content), analogous to Codex MCP's `{threadId, content}`. See
[Conversation continuity](#conversation-continuity) for how `thread_id` works.

| Parameter                       | Type     | Description                                                                                   |
| ------------------------------- | -------- | --------------------------------------------------------------------------------------------- |
| `query` (required)              | string   | Prompt sent verbatim to `agy --print`                                                         |
| `directory` (required)          | string   | Working directory (`agy` cwd); the default workspace root                                     |
| `add_dir`                       | string[] | Extra workspace directories; each maps to one `--add-dir` (repeatable, not comma-joined)      |
| `model`                         | string   | Pass `--model <name>` (e.g. `Gemini 3.5 Flash (High)`; run `agy models` for valid names)      |
| `dangerously_skip_permissions`  | bool     | Pass `--dangerously-skip-permissions` (auto-approve all tool requests). See warning below     |
| `sandbox`                       | bool     | Pass `--sandbox` (terminal restrictions enabled)                                              |
| `continue`                      | bool     | Pass `--continue` (resume the most recent conversation). Mutually exclusive with `conversation` |
| `conversation`                  | string   | Pass `--conversation <ID>` (resume a specific conversation). Mutually exclusive with `continue` |
| `print_timeout`                 | string   | Pass `--print-timeout` (Go duration, e.g. `5m0s`). Keep shorter than `timeout_seconds`        |
| `timeout_seconds`               | int      | Hard wall-clock timeout for the subprocess (default 660)                                      |

### Security note: `dangerously_skip_permissions`

`dangerously_skip_permissions: true` passes `--dangerously-skip-permissions`,
which auto-approves **all** of `agy`'s tool permission requests — including
running shell commands and editing files — with no prompt. The parameter keeps
the `dangerously_` prefix on purpose: enable it only in a trusted, isolated
workspace where you fully trust the prompt. It defaults to `false`.

## Cross-repository analysis example

Analyze multiple repositories from a single invocation by adding directories to
the workspace:

```jsonc
{
  "name": "consult_agy",
  "arguments": {
    "query": "Compare the API surface of the main service with the clients that call it",
    "directory": "/path/to/main-service",
    "add_dir": [
      "/path/to/client-a",
      "/path/to/client-b"
    ]
  }
}
```

This launches `agy --print "..." --add-dir /path/to/client-a --add-dir /path/to/client-b`,
giving the agent read access to all three workspaces in one session.

## Conversation continuity

`agy` can resume prior conversations. This wrapper exposes that directly:

- Each call **without** `continue`/`conversation` starts a **new** thread.
- `continue: true` resumes the most recent conversation. Because "most recent"
  is shared state, concurrent calls can race on it — prefer `conversation`.
- `conversation: "<ID>"` resumes a specific conversation by id.

`continue` and `conversation` are mutually exclusive; passing both returns an
error.

### `thread_id` and multiple threads

Every result includes a `thread_id` in its structured output — the conversation
UUID `agy` used for that `directory`. To run **multiple independent threads**,
keep the `thread_id` from each call and pass it back as `conversation` on that
thread's next turn. (Verified: two fresh calls in one directory produce two
distinct threads, each resumable by its own id.)

How `thread_id` is obtained, and its limits:

- `agy` does not let a caller choose a conversation id (`--conversation` with an
  unknown id prints `Warning: conversation "…" not found` and falls back). So the
  wrapper **reads** the id from `agy`'s own state file
  (`~/.gemini/antigravity-cli/cache/last_conversations.json`, overridable via
  `ANTIGRAVITY_CLI_MCP_SLIM_CONV_CACHE`). This is undocumented internal state;
  every read degrades to `thread_id: null` rather than failing.
- That cache holds only **one** "most recent" id per directory. A `thread_id` for
  a freshly-created thread is therefore reliable only when calls in the same
  directory are not running concurrently. For parallel threads, use a distinct
  `directory` per thread, or run each thread's turns sequentially.

## Timeout configuration

There are two independent timeouts:

- `print_timeout` — `agy`'s own wait timeout (Go duration; `agy` defaults to
  about 5 minutes).
- `timeout_seconds` — this wrapper's hard wall-clock limit (default 660).

Keep `timeout_seconds` longer than `print_timeout` so `agy` can finish or time
out cleanly before the wrapper force-kills the subprocess. When you raise
`print_timeout` for a long task, raise `timeout_seconds` to match.

## Closed parameter surface

The tool deliberately exposes only an explicit allow-list of `agy` flags — there
is no raw flag passthrough and no per-call environment override. This keeps every
invocation fully determined by typed, reviewable inputs and removes two escape
hatches (smuggling `--dangerously-skip-permissions` past the typed parameter, and
injecting `DYLD_INSERT_LIBRARIES` / `LD_PRELOAD` into the `agy` process). When a
future `agy` release adds a flag worth exposing, add a typed parameter for it —
a small, reviewable change.

## Configuration

| Environment variable                  | Default | Purpose                                  |
| ------------------------------------- | ------- | ---------------------------------------- |
| `AGY_CMD`                             | `agy`   | Path to the `agy` CLI binary             |
| `ANTIGRAVITY_CLI_MCP_SLIM_TIMEOUT`    | `660`   | Default subprocess timeout in seconds    |
| `ANTIGRAVITY_CLI_MCP_SLIM_LOG_LEVEL`  | `INFO`  | Logging level for stderr diagnostics     |

## Development

```bash
# Install dev dependencies
pip install -e ".[test,dev]"

# Lint
ruff check .

# Test
pytest
```

## License

[MIT](./LICENSE) © tksfjt1024

# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- `model` parameter mapping to agy's `--model` flag (verified working in print
  mode for models the account can access).
- Structured tool output `{content, thread_id}` (analogous to Codex MCP's
  `{threadId, content}`), declared via the tool's `outputSchema`. `thread_id` is
  agy's conversation UUID for the call's `directory`, read best-effort from agy's
  own state (`last_conversations.json`); it is `null` when unavailable. Pass it
  back as `conversation` to resume a specific thread. Because each call without
  `continue`/`conversation` starts a new thread, retaining distinct thread_ids
  lets a client interleave multiple threads (verified end-to-end). The cache path
  is overridable via `ANTIGRAVITY_CLI_MCP_SLIM_CONV_CACHE`.

### Removed
- `extra_args` raw flag passthrough. The parameter surface is now a closed
  allow-list of typed agy flags, so an invocation cannot smuggle in flags like
  `--dangerously-skip-permissions` outside the explicit typed parameter. New agy
  flags now require a (small, reviewable) server change instead.
- `env` per-call environment passthrough. agy authenticates via the system
  keyring / Google Sign-In (not env vars) and the child already inherits the
  server's environment, so the parameter had no legitimate use and was a
  code-execution vector (e.g. `DYLD_INSERT_LIBRARIES` / `LD_PRELOAD`).

### Security / Hardening
- `$AGY_CMD` is now resolved to an absolute path at startup via `shutil.which`,
  so a caller-supplied `env`/`PATH` cannot redirect which binary is executed.
  Falls back to the configured value (no crash) when agy is not installed.
- An exit code of 0 with empty stdout is now surfaced as a `[WARNING]`
  diagnostic instead of returning a blank success. agy can swallow backend
  errors in print mode (observed: a model the account cannot access returns a
  404 that is logged but never written to stdout/stderr).

## [0.1.0]

### Added
- Initial release.
- MCP tool `consult_agy`: a single-tool, non-interactive wrapper around
  `agy --print` that runs the Antigravity CLI's agentic loop and returns the
  response on stdout.
- Typed parameters mirror the agy CLI flags one-to-one: `add_dir`
  (repeatable `--add-dir`), `dangerously_skip_permissions`, `sandbox`,
  `continue`, `conversation`, `print_timeout`. `continue` and `conversation`
  are mutually exclusive.
- Forward-compatible `extra_args` passthrough for new or uncommon agy flags.
- `$AGY_CMD` for swapping the agy binary path; `ANTIGRAVITY_CLI_MCP_SLIM_TIMEOUT`
  and `ANTIGRAVITY_CLI_MCP_SLIM_LOG_LEVEL` for wrapper configuration.
- Safe subprocess execution: argv-list form (no shell), explicit cwd validation,
  hard wall-clock timeout, `stdin=DEVNULL`, and full argv logged to stderr.
- Tests: `tests/test_basic.py` (argv construction, including the repeatable
  `--add-dir` invariant) and `tests/test_subprocess_stdin_isolation.py`
  (stdin DEVNULL invariant and a parallel smoke test).

[Unreleased]: https://github.com/tksfjt1024/antigravity-cli-mcp-slim/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/tksfjt1024/antigravity-cli-mcp-slim/releases/tag/v0.1.0

# Changelog

## 0.7.0

- OAuth sign-in (client ID and secret) for agents that have no API key option. Turn it on with
  `--public-url`; `remotecode oauth` shows the values. The bearer token keeps working.

## 0.6.0

- Renamed to **remotecode_mcp**; the command is `remotecode`. Tokens, ports and settings carry over.

## 0.5.0

- Renamed from ProjectMCP to **Tether** (`tether` command). Tokens, ports and settings carry over.
- Colored terminal interface.
- `tether start` runs in the background; `tether logs` and `tether info` show what it is doing.

## 0.4.0

- `list` shows running instances with their ports; `stop` closes this folder's server,
  `stop --port N` or `stop --all` close others.
- VS Code shows the port in the status bar and can list and stop running instances.
- Starting a second server for the same folder gives a clear message.

## 0.3.0

- VS Code: "ProjectMCP Changes" panel under Source Control, with side-by-side diffs and
  Accept / Reject per file (safe mode).
- `pull` can open the diffs in VS Code (`v`).

## 0.2.0

### Fixed
- A mistyped setting (for example `"exclude": ".env"`) could silently weaken the sandbox; it is now an error.
- A resumed sandbox could print a token or port that did not match the container.
- `pull` could fail halfway when a file and a folder had the same name.
- Exclude patterns containing `%` could corrupt the sandbox's Git ignore list.
- Non-HTTP connections skipped the token check.

### Added
- `--allow-host` / `--allow-origin` (and config keys) for tunnels and remote agents.
- `status`, `token [--rotate]` and `--version`.
- `pull` saves a backup of every file it replaces or deletes, and blocks `.husky`, `.envrc`, `.idea`, `.vs`.
- Each tool call is logged.
- `Read` refuses binary and very large files.
- Tests, linting, CI for Linux and Windows, uninstall script.

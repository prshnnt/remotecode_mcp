# remotecode_mcp

Serves one project folder to an AI agent over MCP (HTTP on 127.0.0.1, protected by a token).

## Install (Windows)

Needs Python 3.10+. Safe mode also needs Docker Desktop. The VS Code part needs VS Code 1.101+.

    powershell -ExecutionPolicy Bypass -File .\install.ps1

## PowerShell

    cd C:\your\project
    remotecode              # asks for a mode, then runs in the background
    remotecode logs -f      # watch what the agent does
    remotecode info         # show URL and token again
    remotecode direct       # real files
    remotecode safe         # Docker copy
    remotecode pull         # review and copy the sandbox changes back
    remotecode safe --fresh # copy the project again (--discard drops unpulled changes)
    remotecode init         # create .remotecode.json
    remotecode status       # is this folder being served, and on which port
    remotecode list         # every running instance: port, mode, folder
    remotecode stop         # stop this folder's server (--port N or --all for others)
    remotecode token --rotate  # new access token

It prints the URL, the token, a `claude mcp add` command and a JSON config.

## Reviewing changes in VS Code (safe mode)

Open Source Control and find **remotecode_mcp Changes**. Click a file to see your version next to the
agent's, then use the check mark to accept it or the arrow to reject it. Accept copies the file
to your project. Reject puts your version back into the sandbox (safe mode must be running).
The list refreshes after the agent edits when VS Code started the server; otherwise press refresh.
In direct mode there is nothing to accept: use Source Control.

## Remote agents (tunnels)

    remotecode safe
    ngrok http <port> --host-header="127.0.0.1:<port>"

Give the agent `https://<your-domain>/mcp` and the header `Authorization: Bearer <token>`.
In direct mode, `--allow-host <your-domain>` replaces `--host-header`. If the agent sends an
`Origin` header, add `--allow-origin <origin>` (safe mode: applies when the sandbox is created).
Read SECURITY.md first.

### Agents that only offer OAuth

Tell remotecode the address the agent will use, once (it is remembered for the project):

    remotecode start --public-url https://<your-domain>

The terminal then shows the server URL, client ID and client secret (`remotecode oauth` shows them
again). Enter them in the agent. A browser page opens: paste the access token (`remotecode token`)
and choose Allow. The sign-in survives restarts and lapses after 30 days without use.
`remotecode token --rotate` signs every agent out. `--public-url off` turns OAuth off.

In safe mode the address is fixed when the sandbox is created; use `--fresh` to change it.

## VS Code

Open a project and pick a mode once; after that it starts by itself. Click "MCP: ..." in the
status bar to copy the connection command, pull changes, rebuild or stop.
VS Code's own agent sees the tools automatically. Other agents need the copied command or JSON.

## Tools

Read, Write, Edit, Glob, Grep, PowerShell (Bash in safe mode), BashOutput, KillShell.

## .remotecode.json

    {
      "exclude": [".git", "node_modules", ".venv", "__pycache__", ".env", ".env.*"],
      "keep": [".env.example"],
      "sandbox": {
        "image": "python:3.12-slim",
        "apt": ["git", "ripgrep", "nodejs", "npm"],
        "setup": ["pip install -r requirements.txt", "npm install"],
        "ports": [3000],
        "memory": "4g",
        "cpus": "2"
      },
      "port": null,
      "allowed_hosts": [],
      "allowed_origins": []
    }

- `exclude` replaces the default list, so keep every entry you still want.
- `setup` commands run inside the image, after the project is copied in.
- `image` must be Debian or Ubuntu based and have python3 with venv.
- `ports` publishes your app's ports to your PC. The app must listen on 0.0.0.0 inside the sandbox.
- After editing this file, run with `--fresh`.

## Limits

- Direct mode is not a sandbox: shell commands can do anything your account can.
- Safe mode protects your files, but the container can still reach the internet (and may reach
  services on your PC). The agent can read everything that was copied in.
- Review changes before pulling: edited code and package scripts run on your PC when you run them.
- `pull` never writes .git, .vscode, .devcontainer, .claude, .idea, .vs, .husky, .envrc,
  .mcp.json or .remotecode.json.
- `pull` backs up replaced files under `~/.remotecode/<id>/backups`.
- One server per project. VS Code serves the first folder of a multi-folder workspace.
- Debugging is through commands, logs and tests; there are no breakpoints.

## Development

    pip install -e ".[dev]"
    ruff check src tests
    pytest

After changing `vscode/`, rebuild the extension: `cd vscode && npx @vscode/vsce package -o ../remotecode_mcp.vsix`

# Security

remotecode_mcp lets an AI agent read, change and run code. Treat the access token like a password.

- **Direct mode is not a sandbox.** Anyone with the token can run commands as you.
- **Safe mode** protects your files. It still has network access, and the agent can read everything
  that was copied in.
- **Tunnels** (ngrok and similar) put the server on the public internet. Use safe mode, stop the
  tunnel when done, and run `remotecode token --rotate` if the token may have leaked.
- **OAuth** is on only when a public URL is set. Approving a connection needs the access token, so
  check the destination shown on the page and never approve a sign-in you did not start.
- Tool calls are logged to the terminal, including the start of each shell command.
- Review `pull` diffs before running the changed code on your machine.

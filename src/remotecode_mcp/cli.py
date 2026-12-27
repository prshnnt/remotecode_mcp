import argparse
import json
import logging
import os
import socket
import sys
from pathlib import Path

from . import __version__, background, config, instances, ui


def free(port: int) -> bool:
    with socket.socket() as s:
        if os.name != "nt":  # ignore just-closed connections, as the server does
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def show_running(as_json: bool) -> None:
    items = instances.all_running()
    if as_json:
        print(json.dumps(items))
    else:
        ui.instances_table(items)


def stop_instances(args, root: Path, sandbox) -> None:
    """stop [folder] | stop --port N | stop --all"""
    if args.all:
        targets = instances.all_running()
    elif args.port:
        targets = [i for i in instances.all_running() if i["port"] == args.port]
    else:
        live = instances.running(root)
        targets = [live] if live else []
    for item in targets:
        stopped = instances.request_stop(item["folder"])
        (ui.ok if stopped else ui.warn)(
            f"{'Stopped' if stopped else 'Could not stop'} port {item['port']} ({item['folder']})")
    if targets:
        return
    # A sandbox can outlive its terminal window; stop that container too.
    if not args.all and not args.port and sandbox.shutil.which("docker"):
        found = sandbox.docker("container", "inspect", "-f", "{{.State.Running}}",
                               sandbox.name_of(root), check=False)
        if found.stdout.strip() == b"true":
            sandbox.docker("stop", sandbox.name_of(root), check=False)
            ui.ok("Sandbox stopped. Its files are kept.")
            return
    ui.warn("Nothing to stop.")


def fail(message):
    ui.error(message)
    sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(prog="remotecode", description="Serve a project to AI agents over MCP.")
    parser.add_argument("command", nargs="?",
                        help="start (default, background), safe, direct, stop, status, list,\n"
                             "info, logs, pull, init, token, oauth")
    parser.add_argument("folder", nargs="?", default=".")
    parser.add_argument("internal_port", nargs="?", help=argparse.SUPPRESS)
    parser.add_argument("--mode", choices=["direct", "safe"])
    parser.add_argument("--port", type=int)
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--allow-host", action="append", default=[], metavar="HOST",
                        help="direct mode: also accept this Host header, e.g. a tunnel domain")
    parser.add_argument("--allow-origin", action="append", default=[], metavar="URL",
                        help="also accept browser-style requests from this origin")
    parser.add_argument("--public-url", metavar="URL",
                        help="address remote agents use (your tunnel); turns on OAuth. 'off' to forget")
    parser.add_argument("-f", "--follow", action="store_true", help="logs: keep watching")
    parser.add_argument("--background", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--item", action="append", default=[], help=argparse.SUPPRESS)
    parser.add_argument("--all", action="store_true", help="stop: every running instance")
    parser.add_argument("--rotate", action="store_true", help="token: replace the access token")
    parser.add_argument("--fresh", action="store_true", help="safe mode: copy the project again")
    parser.add_argument("--discard", action="store_true", help="allow --fresh to drop unpulled changes")
    parser.add_argument("--yes", action="store_true", help="pull: apply without asking")
    parser.add_argument("--json", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--parent-pipe", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    args.command = args.command or ("start" if sys.stdin.isatty() else "serve")

    logging.basicConfig(format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("remotecode_mcp").setLevel(logging.INFO)
    root = Path(args.folder).resolve()
    if not root.is_dir():
        fail(f"Not a folder: {root}")

    if args.command == "internal":  # runs inside the container
        from .serve import serve
        serve(root, "safe", os.environ.pop("REMOTECODE_TOKEN"), int(args.internal_port), host="0.0.0.0",
              origins=json.loads(os.environ.get("REMOTECODE_ORIGINS", "[]")),
              public_url=os.environ.get("REMOTECODE_PUBLIC_URL") or None)
        return

    try:
        run_command(args, root)
    except KeyboardInterrupt:
        ui.say("\nStopped.")
    except Exception as e:
        from .sandbox import SandboxError
        if isinstance(e, (SandboxError, config.ConfigError)):
            fail(e)
        raise


def run_command(args, root: Path) -> None:
    from . import sandbox

    command = args.command
    if command == "init":
        path = config.config_path(root)
        if path.exists():
            fail(f"{path} already exists")
        path.write_text(json.dumps(config.starter(root), indent=2) + "\n", encoding="utf-8")
        ui.ok(f"Created {path}. Edit it to choose what goes into safe mode.")
        return
    if command == "list":  # before loading settings: a broken file must not block these
        show_running(args.json)
        return
    if command == "stop":
        stop_instances(args, root, sandbox)
        return
    cfg = config.load(root)
    cfg["allowed_origins"] += args.allow_origin
    public_url = config.public_url(root, cfg, args.public_url)
    cfg["public_url"] = public_url  # the sandbox reads it from here
    if command == "token":
        print(config.rotate_token(root) if args.rotate else config.token(root))
        if args.rotate:
            ui.err.print("Restart remotecode to use it (safe mode: pull first, then --fresh).")
        return
    if command == "oauth":
        if not public_url:
            fail("Set the address agents use first: remotecode oauth --public-url https://<your-domain>")
        key = config.token_in_use(root) if instances.running(root) else config.token(root)
        ui.oauth_panel(public_url, key)
        ui.say("A server that is already running needs a restart to pick up a new URL.", "dim")
        return
    if command == "info":
        live = instances.running(root)
        if not live:
            fail("Not running for this folder. Start it with: remotecode start")
        ui.running_panel(live["mode"], live["port"], config.token_in_use(root), background=True,
                         public_url=public_url)
        return
    if command == "logs":
        background.show_log(root, args.follow)
        return
    if command == "status":
        live = instances.running(root)
        rows = [("Project", str(root))]
        if live:
            rows += [("Running", ui.mode_text(live["mode"])), ("Port", str(live["port"])),
                     ("URL", f"http://127.0.0.1:{live['port']}/mcp")]
        else:
            port = args.port or config.port(root, cfg)
            rows += [("Running", "no"),
                     ("Port", f"{port} ({'free' if free(port) else 'used by another program'})")]
        if sandbox.shutil.which("docker"):
            found = sandbox.docker("container", "inspect", "-f", "{{.State.Status}}",
                                   sandbox.name_of(root), check=False)
            rows.append(("Sandbox", found.stdout.decode().strip() or "none"))
        ui.panel("Status", ui.fields(rows), "green" if live else "cyan")
        return
    if command in ("review", "accept", "reject"):  # used by the VS Code review panel
        from . import review
        sandbox.require_docker()
        if command == "review":
            print(json.dumps(review.export(root, cfg)))
        else:
            getattr(review, command)(root, cfg, args.item)
        return
    if command == "pull":
        sandbox.pull(root, cfg, args.yes)
        return
    if command not in ("start", "serve", "direct", "safe"):
        fail(f"Unknown command: {command}")

    mode = command if command in ("direct", "safe") else args.mode
    if root in (Path.home(), Path(root.anchor)):
        fail("Refusing to serve your whole home folder or drive. Open a project folder.")
    live = instances.running(root)
    if live:
        fail(f"Already running for this folder: {live['mode']} mode on port {live['port']}. "
             "See it with 'remotecode info', stop it with 'remotecode stop'.")
    if not mode:
        if not sys.stdin.isatty():
            fail("Choose a mode: --mode direct or --mode safe")
        mode = ui.ask_mode(root)
    port = args.port or config.port(root, cfg)
    resuming = mode == "safe" and sandbox.shutil.which("docker") and sandbox.exists(root)
    if not resuming and not free(port):
        owner = next((i["folder"] for i in instances.all_running() if i["port"] == port), None)
        fail(f"Port {port} is busy" + (f", used by remotecode for {owner}" if owner else "")
             + ". Stop it or pass --port.")
    if command == "start":
        if resuming and not args.fresh:
            ui.warn("Resuming the existing sandbox. Use --fresh to copy your latest files into it.")
        extra = ["--port", str(port)]
        for flag, values in (("--allow-host", args.allow_host), ("--allow-origin", args.allow_origin)):
            for value in values:
                extra += [flag, value]
        extra += [f for f, on in (("--fresh", args.fresh), ("--discard", args.discard)) if on]
        if args.public_url:
            extra += ["--public-url", args.public_url]
        if not background.start(root, mode, extra, public_url):
            sys.exit(1)
        return
    output = "json" if args.json else "quiet" if args.background else "screen"
    if mode == "safe":
        sandbox.run(root, cfg, port, args.fresh, args.discard, output, args.parent_pipe)
    else:
        from .serve import announce, serve
        token = config.token(root)
        serve(root, "direct", token, port, parent_pipe=args.parent_pipe, track=True,
              hosts=cfg["allowed_hosts"] + args.allow_host, origins=cfg["allowed_origins"],
              public_url=public_url,
              on_ready=lambda: announce("direct", port, token, output, public_url))

"""The agent's tools, named and shaped like the ones in coding agents."""
import atexit
import functools
import logging
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

WINDOWS = os.name == "nt"
SHELL = "PowerShell" if WINDOWS else "Bash"
SKIP = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build"}
LIMIT = 30_000
MAX_READ = 10_000_000
log_calls = logging.getLogger("remotecode_mcp.tools")


def glob_regex(pattern: str) -> re.Pattern:
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
            continue
        if pattern.startswith("**", i):
            out, i = out + ".*", i + 2
            continue
        c = pattern[i]
        out += "[^/]*" if c == "*" else "[^/]" if c == "?" else re.escape(c)
        i += 1
    return re.compile(out + r"\Z", re.IGNORECASE if WINDOWS else 0)


def build_server(root: Path, mode: str) -> MCPServer:
    root = root.resolve()
    jobs: dict[int, list] = {}  # pid -> [process, log path, read position]
    where = (
        "an isolated Docker copy of the project; the user's real files change only "
        "when they run 'remotecode pull'"
        if mode == "safe"
        else "the user's real project folder on their computer"
    )
    mcp = MCPServer(
        "remotecode_mcp",
        instructions=f"You are working in {where}. Project root: {root}. Shell: {SHELL}. "
        "Read a file before editing it. Run servers with run_in_background=true.",
    )

    def tool(name: str):
        """Register a tool and log each call, so you can see what the agent does."""
        def register(fn):
            @functools.wraps(fn)
            def logged(*args, **kwargs):
                first = next(iter([*args, *kwargs.values()]), "")
                log_calls.info("%s %r", name, str(first)[:200])
                return fn(*args, **kwargs)
            return mcp.tool(name=name)(logged)
        return register

    def safe(path: str) -> Path:
        p = (root / path).resolve()
        if not p.is_relative_to(root):
            raise ToolError(f"{path} is outside the project folder")
        return p

    def walk(folder: Path):
        if folder.is_file():
            yield folder
            return
        for base, dirs, files in os.walk(folder):
            dirs[:] = sorted(d for d in dirs if d not in SKIP)
            for name in sorted(files):
                p = Path(base) / name
                if p.resolve().is_relative_to(root):
                    yield p

    def rel(p: Path) -> str:
        return p.relative_to(root).as_posix()

    @tool("Read")
    def read(file_path: str, offset: int = 1, limit: int = 1000) -> str:
        """Read a text file. Returns numbered lines starting at line `offset`."""
        p = safe(file_path)
        if not p.is_file():
            raise ToolError(f"No such file: {file_path}")
        if p.stat().st_size > MAX_READ:
            raise ToolError(f"{file_path} is too large to read; use Grep or a shell command")
        raw = p.read_bytes()
        if b"\0" in raw[:8000]:
            raise ToolError(f"{file_path} looks like a binary file")
        lines = raw.decode("utf-8", errors="replace").splitlines()
        start, limit = max(offset, 1), max(limit, 1)
        body = "\n".join(
            f"{n}\t{line}" for n, line in enumerate(lines[start - 1 : start - 1 + limit], start)
        )
        note = " (output cut; use offset and limit)" if len(body) > LIMIT else ""
        return f"{body[:LIMIT]}\n[{len(lines)} lines total]{note}"

    @tool("Write")
    def write(file_path: str, content: str) -> str:
        """Create a file or replace its whole content."""
        p = safe(file_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content.encode("utf-8"))
        return f"Wrote {file_path}"

    @tool("Edit")
    def edit(file_path: str, old_string: str, new_string: str, replace_all: bool = False) -> str:
        """Replace exact text in a file. old_string must be unique unless replace_all is true."""
        p = safe(file_path)
        if not p.is_file():
            raise ToolError(f"No such file: {file_path}")
        try:
            text = p.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            raise ToolError(f"{file_path} is not a UTF-8 text file") from None
        if "\r\n" in text:  # keep Windows line endings
            old_string = old_string.replace("\r\n", "\n").replace("\n", "\r\n")
            new_string = new_string.replace("\r\n", "\n").replace("\n", "\r\n")
        count = text.count(old_string) if old_string else 0
        if count == 0:
            raise ToolError("old_string was not found")
        if count > 1 and not replace_all:
            raise ToolError(f"old_string appears {count} times; add context or set replace_all")
        p.write_bytes(text.replace(old_string, new_string).encode("utf-8"))
        return f"Replaced {count} occurrence(s) in {file_path}"

    @tool("Glob")
    def glob(pattern: str, path: str = ".") -> str:
        """Find files by glob pattern, for example **/*.py or src/*.ts."""
        folder = safe(path)
        rx = glob_regex(pattern)
        found = [rel(f) for f in walk(folder) if rx.match(f.relative_to(folder).as_posix())]
        more = f"\n... {len(found) - 500} more" if len(found) > 500 else ""
        return "\n".join(found[:500]) + more or "No files found"

    @tool("Grep")
    def grep(pattern: str, path: str = ".", glob: str = "**", ignore_case: bool = False) -> str:
        """Search file contents with a regular expression. Returns file:line:text."""
        try:
            rx = re.compile(pattern, re.IGNORECASE if ignore_case else 0)
        except re.error as e:
            raise ToolError(f"Bad regular expression: {e}") from e
        names = glob_regex(glob if "/" in glob or glob == "**" else f"**/{glob}")
        hits = []
        for f in walk(safe(path)):
            if not names.match(rel(f)):
                continue
            try:
                if f.stat().st_size > 2_000_000:
                    continue
                text = f.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            for n, line in enumerate(text.splitlines(), 1):
                if rx.search(line):
                    hits.append(f"{rel(f)}:{n}:{line[:300]}")
                    if len(hits) >= 200:
                        return "\n".join(hits) + "\n[stopped at 200 matches]"
        return "\n".join(hits) or "No matches"

    def launch(command: str):
        fd, log = tempfile.mkstemp(suffix=".log")
        options: dict = {}
        if WINDOWS:
            script = (
                "try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}\n"
                f"{command}\n"
                "$ok = $?\n"
                "if ($LASTEXITCODE) { exit $LASTEXITCODE }\n"
                "if (-not $ok) { exit 1 }"
            )
            shell = shutil.which("pwsh") or "powershell"
            args = [shell, "-NoProfile", "-NonInteractive", "-Command", script]
            options["creationflags"] = subprocess.CREATE_NO_WINDOW
        else:
            args = ["bash", "-c", command]
            options["start_new_session"] = True
        env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONUTF8": "1"}
        env.pop("REMOTECODE_TOKEN", None)
        with os.fdopen(fd, "wb") as out:
            proc = subprocess.Popen(
                args, cwd=root, env=env, stdin=subprocess.DEVNULL,
                stdout=out, stderr=subprocess.STDOUT, **options,
            )
        return proc, log

    def kill(proc) -> None:
        if WINDOWS:
            if proc.poll() is None:
                subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], check=False,
                               stdin=subprocess.DEVNULL, capture_output=True)
        else:
            try:
                os.killpg(proc.pid, 9)
            except ProcessLookupError:
                pass
        proc.wait()

    def read_log(log: str, start: int = 0) -> tuple[str, int]:
        with open(log, "rb") as f:
            end = f.seek(0, os.SEEK_END)
            f.seek(max(start, end - LIMIT))
            return f.read().decode("utf-8", errors="replace"), end

    @tool(SHELL)
    def shell(command: str, timeout_seconds: int = 120, run_in_background: bool = False) -> str:
        """Run a shell command in the project root (PowerShell on Windows, Bash elsewhere)."""
        proc, log = launch(command)
        if run_in_background:
            jobs[proc.pid] = [proc, log, 0]
            return f"Started background job {proc.pid}. Use BashOutput to read it."
        try:
            proc.wait(timeout=max(1, min(timeout_seconds, 600)))
            status = f"Exit code: {proc.returncode}"
        except subprocess.TimeoutExpired:
            kill(proc)
            status = "Timed out. Use run_in_background for long-running commands."
        output, _ = read_log(log)
        try:
            os.remove(log)
        except OSError:
            pass
        return f"{status}\n{output}"

    def job(job_id: int) -> list:
        if job_id not in jobs:
            raise ToolError(f"Unknown job {job_id}. Running jobs: {list(jobs)}")
        return jobs[job_id]

    @tool("BashOutput")
    def shell_output(job_id: int) -> str:
        """New output from a background job since the last check, and its status."""
        entry = job(job_id)
        code = entry[0].poll()
        output, entry[2] = read_log(entry[1], entry[2])
        status = "Running" if code is None else f"Exited with code {code}"
        return f"{status}\n{output}"

    @tool("KillShell")
    def kill_shell(job_id: int) -> str:
        """Stop a background job and its child processes."""
        kill(job(job_id)[0])
        return f"Stopped {job_id}"

    def cleanup() -> None:
        for proc, log, _ in jobs.values():
            kill(proc)
            try:
                os.remove(log)
            except OSError:
                pass

    atexit.register(cleanup)
    return mcp

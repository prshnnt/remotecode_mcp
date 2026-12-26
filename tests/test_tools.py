import asyncio

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from remotecode_mcp.tools import SHELL, build_server


def call(server, tool, **args):
    result = asyncio.run(server.call_tool(tool, args))
    return result.content[0].text


@pytest.fixture
def server(project):
    return build_server(project, "direct")


def test_write_edit_read_search(server, project):
    call(server, "Write", file_path="src/a.py", content="one = 1\r\ntwo = 2\r\n")
    call(server, "Edit", file_path="src/a.py", old_string="one = 1\ntwo", new_string="one = 1\nthree")
    assert (project / "src/a.py").read_bytes() == b"one = 1\r\nthree = 2\r\n"
    assert "2\tthree = 2" in call(server, "Read", file_path="src/a.py")
    assert call(server, "Glob", pattern="**/*.py").splitlines() == ["app.py", "src/a.py"]
    assert call(server, "Grep", pattern="THREE", ignore_case=True) == "src/a.py:2:three = 2"


@pytest.mark.parametrize("path", ["../outside.txt", "/etc/passwd"])
def test_file_tools_stay_inside_the_project(server, path):
    with pytest.raises(ToolError):
        call(server, "Read", file_path=path)


def test_binary_files_are_refused(server, project):
    (project / "blob").write_bytes(b"\0\1\2")
    with pytest.raises(ToolError, match="binary"):
        call(server, "Read", file_path="blob")


def test_ambiguous_edit_is_refused(server, project):
    (project / "d.txt").write_text("x x")
    with pytest.raises(ToolError, match="2 times"):
        call(server, "Edit", file_path="d.txt", old_string="x", new_string="y")


def test_shell(server):
    assert "Exit code: 0" in call(server, SHELL, command="echo hello")
    assert "Exit code: 3" in call(server, SHELL, command="exit 3")

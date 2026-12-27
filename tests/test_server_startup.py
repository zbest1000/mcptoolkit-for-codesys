"""The server must stay up when CODESYS cannot be resolved (issue #1).

A configuration failure used to raise out of `_serve`, so the process exited
during `initialize`. The MCP client reads that as "this server has no tools"
and shows an empty tool list with nothing to explain it -- the reporter of
issue #1 had no way to learn that CODESYS_EXE was the missing piece.

These tests drive the real server over stdio with a deliberately broken
config. No CODESYS is needed -- the point is precisely that there isn't one.

stdout is drained by a reader thread and every response is awaited with a
timeout, so a regression fails the test instead of hanging the suite. Each
request is sent only after the previous reply lands: closing stdin tells the
server to shut down, which races any requests still in flight.
"""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading

import pytest

LAUNCH = "from mcptoolkit_for_codesys.server import main; main()"
REPLY_TIMEOUT_S = 60


class _Server:
    def __init__(self, env: dict[str, str]):
        self.proc = subprocess.Popen(
            [sys.executable, "-c", LAUNCH],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            text=True,
            encoding="utf-8",
        )
        self.lines: queue.Queue[str | None] = queue.Queue()
        self.reader = threading.Thread(target=self._drain, daemon=True)
        self.reader.start()

    def _drain(self) -> None:
        for line in self.proc.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def send(self, message: dict) -> None:
        self.proc.stdin.write(json.dumps(message) + "\n")
        self.proc.stdin.flush()

    def reply(self) -> dict:
        """The next JSON-RPC message carrying an id."""
        while True:
            try:
                line = self.lines.get(timeout=REPLY_TIMEOUT_S)
            except queue.Empty:
                pytest.fail(f"no reply within {REPLY_TIMEOUT_S}s")
            if line is None:
                pytest.fail("server closed stdout without replying")
            line = line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if "id" in message:
                return message

    def request(self, message: dict) -> dict:
        self.send(message)
        return self.reply()

    def close(self) -> None:
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            self.proc.kill()


@pytest.fixture(scope="module")
def broken_server(tmp_path_factory):
    """A server whose CODESYS_EXE / CODESYS_PROFILE do not exist."""
    env = dict(os.environ)
    missing = tmp_path_factory.mktemp("no-codesys")
    env["CODESYS_EXE"] = str(missing / "Common" / "CODESYS.exe")
    env["CODESYS_PROFILE"] = str(missing / "Profiles" / "x.profile.xml")
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("MCPTOOLKIT_SP", None)

    server = _Server(env)
    init = server.request({
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "pytest", "version": "0"},
        },
    })
    server.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    try:
        yield server, init
    finally:
        server.close()


def test_server_completes_initialize(broken_server):
    """It used to exit here instead, with the client showing zero tools."""
    _server, init = broken_server
    assert "result" in init


def test_tool_list_is_served_without_an_install(broken_server):
    server, _init = broken_server
    tools = server.request(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
    )["result"]["tools"]
    # Every registered tool is served. (The number the docs quote is checked
    # in test_docs_match_the_code.py, so adding a tool fails there, by name.)
    from mcptoolkit_for_codesys.tools import REGISTRY
    assert len(tools) == len(REGISTRY.specs())


def test_advertised_names_carry_no_dots(broken_server):
    """Issue #2, checked against what the server actually puts on the wire."""
    server, _init = broken_server
    tools = server.request(
        {"jsonrpc": "2.0", "id": 3, "method": "tools/list"}
    )["result"]["tools"]
    assert not [t["name"] for t in tools if "." in t["name"]]


def test_tool_call_explains_the_misconfiguration(broken_server):
    """The whole point: the user reads the cause, not an empty tool list."""
    server, _init = broken_server
    reply = server.request({
        "jsonrpc": "2.0", "id": 4, "method": "tools/call",
        "params": {"name": "codesys_project_list_open", "arguments": {}},
    })
    envelope = json.loads(reply["result"]["content"][0]["text"])
    assert envelope["status"] == "error"
    assert envelope["error_kind"] == "FileNotFoundError"
    assert "CODESYS_EXE" in envelope["advice"]
    assert "CODESYS_PROFILE" in envelope["advice"]

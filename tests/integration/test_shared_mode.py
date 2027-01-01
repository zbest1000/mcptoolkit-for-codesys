"""Live tests of the shared mode and of the switch between the modes (issue 8).

The person is played by commands that run inside CODESYS on a timer of their
own, outside the watcher, and by keys posted to the editor of the CODESYS
these tests started. No desktop input is used.

Run with:  MCPTOOLKIT_LIVE=1 pytest tests/integration/test_shared_mode.py -v
"""
from __future__ import annotations

import asyncio
import ctypes
import json
import time
from ctypes import wintypes

import pytest

from mcptoolkit_for_codesys import ide_mode
from mcptoolkit_for_codesys.ipc import IpcClient
from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext
from mcptoolkit_for_codesys.watcher_manager import _dialog_details

WM_CHAR = 0x0102
BM_CLICK = 0x00F5
WM_CLOSE = 0x0010

READ = {"target": "PLC_PRG", "_shown": True}        # as the tool sends it

PERSON = r"""
import clr, time
clr.AddReference("System.Windows.Forms")
import System
import System.Windows.Forms as WF
import handlers.internal_h as ih

def main_form():
    return [f for f in WF.Application.OpenForms if f.GetType().Name == "MainForm"][0]

def later(fn, ms=300):
    t = WF.Timer()
    t.Interval = ms
    def go(s, e):
        t.Stop()
        try:
            fn()
        except Exception as exc:
            _HOST.__dict__.setdefault("person_errors", []).append(str(exc))
    t.Tick += go
    t.Start()
    _HOST.__dict__.setdefault("person_timers", []).append(t)

def obj(name):
    return [x for x in projects.primary.find(name, True)][0]

def open_editor(name):
    stub = ih._system_instance("ObjectMgr").GetMetaObjectStub(ih._project_handle(), obj(name).guid)
    return ih._system_instance("Engine").Frame.OpenEditorView(stub, System.Guid.Empty, None)

def walk(c, out):
    out.append(c)
    for k in c.Controls:
        walk(k, out)
    return out
"""


async def _ok(ipc: IpcClient, op: str, args: dict | None = None, timeout: float = 60.0):
    r = await ipc.call(op, args or {}, timeout_s=timeout)
    assert r.status == "ok", f"{op} failed: {r.error}"
    return r.data


def _int(value) -> int:
    return int(str(value).split("#")[-1])       # "DINT#21"


async def act(ipc: IpcClient, script: str, timeout: float = 60.0):
    got = await _ok(ipc, "_eval", {"script": PERSON + script}, timeout=timeout)
    assert got["ok"], got
    return got["result"]


async def tool(ctx: ToolContext, called: str, /, **args):
    return json.loads(await REGISTRY.get(called).handler(ctx, args))


async def to_mode(ctx: ToolContext, mode: str, **args):
    got = await tool(ctx, "codesys.bridge.set_mode", mode=mode, **args)
    assert got["status"] == "ok", got
    assert got["mode"]["running"] == mode
    return got


async def controls(ipc: IpcClient) -> tuple[int, int]:
    """(enabled, all) controls of the main window: what a person can use."""
    got = await act(ipc, "all = walk(main_form(), [])\n"
                         "_result = [len([c for c in all if c.Enabled]), len(all)]")
    return got[0], got[1]


@pytest.fixture
async def ctx(ipc: IpcClient, watcher, scratch_project, templates_dir):
    """A project with a program that counts, in simulation. The mode is put
    back to the one the run was started in."""
    c = ToolContext(ipc=ipc, install=watcher.install, manager=watcher)
    first = ide_mode.mode_now(watcher)["running"]
    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True}, timeout=120.0)
    await _ok(ipc, "device.update", {}, timeout=180.0)
    await _ok(ipc, "pou.set_text", {
        "target": "PLC_PRG",
        "declaration": "PROGRAM PLC_PRG\nVAR\n  iCount : DINT;\n  iStep : DINT := 1;\nEND_VAR",
        "implementation": "iCount := iCount + iStep;"})
    await _ok(ipc, "device.set_communication", {"simulation": True})
    await _ok(ipc, "project.save", {})
    yield c
    # A project that is closed while logged in asks about it in a dialog.
    await ipc.call("online.logout", {}, timeout_s=60.0)
    # What was typed by hand may not be thrown away by the next project.
    await ipc.call("project.save", {}, timeout_s=60.0)
    if ide_mode.mode_now(watcher)["running"] != first:
        await tool(c, "codesys.bridge.set_mode", mode=first, save=True)


def _post_keys(pid: int, handle: int, text: str) -> None:
    user32 = ctypes.windll.user32
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    owner = wintypes.DWORD()
    user32.GetWindowThreadProcessId(wintypes.HWND(handle), ctypes.byref(owner))
    assert owner.value == pid, "the editor is not in the CODESYS of these tests"
    for ch in text:
        user32.PostMessageW(handle, WM_CHAR, ord(ch), 0)
        time.sleep(0.03)
    time.sleep(0.5)


async def type_into(ctx: ToolContext, name: str, text: str) -> None:
    """Type into the implementation of a program, as the person would."""
    handle = await act(ctx.ipc, """
view = open_editor("%s")
areas = [c for c in walk(view, []) if c.GetType().Name == "TextArea"]
areas[-1].Focus()
_result = int(areas[-1].Handle.ToInt64())
""" % name)
    await asyncio.to_thread(_post_keys, ctx.manager.current_pid(), handle, text)


async def _until(check, seconds: float = 15.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        got = check()
        if got:
            return got
        await asyncio.sleep(0.1)
    raise AssertionError("it did not come")


@pytest.mark.asyncio
async def test_switching_there_and_back_keeps_project_login_and_program(ctx, watcher):
    ipc, pid = ctx.ipc, watcher.current_pid()
    await to_mode(ctx, "online", save=True)
    now = await tool(ctx, "codesys.bridge.get_mode")
    assert now["running"] == now["asked_for"] == "online" and now["liveness"] == "healthy"
    locked, _ = await controls(ipc)
    project = (await _ok(ipc, "project.info"))["path"]

    # With a change that is not saved: nothing is saved on the way.
    await _ok(ipc, "pou.set_text", {"target": "PLC_PRG",
                                    "implementation": "iCount := iCount + iStep; // a"})
    got = await to_mode(ctx, "shared")
    assert got["changed"] is True and got["saved"] == [] and len(got["unsaved_projects"]) == 1
    assert (await _ok(ipc, "project.info"))["dirty"] is True
    assert got["project"] == project and watcher.current_pid() == pid
    free, every = await controls(ipc)
    # How many are locked depends on what was opened before in this CODESYS.
    assert free == every and free > locked, (locked, free, every)

    # Everything works, the online part too, without a script running.
    assert (await _ok(ipc, "build.build", {}, timeout=180.0))["errors"] == 0
    state = await _ok(ipc, "online.state")
    assert state["is_logged_in"] is False
    await _ok(ipc, "online.login", {}, timeout=120.0)
    await _ok(ipc, "online.start", {}, timeout=60.0)
    first = (await _ok(ipc, "online.read", {"expression": "PLC_PRG.iCount"}))["values"]
    await asyncio.sleep(0.5)
    runs = (await _ok(ipc, "bridge.mode"))["script_runs"]
    later = (await _ok(ipc, "online.read", {"expression": "PLC_PRG.iCount"}))["values"]
    assert _int(later["PLC_PRG.iCount"]) > _int(first["PLC_PRG.iCount"])
    # CODESYS keeps some memory for every script run: none for a read.
    assert (await _ok(ipc, "bridge.mode"))["script_runs"] == runs

    # Back is refused with unsaved changes, and nothing moved.
    got = await tool(ctx, "codesys.bridge.set_mode", mode="online")
    assert got["error_kind"] == "UnsavedChanges" and got["mode"]["running"] == "shared"
    assert got["mode"]["asked_for"] == "shared"
    assert (await _ok(ipc, "project.info"))["dirty"] is True
    got = await to_mode(ctx, "online", save=True)
    assert len(got["saved"]) == 1 and got["project"] == project
    still, every = await controls(ipc)
    assert still < every
    # The login and the running program were kept, in both directions.
    assert (await _ok(ipc, "online.state"))["is_logged_in"] is True
    third = (await _ok(ipc, "online.read", {"expression": "PLC_PRG.iCount"}))["values"]
    assert _int(third["PLC_PRG.iCount"]) > _int(later["PLC_PRG.iCount"])
    await to_mode(ctx, "shared")
    assert (await _ok(ipc, "online.state"))["is_logged_in"] is True
    await _ok(ipc, "online.stop", {})
    await _ok(ipc, "online.logout", {})

    # After an edit a new download runs the new program.
    await _ok(ipc, "pou.set_text", {"target": "PLC_PRG", "implementation": "iCount := -7;"})
    await _ok(ipc, "online.login", {}, timeout=120.0)
    await _ok(ipc, "online.start", {}, timeout=60.0)
    await asyncio.sleep(0.5)
    got = (await _ok(ipc, "online.read", {"expression": "PLC_PRG.iCount"}))["values"]
    assert _int(got["PLC_PRG.iCount"]) == -7
    await _ok(ipc, "online.logout", {})
    assert watcher.current_pid() == pid


@pytest.mark.asyncio
async def test_what_the_person_typed_is_not_written_over(ctx):
    ipc = ctx.ipc
    await to_mode(ctx, "shared")
    await type_into(ctx, "PLC_PRG", "// by hand ")
    refused = await ipc.call("pou.set_text", {"target": "PLC_PRG", "implementation": "iCount := 5;"})
    assert refused.status == "error" and refused.error_kind == "ChangedByPerson", refused
    assert "PLC_PRG" in refused.error
    refused = await ipc.call("pou.delete", {"target": "PLC_PRG"})
    assert refused.error_kind == "ChangedByPerson"
    # Another object is not in the way.
    await _ok(ipc, "pou.create", {"name": "Other", "pou_type": "program", "language": "st",
                                  "implementation": ";"})
    # Their text is there, and once it was read a write goes through.
    text = (await _ok(ipc, "pou.get_text", READ))["implementation"]
    assert "// by hand" in text
    await _ok(ipc, "pou.set_text", {"target": "PLC_PRG",
                                    "implementation": "// by hand\niCount := 5;"})
    await _ok(ipc, "pou.set_text", {"target": "PLC_PRG",
                                    "implementation": "// by hand\niCount := 6;"})
    # Their work is not thrown away with the project either.
    got = await ipc.call("project.close", {"discard_changes": True})
    assert got.error_kind == "PersonsWork", got
    # A command that comes right behind a key waits until the editor has
    # handed over what was typed.
    handle = await act(ipc, "view = open_editor('Other'); areas = [c for c in walk(view, []) "
                            "if c.GetType().Name == 'TextArea']; areas[-1].Focus()\n"
                            "_result = int(areas[-1].Handle.ToInt64())")
    ctypes.windll.user32.PostMessageW(wintypes.HWND(handle), WM_CHAR, ord("y"), 0)
    await asyncio.sleep(0.05)
    refused = await ipc.call("pou.set_text", {"target": "Other", "implementation": ";"})
    assert refused.error_kind == "ChangedByPerson", refused
    # And while they type the window is not locked under them.
    await type_into(ctx, "PLC_PRG", "x")
    got = await tool(ctx, "codesys.bridge.set_mode", mode="online", save=True)
    assert got["error_kind"] == "PersonBusy" and got["mode"]["running"] == "shared"
    await asyncio.sleep(5.0)
    # After the switch their text is still not written over.
    got = await to_mode(ctx, "online", save=True)
    assert "PLC_PRG" in json.dumps(got["changed_by_person"]) and got["read_first"]
    refused = await ipc.call("pou.set_text", {"target": "PLC_PRG", "implementation": "iCount := 6;"})
    assert refused.error_kind == "ChangedByPerson", refused
    await _ok(ipc, "pou.get_text", READ)
    await _ok(ipc, "pou.set_text", {"target": "PLC_PRG", "implementation": "iCount := 6;"})


@pytest.mark.asyncio
async def test_what_they_type_while_a_command_runs_is_kept(ctx):
    """An earlier click in the same editor used to hide it."""
    ipc = ctx.ipc
    await to_mode(ctx, "shared")
    await type_into(ctx, "PLC_PRG", "\x1b")
    # The command waits with system.delay, in which keys still arrive.
    await act(ipc, "later(lambda: (_HOST.person.saw_input(True), "
                   "obj('PLC_PRG').textual_implementation.insert(0, '// mine ')), 500)\n"
                   "system.delay(1500)")
    assert "// mine" in (await _ok(ipc, "pou.get_text", {"target": "PLC_PRG"}))["implementation"]
    got = await ipc.call("pou.set_text", {"target": "PLC_PRG", "implementation": ";"})
    assert got.error_kind == "ChangedByPerson", got


@pytest.mark.asyncio
async def test_a_dialog_of_the_person_is_left_alone_and_commands_wait(ctx, watcher):
    ipc, pid = ctx.ipc, watcher.current_pid()
    await to_mode(ctx, "shared")
    watcher.command_in_flight = lambda: ipc.busy
    try:
        # A box whose text the dialog guard would say Yes to.
        await act(ipc, """
def ask():
    _HOST.__dict__["test_answer"] = str(WF.MessageBox.Show(
        main_form(), "Keep the drawing?", "Mine", WF.MessageBoxButtons.YesNo))
later(ask)
""")
        box = await _until(lambda: [d for d in _dialog_details(pid) if d["title"] == "Mine"])
        t0 = time.monotonic()
        got = await ipc.call("pou.get_text", {"target": "PLC_PRG"}, timeout_s=12.0)
        waited = time.monotonic() - t0
        assert got.error_kind == "PersonBusy" and 4.0 < waited < 11.0, (waited, got)
        assert watcher.process.heartbeat()["state"] == "held"
        assert watcher.process.liveness() == "healthy"
        assert ide_mode.mode_now(watcher)["waiting"]
        assert [d for d in _dialog_details(pid) if d["title"] == "Mine"], "the guard answered it"
        # A command that waits is run as soon as the person is done.
        waiting = asyncio.ensure_future(
            ipc.call("pou.get_text", {"target": "PLC_PRG"}, timeout_s=40.0))
        await asyncio.sleep(3.0)
        assert not waiting.done()
        no = [b["hwnd"] for b in box[0]["buttons"]][-1]
        ctypes.windll.user32.PostMessageW(wintypes.HWND(no), BM_CLICK, 0, 0)
        assert (await waiting).status == "ok"
        assert await act(ipc, "_result = _HOST.__dict__['test_answer']") == "No"

        # The same with a dialog of CODESYS itself.
        await act(ipc, """
def info():
    [c for c in system.commands
     if " ".join(str(x) for x in (c.tokens or [])) == "file projectinfo"][0].execute()
later(info)
""")
        await _until(lambda: watcher.process.heartbeat().get("state") == "idle" and _own(pid))
        got = await ipc.call("ping", {}, timeout_s=8.0)
        assert got.error_kind == "PersonBusy" and "dialog" in got.error
        for hwnd in _own(pid):
            ctypes.windll.user32.PostMessageW(wintypes.HWND(hwnd), WM_CLOSE, 0, 0)
        await _until(lambda: not _own(pid))
        await _ok(ipc, "ping", {})
    finally:
        watcher.command_in_flight = None


def _own(pid: int) -> list[int]:
    """Windows named 'Project Information' of the CODESYS of these tests."""
    user32, found = ctypes.windll.user32, []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def look(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(wintypes.HWND(hwnd)):
            title = ctypes.create_unicode_buffer(200)
            user32.GetWindowTextW(wintypes.HWND(hwnd), title, 200)
            if title.value == "Project Information":
                found.append(hwnd)
        return True
    user32.EnumWindows(look, 0)
    return found


@pytest.mark.asyncio
async def test_a_diagram_written_in_shared_mode_keeps_what_the_person_drew(ctx):
    """The held write, its comparison and the check for the person's changes
    all work without a running script."""
    ipc = ctx.ipc
    await to_mode(ctx, "shared")
    networks = [{"assign": "xOut", "expr": {"block": "AND", "inputs": ["xA", "xB"]}}]
    declaration = "PROGRAM Draw\nVAR\n  xA, xB, xOut : BOOL;\nEND_VAR"

    async def write():
        return await tool(ctx, "codesys.pou.write_fbd", name="Draw", declaration=declaration,
                          networks=networks, overwrite=True)
    got = await write()
    assert got["status"] == "ok", got
    assert (await write())["status"] == "ok"
    # A key in the editor that changes nothing is no reason to refuse.
    handle = await act(ipc, "view = open_editor('Draw'); view.Focus()\n"
                            "_result = int(view.Handle.ToInt64())")
    await asyncio.to_thread(_post_keys, ctx.manager.current_pid(), handle, "\x1b")
    assert (await write())["status"] == "ok"
    # A change to the object that did not come through a command.
    await act(ipc, "open_editor('Draw').Focus()\n"
                   "later(lambda: (_HOST.person.saw_input(True), "
                   "obj('Draw').textual_declaration.replace('PROGRAM Draw\\nVAR\\n  xA, xB, xOut, xMine"
                   " : BOOL;\\nEND_VAR')))")
    await asyncio.sleep(1.5)
    got = await write()
    assert got.get("error_kind") == "ChangedByPerson", got
    got = await tool(ctx, "codesys.pou.read_diagram", target="Draw")
    assert "xMine" in json.dumps(got)
    assert (await write())["status"] == "ok"


@pytest.mark.asyncio
@pytest.mark.parametrize("which", ["Draw_mcp_old", "Draw"])
async def test_a_change_while_a_diagram_is_held_is_not_lost(ctx, which):
    ipc = ctx.ipc
    await to_mode(ctx, "shared")
    got = await tool(ctx, "codesys.pou.write_fbd", name="Draw",
                     declaration="PROGRAM Draw\nVAR\n  xA, xB, xOut : BOOL;\nEND_VAR",
                     networks=[{"assign": "xOut",
                                "expr": {"block": "AND", "inputs": ["xA", "xB"]}}])
    assert got["status"] == "ok", got
    xml = (await _ok(ipc, "pou.read_diagram", {"target": "Draw"}))["xml"]
    # It happens when the write is held, outside any command.
    await act(ipc, """
import handlers.graph_h as graph_h
def mine():
    if not graph_h.HELD:
        return later(mine, 100)
    stub = ih._system_instance("ObjectMgr").GetMetaObjectStub(ih._project_handle(), obj("%s").guid)
    ih._system_instance("Engine").Frame.OpenEditorView(stub, System.Guid.Empty, None).Focus()
    _HOST.person.saw_input(True)
    obj("%s").textual_declaration.replace("PROGRAM Draw\\nVAR\\n  xA, xB, xOut, xMine : BOOL;\\nEND_VAR")
later(mine, 100)
""" % (which, which))
    await _ok(ipc, "pou.write_diagram", {"name": "Draw", "xml": xml, "overwrite": True,
                                         "hold": "t"}, timeout=120.0)
    await asyncio.sleep(3.0)
    done = await ipc.call("pou.finish_diagram", {"token": "t", "commit": True}, timeout_s=120.0)
    if which == "Draw":
        assert done.status == "ok" and "changed by hand" in json.dumps(done.data), done
    else:
        assert done.error_kind == "ChangedByPerson", done
    assert await act(ipc, "_result = "
                          "_HOST.__dict__.get('person_errors')") is None
    assert "xMine" in (await _ok(ipc, "pou.get_text", {"target": "Draw"}))["declaration"]
    assert await act(ipc, "_result = len(projects.primary.find('Draw_mcp_old', True))") == 0

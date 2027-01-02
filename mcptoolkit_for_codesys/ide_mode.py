"""The two ways CODESYS and the tools share one window, and the switch.

online    The watcher script runs all the time. CODESYS locks its window for
          as long as a script runs, so the tools have it to themselves. This
          is the default, and the only mode without a window (--headless).
shared    The watcher script has returned and a timer does the same work, so
          a person can use the window while tools run. scripts/_shared.py
          explains it.

The mode that runs is what the watcher writes in its heartbeat. Nothing here
guesses it from what was asked for.

The idea of the shared mode and of the mode switch is by MoonSigh99
(issue 8). There the switch restarted CODESYS. It turned out that the watcher
can change over in place, so nothing is closed, logged out or reopened.

The switch, step by step
------------------------
1. The pause is asked, as for every tool that is not read-only.
2. Nothing runs: the mode is noted, and CODESYS starts in it when a tool
   needs it. Nothing else happens.
3. The server sends `bridge.set_mode`. The watcher checks and answers:
     to shared   refused without a window, or when this CODESYS has no
                 command to run a script.
     to online   the window is locked from then on and the person can not
                 save there any more. So it is refused while they type, and
                 with unsaved changes unless save is true. Nothing is ever
                 saved without that.
   A refusal leaves everything as it was.
4. The watcher, after it has answered:
     to shared   the loop ends, the timer is started, the heartbeat says
                 "shared", the script returns.
     to online   a script run is started, the timer stops, the heartbeat
                 says "online", the loop runs inside that script.
   If the new mode does not start, the old one goes on and the heartbeat
   carries the reason.
5. The server waits for a heartbeat that names the new mode, then asks the
   watcher for its mode and its project, so a switch is only reported as done
   when a command was answered in the new mode.

Interrupted at any point:
  the server dies     the watcher finishes the switch alone. The next server
                      reads the mode from the heartbeat.
  CODESYS dies        the call says so. The next call starts CODESYS in the
                      mode that was asked for. Unsaved changes are lost, as
                      with any crash.
  no answer in time   the call reports which mode the watcher names, and
                      that the switch may still come. Asking again is safe.
"""
from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .tools import ToolContext

MODES = ("online", "shared")
DEFAULT_MODE = "online"
SWITCH_TIMEOUT_S = 30.0

MEANING = {
    "online": "The tools have CODESYS to themselves. Its window is locked for a person.",
    "shared": "A person can work in the CODESYS window while tools run. All tools work, online "
              "ones too. A tool waits while the person types or has a dialog open. A write of text, a "
              "diagram or a page over something they changed in an editor is refused until it "
              "was read again, and so is deleting it. Not seen: a replace in the whole "
              "project, edits in dialogs and in the tree. Not checked: device parameters, I/O "
              "mappings, libraries and visualization settings.",
}


def mode_now(manager: Any) -> dict[str, Any]:
    """What runs and what was asked for. Reads files only: it neither starts
    CODESYS nor waits for it."""
    out: dict[str, Any] = {"running": None, "asked_for": manager.ide_mode}
    wp = manager.running_watcher()
    if wp is None:
        out["codesys"] = "not running"
        out["note"] = "CODESYS starts in the mode asked for when a tool needs it."
        return out
    hb = wp.heartbeat()
    liveness = wp.liveness()
    out["codesys"] = "running" if hb is not None else "starting"
    out["pid"] = manager._pid_of(wp)
    out["liveness"] = liveness
    out["started_by_this_server"] = not wp.adopted
    if hb is None:
        return out
    mode = wp.running_mode()
    out["running"] = mode
    out["meaning"] = MEANING[mode]
    asked_there = hb.get("mode_asked")
    if asked_there in MODES and asked_there != mode and not hb.get("mode_problem"):
        out["switching_to"] = asked_there
    if hb.get("mode_problem"):
        out["problem"] = hb["mode_problem"]
    if hb.get("state") == "held" and hb.get("held"):
        out["waiting"] = hb["held"]
    if hb.get("state") == "stopped":
        out["problem"] = "The watcher in this CODESYS was stopped. No tool can reach it."
    if mode != out["asked_for"] and "switching_to" not in out:
        out["note"] = ("This CODESYS runs in another mode than the one asked for. The "
                       "codesys.bridge.set_mode tool changes it.")
    return out


def _error(kind: str, message: str, manager: Any, **extra: Any) -> dict[str, Any]:
    return {"status": "error", "error_kind": kind, "error": message,
            "mode": mode_now(manager), **extra}


def _same_path(a: Any, b: Any) -> bool:
    return str(a or "").replace("/", "\\").lower() == str(b or "").replace("/", "\\").lower()


async def switch(ctx: "ToolContext", mode: str, save: bool = False,
                 timeout_s: float = SWITCH_TIMEOUT_S) -> dict[str, Any]:
    """Change the mode. The steps are in the text at the top of this file."""
    manager = ctx.manager
    if mode == "shared" and not manager.show_ide and manager.running_watcher() is None:
        return _error("SharedNotPossible",
                      "The server starts CODESYS without a window (--headless), so there is "
                      "nothing to share. The person who starts the server can leave that "
                      "switch out.", manager)
    if manager.running_watcher() is None:
        manager.ide_mode = mode
        return {"status": "ok", "changed": False, "mode": mode_now(manager)}

    await manager.ensure_started()
    answer = await ctx.ipc.call("bridge.set_mode", {"mode": mode, "save": bool(save)},
                                timeout_s=60.0)
    data = answer.data if isinstance(answer.data, dict) else {}
    if answer.status != "ok":
        if answer.error_kind == "UnknownOp":
            return _error("NotSupported",
                          "This CODESYS was started with an older watcher that has no modes. "
                          "Ask the user to save their work and close it. The next call starts "
                          "it again.", manager)
        return _error(answer.error_kind or "Refused", answer.error or "", manager, data=data)
    # Accepted. A CODESYS that is started later gets this mode too.
    manager.ide_mode = mode
    if data.get("already"):
        return {"status": "ok", "changed": False, "mode": mode_now(manager)}

    give_up = time.monotonic() + timeout_s * ctx.ipc.timeout_scale
    while True:
        wp = manager.process
        if wp is None or not wp.is_running():
            return _error("WatcherDied",
                          "CODESYS ended while the mode was being changed. The next call "
                          "starts it in the mode asked for. Open the project again and check "
                          "what was saved.", manager, project=data.get("project"))
        hb = wp.heartbeat() or {}
        if hb.get("mode") == mode:
            break
        if hb.get("mode_problem"):
            return _error("SwitchFailed", "The mode was not changed: %s" % hb["mode_problem"],
                          manager, data=data)
        if time.monotonic() >= give_up:
            return _error("SwitchNotConfirmed",
                          "CODESYS accepted the change and has not reported the new mode yet. "
                          "It may still come: ask with codesys.bridge.get_mode, and call this "
                          "again if it does not.", manager, data=data)
        await asyncio.sleep(0.1)

    there = await ctx.ipc.call("bridge.mode", {}, timeout_s=timeout_s)
    now = there.data if isinstance(there.data, dict) else {}
    if there.status != "ok" or now.get("running") != mode:
        return _error("SwitchNotConfirmed",
                      "The watcher reports the new mode and did not answer a command in it: %s"
                      % (there.error or now), manager, data=data)
    out = {"status": "ok", "changed": True, "from": data.get("from"),
           "mode": mode_now(manager), "project": now.get("project"),
           "saved": data.get("saved") or [],
           "unsaved_projects": data.get("unsaved_projects") or [],
           "changed_by_person": data.get("changed_by_person") or [],
           "note": "CODESYS was not restarted. The project stayed open and a login, if there "
                   "was one, was kept."}
    if out["changed_by_person"]:
        out["read_first"] = ("The person changed the objects in changed_by_person and no tool "
                             "has read them since. A write over them is refused in both modes "
                             "until they were read.")
    if not _same_path(now.get("project"), data.get("project")):
        out["warning"] = ("The open project is another one than before the switch (%s)."
                          % data.get("project"))
    return out

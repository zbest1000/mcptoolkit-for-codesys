"""Pause: the person holds the assistant back.

While a pause is on, every tool that changes the project, the controller or
files is refused, and the tools that only read keep working. What counts as
reading is the registry's own read-only table (tools/__init__.py), so a new
tool is held until someone classifies it as read-only. There is no second
list to keep.

The state is one file in the workdir, `pause.json`. Every server on that
workdir obeys it, and it is still there after a restart. A file that is
there and cannot be read counts as a pause: an unknown state never lets a
change through.

Who can set it: the person, with `mcptoolkit-for-codesys pause on|off`, with
the server switch `--pause`, and later from the review page. No tool sets
it, and the tools that write files are kept out of this file and out of the
review store (see server.py).

What this does not stop: a program that runs as the same Windows user can
write the file, and an assistant that has a shell of its own on this
computer is such a program. `pause off` refuses to run without a console a
person types into, which stops the plain case and not a determined one. That is the same limit docs/security.md states for the rest
of the product.

The idea of a pause that the tool side enforces comes from
johannesPettersson80/codesys-mcp-toolkit (MIT licence). Its list of held
actions is kept by hand; this gate is derived from the read-only table.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PAUSE_FILE = "pause.json"
PAUSED = "PausedByUser"
MAX_NOTE = 2000


@dataclass
class PauseState:
    held: bool
    since: str = ""
    note: str = ""
    by: str = ""
    # Set when the file is there and could not be read. `held` is True then.
    problem: str = ""

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"paused": self.held}
        for key in ("since", "note", "by", "problem"):
            if getattr(self, key):
                out[key] = getattr(self, key)
        return out


def pause_file(workdir: Path | str) -> Path:
    return Path(workdir) / PAUSE_FILE


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def read(workdir: Path | str) -> PauseState:
    """The pause state of this workdir. No file: not paused. A file that
    cannot be read or does not say what it should: paused, with the reason
    in `problem`."""
    path = pause_file(workdir)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return PauseState(held=False)
    except OSError as exc:
        return PauseState(held=True, problem="%s could not be read (%s)" % (path, exc))
    try:
        data = json.loads(raw)
    except ValueError as exc:
        return PauseState(held=True, problem="%s is not JSON (%s)" % (path, exc))
    if not isinstance(data, dict) or not isinstance(data.get("held"), bool):
        return PauseState(held=True, problem="%s does not say whether a pause is on" % path)
    return PauseState(held=data["held"], since=str(data.get("since") or ""),
                      note=str(data.get("note") or ""), by=str(data.get("by") or ""))


def set_pause(workdir: Path | str, held: bool, note: str = "", by: str = "command line") -> PauseState:
    """Turn the pause on or off. The file is written beside the old one and
    swapped in, so a write that fails leaves the old state.

    This is for the person: the command line and the review page call it.
    No tool does.
    """
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    state = PauseState(held=bool(held), since=_now(), note=str(note or "")[:MAX_NOTE], by=by)
    path = pause_file(workdir)
    tmp = path.with_name("%s.%d.tmp" % (path.name, os.getpid()))
    try:
        tmp.write_text(json.dumps({"held": state.held, "since": state.since,
                                   "note": state.note, "by": state.by}), encoding="utf-8")
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    from . import review
    review.journal_append(workdir, {"who": "person", "via": by,
                                    "action": "pause" if state.held else "resume",
                                    "note": state.note})
    return state


def holds(tool: str) -> bool:
    """True for a tool a pause refuses: every tool the registry does not
    list as read-only. The batch tool is not asked here: the server runs
    each of its calls through the gate on its own."""
    from .tools import _READ_ONLY
    return tool not in _READ_ONLY


def refusal(tool: str, state: PauseState) -> str:
    """The answer a held tool gets: why, since when, and what to do."""
    from .tools import error_envelope
    if state.problem:
        message = (
            "%s was not run. The pause state of this server cannot be read: %s. A state "
            "that cannot be read counts as a pause, so nothing is changed by mistake. "
            "Tools that only read still work. Tell the user; they set it again with "
            "`mcptoolkit-for-codesys pause off` or `pause on` in a terminal."
            % (tool, state.problem))
    else:
        message = (
            "%s was not run. The user has paused this server%s%s. Tools that only read "
            "still work. Do not try again in a loop and do not look for another way to "
            "make the change: wait until the user says the pause is off, or ask them in "
            "the chat. Only the user can end the pause."
            % (tool, " since %s" % state.since if state.since else "",
               ", with the note: %s" % state.note if state.note else ""))
    extra = {k: v for k, v in state.as_dict().items() if k != "paused"}
    return error_envelope(PAUSED, message, tool=tool, paused=True, **extra)


def check(workdir: Path | str, tool: str, arguments: dict[str, Any] | None = None) -> str | None:
    """The gate every tool call passes: the refusal for a tool that is held
    while a pause is on, or None. A refused call is written to the journal.
    A tool that only reads does not even look at the file."""
    if not holds(tool):
        return None
    state = read(workdir)
    if not state.held:
        return None
    from . import review
    review.note_tool(workdir, tool, arguments, "refused: paused")
    return refusal(tool, state)


def at_a_keyboard() -> bool:
    """True when this process reads from a console a person types into.
    A pipe, a file and the null device are not one. On Windows the null
    device passes for a terminal, so the console itself is asked."""
    try:
        if not sys.stdin.isatty():
            return False
        if os.name == "nt":
            import ctypes
            import msvcrt
            mode = ctypes.c_uint32()
            handle = msvcrt.get_osfhandle(sys.stdin.fileno())
            return bool(ctypes.windll.kernel32.GetConsoleMode(
                ctypes.c_void_p(handle), ctypes.byref(mode)))
    except (AttributeError, OSError, ValueError):
        return False
    return True


def cli(argv: list[str]) -> int:
    """`mcptoolkit-for-codesys pause on|off|status`."""
    from .server import _default_workdir
    p = argparse.ArgumentParser(
        prog="mcptoolkit-for-codesys pause",
        description="Hold the assistant back: while a pause is on, the tools that change "
                    "the project, the controller or files are refused.")
    p.add_argument("command", choices=["on", "off", "status"])
    p.add_argument("--workdir", type=Path, default=_default_workdir(),
                   help="The workdir of the server to pause (default: the server's default).")
    p.add_argument("--note", default="", help="A sentence the assistant is shown with the refusal.")
    args = p.parse_args(argv)
    if args.command == "status":
        state = read(args.workdir)
        if state.problem:
            print("Paused, because the state cannot be read: %s." % state.problem)
        elif state.held:
            print("Paused since %s%s." % (state.since or "an unknown time",
                                           " (%s)" % state.note if state.note else ""))
        else:
            print("Not paused%s." % (" since %s" % state.since if state.since else ""))
        print("Workdir: %s" % Path(args.workdir).resolve())
        return 0
    if args.command == "off" and not at_a_keyboard():
        # Ending a pause is the person's decision. An assistant with a shell
        # runs commands through a pipe or with no input, not at a keyboard.
        print("Run this yourself in a terminal window. A pause is not ended by a program.")
        return 1
    try:
        state = set_pause(args.workdir, args.command == "on", args.note, by="command line")
    except OSError as exc:
        print("The pause state could not be written (%s). Nothing was changed." % exc)
        return 1
    print(("Paused. Tools that change anything are refused; reading tools work."
           if state.held else "Pause ended. The assistant can change things again.")
          + " Workdir: %s" % Path(args.workdir).resolve())
    return 0

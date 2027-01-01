"""The shared mode and the mode switch, without CODESYS (issue 8).

The watcher script is loaded for real. What CODESYS and .NET provide is
played: the timer, the Idle event, the command that runs a script, the open
project. Each play lets the test decide when a tick comes and whether the
person has a dialog open.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import time
import types
from pathlib import Path

import pytest

from mcptoolkit_for_codesys import ide_mode, pause, server
from mcptoolkit_for_codesys import watcher_manager as wm
from mcptoolkit_for_codesys.ipc import IpcClient
from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext
from mcptoolkit_for_codesys.watcher_manager import CodesysInstall, WatcherManager, WatcherProcess

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import _codesys_helpers as h  # noqa: E402
import _registry  # noqa: E402
import _shared  # noqa: E402

READ = {"target": "PLC_PRG", "_shown": True}
WRITE = {"target": "PLC_PRG", "implementation": "b := 2;"}

# Loaded here once, so their ops are known before a test takes the registry apart.
for _module in sorted((SCRIPTS / "handlers").glob("*_h.py")):
    __import__("handlers." + _module.stem)
from handlers import graph_h, hmi_page_h, review_h  # noqa: E402


# --- what CODESYS and .NET provide, played ---------------------------------

class Event:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, fn):
        self.handlers.append(fn)
        return self

    def __isub__(self, fn):
        self.handlers.remove(fn)
        return self

    def fire(self):
        for fn in list(self.handlers):
            fn(None, None)


class Form:
    def __init__(self, name, text=""):
        self.name, self.Text, self.Modal = name, text, False
        self.CanFocus = True

    def GetType(self):
        return types.SimpleNamespace(Name=self.name)


class Forms:
    """System.Windows.Forms."""

    def __init__(self):
        self.main = Form("MainForm")
        forms = self

        class Application:
            Idle = Event()
            OpenForms = [self.main]
            filters = []

            @staticmethod
            def AddMessageFilter(f):
                forms.Application.filters.append(f)

            @staticmethod
            def RemoveMessageFilter(f):
                forms.Application.filters.remove(f)

        class Timer:
            made = []

            def __init__(self):
                self.Tick, self.running = Event(), False
                Timer.made.append(self)

            def Start(self):
                self.running = True

            def Stop(self):
                self.running = False

            def Dispose(self):
                self.running = False

        self.Application, self.Timer = Application, Timer
        self.IMessageFilter = object

    def turn(self):
        """One tick of the timer and the Idle that follows."""
        for t in self.Timer.made:
            if t.running:
                t.Tick.fire()
        self.Application.Idle.fire()

    def key(self, number=0x102):
        for f in self.Application.filters:
            f.PreFilterMessage(types.SimpleNamespace(Msg=number))


class Text:
    def __init__(self, obj, text):
        self.obj, self._text = obj, text

    @property
    def text(self):
        return self._text

    def replace(self, new):
        self._text = new
        self.obj.counter += 1


class Obj:
    def __init__(self, name, decl, impl=None, children=()):
        self.name, self.guid, self.counter = name, "guid-" + name.lower(), 1
        self.type, self.parent, self.children = "", None, list(children)
        self.textual_declaration = Text(self, decl)
        self.textual_implementation = None if impl is None else Text(self, impl)
        self.removed = False

    def get_name(self):
        return self.name

    def get_children(self, recursive=False):
        return list(self.children)

    def remove(self):
        self.removed = True


class Project:
    library = False

    def __init__(self, *objects):
        self.path, self.dirty, self.saves, self.objects = "P.project", False, 0, list(objects)
        self.closed = False

    def get_children(self, recursive=False):
        return list(self.objects)

    def find(self, name, recursive=False):
        return [o for o in self.objects if o.name == name]

    def save(self):
        self.saves += 1
        self.dirty = False

    def close(self):
        self.closed = True


class System:
    """The `system` object of one script run."""
    ui_present = True

    def __init__(self, ide):
        self.ide, self.prompt_handling, self.exited = ide, None, None
        self.commands = [types.SimpleNamespace(
            guid=_shared.EXECUTE_SCRIPT_GUID.upper(), execute=ide.execute)]

    def write_message(self, severity, text):
        pass

    def delay(self, ms):
        self.ide.in_delay()

    def exit(self, code):
        self.ide.exited = True


class Online:
    """The `online` object of one script run: it needs that run."""

    def __init__(self, ide, run):
        self.ide, self.run, self.gateways = ide, run, ["gw"]

    def create_online_application(self, app=None):
        if self.ide.running != self.run:
            raise SystemError("Stack empty.")
        self.ide.fetched += 1
        return types.SimpleNamespace(is_logged_in=self.ide.logged_in, number=self.ide.fetched)


class Ide:
    """CODESYS: runs scripts, holds the project, fires the events."""

    def __init__(self, workdir, mode):
        self.workdir, self.forms = workdir, Forms()
        self.plc = Obj("PLC_PRG", "PROGRAM PLC_PRG", "a := 1;")
        self.other = Obj("Other", "PROGRAM Other", "b := 1;")
        self.diagram = Obj("Draw", "PROGRAM Draw")
        self.project = Project(self.plc, self.other, self.diagram)
        self.projects = types.SimpleNamespace(primary=self.project, all=[self.project])
        self.front = None
        self.running, self.runs, self.fetched, self.logged_in = 1, 1, 0, False
        self.exited, self.data, self.refuse_runs = False, {}, False
        self.in_delay = self._end_loop
        self.turns = []         # what happens in the delays of the loop
        self.names = {"projects": self.projects, "system": System(self),
                      "online": Online(self, 1),
                      "PromptHandling": types.SimpleNamespace(
                          ForwardSimplePrompts=1, LogSimplePrompts=2, LogMessageKeys=4),
                      "__name__": "watcher", "__file__": str(SCRIPTS / "watcher.py")}
        self.mode = mode

    def start(self, monkeypatch):
        """Run watcher.py to the end of the script, as CODESYS does."""
        monkeypatch.setattr(sys, "argv", ["watcher.py", str(self.workdir)])
        monkeypatch.setenv("MCPTOOLKIT_IDE_MODE", self.mode)
        monkeypatch.setattr(_shared.ScriptRuns, "_domain", lambda s: types.SimpleNamespace(
            SetData=self.data.__setitem__))
        monkeypatch.setattr(_shared.SharedHost, "_forms", lambda s: self.forms)
        monkeypatch.setattr(h, "before_text_write", None)
        monkeypatch.setattr(h, "person", None)
        # The tests do not wait for the editor to hand over what was typed.
        monkeypatch.setattr(_shared, "SETTLE_S", 0.0)
        keep = dict(_registry.HANDLERS), h._INJECTED
        self.restore = lambda: (_registry.HANDLERS.clear(), _registry.HANDLERS.update(keep[0]),
                                h.register_injected(keep[1]))
        for op in ("ping", "shutdown", "bridge.mode", "bridge.set_mode"):
            _registry.HANDLERS.pop(op, None)
        source = (SCRIPTS / "watcher.py").read_text(encoding="utf-8")
        exec(compile(source, "watcher.py", "exec"), self.names)
        self.names["_HOST"].person.mark = self.mark
        self.names["_HOST"].person.front = lambda: self.front
        self.running = None
        return self

    def mark(self, key):
        found = [o for o in self.project.objects if o.guid == key[1]]
        return found[0].counter if found else None

    def execute(self, path):
        """Execute Script File..."""
        assert os.path.basename(path) == "_bridge_run.py"
        if self.refuse_runs:
            return
        self.runs += 1
        before, self.running = self.running, self.runs
        try:
            self.data[_shared.BRIDGE_KEY]({
                "system": System(self), "online": Online(self, self.runs),
                "projects": self.projects, "__name__": "x", "System": object()})
        finally:
            self.running = before

    def _end_loop(self):
        if self.turns:
            self.turns.pop(0)()
        else:
            (self.workdir / "STOP").write_text("stop")

    # -- the host side, by hand --
    _n = 0

    def send(self, op, args=None, deadline=60.0):
        Ide._n += 1
        cmd = {"id": "c%04d" % Ide._n, "op": op, "args": args or {},
               "created_ts": time.time(), "deadline_s": deadline}
        (self.workdir / "commands" / (cmd["id"] + ".json")).write_text(json.dumps(cmd))
        return cmd["id"]

    def result(self, cmd_id):
        path = self.workdir / "results" / (cmd_id + ".json")
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def do(self, op, args=None):
        cmd_id = self.send(op, args)
        self.forms.turn()
        got = self.result(cmd_id)
        assert got is not None, op + " was not answered"
        return got

    def beat(self):
        return json.loads((self.workdir / "watcher.heartbeat").read_text(encoding="utf-8"))

    def type_into(self, obj, text="x"):
        """A key in the editor: the filter sees it first, then it lands."""
        self.front = (0, obj.guid)
        self.forms.key()
        if text:
            part = obj.textual_implementation or obj.textual_declaration
            part.replace(part.text + text)
            self.project.dirty = True


@pytest.fixture
def ide_in(tmp_path, monkeypatch):
    made = []

    def make(mode="shared", before=None):
        made.append(Ide(tmp_path, mode))
        if before:
            before(made[-1])
        return made[-1].start(monkeypatch)
    yield make
    for ide in made:
        if hasattr(ide, "restore"):
            ide.restore()


# --- inside CODESYS ---------------------------------------------------------

class TestTheTimer:
    def test_the_script_returns_and_commands_still_run(self, ide_in):
        ide = ide_in()
        assert ide.beat()["mode"] == "shared" and ide.forms.Timer.made[0].running
        assert ide.do("ping", {"echo": "x"})["data"]["echo"] == "x"

    def test_a_tick_alone_runs_nothing(self, ide_in):
        # Ticks also fire inside a build the person started. Idle does not.
        ide = ide_in()
        cmd = ide.send("ping")
        ide.forms.Timer.made[0].Tick.fire()
        assert ide.result(cmd) is None
        ide.forms.Application.Idle.fire()
        assert ide.result(cmd)["status"] == "ok"

    def test_a_command_is_not_run_inside_another(self, ide_in):
        ide = ide_in()
        seen = []

        def nested(args):
            second = ide.send("ping")
            ide.forms.turn()            # a tick and an Idle inside the command
            seen.append((second, ide.result(second)))
            assert ide.beat()["state"] == "busy"
            return {}
        _registry.HANDLERS["nested"] = nested
        assert ide.do("nested")["status"] == "ok"
        assert seen[0][1] is None
        ide.forms.turn()
        assert ide.result(seen[0][0])["status"] == "ok"

    def test_an_error_in_the_cycle_does_not_reach_the_person(self, ide_in):
        ide = ide_in()
        ide.names["_HOST"].cycle = lambda: 1 / 0
        ide.forms.turn()
        assert ide.names["_HOST"].busy is False
        assert "ZeroDivisionError" in (ide.workdir / "log" / "watcher.log").read_text()

    def test_stop_ends_it_and_leaves_codesys_open(self, ide_in):
        ide = ide_in()
        stopped = []
        _registry.STOPPING.append(lambda: stopped.append(1))
        try:
            (ide.workdir / "STOP").write_text("stop")
            ide.forms.turn()
        finally:
            _registry.STOPPING.pop()
        assert stopped == [1] and ide.exited is False
        assert ide.beat()["state"] == "stopped"
        assert ide.forms.Application.Idle.handlers == [] and ide.forms.Application.filters == []
        assert h.before_text_write is None

    def test_quit_does_not_close_over_unsaved_work(self, ide_in):
        ide = ide_in()
        ide.project.dirty = True
        (ide.workdir / "STOP").write_text("quit")
        ide.forms.turn()
        assert ide.exited is False

    def test_quit_closes_a_saved_one(self, ide_in):
        ide = ide_in()
        (ide.workdir / "STOP").write_text("quit")
        ide.forms.turn()
        assert ide.exited is True

    def test_what_a_handler_holds_is_settled_while_idle(self, ide_in):
        ide, calls = ide_in(), []
        _registry.IDLE.append(lambda: calls.append(1))
        try:
            ide.forms.turn()
        finally:
            _registry.IDLE.pop()
        assert calls == [1]

    def test_without_a_window_it_stays_online_and_says_why(self, ide_in):
        def headless(ide):
            ide.names["system"].ui_present = False
        ide = ide_in("shared", headless)
        # The loop ran (and ended): the script did not return early.
        assert ide.beat()["mode"] == "online" and ide.beat()["mode_asked"] == "shared"
        assert "without a window" in ide.beat()["mode_problem"]

    def test_an_unknown_mode_means_online(self, ide_in):
        ide = ide_in("both")
        assert ide.beat()["mode"] == "online" and "both" in ide.beat()["mode_problem"]


class TestThePersonsDialog:
    def _wait(self, ide, monkeypatch, seconds):
        host = ide.names["_HOST"]
        now = host.clock()
        host.clock = lambda: now + seconds
        ide.forms.turn()

    def test_nothing_runs_under_it_and_the_call_is_told(self, ide_in, monkeypatch):
        ide = ide_in()
        ide.forms.main.CanFocus = False
        box = Form("ProjectInfo", "Project Information")
        box.Modal = True
        ide.forms.Application.OpenForms.append(box)
        cmd = ide.send("ping", deadline=60.0)
        ide.forms.turn()
        assert ide.result(cmd) is None
        self._wait(ide, monkeypatch, 2)
        assert ide.beat()["state"] == "held" and "Project Information" in ide.beat()["held"]
        assert ide.result(cmd) is None
        self._wait(ide, monkeypatch, 21)
        got = ide.result(cmd)
        assert got["error_kind"] == "PersonBusy" and "was not run" in got["error"]
        assert not list((ide.workdir / "commands").glob("*.json"))

    def test_it_runs_when_the_dialog_is_gone(self, ide_in, monkeypatch):
        ide = ide_in()
        ide.forms.main.CanFocus = False
        cmd = ide.send("ping")
        ide.forms.turn()
        self._wait(ide, monkeypatch, 2)
        ide.forms.main.CanFocus = True
        ide.forms.turn()
        assert ide.result(cmd)["status"] == "ok" and ide.beat()["state"] == "idle"

    def test_the_second_half_of_a_held_write_is_not_answered_early(self, ide_in, monkeypatch):
        ide = ide_in()
        ide.forms.main.CanFocus = False
        cmd = ide.send("pou.finish_diagram", {"token": "t"}, deadline=40.0)
        ide.forms.turn()
        self._wait(ide, monkeypatch, 30)
        assert ide.result(cmd) is None
        self._wait(ide, monkeypatch, 40)
        assert ide.result(cmd)["error_kind"] == "PersonBusy"

    def test_input_during_a_command_is_reported_before_it_takes_effect(self, ide_in):
        ide, seen = ide_in(), []

        def slow(args):
            seen.append(ide.beat())
            ide.forms.key(0x201)        # a mouse button
            seen.append(ide.beat())
            return {}
        _registry.HANDLERS["slow"] = slow
        ide.do("slow")
        assert seen[0]["person_ts"] < seen[0]["op_started_ts"]
        assert seen[1]["person_ts"] >= seen[1]["op_started_ts"] - 0.05


class TestTheScriptRuns:
    def test_online_objects_come_from_a_run_and_are_used_again_while_logged_in(self, ide_in):
        ide = ide_in()
        online = h.online_obj()
        with pytest.raises(SystemError, match="Stack empty"):
            online._real.create_online_application(ide.plc)
        assert online.create_online_application(ide.plc).number == 1
        assert online.create_online_application(ide.plc).number == 2   # not logged in: fresh
        ide.logged_in = True
        third = online.create_online_application(ide.plc)
        assert online.create_online_application(ide.plc) is third and ide.runs == 4
        assert online.gateways == ["gw"] and ide.runs == 4
        # Each run has its own system: the prompts are set in every one.
        assert h.online_obj() is online

    def test_the_guard_and_the_command_share_one_run(self, ide_in):
        ide = ide_in()
        online = h.online_obj()
        online.begin_command()
        online.checking = True
        first = online.create_online_application(ide.plc)
        online.checking = False
        assert online.create_online_application(ide.plc) is first
        assert online.create_online_application(ide.plc) is not first

    def test_ops_that_need_a_run_get_one_and_errors_come_back(self, ide_in):
        ide, inside = ide_in(), []

        def resolve(args):
            inside.append((ide.running, h.system_obj().prompt_handling))
            raise ValueError("no")
        before = h.system_obj()
        _registry.HANDLERS["library.resolve_missing"], keep = (
            resolve, _registry.HANDLERS.get("library.resolve_missing"))
        try:
            got = ide.do("library.resolve_missing")
        finally:
            if keep:
                _registry.HANDLERS["library.resolve_missing"] = keep
        assert inside == [(2, 7)] and "ValueError: no" in got["error"]
        assert h.system_obj() is before and ide.data[_shared.BRIDGE_KEY] is None

    def test_a_run_that_does_not_start_is_an_error(self, ide_in):
        ide = ide_in()
        ide.refuse_runs = True
        with pytest.raises(RuntimeError, match="did not start"):
            ide.names["_HOST"].runs.run(lambda: 1)


class TestWhatThePersonTyped:
    def test_a_write_over_it_is_refused_until_it_was_read(self, ide_in):
        ide = ide_in()
        ide.type_into(ide.plc, " mine")
        write = {"target": "PLC_PRG", "implementation": "b := 2;"}
        got = ide.do("pou.set_text", write)
        assert got["error_kind"] == "ChangedByPerson" and "PLC_PRG" in got["error"]
        assert ide.plc.textual_implementation.text == "a := 1; mine"
        # A part of the text is not the text.
        ide.do("pou.get_text", {"target": "PLC_PRG", "start_line": 1, "_shown": True})
        assert ide.do("pou.set_text", write)["status"] == "error"
        # Nor is one a tool read for itself and did not show.
        ide.do("pou.get_text", {"target": "PLC_PRG"})
        assert ide.do("pou.set_text", write)["status"] == "error"
        assert "mine" in ide.do("pou.get_text", READ)["data"]["implementation"]
        assert ide.do("pou.set_text", write)["status"] == "ok"
        assert ide.do("pou.set_text", write)["status"] == "ok"

    def test_other_objects_and_keys_that_change_nothing_are_no_reason(self, ide_in):
        ide = ide_in()
        ide.type_into(ide.plc)
        assert ide.do("pou.set_text", {"target": "Other", "implementation": "c;"})["status"] == "ok"
        ide.type_into(ide.other, "")
        assert ide.do("pou.set_text", {"target": "Other", "implementation": "d;"})["status"] == "ok"

    def test_a_diagram_is_written_back_over_the_mark_it_was_read_with(self, ide_in, monkeypatch):
        ide = ide_in()
        monkeypatch.setattr(review_h, "_body_xml", lambda p, o: "<body/>")
        monkeypatch.setattr(graph_h, "import_diagram", lambda *a, **k: {"written": "Draw"})
        monkeypatch.setattr(h, "resolve_application", lambda p, a=None: ide.project)
        write = {"name": "Draw", "xml": "<x/>", "overwrite": True}
        digest = review_h.describe(ide.project, "Draw", ide.diagram)["digest"]
        ide.type_into(ide.diagram, " mine")
        assert ide.do("pou.write_diagram", write)["error_kind"] == "ChangedByPerson"
        assert "after it was read" in ide.do(
            "pou.write_diagram", dict(write, expect_digest=digest))["error"]
        digest = review_h.describe(ide.project, "Draw", ide.diagram)["digest"]
        assert ide.do("pou.write_diagram", dict(write, expect_digest=digest))["status"] == "ok"

    def test_what_a_command_changed_is_not_taken_for_the_persons(self, ide_in):
        ide = ide_in()
        ide.type_into(ide.plc, "")
        for text in ("x;", "y;", "z;"):
            got = ide.do("pou.set_text", {"target": "PLC_PRG", "implementation": text})
            assert got["status"] == "ok"

    def test_deleting_and_replacing_ask_too(self, ide_in):
        ide = ide_in()
        ide.type_into(ide.plc)
        assert ide.do("pou.delete", {"target": "PLC_PRG"})["error_kind"] == "ChangedByPerson"
        assert ide.plc.removed is False
        ide.type_into(ide.diagram)
        got = ide.do("pou.write_diagram", {"name": "Draw", "xml": "<x/>", "overwrite": True})
        assert got["error_kind"] == "ChangedByPerson"
        # The declaration of a diagram is not the diagram.
        ide.do("pou.get_text", {"target": "Draw", "_shown": True})
        got = ide.do("pou.write_diagram", {"name": "Draw", "xml": "<x/>", "overwrite": True})
        assert got["error_kind"] == "ChangedByPerson"

    def test_a_project_with_their_work_is_not_thrown_away(self, ide_in):
        ide = ide_in()
        ide.type_into(ide.plc)
        ide.do("pou.get_text", READ)       # read is not saved
        got = ide.do("project.close", {"discard_changes": True})
        assert got["error_kind"] == "PersonsWork" and not ide.project.closed
        ide.do("project.save")
        assert ide.do("project.close", {"discard_changes": True})["status"] == "ok"

    def test_a_revert_from_the_review_page_is_their_own(self, ide_in):
        ide = ide_in()
        ide.type_into(ide.plc, " mine")
        assert ide.do("pou.set_text", WRITE)["error_kind"] == "ChangedByPerson"
        put = {"path": "PLC_PRG", "to": {"implementation": "a := 1;"}}
        # Not what they were shown: nothing is written.
        got = ide.do("review.put_text", dict(put, expect={"implementation": "a := 1;"}))
        assert got["data"]["applied"] is False and got["data"]["reason"] == "changed"
        # Nor when nothing was compared.
        assert ide.do("review.put_text", put)["status"] == "error"
        assert ide.plc.textual_implementation.text == "a := 1; mine"
        got = ide.do("review.put_text", dict(put, expect={"implementation": "a := 1; mine"}))
        assert got["data"]["applied"] is True
        assert ide.plc.textual_implementation.text == "a := 1;"


def during(ide, what):
    """Run a command, and `what` while it runs."""
    _registry.HANDLERS["slow"] = lambda args: what() or {}
    try:
        assert ide.do("slow")["status"] == "ok"
    finally:
        del _registry.HANDLERS["slow"]


class TestWhatTheyTypedWhileACommandRan:
    def test_it_is_found_after_an_earlier_click(self, ide_in):
        ide = ide_in()
        ide.type_into(ide.plc, "")
        during(ide, lambda: ide.type_into(ide.plc, " mine"))
        assert ide.do("pou.set_text", WRITE)["error_kind"] == "ChangedByPerson"
        got = ide.do("project.close", {"discard_changes": True})
        assert got["error_kind"] == "PersonsWork" and not ide.project.closed

    def test_a_read_it_came_into_does_not_count(self, ide_in):
        ide = ide_in()
        ide.type_into(ide.plc, " first")
        real = _registry.HANDLERS["pou.get_text"]

        def get_text(args):
            out = real(args)
            ide.type_into(ide.plc, " second")
            return out
        _registry.HANDLERS["pou.get_text"] = get_text
        assert "second" not in ide.do("pou.get_text", READ)["data"]["implementation"]
        assert ide.do("pou.set_text", WRITE)["error_kind"] == "ChangedByPerson"

    def test_a_click_that_changes_nothing_is_no_reason(self, ide_in):
        ide = ide_in()
        during(ide, lambda: ide.type_into(ide.plc, ""))
        assert ide.do("pou.set_text", WRITE)["status"] == "ok"


class TestTheEditorHandsOverLate:
    """CODESYS takes what was typed into the object up to a second later."""

    def test_a_command_waits_until_they_are_quiet(self, ide_in, monkeypatch):
        ide = ide_in()
        monkeypatch.setattr(_shared, "SETTLE_S", 1.5)
        host, now = ide.names["_HOST"], [1000.0]
        host.clock = host.person.clock = lambda: now[0]
        ide.type_into(ide.plc, "")
        cmd = ide.send("pou.set_text", WRITE)
        ide.forms.turn()
        assert ide.result(cmd) is None
        ide.plc.textual_implementation.replace("a := 1; mine")      # now it arrives
        now[0] += 1.6
        ide.forms.turn()
        assert ide.result(cmd)["error_kind"] == "ChangedByPerson"

    def test_someone_who_goes_on_typing_does_not_stop_it_for_good(self, ide_in, monkeypatch):
        ide = ide_in()
        monkeypatch.setattr(_shared, "SETTLE_S", 1.5)
        host, now = ide.names["_HOST"], [1000.0]
        host.clock = host.person.clock = lambda: now[0]
        ids = [ide.send("pou.set_text", WRITE),
               ide.send("pou.set_text", {"target": "Other", "implementation": "c;"})]
        for _ in range(11):
            ide.type_into(ide.plc, "")
            ide.forms.turn()
            now[0] += 1.0
            assert "typing" in (host.held or "typing")
        ide.type_into(ide.plc, "")
        ide.forms.turn()
        # Where they are it counts as changed, elsewhere it is no reason.
        assert [ide.result(i)["error_kind"] for i in ids] == ["ChangedByPerson", None]

    def test_an_edit_that_arrives_after_other_commands_is_theirs(self, ide_in):
        ide = ide_in()
        ide.type_into(ide.plc, "")
        assert ide.do("pou.set_text", WRITE)["status"] == "ok"
        ide.plc.textual_implementation.replace("b := 2; mine")
        assert ide.do("pou.set_text", WRITE)["error_kind"] == "ChangedByPerson"

    def test_what_commands_changed_in_the_online_mode_is_not_theirs(self, ide_in):
        ide = ide_in()
        ide.type_into(ide.plc, "")
        ide.names["_HOST"].person.last_key = 0
        ide.turns = [lambda: ide.send("pou.set_text", WRITE),
                     lambda: ide.send("bridge.set_mode", {"mode": "shared"})]
        ide.do("bridge.set_mode", {"mode": "online"})
        assert ide.beat()["mode"] == "shared"
        assert ide.plc.textual_implementation.text == "b := 2;"
        assert ide.do("pou.set_text", WRITE)["status"] == "ok"


class TestTheMouse:
    @pytest.mark.parametrize("number", [0x202, 0x205, 0x203, 0xA3, 0x101])
    def test_a_release_during_a_command_is_reported(self, ide_in, number):
        ide, seen = ide_in(), []
        ide.forms.key(0x201)
        ide.forms.key(0x202)
        time.sleep(0.02)
        during(ide, lambda: (ide.forms.key(number), seen.append(ide.beat()))[0])
        assert seen[0]["person_ts"] >= seen[0]["op_started_ts"]
        assert WatcherManager._command_raised_it(seen[0]) is False

    def test_no_command_starts_while_a_button_is_held(self, ide_in):
        ide = ide_in()
        ide.forms.Control = types.SimpleNamespace(MouseButtons="Left")
        ide.forms.key(0x201)
        cmd = ide.send("ping")
        ide.forms.turn()
        assert ide.result(cmd) is None
        ide.forms.key(0x202)
        ide.forms.turn()
        assert ide.result(cmd)["status"] == "ok"

    def test_a_release_outside_the_window_and_a_stuck_button_do_not_stop_it(self, ide_in):
        ide = ide_in()
        ide.forms.Control = types.SimpleNamespace(MouseButtons="None")
        ide.forms.key(0x201)
        assert ide.do("ping")["status"] == "ok"
        ide.forms.Control.MouseButtons = "Left"
        ide.forms.key(0x201)
        ide.names["_HOST"].mouse_down -= 11
        assert ide.do("ping")["status"] == "ok"


class TestWhatCountsAsRead:
    def test_a_text_read_as_a_diagram_was_not_shown(self, ide_in):
        ide = ide_in()
        ide.type_into(ide.plc, " mine")
        _registry.HANDLERS["pou.read_diagram"] = lambda args: {"xml": "<x/>"}
        ide.do("pou.read_diagram", READ)
        assert ide.do("pou.set_text", WRITE)["error_kind"] == "ChangedByPerson"

    @pytest.mark.parametrize("shown", [True, False])
    def test_a_diagram_a_tool_read_for_itself_was_not_shown(self, ide_in, shown):
        ide = ide_in()
        ide.type_into(ide.diagram, " mine")
        _registry.HANDLERS["pou.read_diagram"] = lambda args: {"xml": "<x/>"}
        _registry.HANDLERS["pou.write_diagram"] = lambda args: {}
        args = {"target": "Draw", "native": True, "digest": True}
        ide.do("pou.read_diagram", dict(args, _shown=True) if shown else args)
        got = ide.do("pou.write_diagram", {"name": "Draw", "xml": "<x/>", "overwrite": True})
        assert got["error_kind"] == (None if shown else "ChangedByPerson")

    def test_the_mark_does_not_reach_the_command(self, ide_in):
        ide, seen = ide_in(), []
        _registry.HANDLERS["look"] = lambda args: seen.append(dict(args)) or {}
        ide.do("look", {"a": 1, "_shown": True})
        assert seen == [{"a": 1}]

    @pytest.mark.parametrize("name, op, args", [
        ("codesys.pou.get_text", "pou.get_text", {"target": "A"}),
        ("codesys.pou.read_diagram", "pou.read_diagram", {"target": "A"}),
        ("codesys.visu.elements", "visu.elements", {"visu": "A"}),
        ("codesys.textlist.read", "textlist.read", {"textlist": "A"}),
        ("codesys.imagepool.read", "imagepool.read", {}),
        ("codesys.alarm.read", "alarm.read", {}), ("codesys.trend.read", "trend.read", {}),
        ("codesys.task.list", "task.list", {})])
    async def test_the_tools_that_show_an_object_say_so(self, tmp_path, name, op, args):
        ctx = _ctx(_manager(tmp_path), **{op.replace(".", "_", 1): {"status": "error"}})
        await REGISTRY.get(name).handler(ctx, args)
        assert ctx.ipc.calls == [(op, dict(args, _shown=True))]
        assert op in _shared.Person.SHOWS


class TestWhatReplacesAnObject:
    OPS = {"visu.remove_elements": ("visu_h", "_find_visu"), "visu.set_page": ("visu_h", "_find_visu"),
           "visu.set_properties": ("visu_h", "_find_visu"),
           "textlist.write": ("hmi_h", "_find_textlist"),
           "imagepool.set_image": ("hmi_h", "_find_pool"),
           "imagepool.remove_image": ("hmi_h", "_find_pool"),
           "task.set": ("task_h", "_resolve_task"), "task.delete": ("task_h", "_resolve_task"),
           "device.unplug": ("device_h", "_device_arg")}

    def ask(self, ide, monkeypatch, op, found):
        module, name = self.OPS[op]
        monkeypatch.setattr(sys.modules["handlers." + module], name, lambda *a: found)
        ran = []
        _registry.HANDLERS[op] = lambda args: ran.append(1) or {}
        return ide.do(op, {})["error_kind"], ran

    @pytest.mark.parametrize("op", sorted(OPS))
    def test_it_is_refused_over_their_work_only(self, ide_in, monkeypatch, op):
        ide = ide_in()
        ide.type_into(ide.plc)
        assert self.ask(ide, monkeypatch, op, ide.plc) == ("ChangedByPerson", [])
        assert self.ask(ide, monkeypatch, op, ide.other) == (None, [1])

    def test_what_is_under_a_device_counts(self, ide_in, monkeypatch):
        ide = ide_in()
        ide.type_into(ide.plc)
        device = Obj("Dev", "", children=[ide.plc])
        assert self.ask(ide, monkeypatch, "device.unplug", device)[0] == "ChangedByPerson"

    def test_alarms_and_trends(self, ide_in, monkeypatch):
        ide = ide_in()
        hmi_h = sys.modules["handlers.hmi_h"]
        config = Obj("Alarms", "", children=[ide.plc])
        monkeypatch.setattr(hmi_h, "_app", lambda p, a: None)
        monkeypatch.setattr(hmi_h, "_alarm_config", lambda a, make: (config, None))
        monkeypatch.setattr(hmi_h, "_trends", lambda a: [ide.other])
        ide.type_into(ide.plc)
        ide.type_into(ide.other)
        for op, args in (("alarm.write", {}), ("trend.write", {"trend": "Other"})):
            _registry.HANDLERS[op] = lambda args: {}
            assert ide.do(op, args)["error_kind"] == "ChangedByPerson"
            read = op.replace("write", "read")
            _registry.HANDLERS[read] = lambda args: {}
            ide.do(read, {"_shown": True})
            assert ide.do(op, args)["status"] == "ok"

    def test_every_op_named_exists(self):
        known = set(_registry.HANDLERS)
        P = _shared.Person
        assert (P.SHOWS | P.REPLACES | P.OPENING | P.CLOSING | _shared.RUN_OPS
                | _shared.ONLINE_READS) - known == set()


class TestAfterTheSwitchToOnline:
    def switch(self, ide, *turns):
        ide.names["_HOST"].person.last_key = 0
        ide.turns = list(turns)
        return ide.do("bridge.set_mode", {"mode": "online", "save": True})

    def test_what_was_not_read_is_still_not_written_over(self, ide_in):
        ide, ids = ide_in(), []
        ide.type_into(ide.plc, " mine")
        got = self.switch(ide, lambda: ids.extend([
            ide.send("pou.set_text", WRITE), ide.send("pou.delete", {"target": "PLC_PRG"}),
            ide.send("pou.get_text", READ), ide.send("pou.set_text", WRITE)]))
        assert got["status"] == "ok" and got["data"]["changed_by_person"] == ["PLC_PRG"]
        assert ide.beat()["mode"] == "online"
        assert [ide.result(i)["error_kind"] for i in ids] == [
            "ChangedByPerson", "ChangedByPerson", None, None]

    def test_work_that_is_not_saved_any_more_is_not_closed(self, ide_in):
        ide, ids = ide_in(), []
        ide.type_into(ide.plc, " mine")

        def dirty():
            ide.project.dirty = True
            ids.append(ide.send("project.close", {"discard_changes": True}))
        ide.project.save = lambda: None             # a save that did not take
        self.switch(ide, dirty)
        assert ide.result(ids[0])["error_kind"] == "PersonsWork"

    async def test_the_tool_says_what_to_read(self, attached, tmp_path):
        def accept(args):
            _beat(tmp_path, mode="online", mode_asked="online")
            return {"data": {"changed_by_person": ["App/PLC_PRG"]}}
        got = await ide_mode.switch(_ctx(attached, bridge_set_mode=accept, bridge_mode={
            "data": {"running": "online"}}), "online")
        assert got["changed_by_person"] == ["App/PLC_PRG"] and "read_first" in got


class TestAStaleOnlineObject:
    def test_one_fetched_while_logged_out_is_not_used_after_a_login(self, ide_in):
        ide = ide_in()
        online = h.online_obj()
        first = online.create_online_application(ide.plc)
        first.is_logged_in = True           # the person logged in and downloaded
        online.begin_command()
        assert online.create_online_application(ide.plc) is not first

    def test_one_that_says_it_is_logged_out_is_dropped(self, ide_in):
        ide = ide_in()
        ide.logged_in, online = True, h.online_obj()
        first = online.create_online_application(ide.plc)
        first.is_logged_in = False
        ide.logged_in = False
        online.create_online_application(ide.plc)
        first.is_logged_in = True
        assert online.create_online_application(ide.plc) is not first

    @pytest.mark.parametrize("op, runs", [("online.read", 2), ("online.write", 1)])
    def test_a_read_runs_again_and_a_write_does_not(self, ide_in, op, runs):
        ide, seen = ide_in(), []
        ide.logged_in = True
        ide.names["_plc_guard"] = lambda op, args: None

        def handler(args):
            seen.append(h.online_obj().create_online_application(ide.plc))
            if len(seen) == 1:
                raise RuntimeError("Invalid variable reference")
            return {}
        _registry.HANDLERS[op] = handler
        ide.do(op)
        assert len(seen) == runs
        ide.do(op)
        assert seen[-1] is not seen[0]


class TestAnAnswerThatCannotBeMade:
    def test_the_call_gets_an_error_and_the_heartbeat_goes_on(self, ide_in, monkeypatch):
        ide = ide_in()
        monkeypatch.setattr(h, "coerce_for_json", lambda x: 1 / 0)
        got = ide.do("ping")
        assert got["error_kind"] == "HandlerException" and "ZeroDivision" in got["error"]
        assert ide.beat()["state"] == "idle"

    def test_an_error_outside_a_command_leaves_no_busy_behind(self, ide_in):
        ide = ide_in()
        ide.names["_dispatch"] = lambda cmd: (_ for _ in ()).throw(KeyboardInterrupt())
        ide.send("ping")
        ide.forms.turn()
        assert ide.beat()["state"] == "idle"


class TestTheSwitchInside:
    def test_there_and_back(self, ide_in):
        steps = []

        def script(ide):
            # The loop is running. Ask for the shared mode from inside it.
            ide.turns.append(lambda: steps.append(ide.send("bridge.set_mode", {"mode": "shared"})))
        ide = ide_in("online", script)
        assert ide.result(steps[0])["data"]["from"] == "online"
        assert ide.beat()["mode"] == "shared" and ide.forms.Timer.made[0].running
        # Back: the loop runs in a new script run, and the timer rests.
        during = []
        ide.turns = [lambda: during.append((ide.beat()["mode"], ide.running,
                                            ide.forms.Timer.made[0].running,
                                            h.before_text_write)),
                     lambda: steps.append(ide.send("bridge.set_mode", {"mode": "shared"}))]
        assert ide.do("bridge.set_mode", {"mode": "online"})["status"] == "ok"
        assert during == [("online", 2, False, None)]
        assert ide.beat()["mode"] == "shared" and ide.forms.Timer.made[0].running
        assert len(ide.forms.Timer.made) == 1 and len(ide.forms.Application.Idle.handlers) == 1
        assert ide.do("ping")["status"] == "ok"

    def test_unsaved_changes_are_never_saved_without_being_told(self, ide_in):
        ide = ide_in()
        ide.project.dirty = True
        got = ide.do("bridge.set_mode", {"mode": "online"})
        assert got["error_kind"] == "UnsavedChanges" and ide.project.saves == 0
        assert got["data"]["unsaved_projects"] == ["P.project"]
        assert ide.beat()["mode"] == "shared" and ide.beat()["mode_asked"] == "shared"
        got = ide.do("bridge.set_mode", {"mode": "online", "save": True})
        assert got["data"]["saved"] == ["P.project"] and ide.project.saves == 1

    def test_a_save_that_fails_leaves_the_mode(self, ide_in):
        ide = ide_in()
        ide.project.dirty = True
        ide.project.save = lambda: 1 / 0
        got = ide.do("bridge.set_mode", {"mode": "online", "save": True})
        assert got["error_kind"] == "SaveFailed" and ide.beat()["mode"] == "shared"

    def test_the_window_is_not_locked_while_they_type(self, ide_in):
        ide = ide_in()
        ide.type_into(ide.plc)
        got = ide.do("bridge.set_mode", {"mode": "online", "save": True})
        assert got["error_kind"] == "PersonBusy" and ide.project.saves == 0

    def test_a_loop_that_does_not_start_leaves_shared_running_and_says_so(self, ide_in):
        ide = ide_in()
        ide.refuse_runs = True
        ide.do("bridge.set_mode", {"mode": "online"})
        assert ide.beat()["mode"] == "shared" and "did not start" in ide.beat()["mode_problem"]
        assert ide.do("ping")["status"] == "ok"
        ide.refuse_runs = False
        ide.do("bridge.set_mode", {"mode": "online"})
        assert ide.beat()["mode"] == "online"

    def test_a_timer_that_does_not_start_leaves_the_loop_running(self, ide_in):
        def script(ide):
            ide.forms.Timer = None
            ide.turns.append(lambda: ide.send("bridge.set_mode", {"mode": "shared"}))
            ide.turns.append(lambda: seen.append(ide.beat()))
        seen = []
        ide_in("online", script)
        assert seen[0]["mode"] == "online" and "timer" in seen[0]["mode_problem"]
        assert seen[0]["mode_asked"] == "shared"


# --- the server side --------------------------------------------------------

def _install():
    return CodesysInstall(key="t", version="3.5.22", install_dir=Path("C"), exe=Path("CODESYS.exe"),
                          profile=Path("p.profile.xml"), sp=22, patch=1)


def _manager(workdir, **kw):
    return WatcherManager(workdir=workdir, watcher_script=workdir / "watcher.py",
                          install=_install(), **kw)


def _beat(workdir, **fields):
    record = {"pid": os.getpid(), "ts": time.time(), "state": "idle", "mode": "shared",
              "mode_asked": "shared", "person_ts": 0.0}
    record.update(fields)
    (workdir / "watcher.heartbeat").write_text(json.dumps(record), encoding="utf-8")


@pytest.fixture
def attached(tmp_path):
    """A manager with a live CODESYS this server started, in shared mode."""
    mgr = _manager(tmp_path)

    class Proc:
        pid, returncode, killed = os.getpid(), None, False

        def poll(self):
            return self.returncode

        def kill(self):
            Proc.killed = True
    (tmp_path / "watcher.ready").write_text("{}")
    _beat(tmp_path)
    mgr._process = WatcherProcess(install=_install(), workdir=tmp_path, proc=Proc())
    return mgr


class TestTheServerKeepsItsHandsOff:
    async def test_a_silent_shared_codesys_is_reported_and_not_killed(self, attached, tmp_path):
        _beat(tmp_path, ts=time.time() - 500)
        assert attached._process.liveness() == "hung"
        with pytest.raises(wm.WatcherUnresponsive, match="shared mode"):
            await attached.ensure_started()
        assert attached._process.proc.killed is False

    async def test_a_stopped_watcher_is_named(self, attached, tmp_path):
        _beat(tmp_path, state="stopped")
        with pytest.raises(wm.WatcherUnresponsive, match="was stopped"):
            await attached.ensure_started()

    def test_an_unreadable_heartbeat_keeps_the_last_mode(self, attached, tmp_path):
        assert attached._process.may_be_killed is False
        (tmp_path / "watcher.heartbeat").unlink()
        assert attached._process.may_be_killed is False

    def test_the_online_mode_is_as_before(self, attached, tmp_path):
        _beat(tmp_path, mode="online")
        assert attached._process.may_be_killed is True
        (tmp_path / "watcher.heartbeat").write_text(json.dumps({"ts": 1}))   # an older watcher
        assert attached._process.running_mode() == "online"

    async def test_the_server_ends_and_the_window_stays(self, attached, tmp_path):
        proc = attached._process.proc
        await attached.stop(hard_kill_after_s=0.1)
        assert proc.killed is False and not (tmp_path / "STOP").exists()
        await attached.stop(even_if_adopted=True)

    async def test_force_recompile_does_not_close_it(self, attached, tmp_path):
        ctx = ToolContext(ipc=IpcClient(tmp_path), install=_install(), manager=attached)
        got = json.loads(await REGISTRY.get("codesys.build.force_recompile").handler(ctx, {}))
        assert got["error_kind"] == "NotRestartable" and "shared" in got["error"]

    def test_the_dialog_guard_only_answers_what_a_command_raised(self, attached, tmp_path):
        attached.command_in_flight = lambda: True
        now = time.time()
        for fields, acts in (
                ({"state": "idle"}, False),
                ({"state": "held"}, False),
                ({"state": "busy", "op_started_ts": now, "person_ts": now - 9}, True),
                ({"state": "busy", "op_started_ts": now, "person_ts": now + 1}, False),
                ({"state": "busy"}, False),
                ({"state": "idle", "mode": "online"}, True)):
            _beat(tmp_path, **fields)
            assert attached._guard_should_act() is acts, fields
        attached.command_in_flight = None
        _beat(tmp_path)
        assert attached._guard_should_act() is False

    def test_the_guard_asks_again_before_it_clicks(self, monkeypatch):
        import ctypes
        clicked = []
        monkeypatch.setattr(wm.sys, "platform", "win32")
        monkeypatch.setattr(wm, "_dialog_details", lambda pid: [
            {"title": "T", "text": "Save?", "buttons": [{"label": "Yes", "hwnd": 5}]}])
        monkeypatch.setattr(ctypes, "windll", types.SimpleNamespace(user32=types.SimpleNamespace(
            SendMessageW=lambda hwnd, *r: clicked.append(hwnd))), raising=False)
        assert wm.dismiss_dialogs(1, still=lambda: False)[0]["clicked"] is None
        assert clicked == []
        wm.dismiss_dialogs(1, still=lambda: True)
        assert clicked == [5]

    async def test_codesys_is_started_in_the_mode_asked_for(self, tmp_path, monkeypatch):
        seen = {}

        class Proc:
            pid, returncode = os.getpid(), None

            def __init__(self, cmd, env=None, **kw):
                seen.update(env)
                (tmp_path / "watcher.ready").write_text("{}")

            def poll(self):
                return None
        monkeypatch.setenv("MCPTOOLKIT_IDE_MODE", "online")
        monkeypatch.setattr(wm.subprocess, "Popen", Proc)
        mgr = _manager(tmp_path, ide_mode="shared")
        monkeypatch.setattr(mgr, "_stage_scripts", lambda: None)
        await mgr.ensure_started()
        assert seen["MCPTOOLKIT_IDE_MODE"] == "shared"


class FakeIpc:
    timeout_scale = 1.0

    def __init__(self, answers):
        self.answers, self.calls = answers, []

    async def call(self, op, args=None, timeout_s=0):
        self.calls.append((op, args))
        got = self.answers[op]
        got = got(args) if callable(got) else got
        return types.SimpleNamespace(status=got.get("status", "ok"), data=got.get("data", {}),
                                     error=got.get("error"), error_kind=got.get("error_kind"))


def _ctx(mgr, **answers):
    return ToolContext(ipc=FakeIpc({k.replace("_", ".", 1): v for k, v in answers.items()}),
                       install=_install(), manager=mgr)


class TestTheTools:
    async def _call(self, ctx, name, **args):
        return json.loads(await REGISTRY.get("codesys.bridge." + name).handler(ctx, args))

    async def test_nothing_running_is_said_and_the_choice_is_kept(self, tmp_path):
        mgr = _manager(tmp_path)
        got = await self._call(_ctx(mgr), "get_mode")
        assert got["running"] is None and got["asked_for"] == "online"
        ctx = _ctx(mgr)
        got = await self._call(ctx, "set_mode", mode="shared")
        assert got["status"] == "ok" and got["changed"] is False and ctx.ipc.calls == []
        assert mgr.ide_mode == "shared" and got["mode"]["running"] is None

    async def test_the_running_mode_is_what_the_watcher_says(self, attached, tmp_path):
        got = await self._call(_ctx(attached), "get_mode")
        assert got["running"] == "shared" and got["asked_for"] == "online" and "note" in got
        _beat(tmp_path, mode="online", mode_problem="no timer")
        got = await self._call(_ctx(attached), "get_mode")
        assert got["running"] == "online" and got["problem"] == "no timer"
        _beat(tmp_path, mode="online")
        assert (await self._call(_ctx(attached), "get_mode"))["switching_to"] == "shared"

    async def test_a_switch_is_done_when_a_command_was_answered_in_it(self, attached, tmp_path):
        _beat(tmp_path, mode="online", mode_asked="online")

        def accept(args):
            asyncio.get_running_loop().call_later(0.2, lambda: _beat(tmp_path))
            return {"data": {"from": "online", "project": "C:/a.project", "saved": []}}
        ctx = _ctx(attached, bridge_set_mode=accept,
                   bridge_mode={"data": {"running": "shared", "project": "c:\\A.project"}})
        got = await self._call(ctx, "set_mode", mode="shared")
        assert got["status"] == "ok" and got["changed"] is True and "warning" not in got
        assert attached.ide_mode == "shared" and [c[0] for c in ctx.ipc.calls] == [
            "bridge.set_mode", "bridge.mode"]

    async def test_a_refusal_changes_nothing(self, attached):
        attached.ide_mode = "shared"
        ctx = _ctx(attached, bridge_set_mode={"status": "error", "error_kind": "UnsavedChanges",
                                              "error": "no"})
        got = await self._call(ctx, "set_mode", mode="online")
        assert got["error_kind"] == "UnsavedChanges" and attached.ide_mode == "shared"
        assert got["mode"]["running"] == "shared"
        assert ctx.ipc.calls[0][1] == {"mode": "online", "save": False}

    async def test_a_failed_switch_reports_what_runs(self, attached, tmp_path):
        def accept(args):
            _beat(tmp_path, mode_asked="online", mode_problem="it did not start")
            return {"data": {}}
        got = await self._call(_ctx(attached, bridge_set_mode=accept), "set_mode", mode="online")
        assert got["error_kind"] == "SwitchFailed" and got["mode"]["running"] == "shared"
        assert got["mode"]["asked_for"] == "online"

    async def test_no_new_heartbeat_is_not_taken_for_success(self, attached):
        ctx = _ctx(attached, bridge_set_mode={"data": {}})
        got = await ide_mode.switch(ctx, "online", timeout_s=0.3)
        assert got["error_kind"] == "SwitchNotConfirmed" and got["mode"]["running"] == "shared"

    async def test_codesys_ends_in_the_middle(self, attached):
        def die(args):
            type(attached._process.proc).returncode = 1
            return {"data": {"project": "a"}}
        got = await self._call(_ctx(attached, bridge_set_mode=die), "set_mode", mode="online")
        assert got["error_kind"] == "WatcherDied" and attached.ide_mode == "online"

    async def test_an_older_watcher_is_named(self, attached):
        ctx = _ctx(attached, bridge_set_mode={"status": "error", "error_kind": "UnknownOp"})
        got = await self._call(ctx, "set_mode", mode="online")
        assert got["error_kind"] == "NotSupported"

    async def test_headless_has_nothing_to_share(self, tmp_path):
        mgr = _manager(tmp_path, show_ide=False)
        got = await self._call(_ctx(mgr), "set_mode", mode="shared")
        assert got["error_kind"] == "SharedNotPossible" and mgr.ide_mode == "online"

    def test_a_pause_holds_the_switch_and_not_the_question(self, tmp_path):
        pause.set_pause(tmp_path, True)
        assert pause.check(tmp_path, "codesys.bridge.set_mode", {})
        assert pause.check(tmp_path, "codesys.bridge.get_mode", {}) is None

    def test_neither_starts_codesys(self):
        for name in ("get_mode", "set_mode"):
            assert REGISTRY.get("codesys.bridge." + name).needs_watcher is False


class TestTheStartSwitch:
    def test_flag_before_environment_before_default(self, monkeypatch):
        monkeypatch.delenv("MCPTOOLKIT_IDE_MODE", raising=False)
        assert server._resolve_ide_mode(None) == "online"
        monkeypatch.setenv("MCPTOOLKIT_IDE_MODE", "Shared")
        assert server._resolve_ide_mode(None) == "shared"
        assert server._resolve_ide_mode("online") == "online"
        monkeypatch.setenv("MCPTOOLKIT_IDE_MODE", "both")
        assert server._resolve_ide_mode(None) == "online"
        assert server._build_parser().parse_args(["--ide-mode", "shared"]).ide_mode == "shared"

    def test_a_timeout_in_shared_mode_does_not_promise_a_restart(self):
        said = server._timeout_envelope("m", {"heartbeat": {"mode": "shared"}})
        assert "not restarted" in said

"""The exact comparison decides a graphical write.

A write is two commands. The first imports the diagram and holds it: the
program that was there before is set aside, not given up, and the export
of what CODESYS made goes back to the host. The host compares it with
what was sent, and the second command keeps the write or takes it back.
When the second command never comes, the watcher takes the write back
itself.

The watcher side runs here against stand-in objects, the host side
against that watcher, and the two together for every language.
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
import traceback
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import _registry  # noqa: E402
import _shared  # noqa: E402
from handlers import graph_h  # noqa: E402

from mcptoolkit_for_codesys import plcopen  # noqa: E402
from mcptoolkit_for_codesys.ipc import IpcClient, IpcTimeout  # noqa: E402
from mcptoolkit_for_codesys.schemas import Result  # noqa: E402
from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext  # noqa: E402

from .test_safe_diagram_import import (  # noqa: E402, F401
    NEXT, XML, Obj, import_all, names, old_program, world, write,
)

OLD_DECL = "PROGRAM P\nVAR\n\tn : INT;\n\tx : BOOL;\nEND_VAR\n"
UNDER = ["Init_entry", "Run_N", "Meth", "Prop", "Hand"]


def forget():
    graph_h.HELD.clear()
    del graph_h.SETTLED[:]
    del graph_h.NOTES[:]


@pytest.fixture(autouse=True)
def nothing_held(tmp_path, monkeypatch):
    """Every test starts and ends with no held write, and notes them in
    its own folder."""
    monkeypatch.setattr(graph_h, "_held_file", lambda: str(tmp_path / "held.json"))
    forget()
    yield
    forget()


def finish(token="t1", commit=True):
    return graph_h.op_finish_diagram({"token": token, "commit": commit})


def next_command(op="project.save"):
    """What the watcher does before it runs a command."""
    return _registry.run_hooks(_registry.BEFORE, (op, {}))


# ---------------------------------------------------------------------------
# The watcher: hold, keep, take back
# ---------------------------------------------------------------------------
class TestHold:
    def test_a_held_overwrite_has_given_nothing_up(self, world):
        make, _ = world
        old = old_program()
        parent = make(old=old)
        out = write(NEXT, overwrite=True, hold="t1")
        assert out["held"] == "t1" and out["replaced"] is True and out["xml"] == NEXT
        assert out["hold_s"] == graph_h.HOLD_SECONDS
        assert out["checked"]["elements"]["step"] == 2
        assert "written" not in out          # it is not written yet
        # Both are there: the old one whole under its set-aside name.
        assert names(parent) == ["P_mcp_old", "P"]
        assert old.get_name() == "P_mcp_old" and names(old) == UNDER
        assert "remove" not in old.calls
        assert not any("move" in c.calls for c in old.get_children())

    def test_keeping_it_gives_what_a_write_in_one_go_gives(self, world):
        make, _ = world
        make(old=old_program())
        one_go = write(NEXT, overwrite=True)
        parent = make(old=old_program())
        write(NEXT, overwrite=True, hold="t1")
        out = finish()
        assert out == one_go and out["replaced"] is True and out["declaration_kept"] is True
        assert names(parent) == ["P"]
        assert sorted(out["kept"]) == ["Hand", "Meth", "Prop"]
        assert [r["name"] for r in out["removed_with_old_chart"]] == ["Init_entry", "Run_N"]
        assert graph_h.HELD == {} and next_command() == []

    def test_taking_it_back_leaves_the_same_old_object(self, world):
        make, _ = world
        old = old_program()
        parent = make(old=old)
        write(NEXT, overwrite=True, hold="t1")
        out = finish(commit=False)
        assert out == {"taken_back": True, "clean": True, "name": "P",
                       "state": "The old P is in place, unchanged."}
        assert parent.get_children() == [old] and old.get_name() == "P"
        assert names(old) == UNDER and old.textual_declaration.text == OLD_DECL
        assert old.xml == XML and graph_h.HELD == {} and next_command() == []

    def test_a_new_program_is_held_and_kept_or_taken_out(self, world):
        make, _ = world
        parent = make()
        out = write(hold="t1", declaration="PROGRAM P\nVAR\n\tn : INT;\nEND_VAR\n")
        assert out["held"] == "t1" and out["replaced"] is False and names(parent) == ["P"]
        done = finish()
        assert done["written"].endswith("P") and done["replaced"] is False
        assert done["declaration"].startswith("PROGRAM P\nVAR\n\tn : INT;")
        parent = make()
        write(hold="t2")
        assert finish("t2", commit=False) == {
            "taken_back": True, "clean": True, "name": "P",
            "state": "Nothing was added to the project."}
        assert names(parent) == []

    def test_the_declaration_is_only_set_when_the_write_is_kept(self, world):
        make, _ = world
        parent = make()
        write(hold="t1", declaration="PROGRAM P\nVAR\n\tnNew : INT;\nEND_VAR\n")
        assert "nNew" not in parent.get_children()[0].textual_declaration.text
        finish()
        assert "nNew" in parent.get_children()[0].textual_declaration.text

    def test_a_write_that_fails_its_own_checks_is_never_held(self, world):
        make, _ = world
        old = old_program()
        parent = make(lambda p, r, x: import_all(p, r, x, error="E1"), old=old)
        with pytest.raises(RuntimeError) as err:
            write(NEXT, overwrite=True, hold="t1")
        assert "The old P is in place, unchanged." in str(err.value)
        assert graph_h.HELD == {} and parent.get_children() == [old]
        with pytest.raises(RuntimeError) as err:
            finish()
        assert "No write is held under this token" in str(err.value)

    def test_a_token_is_needed_and_used_once(self, world):
        make, _ = world
        parent = make()
        with pytest.raises(RuntimeError) as err:
            graph_h.op_finish_diagram({"commit": True})
        assert "'token' is required" in str(err.value)
        write(hold="t1")
        finish()
        with pytest.raises(RuntimeError):
            finish()
        assert names(parent) == ["P"]

    def test_a_second_write_under_a_token_in_use_is_taken_back(self, world):
        make, _ = world
        parent = make()
        write(hold="t1")
        with pytest.raises(RuntimeError) as err:
            graph_h.op_write_diagram({"name": "Q", "xml": XML.replace('"P"', '"Q"'), "hold": "t1"})
        assert "Another write is held under the token t1. Nothing was added" in str(err.value)
        assert names(parent) == ["P"] and list(graph_h.HELD) == ["t1"]

    def test_the_time_a_write_may_be_held_is_bounded(self, world):
        make, _ = world
        make()
        assert write(hold="a", hold_s=0.01)["hold_s"] == 1.0
        make()
        assert write(hold="b", hold_s=99999)["hold_s"] == 600.0
        make()
        assert write(hold="c", hold_s="soon")["hold_s"] == graph_h.HOLD_SECONDS

    def test_keeping_that_fails_puts_the_old_program_back(self, world):
        make, _ = world
        old = old_program()
        old.get_children()[2].fail.add("move")
        parent = make(old=old)
        write(NEXT, overwrite=True, hold="t1")
        with pytest.raises(RuntimeError) as err:
            finish()
        assert "The old P is in place, unchanged." in str(err.value)
        assert parent.get_children() == [old] and names(old) == UNDER and graph_h.HELD == {}

    def test_taking_back_that_fails_names_both_objects(self, world):
        make, _ = world
        parent = make(lambda p, r, x: import_all(p, r, x, new_fail=("remove",)), old=old_program())
        write(NEXT, overwrite=True, hold="t1")
        out = finish(commit=False)
        assert out["clean"] is False and out["taken_back"] is True
        assert "The old P is in the project as P_mcp_old." in out["state"]
        assert "Delete the new P, then rename P_mcp_old to P." in out["state"]
        assert names(parent) == ["P_mcp_old", "P"]

    def test_an_object_that_already_has_the_set_aside_name_is_said(self, world):
        make, _ = world
        parent = make(old=old_program())
        stray = parent.add(Obj("P_mcp_old"))
        out = write(NEXT, overwrite=True)
        assert names(parent) == ["P_mcp_old", "P"] and stray in parent.get_children()
        assert len(out["warnings"]) == 1
        for needle in ("P_mcp_old is in the project beside P.", "did not put it there",
                       "never finished", "rename or delete it"):
            assert needle in out["warnings"][0]
        # Also for a new program, and through a held write.
        parent = make()
        parent.add(Obj("P_mcp_old"))
        write(hold="t1")
        assert "P_mcp_old is in the project beside P." in finish()["warnings"][0]


# ---------------------------------------------------------------------------
# The watcher: the second command never comes
# ---------------------------------------------------------------------------
class TestTheHostIsGone:
    def test_the_next_command_takes_the_write_back_and_is_told(self, world):
        make, _ = world
        old = old_program()
        parent = make(old=old)
        write(NEXT, overwrite=True, hold="t1")
        said = next_command("project.save")
        assert said == [
            "A write of P was held to be compared with what was sent and was not finished "
            "before the next command came (project.save). It was taken back. The old P is in "
            "place, unchanged."]
        assert parent.get_children() == [old] and old.get_name() == "P" and names(old) == UNDER
        assert graph_h.HELD == {}
        assert next_command("project.save") == []        # said once

    def test_a_new_program_is_taken_out_again(self, world):
        make, _ = world
        parent = make()
        write(hold="t1")
        said = next_command("build.build")
        assert len(said) == 1 and said[0].endswith("Nothing was added to the project.")
        assert names(parent) == []

    def test_a_late_finish_is_told_what_happened(self, world):
        make, _ = world
        parent = make(old=old_program())
        write(NEXT, overwrite=True, hold="t1")
        # Another server sent a command in between.
        assert len(next_command("pou.list")) == 1
        with pytest.raises(RuntimeError) as err:
            finish()
        text = str(err.value)
        assert "was not finished before the next command came (pou.list)" in text
        assert text.endswith("The old P is in place, unchanged. Write it again.")
        assert names(parent) == ["P"]

    def test_the_host_that_is_told_by_finish_is_not_told_twice(self, world):
        make, _ = world
        make()
        write(hold="t1")
        graph_h.take_back_unfinished("in time")
        with pytest.raises(RuntimeError):
            finish()
        assert next_command() == []

    def test_ping_and_the_finish_itself_leave_a_held_write_alone(self, world):
        make, _ = world
        parent = make(old=old_program())
        write(NEXT, overwrite=True, hold="t1")
        assert next_command("ping") == [] and next_command("pou.finish_diagram") == []
        assert names(parent) == ["P_mcp_old", "P"] and list(graph_h.HELD) == ["t1"]
        assert finish()["replaced"] is True

    def test_a_held_write_is_taken_back_when_its_time_is_up(self, world, monkeypatch):
        make, _ = world
        old = old_program()
        parent = make(old=old)
        now = [1000.0]
        monkeypatch.setattr(graph_h.time, "time", lambda: now[0])
        write(NEXT, overwrite=True, hold="t1", hold_s=5)
        now[0] += 4.0
        assert _registry.run_hooks(_registry.IDLE) == []
        assert names(parent) == ["P_mcp_old", "P"]      # still in time
        now[0] += 2.0
        assert _registry.run_hooks(_registry.IDLE) == []
        assert parent.get_children() == [old] and old.get_name() == "P" and graph_h.HELD == {}
        # Nobody was there to tell: the next command is.
        assert next_command("ping") == []
        said = next_command("pou.list")
        assert said == ["A write of P was held to be compared with what was sent and was not "
                        "finished in time. It was taken back. The old P is in place, unchanged."]

    def test_nothing_stays_held_when_the_watcher_stops(self, world):
        make, _ = world
        old = old_program()
        parent = make(old=old)
        write(NEXT, overwrite=True, hold="t1")
        said = _registry.run_hooks(_registry.STOPPING)
        assert len(said) == 1 and "before the watcher stopped" in said[0]
        assert parent.get_children() == [old] and old.get_name() == "P"

    def test_a_take_back_that_fails_is_said_with_both_names(self, world):
        make, _ = world
        parent = make(lambda p, r, x: import_all(p, r, x, new_fail=("remove",)), old=old_program())
        write(NEXT, overwrite=True, hold="t1")
        said = next_command("project.save")
        assert "Delete the new P, then rename P_mcp_old to P." in said[0]
        assert names(parent) == ["P_mcp_old", "P"]

    def test_a_hook_that_raises_does_not_stop_a_command(self):
        seen = []

        def bad(op, args):
            raise IOError("no")
        assert _registry.run_hooks([bad, lambda op, args: ["said"]], ("x", {}), seen.append) == ["said"]
        assert len(seen) == 1 and "bad" in seen[0]

    def test_the_watcher_runs_the_hooks(self):
        # watcher.py only runs inside CODESYS. Its text is what can be checked.
        text = (SCRIPTS / "watcher.py").read_text(encoding="utf-8")
        dispatch = text[text.index("def _dispatch(cmd):"):text.index("# Main loop")]
        assert dispatch.index("_registry.run_hooks(_registry.BEFORE, (op, args, gave_way)") \
            < dispatch.index("data = fn(args)")
        # In a result, in an error, and in the two errors before the handler runs.
        assert dispatch.count('"unfinished_writes"') == 4
        loop = text[text.index("def _loop():"):]
        assert "_registry.run_hooks(_registry.IDLE" in loop
        assert loop.index("_registry.run_hooks(_registry.STOPPING") < loop.index(
            'log_info("watcher exiting cleanly.")')


class TestTheWatcherWasStartedAgain:
    """CODESYS stayed open and the watcher script was run again: it has
    forgotten what it held, the project has not."""

    def restart(self, monkeypatch, parent, open_=True):
        proj = SimpleNamespace(path="C:/p/Line.project")
        graph_h.HELD.clear()
        monkeypatch.setattr(graph_h.h, "find_project_by_path",
                            lambda path: proj if open_ and path == proj.path else None)
        monkeypatch.setattr(graph_h.h, "find_object",
                            lambda p, path, prefer_textual=True: parent)

    def hold(self, monkeypatch, **args):
        proj = SimpleNamespace(path="C:/p/Line.project", export_xml=graph_h.h.resolve_project({}).export_xml)
        monkeypatch.setattr(graph_h.h, "resolve_project", lambda a: proj)
        return write(hold="t1", **args)

    def test_the_held_write_is_noted_on_disk_and_the_note_goes_with_it(self, world, monkeypatch):
        make, state = world
        make(old=old_program())
        self.hold(monkeypatch, xml=NEXT, overwrite=True)
        note = json.loads(Path(graph_h._held_file()).read_text(encoding="utf-8"))
        assert note == {"held": [{"token": "t1", "name": "P", "old_name": "P",
                                  "parked": "P_mcp_old", "parent": "Application",
                                  "project": "C:/p/Line.project"}]}
        finish(commit=False)
        assert not Path(graph_h._held_file()).exists()

    def test_the_old_program_is_put_back(self, world, monkeypatch):
        make, _ = world
        old = old_program()
        parent = make(old=old)
        self.hold(monkeypatch, xml=NEXT, overwrite=True)
        self.restart(monkeypatch, parent)
        said = next_command("pou.list")
        assert said == ["A write of P was held to be compared with what was sent and was not "
                        "finished before the watcher was started again. It was taken back. The "
                        "old P is in place, unchanged."]
        assert parent.get_children() == [old] and old.get_name() == "P" and names(old) == UNDER
        assert not Path(graph_h._held_file()).exists() and next_command("pou.list") == []

    def test_a_new_program_is_named_and_not_deleted_by_its_name_alone(self, world, monkeypatch):
        make, _ = world
        parent = make()
        self.hold(monkeypatch)
        self.restart(monkeypatch, parent)
        said = next_command("pou.list")
        assert len(said) == 1 and "P is in the project and was NOT compared." in said[0]
        assert "delete it if it is not what was meant" in said[0] and names(parent) == ["P"]

    def test_a_project_that_is_no_longer_open_took_the_write_with_it(self, world, monkeypatch):
        make, _ = world
        parent = make(old=old_program())
        self.hold(monkeypatch, xml=NEXT, overwrite=True)
        self.restart(monkeypatch, parent, open_=False)
        assert next_command("pou.list") == [] and not Path(graph_h._held_file()).exists()

    def test_a_note_that_cannot_be_used_is_said(self, world, monkeypatch):
        make, _ = world
        parent = make(old=old_program())
        self.hold(monkeypatch, xml=NEXT, overwrite=True)
        self.restart(monkeypatch, parent)

        def broken(p, path, prefer_textual=True):
            raise IOError("tree gone")
        monkeypatch.setattr(graph_h.h, "find_object", broken)
        said = next_command("pou.list")
        assert len(said) == 1 and "Look in the project for P and P_mcp_old." in said[0]


# ---------------------------------------------------------------------------
# Host and watcher together
# ---------------------------------------------------------------------------
class Watcher:
    """The watcher of scripts/watcher.py over the stand-in project: the
    hooks, then the handler, and an error result when it raises.

    `changed(xml)` is what CODESYS makes of a diagram. `lost` names the
    commands that never arrive, `unanswered` those that run and whose
    answer never arrives."""

    def __init__(self, world, old=None, changed=None, lost=(), unanswered=(), new_fail=()):
        make, _ = world
        changed = changed or (lambda xml: xml)
        self.parent = make(
            lambda p, r, x: import_all(p, r, x, kept=changed(x), new_fail=new_fail), old=old)
        self.lost, self.unanswered = set(lost), set(unanswered)
        self.calls: list[tuple[str, dict]] = []

    async def call(self, op, args=None, timeout_s=None):
        args = dict(args or {})
        self.calls.append((op, args))
        if op in self.lost:
            raise IpcTimeout("No result for op after 120.0s.")
        result = self.run(op, args)
        if op in self.unanswered:
            raise IpcTimeout("No result for op after 120.0s.")
        return result

    def run(self, op, args):
        fn = _registry.find(op)
        if fn is None:
            return Result(id="1", status="error", error="Unknown op: %r" % op, error_kind="UnknownOp")
        gave_way = bool(args.get("_yield"))
        if gave_way:
            # A command that gives way is not run while a write is held.
            args = dict(args)
            del args["_yield"]
            waiting = _registry.run_hooks(_registry.HOLDING, ())
            if waiting:
                return Result(id="1", status="error", error=waiting[0], error_kind="WriteHeld")
        unfinished = _registry.run_hooks(_registry.BEFORE, (op, args, gave_way))
        try:
            data = fn(args)
        except Exception:
            return Result(id="1", status="error", error=traceback.format_exc(),
                          error_kind="HandlerException",
                          data={"unfinished_writes": unfinished} if unfinished else {})
        if unfinished:
            data["unfinished_writes"] = unfinished
        return Result(id="1", status="ok", data=data)

    @property
    def ops(self):
        return [op for op, _ in self.calls]


def tool(name: str, ipc, args: dict) -> dict:
    ctx = ToolContext(ipc=ipc, install=None, manager=None)
    return json.loads(asyncio.run(REGISTRY.get("codesys.pou." + name).handler(ctx, args)))


def other(xml: str) -> str:
    """What CODESYS kept is not what was sent: one name is another. The
    counts of elements and wires are the same."""
    assert "xOut" in xml
    return xml.replace("xOut", "xOth")


LANGUAGES = [
    ("write_ladder", {"rungs": [{"logic": {"and": ["xIn", "NOT xStop"]}, "coils": ["xOut"]}]}),
    ("write_fbd", {"networks": [{"assign": "xOut", "expr": {"block": "AND", "inputs": ["xIn", "xGo"]}}]}),
    ("write_sfc", {"sequence": [{"step": "Init"}, {"transition": "xOut"},
                                {"step": "Run", "actions": [{"qualifier": "N", "code": "n := n + 1;"}]},
                                {"transition": "NOT xOut"}]}),
    ("write_cfc", {"chart": {"blocks": [{"id": "a", "type": "AND"}],
                             "wires": [{"from": "xIn", "to": "a.In1"}, {"from": "xGo", "to": "a.In2"},
                                       {"from": "a", "to": "xOut"}]}}),
]
BY_NAME = [pytest.param(t, a, id=t) for t, a in LANGUAGES]


@pytest.fixture
def no_interfaces(monkeypatch):
    """pou.interface is not what is tested here: the project knows no types."""
    monkeypatch.setattr(graph_h, "op_interface", lambda args: {"types": {}, "unknown": []})


@pytest.mark.usefixtures("no_interfaces")
class TestEveryLanguage:
    @pytest.mark.parametrize("name, args", BY_NAME)
    def test_what_codesys_kept_as_sent_is_written(self, world, name, args):
        for old in (None, old_program()):
            ipc = Watcher(world, old=old)
            out = tool(name, ipc, dict(args, name="P", overwrite=old is not None))
            assert out["status"] == "ok" and out["data"]["same_as_sent"] is True, out
            assert out["data"]["replaced"] is (old is not None) and "warnings" not in out["data"]
            assert "xml" not in out["data"] and "held" not in out["data"]
            assert ipc.ops[-2:] == ["pou.write_diagram", "pou.finish_diagram"]
            assert ipc.calls[-1][1] == {"token": ipc.calls[-2][1]["hold"], "commit": True}
            assert names(ipc.parent) == ["P"] and graph_h.HELD == {}
            if old is not None:
                assert sorted(out["data"]["kept"]) == ["Hand", "Meth", "Prop"]

    @pytest.mark.parametrize("name, args", BY_NAME)
    def test_a_difference_leaves_the_old_program_as_it_was(self, world, name, args):
        old = old_program()
        ipc = Watcher(world, old=old, changed=other)
        out = tool(name, ipc, dict(args, name="P", overwrite=True))
        assert out["status"] == "error" and out["error_kind"] == "DiagramNotKept", out
        assert out["taken_back"] is True and out["differences"], out
        assert out["error"].startswith(
            "CODESYS did not keep the %s as it was sent, so it was not written. %s"
            % ("chart" if name == "write_cfc" else "diagram", out["differences"][0]))
        assert out["error"].endswith(
            "The old P is in place, unchanged. Change what differs and write again, or pass "
            "keep_if_different: true to keep what CODESYS makes of it.")
        assert ipc.calls[-1][1]["commit"] is False
        # The same object, under its name, with everything under it.
        assert ipc.parent.get_children() == [old] and old.get_name() == "P"
        assert names(old) == UNDER and old.xml == XML
        assert old.textual_declaration.text == OLD_DECL and graph_h.HELD == {}

    @pytest.mark.parametrize("name, args", BY_NAME)
    def test_a_difference_adds_no_new_program(self, world, name, args):
        ipc = Watcher(world, changed=other)
        out = tool(name, ipc, dict(args, name="P"))
        assert out["status"] == "error" and out["error_kind"] == "DiagramNotKept", out
        assert "Nothing was added to the project." in out["error"]
        assert names(ipc.parent) == [] and graph_h.HELD == {}

    @pytest.mark.parametrize("name, args", BY_NAME)
    def test_the_caller_may_keep_what_codesys_made(self, world, name, args):
        for old in (None, old_program()):
            ipc = Watcher(world, old=old, changed=other)
            out = tool(name, ipc, dict(args, name="P", overwrite=old is not None,
                                       keep_if_different=True))
            assert out["status"] == "ok" and out["data"]["same_as_sent"] is False, out
            assert out["data"]["warnings"][-1].startswith(
                "CODESYS did not keep the %s exactly as it was sent. It was kept because "
                "keep_if_different was passed. " % ("chart" if name == "write_cfc" else "diagram"))
            assert names(ipc.parent) == ["P"] and "xOth" in ipc.parent.get_children()[0].xml
            # The watcher is not asked to judge: the argument stays on the host.
            assert all("keep_if_different" not in a for _, a in ipc.calls)

    @pytest.mark.parametrize("name, args", BY_NAME)
    def test_the_host_dies_between_the_two_commands(self, world, name, args):
        """The write is held and nobody finishes it. The next command, of
        whoever comes next, finds the old program in place and is told."""
        old = old_program()
        ipc = Watcher(world, old=old, lost={"pou.finish_diagram"})
        out = tool(name, ipc, dict(args, name="P", overwrite=True))
        assert out["status"] == "error" and out["error_kind"] == "DiagramNotFinished", out
        for needle in ("is held in CODESYS", "takes a held write back before its next command",
                       "codesys.pou.read_diagram"):
            assert needle in out["error"], out["error"]
        assert names(ipc.parent) == ["P_mcp_old", "P"]       # held, as the dead host left it
        after = ipc.run("pou.finish_diagram", {"token": "of-another-host", "commit": True})
        assert after.status == "error"                      # leaves the held write alone
        assert names(ipc.parent) == ["P_mcp_old", "P"]
        told = ipc.run("pou.write_diagram", {"name": "Q", "xml": XML.replace('"P"', '"Q"')})
        assert told.status == "ok" and len(told.data["unfinished_writes"]) == 1
        assert told.data["unfinished_writes"][0].endswith("The old P is in place, unchanged.")
        assert ipc.parent.get_children()[0] is old and old.get_name() == "P"
        assert names(ipc.parent) == ["P", "Q"] and names(old) == UNDER and graph_h.HELD == {}

    @pytest.mark.parametrize("name, args", BY_NAME)
    def test_the_hold_runs_and_its_answer_is_lost(self, world, name, args):
        """The host gives up on the first command while CODESYS still runs
        it. The host takes the write back with its next breath."""
        old = old_program()
        ipc = Watcher(world, old=old, unanswered={"pou.write_diagram"})
        with pytest.raises(IpcTimeout):
            tool(name, ipc, dict(args, name="P", overwrite=True))
        assert ipc.ops[-2:] == ["pou.write_diagram", "pou.finish_diagram"]
        assert ipc.calls[-1][1] == {"token": ipc.calls[-2][1]["hold"], "commit": False}
        assert ipc.parent.get_children() == [old] and old.get_name() == "P" and graph_h.HELD == {}


@pytest.mark.usefixtures("no_interfaces")
class TestTheHost:
    ARGS = dict(LANGUAGES[0][1], name="P")

    def test_the_hold_never_arrives(self, world):
        ipc = Watcher(world, old=old_program(), lost={"pou.write_diagram"})
        with pytest.raises(IpcTimeout):
            tool("write_ladder", ipc, dict(self.ARGS, overwrite=True))
        # The take-back is sent all the same: the watcher answers that it holds nothing.
        assert ipc.ops == ["pou.write_diagram", "pou.finish_diagram"]
        assert names(ipc.parent) == ["P"] and graph_h.HELD == {}

    def test_keeping_that_fails_is_passed_on_with_how_the_project_stands(self, world):
        old = old_program()
        old.get_children()[2].fail.add("move")
        ipc = Watcher(world, old=old)
        out = tool("write_ladder", ipc, dict(self.ARGS, overwrite=True))
        assert out["status"] == "error" and "The old P is in place, unchanged." in out["error"]
        assert ipc.parent.get_children() == [old]

    def test_a_take_back_that_is_not_clean_says_what_to_do(self, world):
        ipc = Watcher(world, old=old_program(), changed=other, new_fail=("remove",))
        out = tool("write_ladder", ipc, dict(self.ARGS, overwrite=True))
        assert out["error_kind"] == "DiagramNotKept" and out["taken_back"] is False
        assert "Delete the new P, then rename P_mcp_old to P." in out["error"]
        assert out["error"].endswith("The write could NOT be taken back cleanly: do what the last "
                                     "sentences say before writing again.")
        assert "keep_if_different" not in out["error"]

    def test_the_take_back_is_refused_because_someone_was_faster(self, world):
        """Another server's command came between hold and finish."""
        ipc = Watcher(world, old=old_program(), changed=other)
        real = ipc.run

        def run(op, args):
            if op == "pou.finish_diagram":
                # It fails for a reason of its own. The held write went first.
                assert real("pou.write_diagram", {"name": "Q", "xml": "<pou"}).status == "error"
            return real(op, args)
        ipc.run = run
        out = tool("write_ladder", ipc, dict(self.ARGS, overwrite=True))
        assert out["error_kind"] == "DiagramNotKept" and out["taken_back"] is False
        assert "Traceback" not in out["error"] and "RuntimeError" not in out["error"]
        assert out["error"].endswith(
            "A write of P was held to be compared with what was sent and was not finished "
            "before the next command came (pou.write_diagram). It was taken back. The old P is "
            "in place, unchanged. Write it again. That is what CODESYS answered when it was told "
            "to take the write back. Read the program with codesys.pou.read_diagram to see how "
            "it stands before writing again.")
        assert names(ipc.parent) == ["P"] and ipc.parent.get_children()[0].xml == XML

    @pytest.mark.parametrize("at", ["pou.write_diagram", "pou.finish_diagram"])
    async def test_a_cancelled_call_sends_the_take_back_without_waiting(self, world, at):
        old = old_program()
        ipc = Watcher(world, old=old)
        reached, real = asyncio.Event(), ipc.call

        async def call(op, args=None, timeout_s=None):
            if op == at and not reached.is_set():
                if op == "pou.write_diagram":
                    await real(op, args)             # CODESYS holds it; the answer is on its way
                else:
                    ipc.calls.append((op, dict(args)))  # withdrawn before CODESYS took it
                reached.set()
                await asyncio.sleep(60)
            return await real(op, args, timeout_s)
        ipc.call = call
        ctx = ToolContext(ipc=ipc, install=None, manager=None)
        running = asyncio.ensure_future(REGISTRY.get("codesys.pou.write_ladder").handler(
            ctx, dict(self.ARGS, overwrite=True)))
        await reached.wait()
        assert names(ipc.parent) == ["P_mcp_old", "P"]
        running.cancel()
        with pytest.raises(asyncio.CancelledError):
            await running
        for _ in range(5):
            await asyncio.sleep(0)
        assert ipc.calls[-1] == ("pou.finish_diagram", {
            "token": ipc.calls[0][1]["hold"], "commit": False})
        assert ipc.parent.get_children() == [old] and old.get_name() == "P" and graph_h.HELD == {}

    def test_only_the_first_differences_are_named(self, world, monkeypatch):
        many = ["Difference %d." % i for i in range(1, 9)]
        monkeypatch.setattr(plcopen, "diagram_same", lambda sent, kept: many)
        ipc = Watcher(world)
        out = tool("write_ladder", ipc, self.ARGS)
        assert out["error_kind"] == "DiagramNotKept" and out["difference_count"] == 8
        assert out["differences"] == many[:5]
        assert "Difference 5. And 3 more. Nothing was added" in out["error"]
        assert "Difference 6." not in out["error"]

    def test_a_comparison_that_fails_did_not_show_them_equal(self, world, monkeypatch):
        def broken(sent, kept):
            raise ValueError("bad export")
        monkeypatch.setattr(plcopen, "diagram_same", broken)
        ipc = Watcher(world, old=old_program())
        out = tool("write_ladder", ipc, dict(self.ARGS, overwrite=True))
        assert out["error_kind"] == "DiagramNotKept"
        assert "The comparison failed (ValueError: bad export)." in out["error"]
        assert names(ipc.parent) == ["P"] and ipc.parent.get_children()[0].xml == XML

    def test_a_watcher_from_before_held_writes_is_named(self):
        class Old:
            async def call(self, op, args=None, timeout_s=None):
                return Result(id="1", status="ok", data={"written": "Application/P",
                                                         "replaced": False})
        out = tool("write_ladder", Old(), self.ARGS)
        assert out["status"] == "ok" and out["data"]["same_as_sent"] is None
        assert "older version of the scripts" in out["data"]["warnings"][0]
        # The advice names a tool that exists.
        advice = out["data"]["warnings"][0]
        assert "codesys.shutdown" not in advice and "codesys.build.force_recompile" in advice
        assert REGISTRY.get("codesys.build.force_recompile") is not None

    @pytest.mark.parametrize("name", [t for t, _ in LANGUAGES])
    def test_every_write_tool_takes_keep_if_different_and_says_what_it_does(self, name):
        spec = REGISTRY.get("codesys.pou." + name)
        prop = spec.input_schema["properties"]["keep_if_different"]
        assert prop["type"] == "boolean" and prop["default"] is False
        for needle in ("before the old program is given up", "DiagramNotKept",
                       "`keep_if_different: true`", "an existing program stays as it was"):
            assert needle in spec.description, needle
        assert not re.search("[\u2013\u2014]", spec.description + json.dumps(spec.input_schema))


# ---------------------------------------------------------------------------
# No other command of this server between the two
# ---------------------------------------------------------------------------
class TestTogether:
    async def test_a_command_of_another_task_waits_for_the_block_to_end(self, tmp_path):
        ipc = IpcClient(workdir=tmp_path, poll_interval_s=0.005)
        ran: list[str] = []
        first_seen = asyncio.Event()

        async def watcher():
            # Commands in the order of their file names, as the real one does.
            while True:
                for path in sorted(ipc.commands_dir.glob("*.json")):
                    cmd = json.loads(path.read_text(encoding="utf-8"))
                    path.unlink()
                    ran.append(cmd["op"])
                    if cmd["op"] == "first":
                        first_seen.set()
                        await asyncio.sleep(0.05)     # the other task gets its chance
                    (ipc.results_dir / (cmd["id"] + ".json")).write_text(
                        json.dumps({"id": cmd["id"], "status": "ok", "data": {}}), encoding="utf-8")
                await asyncio.sleep(0.005)

        async def pair():
            async with ipc.together():
                await ipc.call("first", {}, timeout_s=5)
                await asyncio.sleep(0.05)             # the host compares
                await ipc.call("second", {}, timeout_s=5)

        async def outsider():
            await first_seen.wait()
            await ipc.call("outsider", {}, timeout_s=5)

        played = asyncio.ensure_future(watcher())
        try:
            await asyncio.wait_for(asyncio.gather(pair(), outsider()), 10)
        finally:
            played.cancel()
        assert ran == ["first", "second", "outsider"]

    async def test_without_a_block_nothing_waits(self, tmp_path):
        ipc = IpcClient(workdir=tmp_path, poll_interval_s=0.005)
        assert ipc._together_lock is None
        with pytest.raises(IpcTimeout):
            await ipc.call("ping", {}, timeout_s=0.05)
        assert ipc._together_lock is None

    async def test_a_block_inside_a_block_does_not_wait_for_itself(self, tmp_path):
        ipc = IpcClient(workdir=tmp_path, poll_interval_s=0.005)
        async with ipc.together():
            async with ipc.together():
                pass
            assert ipc._together_lock.locked()        # the outer one still holds
        assert not ipc._together_lock.locked()

    async def test_a_block_that_fails_lets_the_others_go_on(self, tmp_path):
        ipc = IpcClient(workdir=tmp_path, poll_interval_s=0.005)
        with pytest.raises(ValueError):
            async with ipc.together():
                raise ValueError("compare failed")
        assert not ipc._together_lock.locked()
        async with ipc.together():
            pass


# ---------------------------------------------------------------------------
# Shared mode: the person uses the window while a write is held
# ---------------------------------------------------------------------------
class Hands:
    """The person, with the marks of the objects they change."""

    def __init__(self, monkeypatch, module):
        self.marks, self.front = {}, None
        self.person = _shared.Person(mark=lambda key: self.marks.get(key, 0),
                                     front=lambda: self.front)
        monkeypatch.setattr(module.h, "person", self.person)

    def use(self, obj, change=True):
        self.front = (0, str(obj.guid).lower())
        self.person.saw_input(True)
        if change:
            self.marks[self.front] = self.marks.get(self.front, 0) + 1


class TestThePersonChangesAHeldProgram:
    @pytest.fixture
    def held(self, world, monkeypatch):
        make, _ = world
        old = old_program()
        old.guid = "old"
        parent = make(old=old)
        hands = Hands(monkeypatch, graph_h)
        write(NEXT, overwrite=True, hold="t1")
        new = [o for o in parent.get_children() if o is not old][0]
        new.guid = "new"
        # The guids of the stand-ins are given late, so watch again.
        graph_h._watch(graph_h.HELD["t1"])
        return parent, old, new, hands

    def test_the_old_one_is_not_given_up(self, held):
        parent, old, _new, hands = held
        hands.use(old)
        with pytest.raises(_registry.Refused) as refused:
            finish()
        assert refused.value.kind == "ChangedByPerson" and "taken back" in str(refused.value)
        assert parent.get_children() == [old] and old.get_name() == "P"

    def test_a_change_of_the_new_one_stays_when_it_is_kept(self, held):
        parent, _old, new, hands = held
        hands.use(new)
        new.textual_declaration.replace("PROGRAM P\nVAR\n\tmine : INT;\nEND_VAR\n")
        out = finish()
        assert "mine" in new.textual_declaration.text and names(parent) == ["P"]
        assert "changed by hand" in " ".join(out["warnings"])

    def test_a_change_of_the_new_one_stays_when_it_is_taken_back(self, held):
        parent, old, new, hands = held
        hands.use(new)
        out = finish(commit=False)
        assert out["clean"] is False and "P_by_hand" in out["state"]
        assert sorted(names(parent)) == ["P", "P_by_hand"]
        assert old.get_name() == "P" and new.get_name() == "P_by_hand"

    def test_it_stays_too_when_the_host_never_came_back(self, held):
        parent, _old, new, hands = held
        hands.use(new)
        assert "P_by_hand" in " ".join(next_command())
        assert new in parent.get_children()

    def test_a_click_that_changes_nothing_is_no_reason(self, held):
        parent, old, new, hands = held
        hands.use(old, change=False)
        hands.use(new, change=False)
        assert "changed by hand" not in json.dumps(finish().get("warnings") or [])
        assert parent.get_children() == [new]

    def test_a_change_from_before_the_write_is_not_counted_again(self, world, monkeypatch):
        make, _ = world
        old = old_program()
        old.guid = "old"
        make(old=old)
        hands = Hands(monkeypatch, graph_h)
        hands.use(old)
        hands.person.look()
        write(NEXT, overwrite=True, hold="t1")
        assert finish()["replaced"] is True
        assert hands.person._watches == []

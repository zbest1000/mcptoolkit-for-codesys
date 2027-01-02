"""What a review of the operator screen tools found: which project and which
application a build writes to, a build that is cancelled or loses an answer,
and the file that is written being the file that was checked."""
from __future__ import annotations

import asyncio
import copy
import json
import os
import re
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from mcptoolkit_for_codesys import ipc as ipc_module
from mcptoolkit_for_codesys import server
from mcptoolkit_for_codesys.file_access import ABSOLUTE_ONLY, FILE_ARGS, WRITES, FileAccess
from mcptoolkit_for_codesys.hmi import rebuild
from mcptoolkit_for_codesys.hmi.helper_st import NOTE
from mcptoolkit_for_codesys.ipc import IpcClient, last_gate
from mcptoolkit_for_codesys.schemas import Result
from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext

from .test_hmi_build import DECLARED, SMALL, Answer, FakeCodesys, run_tool
from .test_hmi_faceplate_rebuild_adopt import TWO, Project, build, station
from .test_hmi_faceplate_rebuild_adopt import TestFaceplateBuild as _Faceplate
from .test_hmi_page_hold import hmi_page_h, old_page, page, pages_of, visu_h, world  # noqa: F401
from .test_hmi_review_fixes import Dies

import _registry  # noqa: E402  (scripts/ is on the path by now)
from handlers import hmi_h  # noqa: E402

DECLARED_FACE = copy.deepcopy(_Faceplate.DECLARED)


def ctx_of(ipc):
    return ToolContext(ipc=ipc, install=None, manager=None)


# --- which project, which application ---------------------------------------

class TestTheProjectThatIsMeant:
    def test_every_tool_names_the_project_the_same_way(self):
        odd = [(s.name, k) for s in REGISTRY.specs()
               for k in (s.input_schema.get("properties") or {}) if k == "project"]
        assert odd == []

    def test_the_build_passes_it_on_with_every_command(self, tmp_path):
        fake = Project(DECLARED, str(tmp_path / "Plant.project"))
        out = run_tool("codesys.hmi.build", {"screen": TWO, "project_path": "C:/B/B.project"}, fake)
        assert out["status"] == "ok", out
        missing = [op for op, args in fake.calls if args.get("project_path") != "C:/B/B.project"
                   and op not in ("visu.info", "hmi.finish_pages")]
        assert missing == []


def second_application(fake, elsewhere=()):
    """The same project, seen from its second application."""
    inner = fake.call

    async def call(op, args, timeout_s=60.0):
        answer = await inner(op, args, timeout_s)
        if op == "hmi.pages_there":
            answer.data.update(home="Device/App2", home_guid="app-2",
                               elsewhere=[{"name": n, "path": "Device/Application/" + n}
                                          for n in elsewhere])
        return answer
    fake.call = call


class TestTheHelperProgramOfAnotherApplication:
    def build_both(self, tmp_path, record=True, **more):
        fake = Project(DECLARED, str(tmp_path / "Plant.project"))
        assert build(fake, SMALL)["status"] == "ok"
        before = copy.deepcopy(fake.program)
        if not record:
            (tmp_path / "Plant.hmi.json").unlink()
        fake.rows, fake.calls, fake.alarms = {}, [], {}
        second_application(fake, ["Main"])
        other = copy.deepcopy(SMALL)
        other["pages"][0]["name"] = "Second"
        return fake, before, build(fake, other, application="App2", **more)

    @pytest.mark.parametrize("mode", ["fail", "keep", "overwrite"])
    def test_it_is_never_replaced(self, tmp_path, mode):
        fake, before, out = self.build_both(tmp_path, on_conflict=mode)
        assert out["error_kind"] == "HandMade", out
        assert out["conflicts"][0]["belongs_to"] == ["Device/Application"]
        assert "`helper`" in out["fix"] and "does not change this" in out["fix"]
        assert fake.program == before and fake.changing() == []

    def test_without_a_record_its_note_is_no_proof(self, tmp_path):
        fake, before, out = self.build_both(tmp_path, record=False)
        assert NOTE in before["declaration"] and out["error_kind"] == "HandMade", out
        assert fake.program == before

    def test_a_name_of_its_own_is_fine(self, tmp_path):
        fake = Project(DECLARED, str(tmp_path / "Plant.project"))
        assert build(fake, SMALL)["status"] == "ok"
        fake.rows, fake.program, fake.helper_name, fake.alarms = {}, None, "PRG_HMI2", {}
        second_application(fake, ["Main"])
        out = build(fake, SMALL, helper="PRG_HMI2")
        assert out["status"] == "ok", out
        record = json.loads((tmp_path / "Plant.hmi.json").read_text(encoding="utf-8"))
        assert record["helper"]["name"] == "PRG_HMI"
        assert record["others"]["Device/App2"]["helper"]["name"] == "PRG_HMI2"


class TestTheStartPageOfAnApplication:
    def settings(self, world, monkeypatch, **args):
        kept = {}
        monkeypatch.setattr(hmi_h, "_manager", lambda p, a: NS())
        monkeypatch.setattr(hmi_h, "_clients", lambda m: {"web": None, "target": None})
        monkeypatch.setattr(hmi_h, "_Modify", lambda m: NS(
            __enter__=None, ViewSettings=None))

        class Modify:
            def __init__(self, manager):
                pass

            def __enter__(self):
                return NS(ViewSettings=None)

            def __exit__(self, *exc):
                return False
        monkeypatch.setattr(hmi_h, "_Modify", Modify)
        monkeypatch.setattr(hmi_h, "_apply_settings",
                            lambda view, keys, wanted, part: kept.update(wanted) or dict(wanted))
        monkeypatch.setattr(hmi_h, "op_visu_settings", lambda a: {"manager": dict(kept)})
        hmi_h.op_visu_set_settings(args)
        return kept

    def test_a_page_of_that_name_elsewhere_is_not_in_the_way(self, world, monkeypatch):
        old_page(world, "Main", "a")
        old_page(world, "Main", "b", under=world["other"])
        assert self.settings(world, monkeypatch, application="Panel2",
                             start_visu="Main") == {"start_visu": "Main"}

    def test_a_page_that_is_nowhere_is_still_refused(self, world, monkeypatch):
        with pytest.raises(RuntimeError, match="No visualization named"):
            self.settings(world, monkeypatch, start_visu="Gone")

    def test_the_pictures_are_taken_by_path(self, tmp_path):
        fake = Project(DECLARED, str(tmp_path / "Plant.project"))
        inner, shots = fake.call, []

        async def call(op, args, timeout_s=60.0):
            if op == "visu.screenshot":
                shots.append(args["visu"])
            answer = await inner(op, args, timeout_s)
            if op == "hmi.pages_there":
                for row in answer.data["pages"]:
                    row["path"] = "Device/Application/" + row["name"]
            return answer
        fake.call = call
        out = build(fake, render_dir=str(tmp_path))
        assert out["status"] == "ok" and shots == ["Device/Application/Main"]


# --- a change of the page's settings alone -----------------------------------

class TestAChangeOfASettingAlone:
    def test_another_faceplate_type_is_built(self, tmp_path):
        declared = copy.deepcopy(DECLARED_FACE)
        declared["FB_Motor"] = copy.deepcopy(declared["FB_Pump"])
        fake = Project(declared, str(tmp_path / "Plant.project"))
        fake.task_calls = ["PRG_Station"]
        assert build(fake, station())["status"] == "ok"
        fake.calls = []
        for row in declared["PRG_Station"]:
            if row["type"] == "FB_Pump":
                row["type"] = "FB_Motor"
        other = json.loads(json.dumps(station()).replace('"FB_Pump"', '"FB_Motor"'))
        out = build(fake, other)
        assert out["status"] == "ok", out
        sent = [p for call in fake.sent() for p in call["pages"]]
        assert [p["name"] for p in sent] == ["Pump_Confirm", "Pump"]
        assert all(": FB_Motor;" in p["interface"] for p in sent)
        # And nothing is left to do after it.
        fake.calls = []
        assert build(fake, other)["status"] == "ok" and fake.sent() == []

    def test_an_older_record_does_not_say_and_counts_as_different(self):
        now = {"width": 1, "height": 2, "usage": "page", "background": "#FFF", "interface": None}
        assert rebuild.same_settings(dict(now), now)
        for key in now:
            assert not rebuild.same_settings({k: v for k, v in now.items() if k != key}, now)
        assert not rebuild.same_settings(dict(now, background="#000"), now)

    def test_an_interface_codesys_did_not_keep_is_a_difference(self, tmp_path):
        fake = Project(copy.deepcopy(DECLARED_FACE), str(tmp_path / "Plant.project"))
        fake.task_calls = ["PRG_Station"]
        inner = fake.call

        async def call(op, args, timeout_s=60.0):
            answer = await inner(op, args, timeout_s)
            if op == "hmi.put_pages":
                for row in answer.data["pages"]:
                    row["page"]["interface"] = "VAR_IN_OUT\n\tinst : FB_Old;\nEND_VAR"
            return answer
        fake.call = call
        out = build(fake, station())
        assert out["error_kind"] == "ReadBackDiffers" and "interface" in json.dumps(out["differences"])


# --- a build that is cancelled, or whose answer is lost -----------------------

class Slow(FakeCodesys):
    """Gets to `at` and does not answer. `done` says whether the command
    was carried out by then."""

    def __init__(self, at, done=True):
        FakeCodesys.__init__(self, DECLARED)
        self.start = "Visu_Mine"
        self.at, self.done, self.reached = at, done, asyncio.Event()
        self.ended = {}

    async def call(self, op, args, timeout_s=60.0):
        if op == "hmi.finish_pages" and args.get("if_held") and args["token"] in self.ended:
            self.calls.append((op, dict(args)))
            return Answer({"action": self.ended[args["token"]], "held": False})
        here = op == self.at and not self.reached.is_set()
        if here and not self.done:
            self.reached.set()
            await asyncio.sleep(60)
        answer = await FakeCodesys.call(self, op, args, timeout_s)
        if op == "hmi.finish_pages":
            self.ended[args["token"]] = args["action"]
        if here:
            self.reached.set()
            await asyncio.sleep(60)
        return answer


def cancelled(fake):
    async def go():
        task = asyncio.create_task(REGISTRY.get("codesys.hmi.build").handler(
            ctx_of(fake), {"screen": SMALL}))
        await asyncio.wait_for(fake.reached.wait(), 20)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.1)
    asyncio.run(go())


class TestACancelledBuild:
    @pytest.mark.parametrize("done", [True, False])
    @pytest.mark.parametrize("at", ["pou.create", "task.add_call", "hmi.put_pages", "alarm.write",
                                    "visu.set_settings", "build.build"])
    def test_it_is_taken_back(self, at, done):
        fake = Slow(at, done)
        before = fake.state()
        if at == "pou.create":
            # Nothing has been held yet, and the program is not there.
            cancelled(fake)
        else:
            cancelled(fake)
            if at != "task.add_call":
                assert fake.finished == "take_back"
        assert fake.state() == before

    def test_when_the_pages_were_kept_everything_stays(self):
        fake = Slow("hmi.finish_pages", done=True)
        cancelled(fake)
        assert list(fake.ended.values()) == ["keep"]
        assert fake.program is not None and "PRG_HMI" in fake.task_calls and fake.alarms

    def test_when_the_word_to_keep_did_not_arrive_it_is_taken_back(self):
        fake = Slow("hmi.finish_pages", done=False)
        before = fake.state()
        cancelled(fake)
        assert list(fake.ended.values()) == ["take_back"] and fake.state() == before


class TestALostAnswer:
    def test_pages_that_may_be_held_are_taken_back_by_the_token_of_the_host(self):
        fake = Dies(DECLARED, "hmi.put_pages")
        before = fake.state()
        out = run_tool("codesys.hmi.build", {"screen": TWO}, fake)
        assert out["error_kind"] == "BuildInterrupted" and fake.state() == before
        ended = [a for op, a in fake.calls if op == "hmi.finish_pages"]
        assert len(ended) == 1 and ended[0]["action"] == "take_back" and ended[0]["if_held"]
        assert len(ended[0]["token"]) == 32

    def test_when_that_gets_no_answer_either_the_result_says_how_long(self):
        out = run_tool("codesys.hmi.build", {"screen": TWO},
                       Dies(DECLARED, "hmi.put_pages", back=False))
        assert "at most 50 minutes" in out["error"] and "The build was taken back." not in out["error"]
        assert "it may have been made" in " ".join(out["left_in_place"])

    def test_the_answer_to_keep_is_lost(self):
        class Kept(Dies):
            async def call(self, op, args, timeout_s=60.0):
                if op == "hmi.finish_pages" and args.get("if_held"):
                    return Answer({"action": "keep", "held": False})
                return await Dies.call(self, op, args, timeout_s)
        fake = Kept(DECLARED, "hmi.finish_pages")
        out = run_tool("codesys.hmi.build", {"screen": SMALL}, fake)
        assert out["built"] is True and "kept" in out["error"]
        assert fake.program is not None and "PRG_HMI" in fake.task_calls


class TestTheTokenOfTheHost:
    def test_it_is_taken_and_told_how_it_ended(self, world):
        ask = {"token": "t1", "action": "take_back", "if_held": True}
        assert hmi_page_h.op_finish_pages(dict(ask, token="never"))["action"] is None
        out = hmi_page_h.op_put_pages({"pages": [page("Main", "a")], "token": "t1"})
        assert out["token"] == "t1"
        hmi_page_h.op_finish_pages({"token": "t1", "action": "keep"})
        assert hmi_page_h.op_finish_pages(ask) == {
            "token": "t1", "action": "keep", "held": False,
            "state": "No pages are held under this token."}
        assert pages_of(world["app"]) == [("Main", ["a"])]

    def test_a_hold_that_ran_out_is_told_too(self, world):
        hmi_page_h.op_put_pages({"pages": [page("Main", "a")], "token": "t2", "hold_s": 60})
        world["now"][0] += 61
        hmi_page_h.when_idle()
        got = hmi_page_h.op_finish_pages({"token": "t2", "action": "take_back", "if_held": True})
        assert got["action"] == "take_back" and got["held"] is False


class TestNothingComesBetween:
    def order(self, tmp_path, cancel=False):
        ipc = IpcClient(tmp_path / "w", poll_interval_s=0.01)
        fake, order = FakeCodesys(DECLARED), []

        async def watcher():
            while True:
                for p in sorted(ipc.commands_dir.glob("*.json")):
                    cmd = json.loads(p.read_text(encoding="utf-8"))
                    p.unlink()
                    order.append(cmd["op"])
                    if cancel and cmd["op"] == "build.build":
                        building.cancel()
                        await asyncio.sleep(0.05)
                    await asyncio.sleep(0.02)
                    got = Answer({}) if cmd["op"] == "project.save" \
                        else await fake.call(cmd["op"], cmd["args"])
                    (ipc.results_dir / (cmd["id"] + ".json")).write_text(Result(
                        id=cmd["id"], status=got.status, data=got.data or {},
                        error=got.error).model_dump_json(), encoding="utf-8")
                await asyncio.sleep(0.01)

        async def go():
            nonlocal building
            serving = asyncio.create_task(watcher())
            building = asyncio.create_task(REGISTRY.get("codesys.hmi.build").handler(
                ctx_of(ipc), {"screen": SMALL}))
            while "hmi.put_pages" not in order:
                await asyncio.sleep(0.005)
            await ipc.call("project.save", {}, timeout_s=30)
            if not cancel:
                await building
            serving.cancel()
        building = None
        asyncio.run(go())
        return order

    def test_a_save_waits_for_the_end_of_the_build(self, tmp_path):
        order = self.order(tmp_path)
        assert order.index("project.save") > order.index("hmi.finish_pages")

    def test_a_save_waits_until_a_cancelled_build_was_taken_back(self, tmp_path):
        order = self.order(tmp_path, cancel=True)
        assert order[-1] == "project.save" and "hmi.finish_pages" in order
        assert "pou.delete" in order


# --- files --------------------------------------------------------------------

@pytest.mark.skipif(os.name != "nt", reason="the trick needs a variable with separators in a path")
class TestTheFileThatIsCheckedIsTheFileThatIsWritten:
    def test_a_variable_does_not_lead_past_the_check(self, tmp_path, monkeypatch):
        monkeypatch.setenv("HP", "\\Users\\bob")
        store, free = tmp_path / "work" / "review", tmp_path / "Users" / "work" / "review"
        store.mkdir(parents=True)
        free.mkdir(parents=True)
        access = FileAccess(protected=[str(store)])
        args = {"action": "svg", "symbol": "tee",
                "path": str(tmp_path) + "\\%HP%\\..\\work\\review\\x.svg"}
        given = access.resolved("codesys.hmi.symbols", args)
        assert access.check("codesys.hmi.symbols", given) is None
        run_tool("codesys.hmi.symbols", given)
        assert (free / "x.svg").exists() and not (store / "x.svg").exists()


class TestResolvedPaths:
    @pytest.mark.parametrize("tool", sorted(FILE_ARGS))
    def test_every_file_argument_is_written_out(self, tool, tmp_path, monkeypatch):
        monkeypatch.setenv("MCPTEST_PART", "part")
        raw = os.path.join(str(tmp_path), "$MCPTEST_PART", "..", "x")
        for arg in FILE_ARGS[tool]:
            full = os.path.join(str(tmp_path), "x")
            assert FileAccess().resolved(tool, {arg: raw, "other": raw}) == {arg: full, "other": raw}
            assert FileAccess().resolved(tool, {arg: [raw]}) == {arg: [full]}

    def test_a_relative_path_is_made_absolute_or_left_to_be_refused(self):
        for tool in WRITES:
            arg = FILE_ARGS[tool][0]
            got = FileAccess().resolved(tool, {arg: "x.y"})[arg]
            assert got == ("x.y" if tool in ABSOLUTE_ONLY else os.path.abspath("x.y")), tool

    def test_the_server_hands_on_what_it_checked(self):
        text = open(server.__file__, encoding="utf-8").read()
        call = text[text.index("async def call_one"):]
        first = call.index("arguments = access.resolved(spec.name, arguments)")
        assert first < call.index("access.check(spec.name, arguments)") < call.index("spec.handler(")
        # The record of a build is held to the same rules.
        assert "ctx.file_access = access" in text

    def test_the_record_of_a_build_is_held_to_the_rules(self, tmp_path):
        fake = Project(DECLARED, str(tmp_path / "Plant.project"))
        ctx = ctx_of(fake)
        ctx.file_access = FileAccess(protected=[str(tmp_path)])
        out = json.loads(asyncio.run(REGISTRY.get("codesys.hmi.build").handler(ctx, {"screen": TWO})))
        assert out["error_kind"] == "FileAccessDenied" and fake.changing() == []


# --- the pause, when a tool reads before it writes ---------------------------

class TestThePauseBetweenTheReadAndTheWrite:
    def client(self, tmp_path, state):
        class Sent(IpcClient):
            sent = []

            def _write_command(self, cmd):
                self.sent.append(cmd.op)
                if cmd.op == "pou.read_diagram":
                    state["paused"] = True

            async def _await_result(self, cmd_id, timeout_s):
                return Result(id=cmd_id, status="ok", data={})
        Sent.sent = []
        return Sent(tmp_path)

    def test_the_write_is_not_sent(self, tmp_path):
        state = {"paused": False}
        ipc = self.client(tmp_path, state)
        no = json.dumps({"error": "paused", "error_kind": "PausedByUser"})

        async def go():
            with last_gate(lambda: no if state["paused"] else None) as gate:
                await ipc.call("pou.read_diagram", {})
                got = await ipc.call("pou.write_diagram", {})
                return got, gate
        got, gate = asyncio.run(go())
        assert ipc.sent == ["pou.read_diagram"]
        assert got.error_kind == "PausedByUser" and gate.refusal == no

    def test_a_call_that_was_refused_stays_refused_when_the_pause_ends(self, tmp_path):
        answers = [json.dumps({"error": "paused", "error_kind": "PausedByUser"}), None, None]
        ipc = self.client(tmp_path, {})

        async def go():
            with last_gate(lambda: answers.pop(0)):
                await ipc.call("visu.info", {})
                return await ipc.call("hmi.put_pages", {})
        assert asyncio.run(go()).error_kind == "PausedByUser" and ipc.sent == []

    def test_the_second_half_of_a_write_passes(self, tmp_path):
        state = {"paused": False}
        ipc = self.client(tmp_path, state)

        async def go():
            with last_gate(lambda: "{}" if state["paused"] else None):
                await ipc.call("visu.info", {})
                await ipc.call("hmi.put_pages", {})
                state["paused"] = True
                return await ipc.call("hmi.finish_pages", {})
        assert asyncio.run(go()).status == "ok"

    def test_only_ops_that_exist_and_read_are_on_the_list(self):
        folder = Path(hmi_h.__file__).parent
        known = set(re.findall(r'@_registry\.handler\("([^"]+)"', "".join(
            p.read_text(encoding="utf-8")
            for p in list(folder.glob("*_h.py")) + [folder.parent / "watcher.py"])))
        assert ipc_module.READ_OPS <= known
        words = ("write", "set", "put", "create", "delete", "add", "remove", "finish", "save")
        assert [op for op in ipc_module.READ_OPS
                if op.split(".")[1].split("_")[0] in words] == []


# --- what a later edit could drop without a word -------------------------------

class TestTheWiring:
    def test_the_hooks_of_held_pages_are_registered(self):
        assert hmi_page_h.before_command in _registry.BEFORE
        assert hmi_page_h.when_idle in _registry.IDLE
        assert hmi_page_h.when_stopping in _registry.STOPPING
        assert hmi_page_h.holding in _registry.HOLDING

    def test_an_interruption_after_the_pages_were_kept_takes_nothing_back(self):
        class Later(FakeCodesys):
            async def call(self, op, args, timeout_s=60.0):
                if op == "hmi.pages_there" and self.finished:
                    raise TimeoutError("no answer")
                return await FakeCodesys.call(self, op, args, timeout_s)
        fake = Later(DECLARED)
        out = run_tool("codesys.hmi.build", {"screen": SMALL, "render_dir": "x"}, fake)
        assert out["error_kind"] == "BuildInterrupted" and out["built"] is True
        assert fake.finished == "keep" and fake.program is not None

    def test_a_changed_page_is_modified_in_one_bracket(self, monkeypatch):
        steps = []
        visu = NS(begin_modify=lambda: steps.append("begin"), end_modify=lambda: steps.append("end"),
                  visual_element_list=NS(remove_id=lambda i: steps.append(i)))
        monkeypatch.setattr(visu_h, "_find_element", lambda v, name: NS(id=7))
        monkeypatch.setattr(visu_h, "_add", lambda *a: steps.append("add"))
        hmi_page_h._update(None, visu, {"remove": ["a"], "add": [{"name": "b"}]})
        assert steps == ["begin", 7, "end", "add"]
        visu.visual_element_list = NS(remove_id=lambda i: 1 / 0)
        steps[:] = []
        with pytest.raises(ZeroDivisionError):
            hmi_page_h._update(None, visu, {"remove": ["a"]})
        assert steps == ["begin", "end"]


class TestNamesOnAPage:
    @pytest.fixture
    def els(self, monkeypatch):
        els = [NS(id=1, n="a"), NS(id=2, n="b"), NS(id=3, n="c")]
        visu = NS(begin_modify=lambda: None, end_modify=lambda: None, visual_element_list=None)
        for name, value in {
                "_elements": lambda v: els, "_read": lambda e, p: e.n, "_driver": lambda: None,
                "_check_specs": lambda s, a: None, "_find_visu": lambda p, n: visu,
                "_find_element": lambda v, r: [e for e in els if r in (e.id, e.n)][0],
                "_apply": lambda p, v, e, s: setattr(e, "n", s.get("name", e.n)),
                "_row": lambda e, d: {"id": e.id, "name": e.n}}.items():
            monkeypatch.setattr(visu_h, name, value)
        monkeypatch.setattr(visu_h.h, "resolve_project", lambda a: None)
        monkeypatch.setattr(visu_h.h, "tree_path", lambda v: "V")
        return els

    def rename(self, *pairs):
        visu_h.op_set_properties({"visu": "V", "elements": [
            dict({"element": i}, **({"name": n} if n else {})) for i, n in pairs]})

    def test_two_elements_cannot_get_one_name_in_one_call(self, els):
        with pytest.raises(RuntimeError, match="Nothing was changed.*'X' is already used"):
            self.rename((1, "X"), (2, "X"))
        assert [e.n for e in els] == ["a", "b", "c"]

    def test_two_elements_can_swap_their_names(self, els):
        self.rename((1, "b"), (2, "a"))
        assert [e.n for e in els] == ["b", "a", "c"]

    def test_the_name_of_an_element_that_keeps_it_is_taken(self, els):
        with pytest.raises(RuntimeError, match="already used by element 3"):
            self.rename((1, "c"), (3, None))

    def test_adding_asks_too(self, els):
        with pytest.raises(RuntimeError, match="already used by element 1"):
            visu_h._add(None, None, [{"name": "a"}])


class TestTheRowOfAnElement:
    @pytest.mark.parametrize("value, kept", [(0, 0), (1, None), (2, 2), (None, None)])
    def test_where_its_text_stands(self, monkeypatch, value, kept):
        path = visu_h.h.VISU_SHORT["v_align"][0]
        monkeypatch.setattr(visu_h, "_read", lambda el, p: value if p == path else None)
        for name in ("_kind_of", "_points", "_radius", "_access", "_action_kinds"):
            monkeypatch.setattr(visu_h, name, lambda el: None)
        assert visu_h._row(NS(id=4), True).get("v_align") == kept


class TestThePersonUsesTheWindowDuringABuild:
    def run(self, answers):
        class Shared(FakeCodesys):
            async def call(self, op, args, timeout_s=60.0):
                answer = await FakeCodesys.call(self, op, args, timeout_s)
                if op == "hmi.finish_pages" and args["action"] in answers:
                    got = answers[args["action"]]
                    answer.data = dict(answer.data or {}, **got.get("data", {}))
                    answer.status, answer.error = got.get("status", "ok"), got.get("error")
                return answer
        return run_tool("codesys.hmi.build", {"screen": SMALL}, Shared(DECLARED))

    def test_a_change_of_a_new_page_is_told(self):
        out = self.run({"keep": {"data": {"changed_by_person": ["Main"]}}})
        assert "Main was changed by hand" in " ".join(out["data"]["warnings"])

    def test_a_page_that_was_left_for_them_is_told(self):
        out = self.run({"keep": {"status": "error", "error": "Main was changed by hand"},
                        "take_back": {"data": {"kept_by_hand": ["Main_by_hand"]}}})
        assert out["status"] == "error" and "changed by hand" in out["error"]
        assert "Main_by_hand" in " ".join(out["left_in_place"])

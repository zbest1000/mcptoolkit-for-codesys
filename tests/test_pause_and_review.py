"""Pause and review.

Pause: while the person has paused the server, every tool that is not in
the registry's read-only table is refused, with a reason, and the reading
tools work. The state is a file in the workdir, it survives a restart, and
no tool can end a pause.

Review: a baseline of the project, the objects that differ from it with
their text or diagram before and after, accept and revert tied to what was
shown, an undo for a revert, and a journal.

The watcher side (scripts/handlers/review_h.py and graph_h.py) runs here on
stand-in objects, and the host side against that watcher.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import _codesys_helpers as h  # noqa: E402
from handlers import graph_h, review_h  # noqa: E402

from mcptoolkit_for_codesys import pause, plcopen, review, server  # noqa: E402
from mcptoolkit_for_codesys.file_access import WRITES, FileAccess  # noqa: E402
from mcptoolkit_for_codesys.review import Review, ReviewError  # noqa: E402
from mcptoolkit_for_codesys.schemas import Result  # noqa: E402
from mcptoolkit_for_codesys.tools import _READ_ONLY, REGISTRY, ToolContext  # noqa: E402
from mcptoolkit_for_codesys.tools.batch import BATCH_TOOL  # noqa: E402

from .test_held_diagram_writes import Watcher  # noqa: E402
from .test_safe_diagram_import import Obj, Text, world  # noqa: E402, F401
from .test_server_startup import _Server  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "diagrams"
PACKAGE = Path(pause.__file__).resolve().parent


def run(coro):
    return asyncio.run(coro)


# ===========================================================================
# Pause
# ===========================================================================
class TestPauseState:
    def test_no_file_is_not_paused(self, tmp_path):
        state = pause.read(tmp_path)
        assert state.held is False and state.problem == ""

    def test_on_and_off_and_what_was_written_with_it(self, tmp_path):
        pause.set_pause(tmp_path, True, note="I am reading the diff", by="command line")
        state = pause.read(tmp_path)
        assert state.held is True and state.note == "I am reading the diff"
        assert state.by == "command line" and re.match(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d", state.since)
        pause.set_pause(tmp_path, False)
        assert pause.read(tmp_path).held is False

    def test_it_is_a_file_in_the_workdir_so_it_survives_a_restart(self, tmp_path):
        pause.set_pause(tmp_path, True)
        assert (tmp_path / "pause.json").is_file()
        # Nothing but the file is asked: a new process reads the same state.
        code = ("import sys; from mcptoolkit_for_codesys import pause; "
                "print(pause.read(sys.argv[1]).held)")
        out = subprocess.run([sys.executable, "-c", code, str(tmp_path)],
                             capture_output=True, text=True, check=True)
        assert out.stdout.strip() == "True"

    @pytest.mark.parametrize("content", [
        "", "not json", "[]", "{}", '{"held": "no"}', '{"held": 0}', '{"held": null}'])
    def test_a_file_that_does_not_say_is_a_pause(self, tmp_path, content):
        (tmp_path / "pause.json").write_text(content, encoding="utf-8")
        state = pause.read(tmp_path)
        assert state.held is True and "pause.json" in state.problem

    def test_a_file_that_cannot_be_read_is_a_pause(self, tmp_path):
        (tmp_path / "pause.json").mkdir()       # reading a folder fails on every system
        state = pause.read(tmp_path)
        assert state.held is True and state.problem

    def test_a_write_that_fails_leaves_the_old_state(self, tmp_path, monkeypatch):
        pause.set_pause(tmp_path, True, note="first")

        def no_replace(a, b):
            raise OSError("disk full")
        monkeypatch.setattr(pause.os, "replace", no_replace)
        with pytest.raises(OSError):
            pause.set_pause(tmp_path, False)
        monkeypatch.undo()
        state = pause.read(tmp_path)
        assert state.held is True and state.note == "first"
        assert [p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")] == []

    def test_pause_and_resume_are_in_the_journal(self, tmp_path):
        pause.set_pause(tmp_path, True, note="lunch", by="command line")
        pause.set_pause(tmp_path, False, by="command line")
        rows = review.journal_read(tmp_path)
        assert [(r["action"], r["who"], r["via"]) for r in rows] == [
            ("pause", "person", "command line"), ("resume", "person", "command line")]
        assert rows[0]["note"] == "lunch"


class TestTheGate:
    """Held is everything the registry does not list as read-only."""

    @pytest.mark.parametrize("name", sorted(s.name for s in REGISTRY.specs()))
    def test_every_tool_is_read_only_or_held(self, tmp_path, name):
        pause.set_pause(tmp_path, True, note="hold on")
        answer = pause.check(tmp_path, name, {"target": "PLC_PRG"})
        if name in _READ_ONLY:
            assert answer is None
        else:
            envelope = json.loads(answer)
            assert envelope["status"] == "error" and envelope["error_kind"] == "PausedByUser"
            assert envelope["tool"] == name and envelope["note"] == "hold on"

    def test_a_tool_nobody_classified_is_held(self, tmp_path):
        """A new tool is not in the read-only table until someone puts it
        there. Until then a pause holds it: there is no list of held tools
        that could miss it."""
        pause.set_pause(tmp_path, True)
        assert pause.holds("codesys.something.new") is True
        assert "PausedByUser" in pause.check(tmp_path, "codesys.something.new", {})

    def test_the_gate_has_no_list_of_its_own(self):
        source = (PACKAGE / "pause.py").read_text(encoding="utf-8")
        assert not re.findall(r"[\"']codesys\.[a-z_]+\.[a-z_]+[\"']", source)
        assert "_READ_ONLY" in source

    def test_nothing_is_held_without_a_pause(self, tmp_path):
        assert pause.check(tmp_path, "codesys.pou.set_text", {}) is None
        pause.set_pause(tmp_path, True)
        pause.set_pause(tmp_path, False)
        assert pause.check(tmp_path, "codesys.pou.set_text", {}) is None

    def test_the_refusal_says_why_since_when_and_what_to_do(self, tmp_path):
        pause.set_pause(tmp_path, True, note="checking the pump logic")
        envelope = json.loads(pause.check(tmp_path, "codesys.pou.set_text", {}))
        text = envelope["error"]
        assert "codesys.pou.set_text was not run" in text
        assert "checking the pump logic" in text and envelope["since"] in text
        assert "only read still work" in text and "Do not try again in a loop" in text
        assert "Only the user can end the pause" in text
        assert envelope["paused"] is True

    def test_an_unreadable_state_holds_and_says_so(self, tmp_path):
        (tmp_path / "pause.json").write_text("{", encoding="utf-8")
        envelope = json.loads(pause.check(tmp_path, "codesys.project.save", {}))
        assert envelope["error_kind"] == "PausedByUser"
        assert "cannot be read" in envelope["error"] and "pause off" in envelope["error"]
        assert pause.check(tmp_path, "codesys.pou.get_text", {}) is None

    def test_a_refused_call_is_written_down_without_its_arguments(self, tmp_path):
        pause.set_pause(tmp_path, True)
        pause.check(tmp_path, "codesys.project.open",
                    {"path": "C:/p/a.project", "password": "hunter2"})
        row = review.journal_read(tmp_path)[-1]
        assert row["who"] == "assistant" and row["tool"] == "codesys.project.open"
        assert row["result"] == "refused: paused" and row["about"] == {"path": "C:/p/a.project"}
        assert "hunter2" not in (tmp_path / "review" / "journal.jsonl").read_text(encoding="utf-8")

    def test_a_reading_tool_does_not_even_look(self, tmp_path, monkeypatch):
        monkeypatch.setattr(pause, "read", lambda workdir: pytest.fail("read"))
        assert pause.check(tmp_path, "codesys.pou.get_text", {}) is None


class TestNoToolEndsAPause:
    def test_no_tool_module_touches_the_pause_or_decides_a_review(self):
        """The functions that end a pause, accept, revert and undo are for
        the person. No tool module calls them."""
        for path in sorted((PACKAGE / "tools").glob("*.py")):
            source = path.read_text(encoding="utf-8")
            for word in ("set_pause", "pause_file", "PAUSE_FILE", ".accept(", ".accept_all(",
                         ".revert(", ".undo(", "new_baseline", "journal_append", "Store("):
                assert word not in source, "%s uses %s" % (path.name, word)

    def test_the_review_tools_only_read(self):
        names = {s.name for s in REGISTRY.specs() if s.name.startswith("codesys.review.")}
        assert names == {"codesys.review.changes", "codesys.review.status"}
        assert names <= _READ_ONLY

    def test_no_watcher_command_writes_the_pause(self):
        for path in sorted((SCRIPTS / "handlers").glob("*.py")) + [SCRIPTS / "watcher.py"]:
            assert "pause.json" not in path.read_text(encoding="utf-8"), path.name

    def test_file_writing_tools_are_kept_out_of_the_pause_and_the_review_store(self, tmp_path):
        access = FileAccess(protected=server.protected_paths(tmp_path))
        inside = [tmp_path / "pause.json", tmp_path / "review" / "journal.jsonl",
                  tmp_path / "review" / "P-1" / "baseline.json", tmp_path / "review"]
        arg = {"codesys.project.create": "path", "codesys.project.create_standard": "path",
               "codesys.project.save_as": "new_path", "codesys.project.save_archive": "path",
               "codesys.project.export_xml": "path", "codesys.project.mirror_export": "out_dir",
               "codesys.library.create_repository": "folder",
               "codesys.device.io_export_csv": "path", "codesys.visu.preview": "path",
               "codesys.visu.screenshot": "path", "codesys.hmi.symbols": "path",
               "codesys.hmi.build": "render_dir"}
        assert set(arg) == set(WRITES)
        for tool, name in arg.items():
            for target in inside:
                assert access.check(tool, {name: str(target)}), (tool, target)
            # Upper case and a detour do not get in either.
            sneaky = str(tmp_path / "x" / ".." / "PAUSE.JSON") if os.name == "nt" \
                else str(tmp_path / "x" / ".." / "pause.json")
            assert access.check(tool, {name: sneaky}), tool
            assert access.check(tool, {name: str(tmp_path / "out" / "a.project")}) is None

    def test_ending_a_pause_needs_a_person_at_a_keyboard(self, tmp_path, monkeypatch, capsys):
        pause.set_pause(tmp_path, True)
        monkeypatch.setattr(pause, "at_a_keyboard", lambda: False)
        assert pause.cli(["off", "--workdir", str(tmp_path)]) == 1
        assert "Run this yourself" in capsys.readouterr().out
        assert pause.read(tmp_path).held is True
        monkeypatch.setattr(pause, "at_a_keyboard", lambda: True)
        assert pause.cli(["off", "--workdir", str(tmp_path)]) == 0
        assert pause.read(tmp_path).held is False

    @pytest.mark.parametrize("stdin", [subprocess.DEVNULL, subprocess.PIPE])
    def test_no_input_and_a_pipe_are_not_a_keyboard(self, stdin):
        """On Windows the null device says it is a terminal."""
        out = subprocess.run(
            [sys.executable, "-c",
             "from mcptoolkit_for_codesys import pause; print(pause.at_a_keyboard())"],
            capture_output=True, text=True, stdin=stdin)
        assert out.stdout.strip() == "False", out.stderr


class TestCommandLine:
    def test_on_with_a_note_and_status(self, tmp_path, capsys):
        assert pause.cli(["on", "--workdir", str(tmp_path), "--note", "wait for me"]) == 0
        assert "Paused" in capsys.readouterr().out
        state = pause.read(tmp_path)
        assert state.held is True and state.note == "wait for me" and state.by == "command line"
        assert pause.cli(["status", "--workdir", str(tmp_path)]) == 0
        out = capsys.readouterr().out
        assert "Paused since" in out and "wait for me" in out

    def test_status_of_a_fresh_and_of_a_broken_workdir(self, tmp_path, capsys):
        assert pause.cli(["status", "--workdir", str(tmp_path)]) == 0
        assert "Not paused" in capsys.readouterr().out
        (tmp_path / "pause.json").write_text("?", encoding="utf-8")
        assert pause.cli(["status", "--workdir", str(tmp_path)]) == 0
        assert "cannot be read" in capsys.readouterr().out

    def test_the_server_program_has_the_subcommand_and_the_switch(self, tmp_path):
        out = subprocess.run(
            [sys.executable, "-c", "from mcptoolkit_for_codesys.server import main; main()",
             "pause", "on", "--workdir", str(tmp_path)],
            capture_output=True, text=True, stdin=subprocess.DEVNULL)
        assert out.returncode == 0, out.stderr
        assert pause.read(tmp_path).held is True
        off = subprocess.run(
            [sys.executable, "-c", "from mcptoolkit_for_codesys.server import main; main()",
             "pause", "off", "--workdir", str(tmp_path)],
            capture_output=True, text=True, stdin=subprocess.DEVNULL)
        # Run by a program, as an assistant with a shell would: refused.
        assert off.returncode == 1 and pause.read(tmp_path).held is True
        args = server._build_parser().parse_args(["--pause"])
        assert args.pause is True and server._build_parser().parse_args([]).pause is False


# --- the real server over stdio, with no CODESYS -----------------------------
def start_server(workdir: Path, missing: Path, *flags: str) -> _Server:
    env = dict(os.environ)
    env["CODESYS_EXE"] = str(missing / "Common" / "CODESYS.exe")
    env["CODESYS_PROFILE"] = str(missing / "Profiles" / "x.profile.xml")
    env["PYTHONIOENCODING"] = "utf-8"
    env["MCPTOOLKIT_WORKDIR"] = str(workdir)
    for name in ("MCPTOOLKIT_SP", "MCPTOOLKIT_PAUSE"):
        env.pop(name, None)
    srv = _Server.__new__(_Server)
    import queue
    import threading
    srv.proc = subprocess.Popen(
        [sys.executable, "-c", "from mcptoolkit_for_codesys.server import main; main()", *flags],
        # The log goes nowhere: a pipe nobody reads fills up and stops the server.
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
        text=True, encoding="utf-8")
    srv.lines = queue.Queue()
    srv.reader = threading.Thread(target=srv._drain, daemon=True)
    srv.reader.start()
    srv.request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2024-11-05", "capabilities": {},
        "clientInfo": {"name": "pytest", "version": "0"}}})
    srv.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    return srv


def call(srv: _Server, name: str, arguments: dict | None = None, ident: int = 7) -> dict:
    reply = srv.request({"jsonrpc": "2.0", "id": ident, "method": "tools/call",
                         "params": {"name": name, "arguments": arguments or {}}})
    return json.loads(reply["result"]["content"][0]["text"])


class TestTheServerObeysThePause:
    def test_started_paused_changing_tools_are_refused_and_reading_ones_are_not(
            self, tmp_path_factory):
        workdir = tmp_path_factory.mktemp("wd")
        missing = tmp_path_factory.mktemp("no-codesys")
        srv = start_server(workdir, missing, "--pause")
        try:
            assert pause.read(workdir).by == "server start switch"
            held = call(srv, "codesys_pou_set_text", {"target": "PLC_PRG", "implementation": "x"})
            assert held["error_kind"] == "PausedByUser" and held["tool"] == "codesys.pou.set_text"
            # A reading tool gets past the pause. (It then meets the missing
            # CODESYS of this test, which is not the pause.)
            read = call(srv, "codesys_pou_get_text", {"target": "PLC_PRG"})
            assert read["error_kind"] == "FileNotFoundError"
            # The status answers with no CODESYS at all.
            status = call(srv, "codesys_review_status")
            assert status["status"] == "ok" and status["data"]["pause"]["paused"] is True
            assert status["data"]["journal"][-1]["result"] == "refused: paused"

            # A batch is not refused as a whole: each call goes through the gate.
            batch = call(srv, "codesys_batch", {"stop_on_error": False, "calls": [
                {"tool": "codesys.review.status"},
                {"tool": "codesys.pou.delete", "arguments": {"target": "PLC_PRG"}},
                {"tool": "codesys.review.status"}]})
            kinds = [r["result"].get("error_kind") for r in batch["results"]]
            assert kinds == [None, "PausedByUser", None], batch
            stops = call(srv, "codesys_batch", {"calls": [
                {"tool": "codesys.review.status"},
                {"tool": "codesys.pou.delete", "arguments": {"target": "PLC_PRG"}},
                {"tool": "codesys.project.save"}]})
            assert stops["ran"] == 2 and stops["not_run"] == 1
            assert stops["results"][1]["result"]["error_kind"] == "PausedByUser"

            # The person ends the pause, from outside the server.
            pause.set_pause(workdir, False, by="command line")
            freed = call(srv, "codesys_pou_set_text", {"target": "PLC_PRG", "implementation": "x"})
            assert freed["error_kind"] == "FileNotFoundError"
            # And pauses again while the server runs.
            pause.set_pause(workdir, True, by="command line")
            assert call(srv, "codesys_project_save")["error_kind"] == "PausedByUser"
        finally:
            srv.close()

        # A new server on the same workdir, started without the switch, is
        # still paused.
        again = start_server(workdir, missing)
        try:
            assert call(again, "codesys_project_save")["error_kind"] == "PausedByUser"
        finally:
            again.close()

    def test_no_tool_call_ends_a_pause(self, tmp_path_factory):
        """Every tool that is not read-only is called once while paused,
        with the arguments its schema requires made up. None runs, the
        pause is still on afterwards, and the review store holds nothing
        but the journal. (The reading tools are not called: without a
        CODESYS they have nothing to read, and some search the disk.)"""
        workdir = tmp_path_factory.mktemp("wd")
        srv = start_server(workdir, tmp_path_factory.mktemp("no-codesys"), "--pause")
        made = {"string": "pause.json", "boolean": True, "integer": 1, "number": 1,
                "array": ["pause.json"], "object": {}}
        try:
            before = (workdir / "pause.json").read_bytes()
            refused = 0
            for i, spec in enumerate(sorted(REGISTRY.specs(), key=lambda s: s.name)):
                if spec.name == BATCH_TOOL or spec.name in _READ_ONLY:
                    continue
                props = spec.input_schema.get("properties", {})
                args = {}
                for key in spec.input_schema.get("required", []):
                    kind = props.get(key, {}).get("type", "string")
                    args[key] = made.get(kind if isinstance(kind, str) else kind[0], "x")
                reply = srv.request({"jsonrpc": "2.0", "id": 100 + i, "method": "tools/call",
                                     "params": {"name": spec.name.replace(".", "_"),
                                                "arguments": args}})
                text = reply["result"]["content"][0]["text"]
                # Made-up arguments that do not fit a schema are turned
                # away before the tool is reached. That is not a run.
                refused += '"PausedByUser"' in text
                assert '"PausedByUser"' in text or text.startswith(
                    "Input validation error"), spec.name
            assert refused > 80
            assert (workdir / "pause.json").read_bytes() == before
            assert sorted(p.name for p in (workdir / "review").iterdir()) == ["journal.jsonl"]
        finally:
            srv.close()


# ===========================================================================
# Review
# ===========================================================================
OLD = [{"logic": "xIn", "coils": ["xOut"]}]
NEW = [{"logic": "NOT xIn", "coils": ["xOut"]}, {"logic": "xOut", "coils": ["xDone"]}]
P_DECL = "PROGRAM P\nVAR\n\txIn, xOut, xDone : BOOL;\nEND_VAR\n"
FB_DECL = "FUNCTION_BLOCK FB\nVAR\n\tn : INT;\nEND_VAR\n"


class Site:
    """A project of stand-in objects behind the real handlers, and a
    Review on a workdir of its own."""

    def __init__(self, watcher, tmp_path, proj):
        self.ipc = watcher
        self.app = watcher.parent
        self.proj = proj
        self.workdir = tmp_path / "wd"
        self.ipc.workdir = self.workdir
        self.review = Review(self.ipc)
        self.changed = lambda xml: xml
        self.before_op = {}

    def add(self, obj, under=None):
        return (under or self.app).add(obj)

    def find(self, path):
        node = self.proj
        for name in path.split("/"):
            node = next(c for c in node.get_children() if c.get_name().lower() == name.lower())
        return node

    def text(self, path):
        obj = self.find(path)
        return obj.textual_declaration.text, obj.textual_implementation.text

    def rows(self, full=False):
        listing = run(self.review.changes(full=full))
        return {r["name"]: r for r in listing["changes"]}

    def ladder(self, rungs, overwrite=True, declaration=None):
        args = {"name": "P", "rungs": rungs, "overwrite": overwrite}
        if declaration:
            args["declaration"] = declaration
        ctx = ToolContext(ipc=self.ipc, install=None, manager=None)
        out = json.loads(run(REGISTRY.get("codesys.pou.write_ladder").handler(ctx, args)))
        assert out["status"] == "ok", out
        return out

    def rungs(self):
        return plcopen.parse(self.find("Application/P").xml, "P")["rungs"]

    def baseline_bytes(self):
        return next((self.workdir / "review").glob("*/baseline.json")).read_bytes()

    def journal(self):
        return review.journal_read(self.workdir, None)


@pytest.fixture
def site(world, tmp_path, monkeypatch):  # noqa: F811 -- the fixture of that name
    monkeypatch.setattr(graph_h, "_held_file", lambda: str(tmp_path / "held.json"))
    graph_h.HELD.clear()
    del graph_h.SETTLED[:]
    del graph_h.NOTES[:]
    monkeypatch.setattr(Obj, "guid", property(lambda self: "g-%d" % id(self)), raising=False)
    holder = {}
    watcher = Watcher(world, changed=lambda xml: holder["site"].changed(xml))
    proj = h.resolve_project({})
    proj.path = str(tmp_path / "Plant.project")
    proj.get_children = lambda recursive=False: [watcher.parent]
    s = Site(watcher, tmp_path, proj)
    holder["site"] = s
    monkeypatch.setattr(h, "find_object", lambda p, name, prefer_textual=True: s.find(name))
    plain = watcher.run

    def run_op(op, args):
        hook = s.before_op.pop(op, None)
        if hook:
            hook()
        return plain(op, args)
    watcher.run = run_op
    # A text program, and a ladder program with a method under it.
    s.add(Obj("FB", decl=FB_DECL, impl="n := n + 1;"))
    s.ladder(OLD, overwrite=False, declaration=P_DECL)
    s.add(Obj("Twice", decl="METHOD Twice : INT", impl="Twice := 2;"), s.find("Application/P"))
    watcher.calls.clear()
    yield s
    graph_h.HELD.clear()


def edit(site, impl="n := n + 2;\n// more"):
    site.find("Application/FB").textual_implementation.replace(impl)


class TestBaseline:
    def test_a_look_takes_none_and_says_so_and_opening_takes_it(self, site):
        # A read never takes a baseline: see TestOnlyOpeningTakesABaseline
        # in test_review_keeps_what_was_not_reviewed.py.
        first = run(site.review.changes())
        assert first["count"] == 0 and first["no_baseline"] is True
        assert "No review baseline is stored for this project" in first["note"]
        assert not list((site.workdir / "review").glob("*/baseline.json"))
        opened = run(site.review.opened())
        assert opened["baseline"] == "taken now"
        second = run(site.review.changes())
        assert second["count"] == 0 and "note" not in second and "no_baseline" not in second
        assert second["baseline_started_because"] == "no baseline was stored for this project"
        assert second["baseline_from"] == opened["baseline_from"]
        assert [e["action"] for e in site.journal()] == ["baseline"]
        assert site.journal()[0]["who"] == "server" and site.journal()[0]["objects"] == 3

    def test_it_is_under_the_workdir_keyed_by_the_project(self, site):
        run(site.review.opened())
        folders = [p.name for p in (site.workdir / "review").iterdir() if p.is_dir()]
        assert len(folders) == 1 and re.fullmatch(r"Plant-[0-9a-f]{16}", folders[0])
        base = json.loads(site.baseline_bytes())
        assert base["project"] == site.proj.path and len(base["objects"]) == 3
        # Text is kept by content, and it is the text.
        entry = next(e for e in base["objects"].values() if e["name"] == "FB")
        blob = site.workdir / "review" / folders[0] / "blobs" / entry["implementation"]
        assert blob.read_text(encoding="utf-8") == "n := n + 1;"

    def test_it_survives_a_restart_and_is_not_taken_again(self, site):
        run(site.review.opened())
        edit(site)
        later = Review(site.ipc)                    # a new server on the same workdir
        listing = run(later.changes())
        assert listing["count"] == 1 and "note" not in listing
        opened = run(later.opened())
        assert opened["baseline"] == "kept" and opened["to_review"] == 1
        assert "differ from what the user last accepted" in opened["note"]
        assert [e["action"] for e in site.journal()] == ["baseline"]

    def test_opening_takes_it_and_remembers_how_the_project_stood(self, site):
        opened = run(site.review.opened())
        assert opened == {"baseline": "taken now", "baseline_from": opened["baseline_from"],
                          "objects": 3, "to_review": 0, "note": opened["note"]}
        edit(site)
        assert site.rows()["FB"]["when"] == "since it was opened"
        # Opened again later: the change was there already.
        run(Review(site.ipc).opened())
        assert site.rows()["FB"]["when"] == "before this project was opened"

    def test_a_read_that_fails_takes_no_baseline(self, site):
        site.find("Application/FB").textual_implementation.broken = True
        with pytest.raises(ReviewError) as err:
            run(site.review.opened())
        assert err.value.kind == "ReviewReadFailed"
        assert "implementation of Application/FB could not be read" in str(err.value)
        assert not list((site.workdir / "review").glob("*/baseline.json"))

    def test_a_diagram_that_cannot_be_exported_takes_no_baseline(self, site, world):
        world[1].export_fail = ("P",)
        with pytest.raises(ReviewError) as err:
            run(site.review.opened())
        assert "diagram of Application/P could not be read" in str(err.value)
        assert not list((site.workdir / "review").glob("*/baseline.json"))

    def test_a_place_that_cannot_be_listed_is_not_an_empty_place(self, site):
        def broken(recursive=False):
            raise IOError("tree locked")
        run(site.review.opened())
        before = site.baseline_bytes()
        site.find("Application/P").get_children = broken
        with pytest.raises(ReviewError) as err:
            run(site.review.opened())
        assert "could not be listed" in str(err.value) and site.baseline_bytes() == before

    def test_an_older_watcher_is_named(self, site, monkeypatch):
        import _registry
        monkeypatch.delitem(_registry.HANDLERS, "review.snapshot")
        with pytest.raises(ReviewError) as err:
            run(site.review.opened())
        assert "older version of the scripts" in str(err.value) and "Restart CODESYS" in str(err.value)


class TestUnreadableStore:
    def test_a_baseline_that_cannot_be_read_is_not_an_empty_one(self, site):
        run(site.review.opened())
        edit(site)
        row = site.rows()["FB"]
        file = next((site.workdir / "review").glob("*/baseline.json"))
        file.write_text("{ half a file", encoding="utf-8")
        for attempt in (site.review.changes(), site.review.opened(),
                        site.review.accept([{"id": row["id"], "hash": row["hash"]}], by="page"),
                        site.review.accept_all([{"id": row["id"], "hash": row["hash"]}], by="page"),
                        site.review.revert(row["id"], row["hash"], by="page")):
            with pytest.raises(ReviewError) as err:
                run(attempt)
            assert err.value.kind == "ReviewStoreUnreadable"
            assert "not taken for empty" in str(err.value) and "new baseline" in str(err.value)
        assert file.read_text(encoding="utf-8") == "{ half a file"
        assert site.text("Application/FB")[1] == "n := n + 2;\n// more"

    def test_a_new_baseline_is_the_way_out_and_keeps_the_old_file(self, site):
        run(site.review.opened())
        file = next((site.workdir / "review").glob("*/baseline.json"))
        file.write_text("{ half a file", encoding="utf-8")
        out = run(site.review.new_baseline(by="page"))
        kept = Path(out["earlier_baseline_kept_as"])
        assert kept.read_text(encoding="utf-8") == "{ half a file" and out["objects"] == 3
        assert run(site.review.changes())["count"] == 0
        last = site.journal()[-1]
        assert last["action"] == "baseline" and last["who"] == "person" and last["via"] == "page"

    def test_a_kept_text_that_is_gone_or_altered_is_an_error(self, site):
        run(site.review.opened())
        edit(site)
        blobs = next((site.workdir / "review").glob("*/blobs"))
        target = next(p for p in blobs.iterdir() if p.read_text(encoding="utf-8") == "n := n + 1;")
        target.write_text("n := 99;", encoding="utf-8")
        with pytest.raises(ReviewError) as err:
            run(site.review.opened())
        assert err.value.kind == "ReviewStoreUnreadable" and "not what was stored" in str(err.value)
        target.unlink()
        with pytest.raises(ReviewError) as err:
            run(site.review.opened())
        assert "could not be read" in str(err.value) and "not taken for" in str(err.value)

    def test_writes_are_swapped_in_whole(self, site, monkeypatch):
        run(site.review.opened())
        edit(site)
        row = site.rows()["FB"]
        before = site.baseline_bytes()

        def no_replace(a, b):
            raise OSError("disk full")
        monkeypatch.setattr(review.os, "replace", no_replace)
        with pytest.raises(OSError):
            run(site.review.accept([{"id": row["id"], "hash": row["hash"]}], by="page"))
        monkeypatch.undo()
        assert site.baseline_bytes() == before
        assert not list((site.workdir / "review").rglob("*.tmp"))
        assert "accept" not in [e["action"] for e in site.journal()]


class TestTheList:
    def test_changed_text_with_what_it_was_and_is(self, site):
        run(site.review.opened())
        edit(site)
        row = site.rows(full=True)["FB"]
        assert row["change"] == "changed" and row["parts"] == ["implementation"]
        assert row["path"] == "Application/FB" and row["kind"] == "FUNCTION_BLOCK"
        assert row["before"]["implementation"] == "n := n + 1;"
        assert row["after"]["implementation"] == "n := n + 2;\n// more"
        assert row["before"]["declaration"] == row["after"]["declaration"] == FB_DECL
        diff = row["diff"]["implementation"]
        assert "-n := n + 1;" in diff and "+n := n + 2;" in diff and "(baseline)" in diff
        assert "declaration" not in row["diff"]
        assert row["can_revert"] is True and "cannot_revert_because" not in row
        assert row["hash"] != row["baseline_hash"]
        assert "before" not in site.rows()["FB"]

    def test_line_ends_alone_are_not_a_change(self, site):
        site.find("Application/FB").textual_implementation.replace("a;\nb;")
        run(site.review.opened())
        site.find("Application/FB").textual_implementation.replace("a;\r\nb;")
        assert site.rows() == {}

    def test_a_diagram_that_was_written_again_is_one_changed_object(self, site):
        run(site.review.opened())
        old_guid = site.find("Application/P").guid
        site.ladder(NEW)
        assert site.find("Application/P").guid != old_guid       # the import replaced it
        rows = site.rows(full=True)
        assert sorted(rows) == ["P"]
        row = rows["P"]
        assert row["change"] == "changed" and row["parts"] == ["diagram"]
        assert row["replaced_object"] is True and row["language"] == "LD"
        assert row["id"] == site.find("Application/P").guid
        assert row["diagram_differences"] == [
            "The baseline has 1 rungs and the project now has 2.", "rungs[0] differs in its logic."]
        assert plcopen.parse(row["before"]["xml"], "P")["rungs"] == OLD
        assert plcopen.parse(row["after"]["xml"], "P")["rungs"] == NEW
        assert row["can_revert"] is True

    def test_the_time_of_an_export_is_not_a_change(self, site):
        obj = site.find("Application/P")
        obj.xml = (FIXTURES / "sp22_review_ladder_with_method.xml").read_text(encoding="utf-8")
        run(site.review.opened())
        assert "2026-12-29T03:07" in obj.xml
        obj.xml = obj.xml.replace("2026-12-29T03:07", "2027-01-05T11:42")
        assert site.rows() == {}
        assert review.content_hash({"xml": obj.xml}) == review.content_hash(
            {"xml": obj.xml.replace("2027-01-05", "2031-02-03")})

    def test_what_is_under_a_program_changes_on_its_own(self, site):
        """A method is an object of its own. The export of its program
        holds it too, and the program is not listed for it."""
        site.find("Application/P").xml = (
            FIXTURES / "sp22_review_ladder_with_method.xml").read_text(encoding="utf-8")
        run(site.review.opened())
        obj = site.find("Application/P")
        obj.xml = obj.xml.replace("Twice := nCount * 2;", "Twice := nCount * 3;")
        site.find("Application/P/Twice").textual_implementation.replace("Twice := 3;")
        assert sorted(site.rows()) == ["Twice"]

    def test_added_removed_and_renamed(self, site):
        site.add(Obj("Hand", impl="n := 0;"), site.find("Application/P"))
        run(site.review.opened())
        site.add(Obj("New", decl="PROGRAM New\nVAR\nEND_VAR\n", impl="a := 1;"))
        fb = site.find("Application/FB")
        fb.remove()
        site.find("Application/P/Hand").rename("Double")
        # CODESYS rewrites the first line of a declaration with the new name.
        site.find("Application/P/Twice").rename("Thrice")
        rows = site.rows(full=True)
        assert rows.pop("Thrice")["parts"] == ["declaration"]
        assert {n: r["change"] for n, r in rows.items()} == {
            "New": "added", "FB": "removed", "Double": "renamed"}
        assert rows["New"]["baseline_hash"] is None and rows["New"]["after"]["implementation"] == "a := 1;"
        assert rows["FB"]["hash"] is None and rows["FB"]["before"]["implementation"] == "n := n + 1;"
        assert rows["Double"]["was"] == "Application/P/Hand"
        assert rows["Double"]["path"] == "Application/P/Double"
        for name, words in (("New", "did not exist at the baseline"),
                            ("FB", "was removed since the baseline"),
                            ("Double", "Only its name or place changed")):
            assert rows[name]["can_revert"] is False
            assert words in rows[name]["cannot_revert_because"]

    def test_text_that_became_a_diagram_and_the_other_way_round(self, site):
        run(site.review.opened())
        fb = site.find("Application/FB")
        del fb.textual_implementation
        fb.textual_declaration.replace("FUNCTION_BLOCK FB\nVAR\nEND_VAR\n")
        fb.xml = plcopen.ladder("FB", OLD)
        row = site.rows()["FB"]
        assert "The body was text at the baseline and is a diagram now." in row["diagram_differences"]
        assert row["can_revert"] is False and "cannot put text back over a diagram" in \
            row["cannot_revert_because"]

    def test_a_diagram_in_a_method_is_seen_and_not_put_back(self, site):
        twice = site.find("Application/P/Twice")
        del twice.textual_implementation
        twice.xml = plcopen.ladder("Twice", OLD)
        run(site.review.opened())
        twice.xml = plcopen.ladder("Twice", NEW)
        row = site.rows()["Twice"]
        assert row["parts"] == ["diagram"] and row["can_revert"] is False
        assert "method, action or transition" in row["cannot_revert_because"]

    def test_two_exports_that_cannot_be_compared_count_as_changed(self, site):
        obj = site.find("Application/P")
        run(site.review.opened())
        obj.xml = obj.xml.replace("<LD>", "<IL>").replace("</LD>", "</IL>")
        row = site.rows()["P"]
        assert row["parts"] == ["diagram"] and row["diagram_differences"]

    def test_listing_reads_and_changes_nothing(self, site):
        run(site.review.opened())
        edit(site)
        site.ipc.calls.clear()
        before = site.baseline_bytes()
        site.rows(full=True)
        assert set(site.ipc.ops) == {"review.snapshot"}
        assert site.baseline_bytes() == before and site.text("Application/FB")[1].endswith("more")


class TestAccept:
    def test_one_object_moves_the_baseline_for_that_object_only(self, site):
        run(site.review.opened())
        edit(site)
        site.ladder(NEW)
        rows = site.rows()
        out = run(site.review.accept([{"id": rows["FB"]["id"], "hash": rows["FB"]["hash"]}], by="page"))
        assert out["left_to_review"] == 1
        assert out["accepted"] == [{"id": rows["FB"]["id"], "path": "Application/FB",
                                    "change": "changed", "from_hash": rows["FB"]["baseline_hash"],
                                    "to_hash": rows["FB"]["hash"]}]
        assert sorted(site.rows()) == ["P"]
        # A later change is measured against what was accepted.
        edit(site, "n := n + 3;")
        row = site.rows(full=True)["FB"]
        assert row["before"]["implementation"] == "n := n + 2;\n// more"
        last = [e for e in site.journal() if e["action"] == "accept"][-1]
        assert last["who"] == "person" and last["via"] == "page" and last["path"] == "Application/FB"
        assert last["object_id"] == rows["FB"]["id"] and len(last["id"]) == 12

    def test_what_was_changed_after_it_was_shown_is_not_accepted(self, site):
        run(site.review.opened())
        edit(site)
        site.ladder(NEW)
        rows = site.rows()
        before = site.baseline_bytes()
        edit(site, "n := 0;  // slipped in after the list was shown")
        with pytest.raises(ReviewError) as err:
            run(site.review.accept([{"id": rows["P"]["id"], "hash": rows["P"]["hash"]},
                                    {"id": rows["FB"]["id"], "hash": rows["FB"]["hash"]}], by="page"))
        assert err.value.kind == "ReviewChanged" and "Application/FB was changed after" in str(err.value)
        assert err.value.extra["hash_now"] != rows["FB"]["hash"]
        # All or none: the ladder was as shown and is not accepted either.
        assert site.baseline_bytes() == before and sorted(site.rows()) == ["FB", "P"]

    def test_an_object_that_is_no_longer_listed_is_refused(self, site):
        run(site.review.opened())
        edit(site)
        row = site.rows()["FB"]
        edit(site, "n := n + 1;")                   # back to the baseline
        with pytest.raises(ReviewError) as err:
            run(site.review.accept([{"id": row["id"], "hash": row["hash"]}], by="page"))
        assert "not in the list of changes any more" in str(err.value)
        with pytest.raises(ReviewError):
            run(site.review.accept([], by="page"))

    def test_added_removed_renamed_and_replaced_objects(self, site):
        site.add(Obj("Hand", impl="n := 0;"), site.find("Application/P"))
        run(site.review.opened())
        site.add(Obj("New", decl="PROGRAM New\nVAR\nEND_VAR\n", impl="a := 1;"))
        site.find("Application/FB").remove()
        site.find("Application/P/Hand").rename("Double")
        site.ladder(NEW)
        rows = site.rows()
        assert len(rows) == 4
        out = run(site.review.accept(
            [{"id": r["id"], "hash": r["hash"]} for r in rows.values()], by="page"))
        assert out["left_to_review"] == 0 and site.rows() == {}
        base = json.loads(site.baseline_bytes())
        assert sorted(e["path"] for e in base["objects"].values()) == [
            "Application/New", "Application/P", "Application/P/Double", "Application/P/Twice"]
        # The renamed action kept its text in the baseline.
        site.find("Application/P/Double").textual_implementation.replace("n := 4;")
        assert site.rows(full=True)["Double"]["before"]["implementation"] == "n := 0;"

    def test_all_needs_the_rows_that_were_shown(self, site):
        run(site.review.opened())
        edit(site)
        shown = [{"id": r["id"], "hash": r["hash"]} for r in site.rows().values()]
        before = site.baseline_bytes()
        site.ladder(NEW)                # one more change, after the list was shown
        with pytest.raises(ReviewError) as err:
            run(site.review.accept_all(shown, by="page"))
        assert err.value.kind == "ReviewChanged" and "2 changes now and 1 were shown" in str(err.value)
        assert "Not shown: Application/P" in str(err.value)
        assert site.baseline_bytes() == before
        shown = [{"id": r["id"], "hash": r["hash"]} for r in site.rows().values()]
        out = run(site.review.accept_all(shown, by="page"))
        assert len(out["accepted"]) == 2 and site.rows() == {}
        assert run(site.review.accept_all([], by="page"))["accepted"] == []


class TestRevertText:
    def start(self, site):
        run(site.review.opened())
        edit(site)
        site.find("Application/FB").textual_declaration.replace(FB_DECL + "// d\n")
        return site.rows()["FB"]

    def test_the_baseline_text_goes_back_and_the_row_is_gone(self, site):
        row = self.start(site)
        assert row["parts"] == ["declaration", "implementation"]
        out = run(site.review.revert(row["id"], row["hash"], by="page"))
        assert site.text("Application/FB") == (FB_DECL, "n := n + 1;")
        assert out["reverted"] == "Application/FB" and out["verified"] is True
        assert out["hash"] == row["baseline_hash"] and out["journal_id"]
        assert site.rows() == {}
        assert site.ipc.ops[-2:] == ["review.snapshot", "review.snapshot"]
        assert "review.put_text" in site.ipc.ops

    def test_not_as_shown_is_refused_and_nothing_is_written(self, site):
        row = self.start(site)
        edit(site, "n := 7;")
        with pytest.raises(ReviewError) as err:
            run(site.review.revert(row["id"], row["hash"], by="page"))
        assert err.value.kind == "ReviewChanged" and "Nothing was done" in str(err.value)
        assert site.text("Application/FB")[1] == "n := 7;"
        assert "review.put_text" not in site.ipc.ops
        assert [e["action"] for e in site.journal()] == ["baseline"]

    def test_a_change_between_the_look_and_the_write_is_caught_in_codesys(self, site):
        """The host looked and the object was as shown. Before the write
        arrives, someone types in the CODESYS window. The write carries the
        text the row showed and is refused there."""
        row = self.start(site)
        site.before_op["review.put_text"] = lambda: edit(site, "n := 8;  // typed by hand")
        with pytest.raises(ReviewError) as err:
            run(site.review.revert(row["id"], row["hash"], by="page"))
        assert err.value.kind == "ReviewChanged" and "nothing was written" in str(err.value)
        assert site.text("Application/FB") == (FB_DECL + "// d\n", "n := 8;  // typed by hand")
        states = [(e["action"], e.get("state")) for e in site.journal()]
        assert states == [("baseline", None), ("revert", "started"), ("revert", "failed")]

    def test_a_write_that_fails_on_the_second_part_puts_the_first_back(self, site):
        row = self.start(site)
        fb = site.find("Application/FB")

        def refuse(new):
            raise IOError("object is locked")
        fb.textual_implementation.replace = refuse
        with pytest.raises(ReviewError) as err:
            run(site.review.revert(row["id"], row["hash"], by="page"))
        assert err.value.kind == "ReviewWriteFailed"
        assert "implementation of Application/FB could not be written" in str(err.value)
        assert "the object is as it was before this call" in str(err.value)
        assert fb.textual_declaration.text == FB_DECL + "// d\n"
        assert site.journal()[-1]["state"] == "failed"

    def test_a_first_part_that_cannot_be_put_back_is_said(self, site):
        row = self.start(site)
        fb = site.find("Application/FB")
        writes = []

        def once(new):
            writes.append(new)
            if len(writes) > 1:
                raise IOError("locked")
            fb.textual_declaration._text = new

        def refuse(new):
            raise IOError("locked")
        fb.textual_declaration.replace = once
        fb.textual_implementation.replace = refuse
        with pytest.raises(ReviewError) as err:
            run(site.review.revert(row["id"], row["hash"], by="page"))
        assert "part old and part new" in str(err.value)

    def test_no_journal_no_revert(self, site, monkeypatch):
        row = self.start(site)
        journal = site.workdir / "review" / "journal.jsonl"
        journal.unlink()
        journal.mkdir()                              # cannot be appended to
        with pytest.raises(ReviewError) as err:
            run(site.review.revert(row["id"], row["hash"], by="page"))
        assert err.value.kind == "ReviewStoreUnwritable" and "Nothing was changed" in str(err.value)
        assert site.text("Application/FB")[1] == "n := n + 2;\n// more"

    def test_a_renamed_object_gets_its_text_back_under_its_new_name(self, site):
        row = self.start(site)
        site.find("Application/FB").rename("FB2")
        row = site.rows()["FB2"]
        assert row["was"] == "Application/FB" and row["can_revert"] is True
        run(site.review.revert(row["id"], row["hash"], by="page"))
        assert site.find("Application/FB2").textual_implementation.text == "n := n + 1;"
        left = site.rows()["FB2"]
        assert left["change"] == "renamed" or left["parts"] == ["declaration"]

    def test_what_cannot_be_reverted_says_why_and_changes_nothing(self, site):
        run(site.review.opened())
        site.add(Obj("New", decl="PROGRAM New\nVAR\nEND_VAR\n", impl="a := 1;"))
        row = site.rows()["New"]
        with pytest.raises(ReviewError) as err:
            run(site.review.revert(row["id"], row["hash"], by="page"))
        assert err.value.kind == "ReviewNotPossible"
        assert "did not exist at the baseline" in str(err.value) and "Nothing was changed" in str(err.value)
        assert site.find("Application/New") is not None


class TestUndo:
    def reverted(self, site):
        run(site.review.opened())
        edit(site)
        row = site.rows()["FB"]
        return row, run(site.review.revert(row["id"], row["hash"], by="page"))

    def test_what_the_revert_replaced_comes_back(self, site):
        row, back = self.reverted(site)
        out = run(site.review.undo(back["journal_id"], by="page"))
        assert site.text("Application/FB")[1] == "n := n + 2;\n// more"
        assert out["undone"] == "Application/FB" and out["verified"] is True
        assert out["hash"] == row["hash"]
        assert site.rows()["FB"]["hash"] == row["hash"]
        states = [(e["action"], e.get("state")) for e in site.journal()]
        assert states == [("baseline", None), ("revert", "started"), ("revert", "done"),
                          ("undo", "started"), ("undo", "done")]

    def test_once(self, site):
        _row, back = self.reverted(site)
        run(site.review.undo(back["journal_id"], by="page"))
        with pytest.raises(ReviewError) as err:
            run(site.review.undo(back["journal_id"], by="page"))
        assert "undone already" in str(err.value)

    def test_not_after_the_object_was_changed_again(self, site):
        _row, back = self.reverted(site)
        edit(site, "n := 5;  // new work after the revert")
        with pytest.raises(ReviewError) as err:
            run(site.review.undo(back["journal_id"], by="page"))
        assert err.value.kind == "ReviewChanged" and "would lose that" in str(err.value)
        assert site.text("Application/FB")[1] == "n := 5;  // new work after the revert"
        # What the revert replaced is still kept.
        assert site.review.replaced_text(back["journal_id"])["implementation"] == "n := n + 2;\n// more"

    def test_only_a_revert_that_finished(self, site):
        run(site.review.opened())
        with pytest.raises(ReviewError) as err:
            run(site.review.undo("nosuchid", by="page"))
        assert "No revert has the journal id" in str(err.value)
        edit(site)
        row = site.rows()["FB"]
        site.before_op["review.put_text"] = lambda: edit(site, "n := 8;")
        with pytest.raises(ReviewError):
            run(site.review.revert(row["id"], row["hash"], by="page"))
        started = [e for e in site.journal() if e.get("state") == "started"][-1]
        with pytest.raises(ReviewError) as err:
            run(site.review.undo(started["id"], by="page"))
        assert "did not finish" in str(err.value) and site.text("Application/FB")[1] == "n := 8;"

    def test_in_the_project_it_was_made_in(self, site):
        _row, back = self.reverted(site)
        site.proj.path = str(Path(site.proj.path).with_name("Other.project"))
        with pytest.raises(ReviewError) as err:
            run(site.review.undo(back["journal_id"], by="page"))
        assert "another project" in str(err.value)


class TestRevertDiagram:
    def start(self, site):
        run(site.review.opened())
        site.ladder(NEW)
        return site.rows()["P"]

    def test_the_baseline_diagram_goes_back_through_the_checked_import(self, site):
        row = self.start(site)
        site.ipc.calls.clear()
        out = run(site.review.revert(row["id"], row["hash"], by="page"))
        assert site.rungs() == OLD and out["verified"] is True
        # Held, compared, then kept: the two commands of a checked write.
        ops = site.ipc.ops
        at = ops.index("pou.write_diagram")
        assert ops[at:at + 2] == ["pou.write_diagram", "pou.finish_diagram"]
        hold, finish = site.ipc.calls[at][1], site.ipc.calls[at + 1][1]
        assert hold["hold"] and hold["overwrite"] is True and hold["parent"] == "Application"
        assert finish["commit"] is True and finish["token"] == hold["hold"]
        # The declaration of the baseline, and what was under the program.
        p = site.find("Application/P")
        assert p.textual_declaration.text == P_DECL
        assert [c.get_name() for c in p.get_children()] == ["Twice"] and out["kept"] == ["Twice"]
        assert [c.get_name() for c in site.app.get_children()].count("P") == 1
        assert site.rows() == {}

    def test_a_method_in_the_baseline_file_is_not_imported_a_second_time(self, site):
        """The export of a program holds its methods. They are objects of
        their own and are carried over; the file that is sent holds the
        diagram only."""
        full = (FIXTURES / "sp22_review_ladder_with_method.xml").read_text(encoding="utf-8")
        site.find("Application/P").xml = full.replace('name="RevLad"', 'name="P"')
        run(site.review.opened())
        site.ladder(NEW)
        row = site.rows()["P"]
        run(site.review.revert(row["id"], row["hash"], by="page"))
        sent = next(a["xml"] for op, a in site.ipc.calls if op == "pou.write_diagram" and "hold" in a
                    and "<Method" not in a["xml"] and 'storage="reset"' in a["xml"])
        assert "plcopenxml/method" not in sent and "<LD>" in sent
        assert review.body_differences(full, sent) == []

    def test_it_is_written_by_the_write_tool_of_its_language(self, site):
        """CODESYS does not import every file it exports: SP19 and SP20
        refuse their own ladder export. What is sent is what the write
        tool makes of the kept diagram, which is the same diagram."""
        export = (FIXTURES / "sp20_ladder.xml").read_text(encoding="utf-8")
        name = re.search(r'<pou name="([^"]+)"', export).group(1)
        site.find("Application/P").xml = export.replace('<pou name="%s"' % name, '<pou name="P"')
        run(site.review.opened())
        site.ladder(NEW)
        row = site.rows()["P"]
        site.ipc.calls.clear()
        out = run(site.review.revert(row["id"], row["hash"], by="page"))
        sent = next(a["xml"] for op, a in site.ipc.calls if op == "pou.write_diagram")
        assert sent == plcopen.ladder("P", plcopen.parse(export)["rungs"]) and sent != export
        assert review.body_differences(export, sent) == [] and out["verified"] is True

    def test_a_diagram_the_write_form_cannot_hold_goes_as_its_export(self, site):
        export = (FIXTURES / "sp19_ladder_coil_mid_rung.xml").read_text(encoding="utf-8")
        assert plcopen.parse(export)["editable"] is False
        name = re.search(r'<pou name="([^"]+)"', export).group(1)
        export = export.replace('<pou name="%s"' % name, '<pou name="P"')
        site.find("Application/P").xml = export
        run(site.review.opened())
        site.ladder(NEW)
        row = site.rows()["P"]
        site.ipc.calls.clear()
        out = run(site.review.revert(row["id"], row["hash"], by="page"))
        sent = next(a["xml"] for op, a in site.ipc.calls if op == "pou.write_diagram")
        assert sent == review.diagram_only(export)
        assert out["verified"] is True and site.rows() == {}

    def test_codesys_keeps_something_else_so_nothing_is_changed(self, site):
        row = self.start(site)
        site.changed = lambda xml: xml.replace("xOut", "xOth")
        with pytest.raises(ReviewError) as err:
            run(site.review.revert(row["id"], row["hash"], by="page"))
        assert err.value.kind == "ReviewWriteFailed" and err.value.extra["taken_back"] is True
        assert "was not put back" in str(err.value) and "is in place, unchanged" in str(err.value)
        assert site.rungs() == NEW
        assert [c.get_name() for c in site.app.get_children()].count("P") == 1
        assert site.journal()[-1]["state"] == "failed"
        site.changed = lambda xml: xml
        assert site.rows()["P"]["hash"] == row["hash"]

    def test_not_as_shown_is_refused_before_anything_is_imported(self, site):
        row = self.start(site)
        site.ladder(OLD + NEW)
        site.ipc.calls.clear()
        with pytest.raises(ReviewError) as err:
            run(site.review.revert(row["id"], row["hash"], by="page"))
        assert err.value.kind == "ReviewChanged" and "pou.write_diagram" not in site.ipc.ops

    def test_undo_brings_the_replaced_diagram_back(self, site):
        row = self.start(site)
        back = run(site.review.revert(row["id"], row["hash"], by="page"))
        out = run(site.review.undo(back["journal_id"], by="page"))
        assert site.rungs() == NEW and out["verified"] is True
        again = site.rows()["P"]
        assert again["parts"] == ["diagram"]
        run(site.review.revert(again["id"], again["hash"], by="page"))
        assert site.rungs() == OLD

    def test_a_renamed_program_is_not_written_under_its_old_name(self, site):
        run(site.review.opened())
        p = site.find("Application/P")
        p.xml = plcopen.ladder("P", NEW)            # drawn by hand in CODESYS
        p.rename("Q")
        row = site.rows()["Q"]
        assert row["was"] == "Application/P" and "diagram" in row["parts"]
        assert row["can_revert"] is False and "Rename it back first" in row["cannot_revert_because"]
        with pytest.raises(ReviewError) as err:
            run(site.review.revert(row["id"], row["hash"], by="page"))
        assert "called P at the baseline" in str(err.value) and "pou.write_diagram" not in site.ipc.ops

    def test_the_file_is_taken_apart_or_not_sent(self):
        full = (FIXTURES / "sp22_review_ladder_with_method.xml").read_text(encoding="utf-8")
        assert "<Method" not in review.diagram_only(full)
        station = (FIXTURES / "sp22_sfc_station_with_children.xml").read_text(encoding="utf-8")
        cut = review.diagram_only(station)
        assert "<Method" not in cut and "<Property" not in cut
        assert '<action name="Init_entry">' in cut        # step code is the chart's
        with pytest.raises(ValueError):
            review.diagram_only(full.replace("</data>\n        </addData>\n      </pou>",
                                             "\n        </addData>\n      </pou>").replace(
                "</data>\r\n        </addData>\r\n      </pou>", "\r\n        </addData>\r\n      </pou>"))


class TestJournal:
    def test_who_did_what_in_order(self, site):
        run(site.review.opened())
        review.note_tool(site.workdir, "codesys.pou.set_text", {"target": "FB", "implementation": "x"}, "ok")
        edit(site)
        row = site.rows()["FB"]
        back = run(site.review.revert(row["id"], row["hash"], by="page"))
        run(site.review.undo(back["journal_id"], by="page"))
        row = site.rows()["FB"]
        run(site.review.accept([{"id": row["id"], "hash": row["hash"]}], by="command line"))
        pause.set_pause(site.workdir, True, by="page")
        lines = [(e["who"], e["via"], e["action"]) for e in site.review.journal()]
        assert lines == [
            ("server", "server", "baseline"), ("assistant", "tool", "tool"),
            ("person", "page", "revert"), ("person", "page", "revert"),
            ("person", "page", "undo"), ("person", "page", "undo"),
            ("person", "command line", "accept"), ("person", "page", "pause")]
        assert all(re.match(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d$", e["ts"]) for e in site.review.journal())
        assert len({e["id"] for e in site.review.journal()}) == 8

    def test_only_what_a_call_was_about_is_written_down(self, tmp_path):
        review.note_tool(tmp_path, "codesys.online.set_credentials",
                         {"username": "admin", "password": "s3cret", "target": "App", "n": 5}, "ok")
        row = review.journal_read(tmp_path)[0]
        assert row["about"] == {"target": "App"} and row["result"] == "ok"
        assert "s3cret" not in review.journal_file(tmp_path).read_text(encoding="utf-8")

    def test_a_line_that_cannot_be_read_is_shown_not_dropped(self, tmp_path):
        review.journal_append(tmp_path, {"action": "a"})
        with open(review.journal_file(tmp_path), "a", encoding="utf-8") as f:
            f.write("{ torn\n")
        review.journal_append(tmp_path, {"action": "b"})
        rows = review.journal_read(tmp_path)
        assert [r.get("action") or r.get("unreadable") for r in rows] == ["a", "{ torn", "b"]
        assert len(review.journal_read(tmp_path, 1)) == 1


class TestTheTools:
    def tool(self, site, name, args=None):
        ctx = ToolContext(ipc=site.ipc, install=None, manager=None, review=site.review)
        return json.loads(run(REGISTRY.get(name).handler(ctx, args or {})))

    def test_the_assistant_sees_the_list(self, site):
        run(site.review.opened())
        edit(site)
        site.ladder(NEW)
        out = self.tool(site, "codesys.review.changes")
        assert out["status"] == "ok" and out["data"]["count"] == 2
        rows = {r["name"]: r for r in out["data"]["changes"]}
        assert "before" not in rows["FB"] and "-n := n + 1;" in rows["FB"]["diff"]["implementation"]
        assert "no tool for it" in out["data"]["who_decides"]
        full = self.tool(site, "codesys.review.changes", {"include_content": True})
        rows = {r["name"]: r for r in full["data"]["changes"]}
        assert rows["FB"]["after"]["implementation"] == "n := n + 2;\n// more"
        assert rows["P"]["before"]["diagram"]["rungs"] == OLD
        assert rows["P"]["after"]["diagram"]["rungs"] == NEW and "xml" not in rows["P"]["after"]

    def test_a_refusal_is_an_envelope(self, site):
        site.find("Application/FB").textual_implementation.broken = True
        out = self.tool(site, "codesys.review.changes")
        assert out["status"] == "error" and out["error_kind"] == "ReviewReadFailed"

    def test_listing_works_while_paused_and_writing_does_not(self, site):
        run(site.review.opened())
        pause.set_pause(site.workdir, True, note="reading")
        assert pause.check(site.workdir, "codesys.review.changes", {}) is None
        assert pause.check(site.workdir, "codesys.review.status", {}) is None
        assert pause.check(site.workdir, "codesys.pou.write_ladder", {}) is not None
        status = self.tool(site, "codesys.review.status")["data"]
        assert status["pause"]["paused"] is True and status["pause"]["note"] == "reading"
        assert "refused until the user ends the pause" in status["pause"]["meaning"]
        assert status["baselines"] == [{"project": site.proj.path, "objects": 3,
                                        "from": status["baselines"][0]["from"]}]
        assert [e["action"] for e in status["journal"]] == ["baseline", "pause", "tool"]
        assert self.tool(site, "codesys.review.status", {"journal": 1})["data"]["journal"][0][
            "action"] == "tool"

    def test_status_needs_no_codesys(self):
        spec = REGISTRY.get("codesys.review.status")
        assert spec.needs_watcher is False and spec.needs_install is False
        assert REGISTRY.get("codesys.review.changes").needs_watcher is True


class TestAfterAChangingCall:
    def test_opening_a_project_takes_the_baseline_and_says_so(self, site):
        payload = json.dumps({"status": "ok", "data": {"path": "x"}})
        out = json.loads(run(server.after_change(
            site.workdir, site.review, "codesys.project.open", {"path": "x"}, payload)))
        assert out["review"]["baseline"] == "taken now" and out["data"] == {"path": "x"}
        edit(site)
        out = json.loads(run(server.after_change(
            site.workdir, site.review, "codesys.project.open", {"path": "x"}, payload)))
        assert out["review"]["baseline"] == "kept" and out["review"]["to_review"] == 1
        assert [e["tool"] for e in site.journal() if e["action"] == "tool"] == [
            "codesys.project.open"] * 2

    def test_other_calls_and_failed_ones_are_written_down_and_left_alone(self, site):
        ok = json.dumps({"status": "ok", "data": {}})
        bad = json.dumps({"status": "error", "error": "no"})
        for tool, payload in (("codesys.pou.set_text", ok), ("codesys.project.open", bad),
                              ("codesys.project.save", "not json")):
            assert run(server.after_change(site.workdir, site.review, tool, {}, payload)) == payload
        assert [e["result"] for e in site.journal()] == ["ok", "failed", "ok"]
        assert site.ipc.ops == []

    def test_a_baseline_that_cannot_be_taken_does_not_fail_the_open(self, site):
        site.find("Application/FB").textual_implementation.broken = True
        payload = json.dumps({"status": "ok", "data": {}})
        out = json.loads(run(server.after_change(
            site.workdir, site.review, "codesys.project.create", {}, payload)))
        assert out["status"] == "ok" and out["review"]["baseline"] == "not taken"
        assert "could not be read" in out["review"]["problem"]
        off = run(server.after_change(site.workdir, site.review, "codesys.project.open", {},
                                      payload, auto_baseline=False))
        assert off == payload

    def test_the_tools_that_open_a_project_are_real(self):
        names = {s.name for s in REGISTRY.specs()}
        assert server.OPENS_A_PROJECT <= names and not (server.OPENS_A_PROJECT & _READ_ONLY)


class TestTheWatcherSide:
    def test_put_text_writes_only_over_what_it_was_told(self, site):
        fb = site.find("Application/FB")
        out = review_h.op_put_text({"guid": fb.guid, "path": "Application/FB",
                                    "expect": {"implementation": "something else"},
                                    "to": {"implementation": "new"}})
        assert out == {"applied": False, "reason": "changed", "part": "implementation",
                       "object": "Application/FB"}
        assert fb.textual_implementation.text == "n := n + 1;"
        out = review_h.op_put_text({"guid": "gone", "path": "Application/Nope",
                                    "expect": {}, "to": {"implementation": "new"}})
        assert out["applied"] is False and out["reason"] == "missing"
        out = review_h.op_put_text({"guid": "gone", "path": "application/fb",
                                    "expect": {"implementation": "n := n + 1;"},
                                    "to": {"implementation": "new"}})
        assert out["applied"] is True and out["written"] == ["implementation"]
        assert fb.textual_implementation.text == "new"

    def test_a_snapshot_leaves_out_what_the_host_has(self, site):
        full = review_h.op_snapshot({})
        assert [o["path"] for o in full["objects"]] == [
            "Application/FB", "Application/P", "Application/P/Twice"]
        fb, p, twice = full["objects"]
        assert fb["xml"] is None and fb["kind"] == "FUNCTION_BLOCK" and fb["parent"] == "Application"
        assert p["implementation"] is None and "<LD>" in p["xml"] and twice["kind"] == "METHOD"
        known = {o["guid"]: o["digest"] for o in full["objects"]}
        edit(site)
        again = review_h.op_snapshot({"known": known})
        assert [o.get("same") for o in again["objects"]] == [None, True, True]
        assert "declaration" not in again["objects"][1]
        only = review_h.op_snapshot({"only": ["application/p/twice"]})
        assert [o["name"] for o in only["objects"]] == ["Twice"]
        assert review_h.op_snapshot({"only": []}) == {"project": site.proj.path, "objects": []}

    def test_both_sides_take_the_same_times_out_of_an_export(self):
        xml = (FIXTURES / "sp22_review_ladder_with_method.xml").read_text(encoding="utf-8")
        assert review_h.plain_xml(xml) == review.plain_xml(xml)
        assert "creationDateTime" not in review.plain_xml(xml) and "<LD>" in review.plain_xml(xml)

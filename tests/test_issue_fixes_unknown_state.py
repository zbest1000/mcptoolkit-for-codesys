"""A read that fails is not taken for "empty", "clean" or "saved"; a choice
of application is kept to; and what replaces something is in place before
the old one is given up."""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import _codesys_helpers as h  # noqa: E402
from handlers import (  # noqa: E402
    build_h, checkpoint_h, device_h, graph_h, hmi_h, internal_h, library_h,
    online_h, pou_h, project_h, symbol_h, task_h,
)

from mcptoolkit_for_codesys import plcopen  # noqa: E402
from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext  # noqa: E402
from mcptoolkit_for_codesys.tools import build as build_tool  # noqa: E402
from mcptoolkit_for_codesys.tools import library as library_tool  # noqa: E402
from mcptoolkit_for_codesys.tools.batch import run_batch  # noqa: E402


class Text:
    def __init__(self, text, broken=False, read_only=False):
        self._text = text
        self.broken = broken
        self.read_only = read_only
        self.written = []

    @property
    def text(self):
        if self.broken:
            raise IOError("read failed")
        return self._text

    def replace(self, new):
        if self.read_only:
            raise IOError("write failed")
        self.written.append(new)
        self._text = new


class Obj:
    def __init__(self, name="P", decl=None, impl=None, children=(), fail_children=False,
                 folder=False, kind=""):
        self._name = name
        self.guid = "guid-" + name
        self.parent = None
        self.is_folder = folder
        self.is_device = False
        self.type = kind
        self._children = []
        self.fail_children = fail_children
        for child in children:
            self.add(child)
        if decl is not None:
            self.textual_declaration = decl if isinstance(decl, Text) else Text(decl)
        if impl is not None:
            self.textual_implementation = impl if isinstance(impl, Text) else Text(impl)

    def add(self, child):
        child.parent = self
        self._children.append(child)
        return child

    def get_name(self):
        return self._name

    def get_children(self, recursive=False):
        if self.fail_children:
            raise IOError("IDE unavailable")
        if not recursive:
            return list(self._children)
        out = []
        for c in self._children:
            out.append(c)
            out.extend(c.get_children(True))
        return out

    def find(self, name, recursive=True):
        return [o for o in self.get_children(True) if o.get_name() == name]


def result(status="ok", data=None, error=None):
    return SimpleNamespace(status=status, data=data, error=error)


def run(coro):
    return json.loads(asyncio.run(coro))


# --- 35 -------------------------------------------------------------------
class TestCheckpointTreeReadFailure:
    def test_a_tree_that_cannot_be_listed_keeps_the_earlier_checkpoint(
            self, tmp_path, monkeypatch):
        proj = Obj("", children=[Obj("P", decl="PROGRAM P", impl="x := 1;")])
        proj.path = str(tmp_path / "demo.project")
        monkeypatch.setattr(h, "resolve_project", lambda args: proj)
        file = tmp_path / "cp.json"
        monkeypatch.setattr(checkpoint_h, "_file", lambda p: str(file))
        assert checkpoint_h.op_checkpoint({})["objects"] == 1
        before = file.read_bytes()
        proj.fail_children = True
        with pytest.raises(RuntimeError, match="could not be listed"):
            checkpoint_h.op_checkpoint({})
        assert file.read_bytes() == before
        with pytest.raises(RuntimeError, match="could not be listed"):
            checkpoint_h.op_changes({})

    def test_an_empty_project_is_still_a_checkpoint(self, tmp_path, monkeypatch):
        proj = Obj("")
        proj.path = str(tmp_path / "demo.project")
        monkeypatch.setattr(h, "resolve_project", lambda args: proj)
        monkeypatch.setattr(checkpoint_h, "_file", lambda p: str(tmp_path / "cp.json"))
        assert checkpoint_h.op_checkpoint({})["objects"] == 0

    def test_walk_textual_writes_down_what_it_could_not_list(self):
        bad = Obj("Folder", fail_children=True, folder=True)
        proj = Obj("", children=[Obj("A", impl="a;"), bad])
        unread = []
        found = h.walk_textual(proj, unread)
        assert [p for p, o in found] == ["A"]
        assert unread == [{"object": "Folder", "error": "IDE unavailable"}]
        assert [p for p, o in h.walk_textual(proj)] == ["A"]


# --- 36 -------------------------------------------------------------------
@pytest.fixture
def checkpointed(tmp_path, monkeypatch):
    pou = Obj("Main", decl="PROGRAM Main\nVAR\nEND_VAR", impl="x := 1;")
    proj = Obj("", children=[pou])
    proj.path = str(tmp_path / "demo.project")
    monkeypatch.setattr(h, "resolve_project", lambda args: proj)
    monkeypatch.setattr(h, "find_object", lambda p, target: pou)
    monkeypatch.setattr(checkpoint_h, "_file", lambda p: str(tmp_path / "cp.json"))
    checkpoint_h.op_checkpoint({})
    pou.textual_declaration.replace("PROGRAM Main\nVAR\n\tn : INT;\nEND_VAR")
    pou.textual_implementation.replace("x := 2;")
    pou.textual_declaration.written = []
    pou.textual_implementation.written = []
    return pou


class TestRevertIsAllOrNothing:
    def test_an_unreadable_implementation_leaves_the_declaration_alone(self, checkpointed):
        checkpointed.textual_implementation.broken = True
        with pytest.raises(RuntimeError, match="Nothing was changed"):
            checkpoint_h.op_revert_object({"target": "Main"})
        assert checkpointed.textual_declaration.written == []
        assert "n : INT" in checkpointed.textual_declaration.text

    def test_a_failed_second_write_puts_the_first_part_back(self, checkpointed):
        checkpointed.textual_implementation.read_only = True
        with pytest.raises(RuntimeError) as err:
            checkpoint_h.op_revert_object({"target": "Main"})
        assert "implementation of Main could not be written" in str(err.value)
        assert "as it was before this call" in str(err.value)
        assert "n : INT" in checkpointed.textual_declaration.text

    def test_both_parts_come_back(self, checkpointed):
        out = checkpoint_h.op_revert_object({"target": "Main"})
        assert out["restored"] == ["declaration", "implementation"]
        assert checkpointed.textual_implementation.text == "x := 1;"


# --- 37, 40, 61 -----------------------------------------------------------
@pytest.fixture
def export(monkeypatch):
    def go(proj, out_dir, **more):
        monkeypatch.setattr(project_h.h, "resolve_project", lambda args: proj)
        return project_h.op_mirror_export(dict({"out_dir": str(out_dir)}, **more))
    return go


def _record(folder):
    return json.loads((folder / project_h.MIRROR_MANIFEST).read_text())["files"]


class TestMirrorExportKeepsTheLastGoodFile:
    def test_a_failed_replacement_is_not_cleaned_away(self, tmp_path, export, monkeypatch):
        proj = Obj("", children=[Obj("P", impl="a;")])
        export(proj, tmp_path)
        good = (tmp_path / "P.st").read_bytes()
        real_open = open

        def failing_open(path, mode="r", *a, **k):
            if str(path).endswith("P.st") and "w" in mode:
                raise OSError("disk full")
            return real_open(path, mode, *a, **k)

        monkeypatch.setattr(project_h, "open", failing_open, raising=False)
        out = export(proj, tmp_path, clean=True)
        assert out["failed"][0]["error"] == "disk full"
        assert out["incomplete"] is True and out["old_files_removed"] == 0
        assert (tmp_path / "P.st").read_bytes() == good
        assert _record(tmp_path) == ["P.st"]

    def test_unreadable_text_is_reported_and_writes_no_file(self, tmp_path, export):
        pou = Obj("P", decl="PROGRAM P", impl=Text("a;"))
        proj = Obj("", children=[pou])
        export(proj, tmp_path)
        good = (tmp_path / "P.st").read_bytes()
        pou.textual_implementation.broken = True
        out = export(proj, tmp_path, clean=True)
        assert out["file_count"] == 0 and out["incomplete"] is True
        row = out["failed"][0]
        assert row["object"] == "P" and row["part"] == "implementation"
        assert (tmp_path / "P.st").read_bytes() == good

    def test_a_first_export_of_unreadable_text_writes_nothing(self, tmp_path, export):
        pou = Obj("P", decl="PROGRAM P", impl=Text("a;", broken=True))
        out = export(Obj("", children=[pou]), tmp_path)
        assert out["failed"][0]["part"] == "implementation"
        assert not (tmp_path / "P.st").exists()

    def test_empty_text_that_reads_fine_is_exported(self, tmp_path, export):
        out = export(Obj("", children=[Obj("P", decl="PROGRAM P", impl="")]), tmp_path)
        assert out["file_count"] == 1 and "failed" not in out

    def test_an_export_without_clean_keeps_the_history(self, tmp_path, export):
        export(Obj("", children=[Obj("P", impl="a;")]), tmp_path)
        (tmp_path / "Mine.st").write_text("by hand")
        renamed = Obj("", children=[Obj("Q", impl="a;")])
        export(renamed, tmp_path)
        assert _record(tmp_path) == ["P.st", "Q.st"]
        out = export(renamed, tmp_path, clean=True)
        assert out["old_files_removed"] == 1
        assert not (tmp_path / "P.st").exists()
        assert (tmp_path / "Q.st").exists() and (tmp_path / "Mine.st").exists()
        assert _record(tmp_path) == ["Q.st"]


# --- 38 -------------------------------------------------------------------
class TestBuildMessagesThatCannotBeRead:
    def _system(self, monkeypatch, objects, texts, plain):
        system = SimpleNamespace(
            get_message_objects=lambda *a: plain() if not a else objects(),
            get_messages=lambda *a: texts())
        monkeypatch.setattr(build_h.h, "system_obj", lambda: system)
        monkeypatch.setattr(build_h, "_build_guid", lambda: "GUID")

    def test_every_way_failing_is_not_a_clean_build(self, monkeypatch):
        def fail():
            raise IOError("message service is gone")
        self._system(monkeypatch, fail, fail, fail)
        summary = build_h._build_summary(build_h._drain_messages())
        assert summary["diagnostics"] == "unavailable"
        assert summary["severity_confirmed"] is False
        assert "message service is gone" in summary["diagnostics_error"]

        async def call(op, args, timeout_s=0):
            return result(data=summary if op == "build.build" else {"missing": []})
        ctx = ToolContext(ipc=SimpleNamespace(call=call), install=None, manager=None)
        out = run(build_tool._validate_handler(ctx, {}))
        assert out["verdict"] == "unverified"
        assert "Do not treat this build as clean" in out["note"]

    def test_an_answer_with_no_messages_is_still_clean(self, monkeypatch):
        def fail():
            raise IOError("no text interface")
        self._system(monkeypatch, lambda: [], fail, fail)
        summary = build_h._build_summary(build_h._drain_messages())
        assert summary == {"errors": 0, "warnings": 0, "messages": []}


# --- 39 -------------------------------------------------------------------
class TestSymbolSetEmptyName:
    @pytest.fixture
    def pou(self, monkeypatch):
        obj = Obj(decl="PROGRAM P\nVAR\n\ta : INT;\nEND_VAR")
        monkeypatch.setattr(symbol_h.h, "resolve_project", lambda args: object())
        monkeypatch.setattr(symbol_h.h, "find_object", lambda proj, target, *a, **k: obj)
        return obj

    @pytest.mark.parametrize("more", [{"name": ""}, {"name": "  "}, {"names": [""]},
                                      {"names": ["a", None]}])
    def test_an_empty_name_is_refused(self, pou, more):
        with pytest.raises(RuntimeError, match="nothing was changed"):
            symbol_h.op_set(dict({"target": "P"}, **more))
        assert pou.textual_declaration.written == []

    def test_no_name_at_all_is_the_whole_object(self, pou):
        symbol_h.op_set({"target": "P"})
        assert pou.textual_declaration.text.startswith("{attribute 'symbol'")


# --- 41 -------------------------------------------------------------------
class TestTypedStrings:
    def test_a_typed_string_is_text(self):
        assert not h.values_match("STRING#'001'", "1")
        assert h.values_match("STRING#'001'", "001")
        assert not h.values_match("STRING#'Abc'", "abc")
        assert h.values_match("STRING#'Abc'", "Abc")
        assert h.values_match("STRING#'Batch#42'", "Batch#42")
        assert h.values_match("STRING#'Batch#42'", "'Batch#42'")
        assert h.values_match('WSTRING#"wide#1"', "wide#1")
        assert h.values_match("'Abc'", "STRING#'Abc'")

    def test_numbers_are_still_numbers(self):
        assert h.values_match("INT#001", "1")
        assert h.values_match("TRUE", True)


# --- 42 -------------------------------------------------------------------
class DiagramParent(Obj):
    def __init__(self, fail_new=True, fail_backup=False):
        Obj.__init__(self, "Application")
        self.fail_new = fail_new
        self.fail_backup = fail_backup

    def import_xml(self, path, *a):
        if path.endswith(".old"):
            if self.fail_backup:
                raise IOError("backup refused")
            old = Obj("P", decl="PROGRAM P")
            old.remove = lambda: self._children.remove(old)
            self.add(old)
            return
        if self.fail_new:
            raise IOError("import failed")
        self.add(Obj("P", decl="PROGRAM P"))


class TestDiagramOverwrite:
    @pytest.fixture
    def setup(self, tmp_path, monkeypatch):
        def build(**kind):
            parent = DiagramParent(**kind)
            old = Obj("P", decl="PROGRAM P")
            old.remove = lambda: parent._children.remove(old)
            parent.add(old)
            proj = SimpleNamespace(
                export_xml=lambda objs, path, *a: Path(path).write_text("<old/>"))
            monkeypatch.setattr(graph_h.h, "resolve_project", lambda args: proj)
            monkeypatch.setattr(graph_h.h, "resolve_application", lambda p, name=None: parent)
            monkeypatch.setattr(graph_h, "_tmp", lambda name: str(tmp_path / "P.xml"))
            return parent
        return build

    def test_a_raising_import_puts_the_old_object_back(self, setup, tmp_path):
        parent = setup()
        with pytest.raises(RuntimeError, match="The old P is back"):
            graph_h.op_write_diagram({"name": "P", "xml": "<x/>", "overwrite": True})
        assert [c.get_name() for c in parent.get_children()] == ["P"]
        assert not (tmp_path / "P.xml.old").exists()

    def test_the_copy_is_kept_when_it_cannot_be_put_back(self, setup, tmp_path):
        parent = setup(fail_backup=True)
        with pytest.raises(RuntimeError) as err:
            graph_h.op_write_diagram({"name": "P", "xml": "<x/>", "overwrite": True})
        assert "could NOT be put back" in str(err.value)
        assert str(tmp_path / "P.xml.old") in str(err.value)
        assert parent.get_children() == []
        assert (tmp_path / "P.xml.old").read_text() == "<old/>"

    def test_a_good_import_replaces_and_cleans_up(self, setup, tmp_path):
        setup(fail_new=False)
        out = graph_h.op_write_diagram({"name": "P", "xml": "<x/>", "overwrite": True})
        assert out["replaced"] is True
        assert list(tmp_path.iterdir()) == []


# --- 43 -------------------------------------------------------------------
class TestCreateOverwrite:
    def test_a_failed_create_leaves_the_old_project(self, tmp_path, monkeypatch):
        path = tmp_path / "P.project"
        path.write_bytes(b"the only copy")

        def create(p):
            raise IOError("disk error")
        monkeypatch.setattr(project_h.h, "projects_obj", lambda: SimpleNamespace(create=create))
        with pytest.raises(RuntimeError, match="back in place, unchanged"):
            project_h.op_create({"path": str(path), "overwrite": True})
        assert path.read_bytes() == b"the only copy"
        assert [p.name for p in tmp_path.iterdir()] == ["P.project"]

    def test_a_good_create_replaces_it(self, tmp_path, monkeypatch):
        path = tmp_path / "P.project"
        path.write_bytes(b"old")

        def create(p):
            assert not os.path.exists(p)
            Path(p).write_bytes(b"new")
            return SimpleNamespace(path=p)
        monkeypatch.setattr(project_h.h, "projects_obj", lambda: SimpleNamespace(create=create))
        monkeypatch.setattr(project_h, "_project_summary", lambda p: {"path": p.path})
        out = project_h.op_create({"path": str(path), "overwrite": True})
        assert out["created"] is True and "note" not in out
        assert path.read_bytes() == b"new"
        assert [p.name for p in tmp_path.iterdir()] == ["P.project"]


# --- 44 -------------------------------------------------------------------
class UnknownDirty:
    path = "demo.project"
    closed = 0

    @property
    def dirty(self):
        raise IOError("not available")

    def close(self):
        self.closed += 1


class TestCloseWithUnknownState:
    def test_it_stays_open(self, monkeypatch):
        proj = UnknownDirty()
        monkeypatch.setattr(project_h.h, "resolve_project", lambda args: proj)
        with pytest.raises(RuntimeError, match="could not be read"):
            project_h.op_close({})
        assert proj.closed == 0

    def test_discard_changes_still_closes(self, monkeypatch):
        proj = UnknownDirty()
        monkeypatch.setattr(project_h.h, "resolve_project", lambda args: proj)
        out = project_h.op_close({"discard_changes": True})
        assert proj.closed == 1 and out["was_dirty"] is None


# --- 45 -------------------------------------------------------------------
class TestLadderEmptyBranch:
    @pytest.mark.parametrize("branch", [{"and": []}, {"and": [{"and": []}]},
                                        {"and": [None, ""]}])
    def test_a_nested_empty_branch_is_refused(self, branch):
        with pytest.raises(plcopen.DiagramError, match="empty branch"):
            plcopen.ladder("P", [{"logic": {"or": ["x", branch]}, "coils": ["y"]}])

    def test_a_rung_without_logic_is_still_allowed(self):
        assert "<coil" in plcopen.ladder("P", [{"coils": ["y"]}])
        assert "<coil" in plcopen.ladder(
            "P", [{"logic": {"or": ["x", {"and": ["a", "b"]}]}, "coils": ["y"]}])


# --- 46, 59 ---------------------------------------------------------------
class Row:
    def __init__(self, rid, text):
        self.id = rid
        self.defaulttext = text

    def setdefaulttext(self, text):
        self.defaulttext = text

    def setlanguagetext(self, lang, text):
        return True

    def languagetextcount(self):
        return 0


class Rows(list):
    def add(self, rid, text):
        row = Row(rid, text)
        self.append(row)
        return row


class TextList(Obj):
    is_textlist = True

    def __init__(self, name):
        Obj.__init__(self, name)
        self.rows = Rows()

    def languagecount(self):
        return 0


class Pool(Obj):
    is_imagepool = True

    def __init__(self, name, ids):
        Obj.__init__(self, name)
        pool = self

        class Images(list):
            def remove(self, image_id):
                pool.images[:] = [i for i in pool.images if i.id != image_id]
        self.images = Images(
            SimpleNamespace(id=i, filepath="f.png", linktype="Embedded") for i in ids)


class App(Obj):
    def create_textlist(self, name):
        return self.add(TextList(name))


@pytest.fixture
def two_apps(monkeypatch):
    app_a, app_b = App("AppA"), App("AppB")
    proj = Obj("", children=[app_a, app_b])
    monkeypatch.setattr(hmi_h.h, "resolve_project", lambda args: proj)
    monkeypatch.setattr(
        hmi_h.h, "resolve_application",
        lambda p, name=None: {"AppA": app_a, "AppB": app_b}[name or "AppA"])
    return app_a, app_b


class TestApplicationScope:
    def test_textlist_write_stays_in_the_application_given(self, two_apps):
        app_a, app_b = two_apps
        labels = app_a.add(TextList("Labels"))
        labels.rows.add("1", "A only")
        out = hmi_h.op_textlist_write({"application": "AppB", "textlist": "Labels",
                                       "rows": [{"id": "1", "text": "B only"}]})
        assert labels.rows[0].defaulttext == "A only"
        assert out["created"] is True and out["textlist"] == "AppB/Labels"

    def test_textlist_read_does_not_fall_back_to_another_application(self, two_apps):
        two_apps[0].add(TextList("Labels"))
        with pytest.raises(RuntimeError, match="not found in application AppB"):
            hmi_h.op_textlist_read({"application": "AppB", "textlist": "Labels"})

    def test_without_an_application_the_whole_project_is_searched(self, two_apps):
        labels = two_apps[0].add(TextList("Labels"))
        labels.rows.add("1", "A only")
        hmi_h.op_textlist_write({"textlist": "Labels", "rows": [{"id": "1", "text": "new"}]})
        assert labels.rows[0].defaulttext == "new"

    def test_remove_image_stays_in_the_application_given(self, two_apps):
        pool = two_apps[0].add(Pool("Logos", ["Icon"]))
        with pytest.raises(RuntimeError, match="not found in application AppB"):
            hmi_h.op_imagepool_remove_image(
                {"application": "AppB", "pool": "Logos", "id": "Icon"})
        assert [i.id for i in pool.images] == ["Icon"]
        hmi_h.op_imagepool_remove_image({"application": "AppA", "pool": "Logos", "id": "Icon"})
        assert list(pool.images) == []


# --- 47, 51 ---------------------------------------------------------------
class Calls(list):
    def add(self, name, comment=None):
        self.append(name)


class Task(Obj):
    def __init__(self):
        Obj.__init__(self, "MainTask")
        self.pous = Calls()
        self.interval = "t#20ms"
        self.priority = "1"

    @property
    def watchdog(self):
        raise IOError("no watchdog on this target")


@pytest.fixture
def task(monkeypatch):
    t = Task()
    monkeypatch.setattr(task_h, "_resolve_task", lambda proj, args: t)
    return t


class TestTaskCalls:
    def _project(self, monkeypatch, *children):
        proj = Obj("", children=children)
        monkeypatch.setattr(task_h.h, "resolve_project", lambda args: proj)

    def test_a_folder_is_not_a_program(self, task, monkeypatch):
        self._project(monkeypatch, Obj("Utilities", folder=True))
        with pytest.raises(RuntimeError, match="Utilities is a folder"):
            task_h.op_add_call({"pou": "Utilities"})
        assert task.pous == []

    def test_a_function_block_is_not_a_program(self, task, monkeypatch):
        self._project(monkeypatch, Obj("Motor", decl="FUNCTION_BLOCK Motor\nVAR\nEND_VAR"))
        with pytest.raises(RuntimeError, match="Motor is FUNCTION_BLOCK"):
            task_h.op_add_call({"pou": "Motor"})
        assert task.pous == []

    def test_a_program_is_added(self, task, monkeypatch):
        self._project(monkeypatch, Obj(
            "Main", decl="(* main *)\n{attribute 'qualified_only'}\nPROGRAM Main\nVAR\nEND_VAR"))
        assert task_h.op_add_call({"pou": "Main"})["added"] is True
        assert task.pous == ["Main"]

    def test_allow_missing_still_lets_a_library_program_through(self, task, monkeypatch):
        self._project(monkeypatch, Obj("Utilities", folder=True))
        assert task_h.op_add_call({"pou": "Lib.Run", "allow_missing": True})["added"] is True

    def test_declared_kind(self):
        assert h.declared_kind("PROGRAM P") == "PROGRAM"
        assert h.declared_kind("// PROGRAM\nFUNCTION_BLOCK FB") == "FUNCTION_BLOCK"
        assert h.declared_kind("FUNCTION F : INT") == "FUNCTION"
        assert h.declared_kind("") is None


class TestWatchdogFailure:
    def test_it_is_an_error_and_says_what_was_changed(self, task, monkeypatch):
        monkeypatch.setattr(task_h.h, "resolve_project", lambda args: object())
        with pytest.raises(RuntimeError) as err:
            task_h.op_set({"interval": "t#10ms", "watchdog_enabled": True})
        assert "watchdog of MainTask could not be changed" in str(err.value)
        assert "Already changed by this call: interval." in str(err.value)
        with pytest.raises(RuntimeError, match="Nothing was changed"):
            task_h.op_set({"watchdog_enabled": True})

    def test_a_batch_stops_at_it(self):
        ran = []

        class Content:
            def __init__(self, text):
                self.text = text

        async def call_one(name, arguments):
            ran.append(name)
            if name == "codesys.task.set":
                return [Content(json.dumps({
                    "status": "error", "error": "task.set: the watchdog could not be changed"}))]
            return [Content('{"status": "ok"}')]
        out = json.loads(asyncio.run(run_batch({"calls": [
            {"tool": "codesys.task.set",
             "arguments": {"name": "MainTask", "watchdog_enabled": True}},
            {"tool": "codesys.task.list", "arguments": {}},
        ]}, call_one)))
        assert out["status"] == "error" and out["failed"] == 1 and out["not_run"] == 1
        assert ran == ["codesys.task.set"]


# --- 48 -------------------------------------------------------------------
class TestRenameWithUnreadableReferences:
    @pytest.fixture
    def project(self, monkeypatch):
        target = Obj("P", decl="PROGRAM P", impl="x := 1;")
        target.renamed_to = None
        target.rename = lambda new: setattr(target, "renamed_to", new)
        other = Obj("Q", decl="PROGRAM Q", impl=Text("P();", broken=True))
        proj = Obj("", children=[target, other])
        monkeypatch.setattr(pou_h.h, "resolve_project", lambda args: proj)
        monkeypatch.setattr(pou_h.h, "find_object", lambda p, t, *a, **k: target)
        monkeypatch.setattr(pou_h, "_compiler_rename", lambda *a: None)
        return target, other

    def test_nothing_is_renamed(self, project):
        target, other = project
        with pytest.raises(RuntimeError) as err:
            pou_h.op_rename({"target": "P", "new_name": "Renamed", "update_references": True})
        assert "nothing was changed" in str(err.value)
        assert "Q, implementation" in str(err.value)
        assert target.renamed_to is None

    def test_a_dry_run_says_the_search_is_incomplete(self, project):
        out = pou_h.op_rename({"target": "P", "new_name": "Renamed",
                               "update_references": True, "dry_run": True})
        assert out["incomplete"] is True
        assert out["unread"][0]["object"] == "Q, implementation"

    def test_readable_references_are_renamed(self, project):
        target, other = project
        other.textual_implementation.broken = False
        pou_h.op_rename({"target": "P", "new_name": "Renamed", "update_references": True})
        assert target.renamed_to == "Renamed"
        assert other.textual_implementation.text == "Renamed();"


# --- 49, 58, 65 -----------------------------------------------------------
class TestIoVariableCheck:
    @pytest.fixture
    def proj(self):
        prog = Obj("P", decl="PROGRAM P\nVAR\n\tx : BOOL;\n\tfb : Motor;\nEND_VAR")
        return Obj("", children=[Obj("AppA", children=[prog])])

    def test_the_application_has_to_hold_the_object(self, proj):
        why = device_h._check_io_variable(proj, "MissingApp.P.x")
        assert "'MissingApp' has no 'P'" in why and "AppA/P" in why

    def test_the_right_application_passes(self, proj):
        assert device_h._check_io_variable(proj, "AppA.P.x") is None
        assert device_h._check_io_variable(proj, "P.x") is None
        assert "not declared" in device_h._check_io_variable(proj, "AppA.P.y")

    def test_an_object_outside_the_applications_is_seen_from_each(self, proj, monkeypatch):
        proj.add(Obj("GVL_IO", decl="VAR_GLOBAL\n\tw : WORD;\nEND_VAR"))
        monkeypatch.setattr(device_h.h, "find_applications",
                            lambda p: [o for o in p.get_children(True) if o.get_name() == "AppA"])
        assert device_h._check_io_variable(proj, "AppA.GVL_IO.w") is None
        assert "has no 'GVL_IO'" in device_h._check_io_variable(proj, "MissingApp.GVL_IO.w")

    def test_a_member_of_an_instance_is_checked_by_its_instance(self, proj):
        assert device_h._check_io_variable(proj, "P.fb.running") is None
        assert "not declared" in device_h._check_io_variable(proj, "P.nothing.running")


class Mapping:
    def __init__(self, value, reject=None, stuck=False):
        self._value = value
        self.reject = reject
        self.stuck = stuck
        self.changed = False

    @property
    def variable(self):
        return self._value

    @variable.setter
    def variable(self, new):
        if new == self.reject:
            raise IOError("not a valid variable")
        if self.stuck and self.changed:
            raise IOError("locked")
        self.changed = True
        self._value = new


class TestMapIoRollback:
    def _run(self, monkeypatch, a, b):
        rows = [{"channel": "A", "address": "%IX0.0", "variable": "oldA", "_mapping": a},
                {"channel": "B", "address": "%IX0.1", "variable": "oldB", "_mapping": b}]
        monkeypatch.setattr(device_h.h, "resolve_project", lambda args: object())
        monkeypatch.setattr(device_h, "_device_arg", lambda proj, args, op: Obj("Device"))
        monkeypatch.setattr(device_h, "_io_channels", lambda dev: rows)
        return device_h.op_map_io({"target": "Device", "mappings": [
            {"channel": "A", "variable": "newA"}, {"channel": "B", "variable": "newB"}]})

    def test_the_rejected_channel_is_named_and_the_stuck_one_listed(self, monkeypatch):
        a, b = Mapping("oldA", stuck=True), Mapping("oldB", reject="newB")
        with pytest.raises(RuntimeError) as err:
            self._run(monkeypatch, a, b)
        text = str(err.value)
        assert "rejected the mapping of 'B'" in text
        assert "still carry the new mapping: A" in text
        assert "nothing was changed" not in text
        assert a.variable == "newA"

    def test_a_clean_rollback_says_nothing_was_changed(self, monkeypatch):
        a, b = Mapping("oldA"), Mapping("oldB", reject="newB")
        with pytest.raises(RuntimeError) as err:
            self._run(monkeypatch, a, b)
        assert "nothing was changed" in str(err.value)
        assert "rejected the mapping of 'B'" in str(err.value)
        assert a.variable == "oldA"


class TestSetParameterOnSeveralConnectors:
    @pytest.fixture
    def params(self, monkeypatch):
        one = SimpleNamespace(name="Delay", value="10")
        two = SimpleNamespace(name="Delay", value="20")
        monkeypatch.setattr(device_h.h, "resolve_project", lambda args: object())
        monkeypatch.setattr(device_h, "_resolve_device", lambda proj, args: Obj("Device"))
        monkeypatch.setattr(device_h, "_iter_device_params",
                            lambda dev: iter([("1", one), ("2", two)]))
        return one, two

    def test_an_ambiguous_name_changes_nothing(self, params):
        with pytest.raises(RuntimeError) as err:
            device_h.op_set_parameter({"target": "Device", "name": "Delay", "value": "30"})
        assert "several connectors (1, 2)" in str(err.value)
        assert (params[0].value, params[1].value) == ("10", "20")

    def test_a_connector_picks_one(self, params):
        out = device_h.op_set_parameter(
            {"target": "Device", "name": "Delay", "value": "30", "connector": "2"})
        assert out["connector_id"] == "2"
        assert (params[0].value, params[1].value) == ("10", "30")


# --- 50, 52 ---------------------------------------------------------------
class OnlineApp:
    is_logged_in = True
    application_state = "stop"

    def __init__(self, values, prepared_fails=False, forced_fails=False):
        self.values = values
        self.reads = []
        self.prepared_fails = prepared_fails
        self.forced_fails = forced_fails
        self.prepared = []
        self.commits = 0

    def read_value(self, expr):
        self.reads.append(expr)
        return self.values[expr]

    def get_prepared_expressions(self):
        if self.prepared_fails:
            raise IOError("online connection lost")
        return []

    def get_forced_expressions(self):
        if self.forced_fails:
            raise IOError("online connection lost")
        return ["P.forced"]

    def set_prepared_value(self, expr, value):
        self.prepared.append(expr)

    def write_prepared_values(self):
        self.commits += 1


@pytest.fixture
def online(monkeypatch):
    def install(values, **more):
        oapp = OnlineApp(values, **more)
        monkeypatch.setattr(online_h, "_online_app", lambda args: (object(), oapp))
        monkeypatch.setattr(online_h, "_target", lambda app: {"simulation": True})
        monkeypatch.setattr(online_h, "_task_names", lambda app: ["MainTask"])
        return oapp
    return install


class TestCaseLevelExpectations:
    def test_expect_beside_steps_is_checked_after_the_last_step(self, online):
        oapp = online({"P.x": "FALSE"})
        out = online_h.op_test({"cases": [
            {"reset": False, "steps": [{"cycles": 0}], "expect": {"P.x": True}}]})
        assert out["all_passed"] is False and oapp.reads == ["P.x"]
        row = out["cases"][0]["failures"][0]
        assert row["step"] == 1 and row["actual"] == "FALSE"

    def test_it_passes_when_it_holds(self, online):
        online({"P.x": "TRUE"})
        out = online_h.op_test({"cases": [
            {"reset": False, "steps": [{"cycles": 0}], "expect": {"P.x": True}}]})
        assert out["all_passed"] is True

    @pytest.mark.parametrize("key, value", [("set", {"P.x": True}), ("cycles", 3),
                                            ("until", True)])
    def test_other_case_level_keys_beside_steps_are_refused(self, online, key, value):
        oapp = online({"P.x": "TRUE"})
        case = {"reset": False, "steps": [{"cycles": 0}], key: value}
        with pytest.raises(RuntimeError, match="beside 'steps'"):
            online_h.op_test({"cases": [{"reset": False, "cycles": 0}, case]})
        assert oapp.reads == []


class TestPreparedValuesThatCannotBeRead:
    def test_the_commit_does_not_run(self, online):
        oapp = online({"P.x": "FALSE"}, prepared_fails=True)
        with pytest.raises(RuntimeError, match="did not say which values are already prepared"):
            online_h._commit_values(oapp, {"P.x": "TRUE"}, oapp.write_prepared_values,
                                    "write", False)
        assert oapp.commits == 0 and oapp.prepared == []

    def test_discard_prepared_does_not_get_past_it(self, online):
        oapp = online({"P.x": "FALSE"}, prepared_fails=True)
        with pytest.raises(RuntimeError, match="nothing was changed"):
            online_h._commit_values(oapp, {"P.x": "TRUE"}, oapp.write_prepared_values,
                                    "write", True)
        assert oapp.commits == 0

    def test_a_readable_empty_list_still_commits(self, online):
        oapp = online({"P.x": "FALSE"})
        online_h._commit_values(oapp, {"P.x": "TRUE"}, oapp.write_prepared_values,
                                "write", False)
        assert oapp.commits == 1

    def test_forced_reports_unknown_as_unknown(self, online):
        online({}, prepared_fails=True, forced_fails=True)
        out = online_h.op_forced({})
        assert out["forced"] is None and out["prepared"] is None
        assert sorted(out["unavailable"]) == ["forced", "prepared"]

    def test_forced_reports_lists_when_they_can_be_read(self, online):
        online({})
        assert online_h.op_forced({}) == {"forced": ["P.forced"], "prepared": []}


# --- 53, 54, 55 -----------------------------------------------------------
class Ipc:
    def __init__(self, script):
        self.script = script
        self.calls = []

    async def call(self, op, args, timeout_s=0):
        self.calls.append((op, dict(args)))
        answer = self.script(op, args, len([c for c in self.calls if c[0] == op]))
        if isinstance(answer, Exception):
            raise answer
        return answer


def _library_file(root, vendor, name, version):
    folder = root / vendor / name / version
    folder.mkdir(parents=True)
    (folder / (name + ".library")).write_text("x")
    return folder / (name + ".library")


def _missing(name, version, vendor):
    raw = "%s, %s (%s)" % (name, version, vendor)
    return {"name": name, "version": version, "vendor": vendor, "raw": raw}


def _install_missing(ipc, tmp_path, **args):
    ctx = ToolContext(ipc=ipc, install=SimpleNamespace(install_dir=tmp_path / "none" / "x"),
                      manager=None)
    return run(library_tool._install_missing_handler(ctx, args))


class TestInstallMissing:
    def test_a_raising_add_after_a_remove_blocks_the_save(self, tmp_path):
        root = tmp_path / "Managed Libraries"
        _library_file(root, "Vendor", "First", "2.0")
        _library_file(root, "Vendor", "Second", "2.0")
        missing = [_missing("First", "1.0", "Vendor"), _missing("Second", "1.0", "Vendor")]

        def script(op, args, count):
            if op == "library.diagnose":
                return result(data={"missing": missing})
            if op == "library.add" and count == 2:
                return TimeoutError("no answer")
            if op == "library.list_project":
                return result(data={"references": [{"name": "First, 2.0 (Vendor)"}]})
            return result(data={})
        ipc = Ipc(script)
        out = _install_missing(ipc, tmp_path, search_paths=[str(root)])
        assert "project.save" not in [c[0] for c in ipc.calls]
        assert out["saved_after_fix"] is False
        second = out["actions"][1]
        assert second["outcome"] == "fix_uncertain_after_remove"
        assert second["original_reference_present"] is False
        assert second["replacement_reference_present"] is False
        assert "NOT saved" in second["warning"]

    def test_the_replacement_is_added_with_its_vendor(self, tmp_path):
        root = tmp_path / "Managed Libraries"
        _library_file(root, "Vendor", "First", "2.0")

        def script(op, args, count):
            if op == "library.diagnose":
                return result(data={"missing": [_missing("First", "1.0", "Vendor")]})
            return result(data={})
        ipc = Ipc(script)
        out = _install_missing(ipc, tmp_path, search_paths=[str(root)])
        assert ("library.add", {"name": "First, 2.0 (Vendor)"}) in ipc.calls
        assert out["actions"][0]["outcome"] == "version_fixed"
        assert out["saved_after_fix"] is True

    def test_another_vendors_file_is_not_installed(self, tmp_path):
        root = tmp_path / "libs"
        _library_file(root, "VendorB", "Motion", "1.0")

        def script(op, args, count):
            if op == "library.diagnose":
                return result(data={"missing": [_missing("Motion", "1.0", "VendorA")]})
            return result(data={})
        ipc = Ipc(script)
        out = _install_missing(ipc, tmp_path, search_paths=[str(root)], strict_version=True)
        assert [c[0] for c in ipc.calls] == ["library.diagnose", "library.diagnose"]
        action = out["actions"][0]
        assert action["outcome"] == "vendor_mismatch"
        assert action["found_vendors"] == ["VendorB"] and action["wanted_vendor"] == "VendorA"

    def test_the_same_vendor_is_installed(self, tmp_path):
        root = tmp_path / "libs"
        file = _library_file(root, "Vendor A", "Motion", "1.0")

        def script(op, args, count):
            if op == "library.diagnose":
                return result(data={"missing": [_missing("Motion", "1.0", "Vendor-A")]})
            return result(data={})
        ipc = Ipc(script)
        out = _install_missing(ipc, tmp_path, search_paths=[str(root)])
        assert ("library.install", {"path": str(file), "overwrite": False}) in ipc.calls
        assert out["actions"][0]["outcome"] == "installed"

    def test_a_file_outside_a_vendor_folder_is_not_turned_away(self, tmp_path):
        root = tmp_path / "downloads"
        root.mkdir()
        (root / "Motion.library").write_text("x")
        assert library_tool._layout_vendor(
            {"path": str(root / "Motion.library"), "name": "Motion"}) == ""

    def test_a_failed_second_diagnosis_is_not_zero_missing(self, tmp_path):
        def script(op, args, count):
            if op == "library.diagnose" and count == 1:
                return result(data={"missing": [_missing("Gone", "1.0", "Vendor")]})
            return result(status="error", error="IDE busy")
        out = _install_missing(Ipc(script), tmp_path, search_paths=[str(tmp_path / "empty")])
        assert out["status"] == "unverified"
        assert out["before_missing_count"] == 1 and out["after_missing_count"] is None
        assert out["verify_error"] == "IDE busy"


# --- 56 -------------------------------------------------------------------
class TestSeveralLibraryManagers:
    @pytest.fixture
    def proj(self, monkeypatch):
        def app(name):
            return Obj(name, children=[
                Obj("Library Manager", kind=library_h._TYPEGUID_LIBMANAGER)])
        apps = {"AppA": app("AppA"), "AppB": app("AppB")}
        proj = Obj("", children=[Obj("Device", children=list(apps.values()))])
        monkeypatch.setattr(library_h.h, "resolve_application",
                            lambda p, name=None: apps[name.split("/")[-1]])
        return proj, apps

    def test_the_error_names_an_argument_the_tools_take(self, proj):
        with pytest.raises(RuntimeError) as err:
            library_h._find_project_libmanager(proj[0], {})
        assert "application: 'Device/AppA'" in str(err.value)
        assert "Device/AppB" in str(err.value) and "path=" not in str(err.value)

    def test_application_picks_one(self, proj):
        found = library_h._find_project_libmanager(proj[0], {"application": "Device/AppB"})
        assert found.parent is proj[1]["AppB"]

    @pytest.mark.parametrize("tool", ["list_project", "add", "remove", "update",
                                      "diagnose", "install_missing"])
    def test_the_tools_accept_application(self, tool):
        schema = REGISTRY.get("codesys.library." + tool).input_schema
        assert "application" in schema["properties"]


# --- 57 -------------------------------------------------------------------
class Manager:
    process = None

    def __init__(self):
        self.stops = 0

    def current_pid(self):
        return 100 + self.stops

    async def stop(self, even_if_adopted=False):
        self.stops += 1

    async def ensure_started(self):
        pass


class TestForceRecompileWithOtherUnsavedProjects:
    def _run(self, projects, args=None):
        def script(op, a, count):
            if op == "project.list_open":
                return result(data={"projects": projects})
            if op == "project.save":
                return result(data={"project": {"path": "A.project"}})
            if op == "build.build":
                return result(data={"errors": 0, "warnings": 0, "messages": []})
            return result(data={})
        ipc, manager = Ipc(script), Manager()
        ctx = ToolContext(ipc=ipc, install=None, manager=manager)
        return run(build_tool._force_recompile_handler(ctx, args or {})), ipc, manager

    def test_it_refuses_and_names_the_other_project(self):
        out, ipc, manager = self._run([
            {"path": "A.project", "primary": True, "dirty": True},
            {"path": "B.project", "primary": False, "dirty": True}])
        assert out["status"] == "error" and out["unsaved_projects"] == ["B.project"]
        assert manager.stops == 0
        assert [c[0] for c in ipc.calls] == ["project.list_open"]

    def test_the_project_asked_for_is_the_one_that_may_be_unsaved(self):
        out, ipc, manager = self._run([
            {"path": "A.project", "primary": True, "dirty": True},
            {"path": "B.project", "primary": False, "dirty": True}],
            {"project_path": "B.project"})
        assert out["unsaved_projects"] == ["A.project"] and manager.stops == 0

    def test_a_saved_second_project_does_not_stop_it(self):
        out, ipc, manager = self._run([
            {"path": "A.project", "primary": True, "dirty": True},
            {"path": "B.project", "primary": False, "dirty": False}])
        assert manager.stops == 1
        assert "project.save" in [c[0] for c in ipc.calls]


# --- 60 -------------------------------------------------------------------
class TestFbdRoundTrip:
    def test_two_titled_networks_stay_two(self):
        xml = plcopen.fbd("P", [{"title": "One", "assign": "x", "expr": "a"},
                                {"title": "Two", "assign": "y", "expr": "b"}])
        networks = plcopen.parse(xml)["networks"]
        assert [n["title"] for n in networks] == ["One", "Two"]
        assert [[e["expression"] for e in n["elements"]] for n in networks] == [
            ["a", "x"], ["b", "y"]]

    def test_numbering_by_ranges_is_still_read(self):
        xml = plcopen.fbd("P", [{"assign": "x", "expr": "a"}, {"assign": "y", "expr": "b"}])
        xml = xml.replace('localId="3"', 'localId="10000000001"').replace(
            'localId="4"', 'localId="10000000002"').replace(
            'refLocalId="3"', 'refLocalId="10000000001"')
        networks = plcopen.parse(xml)["networks"]
        assert [[e["expression"] for e in n["elements"]] for n in networks] == [
            ["a", "x"], ["b", "y"]]


# --- 62 -------------------------------------------------------------------
class TestSetInfoWithoutTheCurrentRecord:
    def test_nothing_is_written(self, monkeypatch):
        sent = []

        class Project:
            def get_project_info(self):
                raise IOError("not available")

            def set_project_info(self, *fields):
                sent.append(fields)
        monkeypatch.setattr(project_h.h, "resolve_project", lambda args: Project())
        with pytest.raises(RuntimeError, match="nothing was changed"):
            project_h.op_set_info({"title": "New Title"})
        assert sent == []

    def test_the_other_fields_are_kept_when_it_can_be_read(self, monkeypatch):
        sent = []

        class Project:
            def get_project_info(self):
                return SimpleNamespace(title="Old", version="1.0", author="Me",
                                       company="Co", description="D")

            def set_project_info(self, *fields):
                sent.append(fields)
        monkeypatch.setattr(project_h.h, "resolve_project", lambda args: Project())
        project_h.op_set_info({"title": "New Title"})
        assert sent == [("New Title", "1.0", "Me", "Co", "D")]


# --- 63 -------------------------------------------------------------------
class TestRenameOneOfTwoQualifiedUses:
    TEXT = "VAR_GLOBAL\n\tsum : INT := A.x + B.x;\nEND_VAR"

    def test_a_column_picks_the_one_use(self, monkeypatch):
        owner = Obj("A", decl="VAR_GLOBAL\n\tx : INT;\nEND_VAR")
        user = Obj("G", decl=self.TEXT)
        proj = Obj("", children=[owner, user])
        column = self.TEXT.split("\n")[1].index("A.x") + 3
        refs = [
            {"object_guid": owner.guid, "name": "x", "line": 2, "column": None},
            {"object_guid": user.guid, "name": "x", "line": 2, "column": column},
        ]
        monkeypatch.setattr(internal_h, "compiler_references", lambda *a: refs)
        edits, listing, problems, count = internal_h.plan_rename(
            proj, owner, "x", "x", "speed")
        assert problems == [] and count == 2
        after = dict((id(t), a) for t, b, a in edits)
        assert after[id(user.textual_declaration)] == self.TEXT.replace("A.x", "A.speed")
        assert "speed : INT;" in after[id(owner.textual_declaration)]

    def test_without_a_column_two_qualifiers_are_a_problem(self):
        text, problems = h.rename_at(self.TEXT, "x", "speed", [(2, None)], "decl", False)
        assert text == self.TEXT
        assert "through a, b" in problems[0] and "without saying which" in problems[0]

    def test_two_uses_named_twice_are_both_renamed(self):
        text, problems = h.rename_at(
            self.TEXT, "x", "speed", [(2, None), (2, None)], "decl", False)
        assert problems == []
        assert "A.speed + B.speed" in text

    def test_the_same_qualifier_twice_is_not_a_problem(self):
        source = "VAR_GLOBAL\n\tsum : INT := A.x + A.x;\nEND_VAR"
        text, problems = h.rename_at(source, "x", "speed", [(2, None)], "decl", False)
        assert problems == [] and "A.speed + A.speed" in text


# --- 64 -------------------------------------------------------------------
class TestBatchHints:
    def test_the_batch_is_marked_for_the_most_it_can_hold(self):
        batch = REGISTRY.get("codesys.batch").to_mcp_tool().annotations
        delete = REGISTRY.get("codesys.pou.delete").to_mcp_tool().annotations
        read = REGISTRY.get("codesys.online.read").to_mcp_tool().annotations
        assert batch.destructiveHint is True and delete.destructiveHint is True
        assert batch.openWorldHint is True and read.openWorldHint is True
        assert batch.readOnlyHint is False

"""The watcher's handlers, run on CPython against stand-in CODESYS objects.

The handlers only run for real inside CODESYS (IronPython), which CI does not
have. Their logic is plain Python over a small object surface, so the parts
that decide which controller is written to, what is deleted and what is
reported are exercised here with fakes.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import _codesys_helpers as h  # noqa: E402
from handlers import build_h, online_h, project_h, task_h  # noqa: E402

APP = h.TYPEGUID_APPLICATION
TASK_CONFIG = "ae1de277-a207-4a28-9efb-456c06bd52f3"
TASK = "98a2708a-9b18-4f31-82ed-a1465b24fa2d"


class Text:
    def __init__(self, text):
        self.text = text


class Node:
    """A project tree object."""

    def __init__(self, name, type_guid="", children=(), is_device=False,
                 is_folder=False, decl=None, impl=None):
        self._name = name
        self.type = type_guid
        self.is_device = is_device
        self.is_folder = is_folder
        self.guid = "guid-" + name + "-" + str(id(self))
        self.parent = None
        self._children = list(children)
        for ch in self._children:
            ch.parent = self
        if decl is not None:
            self.textual_declaration = Text(decl)
        if impl is not None:
            self.textual_implementation = Text(impl)

    def get_name(self):
        return self._name

    def get_children(self, recursive=False):
        return list(self._children)


def two_plcs():
    """Two devices, each with the default-named Application and MainTask."""
    def plc(name, body):
        return Node(name, is_device=True, children=[
            Node("Plc Logic", children=[
                Node("Application", APP, children=[
                    Node("PLC_PRG", decl="PROGRAM PLC_PRG", impl=body),
                    Node("Task Configuration", TASK_CONFIG, children=[
                        Node("MainTask", TASK),
                    ]),
                ]),
            ]),
        ])
    return Node("", children=[plc("PLC_A", "a := 1;"), plc("PLC_B", "b := 2;")])


class TestWhichApplication:
    ENTRIES = [("Application", "PLC_A"), ("Application", "PLC_B")]

    def test_a_name_that_fits_two_controllers_is_refused(self):
        # It used to resolve to the first. A login, write or reset then went
        # to a controller nobody had named.
        with pytest.raises(RuntimeError) as err:
            h.choose_application(self.ENTRIES, "Application")
        assert "PLC_A/Application" in str(err.value)
        assert "PLC_B/Application" in str(err.value)

    def test_the_device_name_or_the_full_label_picks_one(self):
        assert h.choose_application(self.ENTRIES, "PLC_B") == 1
        assert h.choose_application(self.ENTRIES, "PLC_A/Application") == 0
        assert h.choose_application(self.ENTRIES, "plc_b/application") == 1
        assert h.choose_application(self.ENTRIES, "PLC_B\\Application") == 1

    def test_no_name_is_only_fine_when_there_is_one(self):
        assert h.choose_application([("Application", "Device")]) == 0
        with pytest.raises(RuntimeError):
            h.choose_application(self.ENTRIES)

    def test_unknown_and_empty(self):
        with pytest.raises(RuntimeError) as err:
            h.choose_application(self.ENTRIES, "Nope")
        assert "PLC_A/Application" in str(err.value)
        with pytest.raises(RuntimeError):
            h.choose_application([], None)

    def test_an_application_without_a_device(self):
        assert h.choose_application([("App", None)], "App") == 0

    def test_resolved_in_a_tree(self):
        proj = two_plcs()
        app = h.resolve_application(proj, "PLC_B")
        assert h.tree_path(app) == "PLC_B/Plc Logic/Application"
        assert h.owning_device(app).get_name() == "PLC_B"
        with pytest.raises(RuntimeError):
            h.resolve_application(proj, "Application")


class OnlineApp:
    """Stands in for ScriptOnlineApplication's prepared-value behaviour."""

    def __init__(self, prepared=(), unreadable=(), fail_commit=False):
        self.prepared = dict((e, "?") for e in prepared)
        self.unreadable = set(unreadable)
        self.values = {}
        self.fail_commit = fail_commit
        self.commits = []

    def get_prepared_expressions(self):
        return list(self.prepared)

    def set_prepared_value(self, expr, value):
        if value in (None, ""):
            self.prepared.pop(expr, None)
        else:
            self.prepared[expr] = value

    def read_value(self, expr):
        if expr in self.unreadable:
            raise RuntimeError("unknown expression")
        return self.values.get(expr, "0")

    def write_prepared_values(self):
        if self.fail_commit:
            raise RuntimeError("write failed")
        self.commits.append(dict(self.prepared))
        self.values.update(self.prepared)
        self.prepared.clear()


class TestWriteOnlyWhatWasNamed:
    def _write(self, oapp, targets, discard=False):
        return online_h._commit_values(
            oapp, targets, oapp.write_prepared_values, "write", discard)

    def test_values_already_prepared_stop_the_write(self):
        # CODESYS commits everything that is prepared. A value left by a
        # failed call, or prepared by hand in the IDE, used to be written
        # along with the caller's.
        oapp = OnlineApp(prepared=["GVL.xValve"])
        with pytest.raises(RuntimeError) as err:
            self._write(oapp, {"PLC_PRG.i": 1})
        assert "GVL.xValve" in str(err.value) and "nothing was changed" in str(err.value)
        assert oapp.commits == [] and "PLC_PRG.i" not in oapp.prepared

    def test_they_can_be_dropped_first(self):
        oapp = OnlineApp(prepared=["GVL.xValve"])
        exprs, values, dropped = self._write(oapp, {"PLC_PRG.i": 1}, discard=True)
        assert oapp.commits == [{"PLC_PRG.i": "1"}]
        assert dropped == ["GVL.xValve"] and values == {"PLC_PRG.i": "1"}

    def test_one_bad_expression_and_nothing_is_written(self):
        oapp = OnlineApp(unreadable=["typo"])
        with pytest.raises(RuntimeError) as err:
            self._write(oapp, {"A": 1, "typo": 2})
        assert "typo" in str(err.value)
        assert oapp.prepared == {} and oapp.commits == []

    def test_a_failed_commit_takes_its_preparations_back(self):
        oapp = OnlineApp(fail_commit=True)
        with pytest.raises(RuntimeError):
            self._write(oapp, {"A": 1, "B": 2})
        assert oapp.prepared == {}

    def test_the_result_names_the_controller(self):
        app = h.resolve_application(two_plcs(), "PLC_B")
        assert online_h._target(app)["application"] == "PLC_B/Application"


class Project:
    def __init__(self, dirty=False, path="C:/p/x.project", info=None):
        self.dirty = dirty
        self.path = path
        self._info = info
        self.closed = False

    def close(self):
        self.closed = True

    def get_project_info(self):
        if self._info is None:
            raise RuntimeError("no project information")
        return self._info


class TestUnsavedWork:
    def test_closing_a_changed_project_is_refused(self):
        with pytest.raises(RuntimeError) as err:
            project_h._refuse_if_unsaved(Project(dirty=True), {}, "project.close")
        assert "unsaved changes" in str(err.value) and "discard_changes" in str(err.value)

    def test_unless_the_caller_says_to_discard(self):
        info = project_h._refuse_if_unsaved(
            Project(dirty=True), {"discard_changes": True}, "project.close")
        assert info == {"path": "C:/p/x.project", "was_dirty": True,
                        "changes_discarded": True}

    def test_a_saved_project_closes_freely(self):
        info = project_h._refuse_if_unsaved(Project(dirty=False), {}, "project.close")
        assert info["was_dirty"] is False and info["changes_discarded"] is False

    def test_the_close_op_does_not_close_what_it_refuses(self, monkeypatch):
        proj = Project(dirty=True)
        monkeypatch.setattr(project_h.h, "resolve_project", lambda args: proj)
        with pytest.raises(RuntimeError):
            project_h.op_close({})
        assert proj.closed is False
        out = project_h.op_close({"discard_changes": True})
        assert proj.closed is True and out["changes_discarded"] is True


class TestSetInfo:
    def test_nothing_to_write_to_is_an_error_not_updated(self, monkeypatch):
        # It used to return updated: true having changed nothing.
        proj = Project(info=None)
        monkeypatch.setattr(project_h.h, "resolve_project", lambda args: proj)
        with pytest.raises(RuntimeError) as err:
            project_h.op_set_info({"title": "Pump"})
        assert "nothing was changed" in str(err.value)

    def test_only_the_supplied_fields_are_written(self, monkeypatch):
        class Info:
            title = "Old"
            author = "A"
        proj = Project(info=Info())
        monkeypatch.setattr(project_h.h, "resolve_project", lambda args: proj)
        out = project_h.op_set_info({"title": "Pump", "company": "ACME"})
        assert proj._info.title == "Pump" and proj._info.author == "A"
        assert out["fields_set"] == ["title"] and out["fields_skipped"] == ["company"]
        assert out["not_confirmed"] == []


class TestMirrorExport:
    def _export(self, proj, out_dir):
        dirs, files = [], []
        state = {"root": str(out_dir), "seen": set(), "relocated": [], "failed": []}
        project_h._mirror_walk(proj, str(out_dir), dirs, files, state=state)
        return files, state

    def test_same_named_objects_on_two_plcs_both_survive(self, tmp_path):
        # Both mapped to PLC_PRG.st and the second replaced the first, while
        # the result still listed two files.
        files, state = self._export(two_plcs(), tmp_path)
        paths = [Path(f["path"]) for f in files]
        assert len(set(paths)) == 2
        texts = sorted(p.read_text(encoding="utf-8") for p in paths)
        assert "a := 1;" in texts[0] and "b := 2;" in texts[1]
        assert state["relocated"][0]["object"] == "PLC_B/Plc Logic/Application/PLC_PRG"
        assert paths[1] == tmp_path / "PLC_B" / "Plc Logic" / "Application" / "PLC_PRG.st"

    def test_a_single_plc_keeps_the_flat_layout(self, tmp_path):
        proj = Node("", children=[Node("Device", is_device=True, children=[
            Node("Application", APP, children=[Node("PLC_PRG", impl="x := 1;")])])])
        files, state = self._export(proj, tmp_path)
        assert [Path(f["path"]) for f in files] == [tmp_path / "PLC_PRG.st"]
        assert state["relocated"] == []

    def test_files_are_utf8(self, tmp_path):
        proj = Node("", children=[Node("GVL", decl="VAR_GLOBAL\n\t// Füllstand °C\nEND_VAR")])
        files, _ = self._export(proj, tmp_path)
        raw = Path(files[0]["path"]).read_bytes()
        assert "Füllstand °C" in raw.decode("utf-8")
        assert files[0]["bytes"] == len(raw)

    def test_clean_removes_the_old_export_and_nothing_else(self, tmp_path):
        (tmp_path / "Folder").mkdir()
        (tmp_path / "Folder" / "Old.st").write_text("x")
        (tmp_path / "Gone.st").write_text("x")
        (tmp_path / "README.md").write_text("keep")
        (tmp_path / ".git").mkdir()
        (tmp_path / ".git" / "packed.st").write_text("keep")
        (tmp_path / "Manual.st").write_text("keep")
        earlier = ["Folder/Old.st", "Gone.st", "Kept.st", "../outside.st", "README.md"]
        (tmp_path / "Kept.st").write_text("new")
        removed = project_h._clean_mirror(str(tmp_path), earlier, [str(tmp_path / "Kept.st")])
        assert removed == 2
        left = sorted(p.relative_to(tmp_path).as_posix()
                      for p in tmp_path.rglob("*") if p.is_file())
        assert left == [".git/packed.st", "Kept.st", "Manual.st", "README.md"]
        assert not (tmp_path / "Folder").exists()


class BuildProject(object):
    """Like ScriptProject, `active_application` is a property and there is
    no method to set it (the handler used to call one that does not exist)."""

    def __init__(self, tree, active):
        self._tree = tree
        self._active = active
        self.activated = []

    def get_children(self, recursive=False):
        return self._tree.get_children(recursive)

    @property
    def active_application(self):
        return self._active

    @active_application.setter
    def active_application(self, app):
        self.activated.append(app.get_name() + "@" + h.owning_device(app).get_name())
        self._active = app


class TestBuildANamedApplication:
    def test_it_is_found_built_and_the_active_one_put_back(self, monkeypatch):
        # The type GUID used to be the task configuration's: no application
        # was ever found, so every named build failed.
        tree = two_plcs()
        first = h.resolve_application(tree, "PLC_A")
        proj = BuildProject(tree, first)
        monkeypatch.setattr(build_h.h, "resolve_project", lambda args: proj)
        built = []
        out = build_h._on_application(
            {"application": "PLC_B"},
            lambda app: built.append(h.owning_device(app).get_name()) or "done")
        assert out == "done" and built == ["PLC_B"]
        assert proj.activated == ["Application@PLC_B", "Application@PLC_A"]
        assert proj.active_application is first

    def test_an_ambiguous_name_is_refused(self, monkeypatch):
        tree = two_plcs()
        proj = BuildProject(tree, None)
        monkeypatch.setattr(build_h.h, "resolve_project", lambda args: proj)
        with pytest.raises(RuntimeError):
            build_h._on_application({"application": "Application"}, lambda app: None)
        assert proj.activated == []

    def test_without_a_name_the_active_one_is_used_and_left_alone(self, monkeypatch):
        tree = two_plcs()
        active = h.resolve_application(tree, "PLC_A")
        proj = BuildProject(tree, active)
        monkeypatch.setattr(build_h.h, "resolve_project", lambda args: proj)
        assert build_h._on_application({}, lambda app: app) is active
        assert proj.activated == []


class TestWhichTask:
    def test_a_task_name_in_two_applications_is_refused(self):
        # task.delete MainTask used to delete the first PLC's.
        with pytest.raises(RuntimeError) as err:
            task_h._resolve_task(two_plcs(), {"name": "MainTask"})
        assert "PLC_A/Plc Logic/Application/Task Configuration/MainTask" in str(err.value)

    def test_the_application_says_which(self):
        task = task_h._resolve_task(
            two_plcs(), {"name": "MainTask", "application": "PLC_B"})
        assert h.tree_path(task).startswith("PLC_B/")

    def test_unknown(self):
        with pytest.raises(RuntimeError):
            task_h._resolve_task(two_plcs(), {"name": "Nope", "application": "PLC_A"})

"""The one way a graphical program gets into the project.

What CODESYS reports during the import is collected, the result is read
back and compared with what was sent, a failed write leaves the old
program as it was, and what is under a program survives an overwrite.

The handler runs inside CODESYS. Here it runs against stand-in objects
that fail in each way the real ones can.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import _codesys_helpers as h  # noqa: E402
from handlers import graph_h  # noqa: E402

from mcptoolkit_for_codesys import plcopen  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "diagrams"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


# --- stand-ins ---------------------------------------------------------------
class Text:
    def __init__(self, text, broken=False):
        self._text = text
        self.broken = broken

    @property
    def text(self):
        if self.broken:
            raise IOError("read failed")
        return self._text

    def replace(self, new):
        self._text = new


class Obj:
    """A project tree object. `fail` names the calls that raise."""

    def __init__(self, name, decl=None, impl=None, children=(), xml="", fail=()):
        self._name = name
        self.parent = None
        self._children = []
        self.xml = xml
        self.fail = set(fail)
        self.calls = []
        if decl is not None:
            self.textual_declaration = decl if isinstance(decl, Text) else Text(decl)
        if impl is not None:
            self.textual_implementation = Text(impl)
        for child in children:
            self.add(child)

    def add(self, child):
        child.parent = self
        self._children.append(child)
        return child

    def get_name(self):
        return self._name

    def get_children(self, recursive=False):
        return list(self._children)

    def _do(self, what):
        self.calls.append(what)
        if what in self.fail:
            raise IOError(what + " refused")

    def rename(self, new):
        self._do("rename")
        if isinstance(getattr(self, "textual_declaration", None), Text):
            # CODESYS rewrites the first line with the new name.
            self.textual_declaration._text = self.textual_declaration._text.replace(
                self._name, new, 1)
        self._name = new

    def remove(self):
        self._do("remove")
        self.parent._children.remove(self)

    def move(self, target, index=-1):
        self._do("move")
        if "move_back" in self.fail and getattr(target, "is_old", False):
            raise IOError("move back refused")
        self.parent._children.remove(self)
        target.add(self)


class Reporter(object):
    """Stands in for the ImportReporter class CODESYS gives a script."""


class Parent(Obj):
    """An application. `importer(parent, reporter, xml)` plays CODESYS."""

    def __init__(self, importer=None, **kw):
        Obj.__init__(self, "Application", **kw)
        self.importer = importer or import_all
        self.imports = 0

    def import_xml(self, reporter, path, folders=True):
        self.imports += 1
        with open(path, encoding="utf-8") as f:
            return self.importer(self, reporter, f.read())


def import_all(parent, reporter, xml, kept=None, warn=(), error=None, new_fail=()):
    """CODESYS takes everything: the program and its actions."""
    name = re.search(r'<pou name="([^"]+)"', xml).group(1)
    new = parent.add(Obj(name, decl="PROGRAM %s\nVAR\nEND_VAR\n" % name,
                         xml=xml if kept is None else kept, fail=new_fail))
    reporter.added(new)
    for action in graph_h.diagram_summary(xml)["actions"]:
        reporter.added(new.add(Obj(action, impl="")))
    for text in warn:
        reporter.warning(text)
    if error:
        reporter.error(error)
    return new


@pytest.fixture
def world(tmp_path, monkeypatch):
    """(make, state): `make(importer=..., old=...)` builds the application."""
    state = SimpleNamespace(parent=None, export_fail=())

    def export_xml(objs, path, *a):
        # By name, or the object itself: a name changes when it is set aside.
        if objs[0].get_name() in state.export_fail or any(objs[0] is o for o in state.export_fail):
            raise IOError("export refused")
        Path(path).write_text(objs[0].xml, encoding="utf-8")

    proj = SimpleNamespace(export_xml=export_xml)
    monkeypatch.setattr(graph_h.h, "resolve_project", lambda args: proj)
    monkeypatch.setattr(graph_h.h, "resolve_application", lambda p, name=None: state.parent)
    monkeypatch.setattr(graph_h, "_tmp", lambda name: str(tmp_path / (name + ".xml")))
    monkeypatch.setattr(graph_h.h, "_g", lambda name: {
        "ImportReporter": Reporter, "ConflictResolve": SimpleNamespace(Skip="skip", Copy="copy"),
    }[name])

    def make(importer=None, old=None, **kw):
        state.parent = Parent(importer, **kw)
        if old is not None:
            old.is_old = True
            state.parent.add(old)
        return state.parent
    state.tmp = tmp_path
    return make, state


SEQ = [{"step": "Init", "entry": "n := n + 1;"}, {"transition": "x"},
       {"step": "Run", "actions": [{"qualifier": "N", "code": "n := n + 2;"}]},
       {"transition": "NOT x"}]
XML = plcopen.sfc("P", SEQ)
NEXT = plcopen.sfc("P", [{"step": "Init"}, {"transition": "x"},
                         {"step": "Go", "actions": [{"qualifier": "N", "code": "n := n + 3;"}]},
                         {"transition": "NOT x"}])


def old_program(**kw):
    """A program written from SEQ, with a method, a property and an action
    its chart does not use."""
    return Obj("P", decl="PROGRAM P\nVAR\n\tn : INT;\n\tx : BOOL;\nEND_VAR\n", xml=XML, children=[
        Obj("Init_entry", impl="n := n + 1;"), Obj("Run_N", impl="n := n + 2;"),
        Obj("Meth", decl="METHOD Meth : INT", impl="Meth := 7;"), Obj("Prop"),
        Obj("Hand", impl="n := n + 100;")], **kw)


def write(xml=XML, **args):
    call = {"name": "P", "xml": xml}
    call.update(args)
    return graph_h.op_write_diagram(call)


def names(obj):
    return [c.get_name() for c in obj.get_children()]


def refused(**args):
    with pytest.raises(RuntimeError) as err:
        write(**args)
    assert "\n" not in str(err.value)       # one line: it is the error summary
    return str(err.value)


# --- a new program -----------------------------------------------------------
class TestNewProgram:
    def test_a_good_import_says_what_codesys_kept(self, world):
        make, state = world
        parent = make()
        out = write(declaration="PROGRAM P\nVAR\n\tn : INT;\nEND_VAR\n")
        assert out["replaced"] is False and out["written"] == "Application/P"
        assert out["checked"]["elements"]["step"] == 2 and out["checked"]["wires"] == 7
        assert out["declaration"].startswith("PROGRAM P\nVAR\n\tn : INT;")
        assert "warnings" not in out and "kept" not in out
        assert names(parent) == ["P"]
        assert list(state.tmp.iterdir()) == []

    def test_warnings_come_back_once_each_with_a_count(self, world):
        make, _ = world
        make(lambda p, r, x: import_all(p, r, x, warn=["guessed", "guessed", "other"]))
        assert write()["warnings"] == ["guessed (2 times)", "other"]

    def test_an_import_that_raises_leaves_nothing(self, world):
        make, state = world

        def importer(parent, reporter, xml):
            raise IOError("invalid child element 'fooBar'")
        parent = make(importer)
        text = refused()
        assert "CODESYS did not accept the diagram: invalid child element 'fooBar'" in text
        assert text.endswith("Nothing was added to the project.")
        assert names(parent) == [] and list(state.tmp.iterdir()) == []

    def test_a_message_of_several_lines_comes_back_on_one(self, world):
        make, _ = world

        def importer(parent, reporter, xml):
            raise IOError("Login failed:\r\n  line two")
        make(importer)
        assert "Login failed: line two Nothing was added" in refused()

    def test_a_reported_error_takes_the_import_out_again(self, world):
        make, _ = world
        parent = make(lambda p, r, x: import_all(p, r, x, error="Object 'P' is not accepted",
                                                 warn=["a warning"]))
        text = refused()
        assert "CODESYS reported an error: Object 'P' is not accepted" in text
        assert "CODESYS warned: a warning" in text
        assert text.endswith("Nothing was added to the project.")
        assert names(parent) == []

    def test_nothing_imported_is_an_error(self, world):
        make, _ = world
        make(lambda p, r, x: None)
        assert "CODESYS imported nothing" in refused()

    def test_a_chart_kept_in_part_is_an_error(self, world):
        make, _ = world
        # What CODESYS made of a chart whose second path does not reach the
        # closing of its branch: a real export.
        sent = plcopen.sfc("Partial", [
            {"step": "Init"},
            {"alternative": [[{"transition": "xGo"}, {"step": "Other"}, {"transition": "TRUE"}],
                             [{"transition": "NOT xGo"}, {"jump": "Init"}]]}])
        kept = fixture("sp22_sfc_partly_imported.xml")
        parent = make(lambda p, r, x: import_all(
            p, r, x, kept=kept, warn=["Some dangling SFC elements were ignored"]))
        text = refused(name="Partial", xml=sent)
        assert "CODESYS did not keep everything that was sent." in text
        assert "1 of 2 jumpStep elements" in text and "2 of 3 transition elements" in text
        assert "CODESYS warned: Some dangling SFC elements were ignored" in text
        assert names(parent) == []

    def test_a_second_definition_of_a_name_is_skipped_and_is_an_error(self, world):
        make, _ = world
        answers = []

        def importer(parent, reporter, xml):
            new = import_all(parent, reporter, xml)
            answers.append(reporter.resolve_conflict(new.get_children()[0]))
            reporter.skipped("Init_entry")
        parent = make(importer)
        text = refused()
        assert answers == ["skip"]          # never a copy under another name
        assert "The name Init_entry is used twice" in text and "skipped" not in text
        assert names(parent) == []

    def test_an_object_codesys_skips_is_an_error(self, world):
        make, _ = world

        def importer(parent, reporter, xml):
            import_all(parent, reporter, xml)
            reporter.skipped("Thing")
        make(importer)
        assert "CODESYS skipped Thing." in refused()

    def test_a_program_that_cannot_be_read_back_is_an_error(self, world):
        make, state = world
        parent = make()
        state.export_fail = ("P",)
        text = refused()
        assert "could not be read back to check it (export refused)" in text
        assert names(parent) == []

    def test_an_import_that_cannot_be_taken_out_is_named(self, world):
        make, _ = world
        parent = make(lambda p, r, x: import_all(p, r, x, error="bad", new_fail=["remove"]))
        text = refused()
        assert "could NOT be taken out again: P is in the project" in text
        assert names(parent) == ["P"]

    def test_name_and_xml_are_needed(self, world):
        make, _ = world
        make()
        with pytest.raises(RuntimeError, match="'name' and 'xml' are required"):
            graph_h.op_write_diagram({"name": "P"})


# --- replacing a program -----------------------------------------------------
class TestOverwrite:
    def test_an_existing_program_needs_overwrite(self, world):
        make, _ = world
        parent = make(old=old_program())
        assert "already has an object called P" in refused()
        assert parent.imports == 0

    def test_names_do_not_differ_by_case(self, world):
        make, _ = world
        parent = make(old=Obj("p", decl="PROGRAM p", xml=XML))
        assert "already has an object called p" in refused()
        assert parent.imports == 0

    def test_what_the_old_chart_did_not_use_moves_to_the_new_program(self, world):
        make, state = world
        old = old_program()
        parent = make(old=old)
        out = write(NEXT, overwrite=True)
        assert names(parent) == ["P"]
        new = parent.get_children()[0]
        assert new is not old
        assert names(new) == ["Go_N", "Meth", "Prop", "Hand"]
        assert out["replaced"] is True and out["kept"] == ["Meth", "Prop", "Hand"]
        # The step code of the old chart went with it, and is handed back.
        assert out["removed_with_old_chart"] == [
            {"name": "Init_entry", "code": "n := n + 1;"}, {"name": "Run_N", "code": "n := n + 2;"}]
        assert list(state.tmp.iterdir()) == []

    def test_the_declaration_stays_when_none_is_given(self, world):
        make, _ = world
        make(old=old_program())
        out = write(NEXT, overwrite=True)
        assert out["declaration_kept"] is True
        assert out["declaration"] == "PROGRAM P\nVAR\n\tn : INT;\n\tx : BOOL;\nEND_VAR\n"

    def test_a_given_declaration_wins(self, world):
        make, _ = world
        make(old=old_program())
        out = write(NEXT, overwrite=True, declaration="PROGRAM P\nVAR\n\tq : INT;\nEND_VAR\n")
        assert "declaration_kept" not in out and "q : INT" in out["declaration"]

    def test_a_function_block_is_not_replaced_by_a_program_when_type_is_left_out(self, world):
        make, state = world
        old = Obj("P", decl="FUNCTION_BLOCK P\nVAR\n\tn : INT;\nEND_VAR\n", xml=XML,
                  children=[Obj("Meth", decl="METHOD Meth : INT", impl="Meth := 7;")])
        parent = make(old=old)
        text = refused(xml=NEXT, overwrite=True)
        assert text == ("P is a FUNCTION_BLOCK and the diagram that was sent is a PROGRAM. Pass "
                        "type: function_block to keep it, or pass 'declaration' to change the "
                        "type. Nothing was changed.")
        # Nothing was touched: not set aside, nothing imported.
        assert parent.imports == 0 and old.calls == [] and parent.get_children() == [old]
        assert old.textual_declaration.text == "FUNCTION_BLOCK P\nVAR\n\tn : INT;\nEND_VAR\n"
        assert names(old) == ["Meth"] and list(state.tmp.iterdir()) == []

    def test_a_program_is_not_replaced_by_a_function_block_either(self, world):
        make, _ = world
        old = old_program()
        parent = make(old=old)
        text = refused(xml=plcopen.sfc("P", SEQ, "function_block"), overwrite=True)
        assert "P is a PROGRAM and the diagram that was sent is a FUNCTION_BLOCK" in text
        assert "Pass type: program to keep it" in text and text.endswith("Nothing was changed.")
        assert parent.imports == 0 and old.calls == []

    def test_the_same_type_is_written_and_a_given_declaration_changes_the_type(self, world):
        make, _ = world
        make(old=Obj("P", decl="FUNCTION_BLOCK P\nVAR\n\tn : INT;\nEND_VAR\n", xml=XML))
        assert write(plcopen.sfc("P", SEQ, "function_block"), overwrite=True)["replaced"] is True
        make(old=Obj("P", decl="FUNCTION_BLOCK P\nVAR\n\tn : INT;\nEND_VAR\n", xml=XML))
        out = write(NEXT, overwrite=True, declaration="PROGRAM P\nVAR\n\tq : INT;\nEND_VAR\n")
        assert out["replaced"] is True and out["declaration"].startswith("PROGRAM P")

    def test_a_declaration_whose_type_cannot_be_told_is_handed_back(self, world):
        make, _ = world
        make(old=Obj("P", decl="VAR\n\tn : INT;\nEND_VAR\n", xml=XML))
        out = write(NEXT, overwrite=True)
        assert out["old_declaration"] == "VAR\n\tn : INT;\nEND_VAR\n"
        assert out["declaration"].startswith("PROGRAM P") and "declaration_kept" not in out
        assert "another type" in out["warnings"][-1]

    def test_the_type_a_file_states(self):
        assert graph_h.sent_kind(XML) == "PROGRAM"
        assert graph_h.sent_kind(plcopen.sfc("P", SEQ, "function_block")) == "FUNCTION_BLOCK"
        assert graph_h.sent_kind("<pou pouType='function' name='F'>") == "FUNCTION"
        assert graph_h.sent_kind("<project/>") is None and graph_h.sent_kind(None) is None

    def test_under_the_parent_that_is_named_and_not_under_the_application(self, world, monkeypatch):
        make, _ = world
        application = make()
        folder = Parent()
        folder._name = "POUs"
        asked = []

        def find_object(proj, path, prefer_textual=True):
            asked.append((path, prefer_textual))
            return folder
        monkeypatch.setattr(graph_h.h, "find_object", find_object)
        out = write(parent="POUs")
        assert asked == [("POUs", False)]
        assert names(folder) == ["P"] and names(application) == []
        assert out["written"] == "POUs/P" and folder.imports == 1 and application.imports == 0
        # Without `parent` it goes under the application, and the folder is not asked for.
        assert write()["written"] == "Application/P" and len(asked) == 1

    def test_step_code_the_new_chart_defines_again_is_not_listed_as_removed(self, world):
        make, _ = world
        make(old=old_program())
        out = write(XML, overwrite=True)
        assert "removed_with_old_chart" not in out and out["kept"] == ["Meth", "Prop", "Hand"]

    def test_a_graphical_step_action_of_the_old_chart_is_kept(self, world):
        make, _ = world
        old = old_program()
        del old.get_children()[1].textual_implementation     # Run_N is drawn, not text
        parent = make(old=old)
        out = write(NEXT, overwrite=True)
        assert out["kept"] == ["Run_N", "Meth", "Prop", "Hand"]
        assert [r["name"] for r in out["removed_with_old_chart"]] == ["Init_entry"]
        assert "Run_N" in names(parent.get_children()[0])

    def test_step_code_that_cannot_be_read_is_kept(self, world):
        make, _ = world
        old = old_program()
        old.get_children()[0].textual_implementation.broken = True
        make(old=old)
        out = write(NEXT, overwrite=True)
        assert out["kept"][0] == "Init_entry"

    def test_the_old_one_is_set_aside_under_a_free_name(self, world):
        make, _ = world
        seen = []

        def importer(parent, reporter, xml):
            seen.append(names(parent))
            return import_all(parent, reporter, xml)
        parent = make(importer, old=old_program())
        parent.add(Obj("P_mcp_old"))
        write(NEXT, overwrite=True)
        assert seen == [["P_mcp_old2", "P_mcp_old"]]
        assert names(parent) == ["P_mcp_old", "P"]


class TestRefusedBeforeAnythingChanges:
    def test_the_new_chart_would_write_over_an_unused_object(self, world):
        make, _ = world
        old = old_program()
        parent = make(old=old)
        clash = plcopen.sfc("P", [{"step": "Init", "actions": [{"name": "Hand", "code": "n := 0;"}]},
                                  {"transition": "x"}])
        text = refused(xml=clash, overwrite=True)
        assert "The new chart defines Hand" in text and text.endswith("Nothing was changed.")
        assert parent.imports == 0 and old.calls == [] and names(parent) == ["P"]

    def test_an_old_program_that_cannot_be_read(self, world):
        make, state = world
        old = old_program()
        parent = make(old=old)
        state.export_fail = ("P",)
        text = refused(xml=NEXT, overwrite=True)
        assert "could not be read to tell which of them belong to its chart" in text
        assert text.endswith("Nothing was changed.")
        assert parent.imports == 0 and old.calls == []

    def test_an_old_program_without_children_needs_no_reading(self, world):
        make, state = world
        old = Obj("P", decl="PROGRAM P\nVAR\nEND_VAR\n", xml=XML)
        make(old=old)
        # The old program itself cannot be exported, whatever it is called.
        state.export_fail = (old,)
        assert write(NEXT, overwrite=True)["replaced"] is True

    def test_an_old_program_with_children_is_read_and_that_can_fail(self, world):
        make, state = world
        old = old_program()
        parent = make(old=old)
        state.export_fail = (old,)
        assert "could not be read to tell which of them belong" in refused(xml=NEXT, overwrite=True)
        assert parent.imports == 0 and old.calls == []

    def test_a_declaration_that_cannot_be_read(self, world):
        make, _ = world
        old = Obj("P", decl=Text("PROGRAM P", broken=True), xml=XML)
        parent = make(old=old)
        text = refused(xml=NEXT, overwrite=True)
        assert "The declaration of P could not be read" in text and "Pass 'declaration'" in text
        assert parent.imports == 0 and old.calls == []
        # With a declaration given it is not needed.
        assert write(NEXT, overwrite=True, declaration="PROGRAM P\nVAR\nEND_VAR\n")["replaced"]

    def test_the_old_one_cannot_be_set_aside(self, world):
        make, _ = world
        old = old_program(fail=["rename"])
        parent = make(old=old)
        text = refused(xml=NEXT, overwrite=True)
        assert "could not be set aside" in text and text.endswith("Nothing was changed.")
        assert parent.imports == 0 and names(parent) == ["P"]


class TestTheOldProgramComesBack:
    """Every failure after the old program was set aside ends with the
    same object under its old name, with everything under it."""

    def check(self, parent, old):
        assert parent.get_children() == [old]
        assert old.get_name() == "P"
        assert names(old) == ["Init_entry", "Run_N", "Meth", "Prop", "Hand"]
        assert old.textual_declaration.text.startswith("PROGRAM P\n")

    def test_the_import_raises(self, world):
        make, state = world

        def importer(parent, reporter, xml):
            raise IOError("import failed")
        old = old_program()
        parent = make(importer, old=old)
        text = refused(xml=NEXT, overwrite=True)
        assert "import failed" in text and text.endswith("The old P is in place, unchanged.")
        self.check(parent, old)
        assert list(state.tmp.iterdir()) == []

    def test_codesys_reports_an_error(self, world):
        make, _ = world
        old = old_program()
        parent = make(lambda p, r, x: import_all(p, r, x, error="not accepted"), old=old)
        assert refused(xml=NEXT, overwrite=True).endswith("The old P is in place, unchanged.")
        self.check(parent, old)

    def test_what_codesys_added_without_saying_so_is_taken_out_too(self, world):
        make, _ = world

        def importer(parent, reporter, xml):
            # The new program is in the project, and the reporter was not told.
            parent.add(Obj("P", decl="PROGRAM P\nVAR\nEND_VAR\n", xml=xml))
            reporter.error("not accepted")
        old = old_program()
        parent = make(importer, old=old)
        text = refused(xml=NEXT, overwrite=True)
        assert "CODESYS reported an error: not accepted" in text
        assert text.endswith("The old P is in place, unchanged.")
        self.check(parent, old)

    def test_a_new_program_that_was_added_without_saying_so_and_fails(self, world):
        make, _ = world

        def importer(parent, reporter, xml):
            parent.add(Obj("P", decl="PROGRAM P\nVAR\nEND_VAR\n", xml=xml))
            reporter.error("not accepted")
        parent = make(importer)
        assert refused().endswith("Nothing was added to the project.")
        assert parent.get_children() == []

    def test_codesys_imports_nothing(self, world):
        make, _ = world
        old = old_program()
        parent = make(lambda p, r, x: None, old=old)
        assert refused(xml=NEXT, overwrite=True).endswith("The old P is in place, unchanged.")
        self.check(parent, old)

    def test_codesys_keeps_less_than_was_sent(self, world):
        make, _ = world
        old = old_program()
        less = re.sub(r"<jumpStep.*?</jumpStep>", "", NEXT, flags=re.S)
        parent = make(lambda p, r, x: import_all(p, r, x, kept=less), old=old)
        text = refused(xml=NEXT, overwrite=True)
        assert "0 of 1 jumpStep element," in text and "6 of 7 wires" in text
        self.check(parent, old)

    def test_the_new_program_cannot_be_read_back(self, world):
        make, state = world
        old = old_program()
        parent = make(old=old)

        def export_xml(objs, path, *a):
            if objs[0] is not old:
                raise IOError("export refused")
            Path(path).write_text(objs[0].xml, encoding="utf-8")
        graph_h.h.resolve_project({}).export_xml = export_xml
        assert "could not be read back" in refused(xml=NEXT, overwrite=True)
        self.check(parent, old)

    def test_a_child_cannot_move(self, world):
        make, _ = world
        old = old_program()
        old.get_children()[3].fail.add("move")          # Prop; Meth moved before it
        parent = make(old=old)
        text = refused(xml=NEXT, overwrite=True)
        assert "move refused" in text and text.endswith("The old P is in place, unchanged.")
        self.check_any_order(parent, old)

    def test_the_old_one_cannot_be_deleted(self, world):
        make, _ = world
        old = old_program(fail=["remove"])
        parent = make(old=old)
        text = refused(xml=NEXT, overwrite=True)
        assert "remove refused" in text and text.endswith("The old P is in place, unchanged.")
        self.check_any_order(parent, old)

    def test_the_declaration_cannot_be_written(self, world):
        make, _ = world
        old = old_program()

        def importer(parent, reporter, xml):
            new = import_all(parent, reporter, xml)
            new.textual_declaration.replace = None       # calling it raises
            return new
        parent = make(importer, old=old)
        assert refused(xml=NEXT, overwrite=True).endswith("The old P is in place, unchanged.")
        self.check(parent, old)

    def check_any_order(self, parent, old):
        assert parent.get_children() == [old] and old.get_name() == "P"
        assert sorted(names(old)) == ["Hand", "Init_entry", "Meth", "Prop", "Run_N"]


class TestWhenUndoingFailsTheStateIsNamed:
    def test_the_old_one_cannot_get_its_name_back(self, world):
        make, _ = world
        old = old_program()
        real = old.rename

        def rename(new):
            if new == "P":
                raise IOError("locked")
            real(new)
        old.rename = rename
        parent = make(lambda p, r, x: import_all(p, r, x, error="bad"), old=old)
        text = refused(xml=NEXT, overwrite=True)
        assert "could NOT get its name back (locked)" in text
        assert "as P_mcp_old. Rename it to P." in text
        assert names(parent) == ["P_mcp_old"] and len(names(old)) == 5

    def test_a_child_that_cannot_move_back_keeps_the_new_program(self, world):
        make, _ = world
        old = old_program()
        old.get_children()[2].fail.add("move_back")     # Meth moves, then cannot return
        old.get_children()[4].fail.add("move")          # Hand stops the write
        parent = make(old=old)
        text = refused(xml=NEXT, overwrite=True)
        assert "The old P is in the project as P_mcp_old." in text
        assert "Meth moved to it and could not be moved back" in text
        assert "Delete the new P, then rename P_mcp_old to P." in text
        # Nothing was deleted: the method is under the new program.
        assert names(parent) == ["P_mcp_old", "P"]
        assert "Meth" in names(parent.get_children()[1])

    def test_the_new_one_cannot_be_taken_out(self, world):
        make, _ = world
        old = old_program()
        parent = make(lambda p, r, x: import_all(p, r, x, error="bad", new_fail=["remove"]),
                      old=old)
        text = refused(xml=NEXT, overwrite=True)
        assert "The new one could NOT be taken out again." in text
        assert names(parent) == ["P_mcp_old", "P"] and len(names(old)) == 5


# --- what a file holds, and what is missing ----------------------------------
LATCH = [
    {"step": "Idle", "entry": "nStarts := nStarts + 1;"}, {"transition": "xOn"},
    {"step": "Start", "actions": [{"qualifier": "S", "name": "Motor", "code": "nMotor := nMotor + 1;"}],
     "exit": "xLeft := TRUE;"},
    {"transition": "xOff"},
    {"step": "Stop", "actions": [{"qualifier": "R", "name": "Motor"},
                                 {"qualifier": "N", "code": "IF nMotor > 100 THEN\n\tnMotor := 0;\nEND_IF"}]},
    {"transition": "NOT xOn AND\n NOT xOff"}]
BRANCHES = [
    {"step": "Init", "entry": "nRuns := nRuns + 1;"},
    {"transition": "xGo"},
    {"parallel": [[{"step": "Fill", "actions": [{"qualifier": "N", "code": "xValve := TRUE;"}]}],
                  [{"step": "Heat"}]]},
    {"transition": "TRUE"},
    {"step": "Check", "exit": "nChecks := nChecks + 1;"},
    {"alternative": [[{"transition": "xOk"}, {"step": "Done"}, {"transition": "NOT xGo"}],
                     [{"transition": "NOT xOk"}, {"jump": "Init"}]]}]
LADDER = [
    {"title": "Latch", "comment": "Start latches, stop releases",
     "logic": {"and": [{"or": ["xStart", "xRun"]}, "NOT xStop"]}, "coils": ["xRun"]},
    {"logic": {"and": ["xRun", {"block": "TON", "instance": "tDelay", "inputs": {"PT": "T#50MS"}}]},
     "coils": [{"coil": "xDone", "kind": "set"}, "xLamp"]},
    {"logic": {"contact": "xStop", "edge": "rising"}, "coils": [{"coil": "xDone", "kind": "reset"}]},
    {"coils": [{"coil": "xAlways", "kind": "negated"}]}]
FBD = [
    {"title": "Gate", "assign": "y",
     "expr": {"block": "OR", "inputs": [{"block": "AND", "inputs": ["a", "NOT b"]}, "c"]}},
    {"assign": "z", "expr": {"block": "TON", "instance": "t1", "inputs": {"IN": "c", "PT": "T#50MS"},
                             "outputs": {"ET": "et"}}},
    {"assign": "n", "expr": {"block": "ADD", "inputs": ["n", 1]}},
    {"comment": "only a comment", "assign": "w", "expr": {"not": "a"}},
    {"expr": {"block": "CTU", "instance": "c1", "inputs": {"CU": "a", "PV": 5},
              "outputs": {"CV": "cv", "Q": "q"}}},
    {"assign": "m", "expr": {"block": "SEL", "inputs": [
        "a", {"block": "INT_TO_DINT", "inputs": ["n"]}, "m"]}}]
CFC = {
    "blocks": [{"id": "and1", "type": "AND"}, {"id": "add1", "type": "ADD"},
               {"id": "ctu1", "type": "CTU", "instance": "ctuCount"}],
    "wires": [{"from": "xA", "to": "and1.In1"}, {"from": "xB", "to": "and1.In2"},
              {"from": "and1", "to": "xOut"}, {"from": "nIn", "to": "add1.In1"},
              {"from": "5", "to": "add1.In2"}, {"from": "add1", "to": "nOut"},
              {"from": "xA", "to": "ctu1.CU"}, {"from": "10", "to": "ctu1.PV"},
              {"from": "ctu1.CV", "to": "wCount"}, {"from": "ctu1.Q", "to": "xFull"}]}
# What was sent, and the file CODESYS exported after importing it.
SENT = {
    "sfc_latch": lambda: plcopen.sfc("Latch", LATCH),
    "sfc_branches": lambda: plcopen.sfc("Seq", BRANCHES),
    "ladder": lambda: plcopen.ladder("Drive", LADDER),
    "fbd": lambda: plcopen.fbd("Logic", FBD),
    "cfc": lambda: plcopen.cfc("Chart", CFC),
}


class TestSummary:
    @pytest.mark.parametrize("sp", ["sp22", "sp20", "sp19"])
    @pytest.mark.parametrize("what", sorted(SENT))
    def test_codesys_kept_all_of_what_this_project_writes(self, sp, what):
        sent = graph_h.diagram_summary(SENT[what]())
        kept = graph_h.diagram_summary(fixture("%s_%s.xml" % (sp, what)))
        assert graph_h.diagram_losses(sent, kept) == []

    def test_an_sfc(self):
        s = graph_h.diagram_summary(fixture("sp22_sfc_branches.xml"))
        assert s["elements"] == {
            "step": 5, "inVariable": 5, "transition": 5, "jumpStep": 2, "actionBlock": 1,
            "action": 1, "simultaneousDivergence": 1, "simultaneousConvergence": 1,
            "selectionDivergence": 1, "selectionConvergence": 1}
        assert s["wires"] == 23
        assert s["steps"] == ["Init", "Fill", "Heat", "Check", "Done"]
        assert sorted(s["actions"]) == ["Check_exit", "Fill_N", "Init_entry"]
        assert sorted(s["references"]) == ["Check_exit", "Fill_N", "Init_entry"]

    def test_sent_and_kept_count_the_same(self):
        for what in ("sfc_latch", "sfc_branches", "cfc"):
            sent = graph_h.diagram_summary(SENT[what]())
            kept = graph_h.diagram_summary(fixture("sp22_%s.xml" % what))
            assert (sent["elements"], sent["wires"]) == (kept["elements"], kept["wires"]), what

    def test_an_output_exported_inside_its_box_is_still_an_output(self):
        # CODESYS exports the ET output of the timer and the CV output of
        # the counter as text inside the box.
        xml = fixture("sp22_fbd.xml")
        assert xml.count("<outVariable ") == 6
        s = graph_h.diagram_summary(xml)
        sent = graph_h.diagram_summary(SENT["fbd"]())
        assert s["elements"]["outVariable"] == 8 == sent["elements"]["outVariable"]
        assert s["wires"] == sent["wires"]

    def test_a_comment_counts_when_it_has_text(self):
        sent = graph_h.diagram_summary(SENT["ladder"]())
        kept = graph_h.diagram_summary(fixture("sp22_ladder.xml"))
        assert sent["elements"]["comment"] == 1 == kept["elements"]["comment"]
        assert fixture("sp22_ladder.xml").count("<comment ") > 1

    def test_only_the_chart_itself_is_counted_not_what_is_under_the_program(self):
        s = graph_h.diagram_summary(fixture("sp22_sfc_station_with_children.xml"))
        assert s["steps"] == ["Init", "Run"] and s["elements"]["step"] == 2
        assert sorted(s["actions"]) == ["Hand", "Init_entry", "Run_N"]
        # Hand is an action of the block that no step uses.
        assert sorted(s["references"]) == ["Init_entry", "Run_N"]

    def test_a_chart_taken_in_part(self):
        sent = graph_h.diagram_summary(plcopen.sfc("Partial", [
            {"step": "Init"},
            {"alternative": [[{"transition": "xGo"}, {"step": "Other"}, {"transition": "TRUE"}],
                             [{"transition": "NOT xGo"}, {"jump": "Init"}]]}]))
        kept = graph_h.diagram_summary(fixture("sp22_sfc_partly_imported.xml"))
        assert graph_h.diagram_losses(sent, kept) == [
            "CODESYS kept 2 of 3 inVariable elements, 1 of 2 jumpStep elements, "
            "2 of 3 transition elements, 8 of 12 wires."]

    def test_missing_steps_and_actions_are_named(self):
        sent = graph_h.diagram_summary(XML)
        kept = graph_h.diagram_summary(
            XML.replace('name="Run"', 'name="Other"').replace('<action name="Run_N">',
                                                              '<action name="Run_N_1">'))
        assert graph_h.diagram_losses(sent, kept) == [
            "Steps not kept: Run.", "Actions not kept: Run_N."]

    def test_a_name_defined_twice_and_kept_once_is_a_loss(self):
        sent = {"elements": {}, "wires": 0, "steps": [], "actions": ["Motor", "motor"]}
        kept = {"elements": {}, "wires": 0, "steps": [], "actions": ["Motor", "Motor_1"]}
        assert graph_h.diagram_losses(sent, kept) == ["Actions not kept: motor."]

    def test_more_than_was_sent_is_not_a_loss(self):
        sent = graph_h.diagram_summary(XML)
        kept = graph_h.diagram_summary(XML)
        kept["elements"]["vendorElement"] = 3
        kept["wires"] += 2
        assert graph_h.diagram_losses(sent, kept) == []

    def test_text_that_looks_like_markup_is_not_counted(self):
        xml = XML.replace("<SFC>", "<SFC><!-- <step localId=\"99\" name=\"Ghost\"/> -->"
                                   "<documentation><![CDATA[<step localId=\"98\"/>]]></documentation>")
        assert graph_h.diagram_summary(xml) == graph_h.diagram_summary(XML)

    def test_quotes_of_either_kind_and_a_greater_than_sign_in_a_value(self):
        xml = XML.replace('<step localId="0"', "<step note='a > b' localId='0'")
        assert graph_h.diagram_summary(xml) == graph_h.diagram_summary(XML)


# --- pou.interface -------------------------------------------------------------
class _Broken(Obj):
    """An object whose declaration cannot be read."""

    @property
    def textual_declaration(self):
        raise IOError("no declaration")


class _Var:
    def __init__(self, name, org=None, hidden=False, broken=False):
        self.Name, self.OrgName, self.hidden, self.broken = name, org, hidden, broken

    def HasAttribute(self, name):
        if self.broken:
            raise IOError("no attributes")
        return self.hidden and name == "hide"


class _Signature:
    def __init__(self, kind, inputs=(), outputs=(), in_outs=()):
        self.POUType, self.Inputs, self.Outputs, self.InOuts = kind, inputs, outputs, in_outs


class _Library:
    def __init__(self, path, found):
        self.LibraryPath, self.found = path, found

    def FindSignature(self, name):
        if name == "Boom":
            raise IOError("no such signature")
        return self.found.get(name)


@pytest.fixture
def project(monkeypatch):
    """`set(objects, libraries)` gives pou.interface a project to read."""
    from handlers import internal_h
    state = SimpleNamespace(objects=[], libraries=None, asked=0)

    def get_children(recursive):
        assert recursive is True
        state.asked += 1
        return list(state.objects)

    def system_instance(name):
        assert name == "LanguageModelMgr"
        if state.libraries is None:
            raise internal_h.NotAvailable("not here")
        return SimpleNamespace(LibraryContexts=state.libraries)
    monkeypatch.setattr(graph_h.h, "resolve_project",
                        lambda args: SimpleNamespace(get_children=get_children))
    monkeypatch.setattr(internal_h, "_system_instance", system_instance)
    return state


FB = "FUNCTION_BLOCK FbCount\nVAR_INPUT\n\txUp : BOOL;\nEND_VAR\n"


class TestInterface:
    def test_a_type_of_the_project_comes_with_its_declaration(self, project):
        root = Obj("Root")
        project.objects = [
            root.add(Obj("FbCount", decl="PROGRAM FbCount\nVAR\nEND_VAR\n")),   # a program
            root.add(Obj("FbCount")),                                          # a folder
            root.add(_Broken("FbCount")),                                      # unreadable
            root.add(Obj("FbCount", decl=FB)),
            root.add(Obj("Scale", decl="FUNCTION Scale : REAL\nVAR_INPUT\n\tr : REAL;\nEND_VAR\n")),
            root.add(Obj("GVL", decl="VAR_GLOBAL\nEND_VAR\n"))]
        out = graph_h.op_interface({"types": ["fbcount", "Lib.Scale", "GVL", "Nowhere"]})
        assert out["types"] == {
            "fbcount": {"declaration": FB, "path": "Root/FbCount"},
            "Lib.Scale": {"declaration": project.objects[4].textual_declaration.text,
                          "path": "Root/Scale"}}
        # A program or a variable list of that name is not a type of a box.
        assert out["unknown"] == ["GVL", "Nowhere"]
        assert project.asked == 1               # the project is listed once

    def test_no_types_asks_for_nothing(self, project):
        assert graph_h.op_interface({}) == {"types": {}, "unknown": []}
        assert project.asked == 0

    def test_the_bases_of_a_function_block_that_extends_another_come_first_base_first(self, project):
        top = "FUNCTION_BLOCK FbTop\nVAR_INPUT\n\txTop : BOOL;\nEND_VAR\n"
        mid = ("(* EXTENDS Nothing *)\nFUNCTION_BLOCK FbMid EXTENDS FbTop IMPLEMENTS ITF\n"
               "VAR_INPUT\n\txMid : BOOL;\nEND_VAR\n")
        low = ("FUNCTION_BLOCK FbLow EXTENDS FbMid // EXTENDS Other\nVAR\n"
               "\ts : STRING := ' EXTENDS Wrong ';\nEND_VAR\n")
        project.objects = [Obj("FbLow", decl=low), Obj("FbMid", decl=mid), Obj("FbTop", decl=top)]
        row = graph_h.op_interface({"types": ["FbLow"]})["types"]["FbLow"]
        assert row["bases"] == [{"name": "FbTop", "declaration": top},
                                {"name": "FbMid", "declaration": mid}]
        assert "base_not_found" not in row and row["declaration"] == low
        assert graph_h.base_of(top) is None and graph_h.base_of(mid) == "FbTop"
        assert graph_h.base_of("FUNCTION_BLOCK A\nVAR\n\tx : INT; // EXTENDS B\nEND_VAR") is None

    def test_a_base_that_is_not_in_the_project_is_named(self, project):
        project.objects = [Obj("FbKid", decl="FUNCTION_BLOCK FbKid EXTENDS Lib.FbBase\nVAR\nEND_VAR"),
                           Obj("A", decl="FUNCTION_BLOCK A EXTENDS B\nVAR\nEND_VAR"),
                           Obj("B", decl="FUNCTION_BLOCK B EXTENDS A\nVAR\nEND_VAR")]
        out = graph_h.op_interface({"types": ["FbKid", "A"]})["types"]
        assert out["FbKid"]["base_not_found"] == "Lib.FbBase" and "bases" not in out["FbKid"]
        # Two blocks that extend each other: the walk ends, and says where.
        assert out["A"]["base_not_found"] == "A" and [b["name"] for b in out["A"]["bases"]] == ["B"]

    def test_a_library_type_comes_with_its_pins_and_hidden_pins_are_left_out(self, project):
        ton = _Signature("FunctionBlock",
                         [_Var("in", "IN"), _Var("PT"), _Var("xSecret", hidden=True),
                          _Var("xOdd", broken=True)],
                         [_Var("Q"), _Var("ET")], [_Var("io")])
        project.libraries = [
            _Library("Other, 1.0 (Somebody)", {"TON": [_Signature("Interface"), None]}),
            _Library("Standard, 3.5 (System)", {"TON": [_Signature("Program"), ton],
                                                "LEN": [_Signature("Function", [_Var("STR")])]})]
        out = graph_h.op_interface({"types": ["Standard.TON", "LEN", "Boom", "Missing"]})
        assert out["types"] == {
            "Standard.TON": {"kind": "function_block", "library": "Standard, 3.5 (System)",
                             "inputs": ["IN", "PT", "xOdd"], "outputs": ["Q", "ET"],
                             "in_outs": ["io"]},
            "LEN": {"kind": "function", "library": "Standard, 3.5 (System)", "inputs": ["STR"],
                    "outputs": [], "in_outs": []}}
        assert out["unknown"] == ["Boom", "Missing"]

    def test_the_project_wins_over_a_library_and_no_compiler_is_no_error(self, project):
        project.objects = [Obj("TON", decl="FUNCTION_BLOCK TON\nVAR_INPUT\n\tx : BOOL;\nEND_VAR")]
        project.libraries = [_Library("Standard", {"TON": [_Signature("FunctionBlock")]})]
        assert "declaration" in graph_h.op_interface({"types": ["TON"]})["types"]["TON"]
        project.objects, project.libraries = [], None
        assert graph_h.op_interface({"types": ["TON"]}) == {"types": {}, "unknown": ["TON"]}

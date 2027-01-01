"""Edits never write over text that could not be read, simulation tests
compare values exactly, an export only removes what an export wrote, and
requests that cannot be done in full are refused before anything changes."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import _codesys_helpers as h  # noqa: E402
from handlers import internal_h, online_h, pou_h, project_h, symbol_h  # noqa: E402

from mcptoolkit_for_codesys import libdocs  # noqa: E402
from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext  # noqa: E402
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
            raise RuntimeError("read failed")
        return self._text

    def replace(self, new):
        if self.read_only:
            raise RuntimeError("write failed")
        self.written.append(new)
        self._text = new


class Obj:
    def __init__(self, name="P", decl=None, impl=None, children=(), fail_children=False):
        self._name = name
        self.guid = "guid-" + name
        self.parent = None
        self.is_folder = False
        self.is_device = False
        self.type = ""
        self._children = list(children)
        self.fail_children = fail_children
        if decl is not None:
            self.textual_declaration = decl if isinstance(decl, Text) else Text(decl)
        if impl is not None:
            self.textual_implementation = impl if isinstance(impl, Text) else Text(impl)

    def get_name(self):
        return self._name

    def get_children(self, recursive=False):
        if self.fail_children:
            raise RuntimeError("IDE unavailable")
        return list(self._children)


@pytest.fixture
def use(monkeypatch):
    def install(obj):
        for module in (pou_h, symbol_h):
            monkeypatch.setattr(module.h, "resolve_project", lambda args: object())
            monkeypatch.setattr(module.h, "find_object", lambda proj, target, *a, **k: obj)
        return obj
    return install


# --- 19 -------------------------------------------------------------------
class TestUnreadableTextIsNotOverwritten:
    def test_add_variable(self, use):
        obj = use(Obj(decl=Text("PROGRAM P\nVAR\n\ta : INT;\nEND_VAR", broken=True)))
        with pytest.raises(RuntimeError, match="could not be read"):
            pou_h.op_add_variable({"target": "P", "name": "b", "type": "REAL"})
        assert obj.textual_declaration.written == []

    def test_an_empty_declaration_that_reads_fine_still_works(self, use):
        obj = use(Obj(decl=Text("")))
        out = pou_h.op_add_variable({"target": "P", "name": "b", "type": "REAL"})
        assert out["created_section"] is True
        assert "b : REAL;" in obj.textual_declaration.written[0]

    def test_replace_text(self, use):
        obj = use(Obj(impl=Text("X := 1;", broken=True)))
        with pytest.raises(RuntimeError, match="could not be read"):
            pou_h.op_replace_text({"target": "P", "old_text": "X", "new_text": "Y"})
        assert obj.textual_implementation.written == []

    def test_symbol_set(self, use):
        obj = use(Obj(decl=Text("PROGRAM P\nVAR\n\ta : INT;\nEND_VAR", broken=True)))
        with pytest.raises(RuntimeError, match="could not be read"):
            symbol_h.op_set({"target": "P", "name": "a"})
        assert obj.textual_declaration.written == []


# --- 20, 21, 25 -----------------------------------------------------------
class TestValuesMatch:
    def test_large_whole_numbers_one_apart_differ(self):
        assert not h.values_match("LINT#9007199254740993", "9007199254740992")
        assert h.values_match("LINT#9007199254740993", "9007199254740993")
        assert h.values_match("LINT#9007199254740993", 9007199254740993)

    def test_typed_and_plain_whole_numbers_match(self):
        assert h.values_match("INT#5", 5)
        assert h.values_match("INT#5", "5")
        assert h.values_match("INT#5", 5.0)
        assert h.values_match("16#FF", 255)
        assert h.values_match("TRUE", True) and h.values_match("TRUE", 1)

    def test_whole_numbers_within_a_tolerance(self):
        assert h.values_match("INT#7", 5, 2)
        assert not h.values_match("INT#8", 5, 2)

    def test_text_in_quotes_keeps_its_hash(self):
        assert not h.values_match("'Batch#42'", "'Lot#42'")
        assert h.values_match("'Batch#42'", "'Batch#42'")
        assert h.values_match("'Batch#42'", "Batch#42")
        assert h.plain_value("'Batch#42'") == "Batch#42"

    def test_strings_compare_with_their_case(self):
        assert not h.values_match("'Start'", "START")
        assert h.values_match("'Start'", "Start")
        assert h.values_match('"wide#1"', "wide#1")

    def test_zero_tolerance_is_exact(self):
        assert not h.values_match("LREAL#0.0000000005", 0)
        assert h.values_match("LREAL#0.0000000005", 0, 1e-9)
        assert h.values_match("REAL#1.5", 1.5)
        assert not h.values_match("REAL#1.5", 1.6, 0.05)
        assert h.values_match("REAL#1.5", 1.52, 0.05)


class OnlineApp:
    is_logged_in = True
    application_state = "stop"

    def __init__(self, values):
        self.values = values
        self.reads = []

    def read_value(self, expr):
        return self.values[expr]

    def read_values(self, exprs):
        self.reads.append(list(exprs))
        return [self.values[e] for e in exprs]


@pytest.fixture
def online(monkeypatch):
    def install(values):
        oapp = OnlineApp(values)
        monkeypatch.setattr(online_h, "_online_app", lambda args: (object(), oapp))
        monkeypatch.setattr(online_h, "_target", lambda app: {"simulation": True})
        monkeypatch.setattr(online_h, "_task_names", lambda app: ["MainTask"])

        class System:
            def delay(self, ms):
                pass
        monkeypatch.setattr(online_h.h, "system_obj", lambda: System())
        return oapp
    return install


def _one_case(expect, **more):
    case = {"reset": False, "cycles": 0, "expect": expect}
    case.update(more)
    if "steps" in more:
        # 'cycles' beside 'steps' is refused: it belongs in a step.
        del case["cycles"]
    return {"cases": [case]}


class TestOnlineTest:
    def test_case_expectations_after_steps(self, online):
        online({"P.x": "FALSE"})
        out = online_h.op_test(_one_case({"P.x": True}, steps=[{"cycles": 0}]))
        assert out["all_passed"] is False
        assert out["cycles_run"] == 0
        assert out["cases"][0]["failures"] == [
            {"step": 1, "expression": "P.x", "expected": True, "actual": "FALSE", "final": True}
        ]

    def test_case_expectations_do_not_replace_step_checks(self, online):
        online({"P.x": "FALSE", "P.n": "REAL#1.1"})
        step = {"cycles": 0, "expect": {"P.x": True}}
        out = online_h.op_test(_one_case({"P.n": 1}, steps=[step], tolerance=0.2))
        assert [f["expression"] for f in out["cases"][0]["failures"]] == ["P.x"]

    def test_final_expectation_uses_the_last_step_number(self, online):
        online({"P.x": "FALSE"})
        steps = [{"cycles": 0}, {"cycles": 0, "expect": {"P.x": False}}]
        out = online_h.op_test(_one_case({"P.x": True}, steps=steps))
        assert out["cases"][0]["failures"][0]["step"] == 2

    @pytest.mark.parametrize("more", [{}, {"steps": []}])
    def test_a_case_without_steps_is_checked_once(self, online, more):
        oapp, reads = online({"P.x": "FALSE"}), []
        oapp.read_value = lambda expr: reads.append(expr) or "FALSE"
        case = dict({"reset": False, "cycles": 0, "expect": {"P.x": True}}, **more)
        out = online_h.op_test({"cases": [case]})
        assert reads == ["P.x"]
        assert out["cases"][0]["failures"] == [
            {"step": 1, "expression": "P.x", "expected": True, "actual": "FALSE"}]

    def test_the_last_step_and_the_case_can_be_told_apart(self, online):
        online({"P.x": "FALSE"})
        out = online_h.op_test(_one_case(
            {"P.x": True}, steps=[{"cycles": 0, "expect": {"P.x": True}}]))
        assert [f.get("final") for f in out["cases"][0]["failures"]] == [None, True]

    @pytest.mark.parametrize("case", [
        {}, {"steps": [{"cycles": 1}]}, {"expect": {}}, {"steps": [{"expect": {}}], "expect": {}}])
    def test_a_case_that_checks_nothing_is_refused(self, online, monkeypatch, case):
        online({"P.x": "TRUE"})
        ran = []
        monkeypatch.setattr(online_h, "op_reset", lambda args: ran.append("reset"))
        monkeypatch.setattr(online_h, "op_single_cycle", lambda args: ran.append("cycle"))
        good = {"reset": False, "cycles": 1, "expect": {"P.x": True}}
        with pytest.raises(RuntimeError, match=r"cases\[1\] has no 'expect'.*Nothing was run"):
            online_h.op_test({"cases": [good, case]})
        assert ran == []

    @pytest.mark.parametrize("case", [
        {"steps": [{"cycles": 10, "until": True}], "expect": {"P.x": True}},
        {"steps": [{"cycles": 0, "expect": {"P.x": True}}, {"until": True, "expect": {}}]}])
    def test_until_without_something_to_wait_for_is_refused(self, online, case):
        online({"P.x": "TRUE"})
        with pytest.raises(RuntimeError, match="'until'.*'expect' in the same step.*Nothing was run"):
            online_h.op_test({"cases": [dict(case, reset=False)]})

    def test_values_that_mean_nothing_may_stand_beside_steps(self, online):
        online({"P.x": "TRUE"})
        out = online_h.op_test({"cases": [{
            "reset": False, "set": {}, "until": False,
            "steps": [{"cycles": 0, "expect": {"P.x": True}}]}]})
        assert out["all_passed"] is True

    def test_the_schema_offers_no_default_that_is_refused_beside_steps(self):
        case = REGISTRY.get("codesys.online.test").input_schema[
            "properties"]["cases"]["items"]["properties"]
        for key in ("set", "cycles", "until"):
            assert "default" not in case[key]
            assert "steps" in case[key]["description"]

    def test_large_whole_numbers(self, online):
        online({"G.n": "LINT#9007199254740993"})
        out = online_h.op_test(_one_case({"G.n": "9007199254740992"}))
        assert out["all_passed"] is False
        row = out["cases"][0]["failures"][0]
        assert row["actual"] == "LINT#9007199254740993" and row["expected"] == "9007199254740992"

    def test_text_with_a_hash(self, online):
        online({"G.s": "'Batch#42'"})
        assert online_h.op_test(_one_case({"G.s": "'Lot#42'"}))["all_passed"] is False
        assert online_h.op_test(_one_case({"G.s": "Batch#42"}))["all_passed"] is True

    def test_zero_tolerance(self, online):
        online({"G.r": "LREAL#0.0000000005"})
        assert online_h.op_test(_one_case({"G.r": 0}))["all_passed"] is False
        assert online_h.op_test(_one_case({"G.r": 0}, tolerance=1e-6))["all_passed"] is True


# --- 26 -------------------------------------------------------------------
class TestWatch:
    def test_a_repeated_expression_is_sampled_once(self, online):
        oapp = online({"X": "INT#1"})
        out = online_h.op_watch({"expressions": ["X", "X"], "max_samples": 2})
        assert out["count"] == 2
        assert out["summary"]["X"]["samples"] == 2
        assert oapp.reads[0] == ["X"]


# --- 22, 23 ---------------------------------------------------------------
SHARED = "PROGRAM P\nVAR\n\ta, b : BOOL;\n\tc : INT;\nEND_VAR"


class TestSymbolSet:
    def test_one_variable_of_a_shared_line_is_refused(self, use):
        obj = use(Obj(decl=SHARED))
        with pytest.raises(RuntimeError, match="shares its declaration line with b"):
            symbol_h.op_set({"target": "P", "name": "a", "access": "read"})
        assert obj.textual_declaration.written == []

    def test_every_variable_of_the_line_is_reported(self, use):
        obj = use(Obj(decl=SHARED))
        out = symbol_h.op_set({"target": "P", "names": ["a", "b"], "access": "read"})
        assert [(r["variable"], r["before"], r["changed"]) for r in out["symbols"]] == [
            ("a", None, True), ("b", None, True)]
        marked = h.symbol_pragmas(obj.textual_declaration.text)["variables"]
        assert marked == {"a": "read", "b": "read"}

    def test_a_variable_on_its_own_line(self, use):
        obj = use(Obj(decl=SHARED))
        symbol_h.op_set({"target": "P", "name": "c", "access": "read"})
        assert h.symbol_pragmas(obj.textual_declaration.text)["variables"] == {"c": "read"}

    def test_an_empty_names_list_changes_nothing(self, use):
        obj = use(Obj(decl=SHARED))
        with pytest.raises(RuntimeError, match="'names' is empty"):
            symbol_h.op_set({"target": "P", "names": []})
        assert obj.textual_declaration.written == []

    def test_no_selector_still_means_the_whole_object(self, use):
        obj = use(Obj(decl=SHARED))
        out = symbol_h.op_set({"target": "P"})
        assert out["symbols"][0]["variable"] == "(whole object)"
        assert h.symbol_pragmas(obj.textual_declaration.text)["object"] == "readwrite"


# --- 24 -------------------------------------------------------------------
class TestDuplicateVariables:
    def test_second_declaration_on_a_line_is_seen(self):
        found = h.parse_var_declarations("VAR\n\ta : INT; b : BOOL := TRUE;\nEND_VAR")
        assert [(v["name"], v["type"], v["init"]) for v in found] == [
            ("a", "INT", None), ("b", "BOOL", "TRUE")]

    def test_add_variable_refuses_it(self, use):
        obj = use(Obj(decl="PROGRAM P\nVAR\n\ta : INT; b : BOOL;\nEND_VAR"))
        with pytest.raises(RuntimeError, match="already declared"):
            pou_h.op_add_variable({"target": "P", "name": "b", "type": "REAL"})
        assert obj.textual_declaration.written == []

    def test_a_declaration_spread_over_two_lines(self):
        with pytest.raises(RuntimeError, match="already declared"):
            h.add_variable_to_declaration("VAR\n\tb\n\t\t: BOOL;\nEND_VAR", "b", "REAL")

    def test_a_name_inside_a_comment_or_an_initial_value_is_no_duplicate(self):
        text = "VAR\n\t// b : old\n\ta : ST := (b := 1);\n\ts : STRING := 'b : x';\nEND_VAR"
        new_text, _, _ = h.add_variable_to_declaration(text, "b", "REAL")
        assert "\tb : REAL;" in new_text


# --- 27 -------------------------------------------------------------------
class TestRenameAt:
    TEXT = "VAR\n x : INT := GVL.x;\nEND_VAR"

    def test_the_declaring_object_keeps_the_qualified_name(self):
        text, problems = h.rename_at(self.TEXT, "x", "counter", [(2, None)], "decl")
        assert problems == []
        assert text == "VAR\n counter : INT := GVL.x;\nEND_VAR"

    def test_another_object_keeps_its_local_of_the_same_name(self):
        text, problems = h.rename_at(self.TEXT, "x", "counter", [(2, None)], "decl",
                                     owner=False)
        assert problems == []
        assert text == "VAR\n x : INT := GVL.counter;\nEND_VAR"

    def test_a_qualified_use_alone_is_renamed(self):
        text, _ = h.rename_at("VAR\n y : INT := GVL.x;\nEND_VAR", "x", "counter",
                              [(2, None)], "decl", owner=False)
        assert text == "VAR\n y : INT := GVL.counter;\nEND_VAR"

    def test_a_plain_use_in_an_initial_value(self):
        text, _ = h.rename_at("VAR\n y : INT := x + 1;\nEND_VAR", "x", "counter",
                              [(2, None)], "decl")
        assert text == "VAR\n y : INT := counter + 1;\nEND_VAR"


# --- 33 -------------------------------------------------------------------
class TestWritesAcrossLines:
    def kinds(self, text):
        return [x["kind"] for x in h.find_identifier(text, "x")]

    def test_assignment_on_the_next_line(self):
        assert self.kinds("x\n := 1;") == ["write"]
        assert self.kinds("x := 1;") == ["write"]

    def test_output_on_the_next_line(self):
        assert self.kinds("fb(Q =>\n x);") == ["write"]

    def test_reads_stay_reads(self):
        assert self.kinds("y := x;\nz := 1;") == ["read"]
        assert self.kinds("y :=\n x;\nz := 2;") == ["read"]
        assert self.kinds("IF x\nTHEN y := 1;\nEND_IF") == ["read"]

    def test_comments_and_strings_between_are_ignored(self):
        assert self.kinds("x // := 5\n;") == ["read"]
        assert self.kinds("x (* note *)\n := 1;") == ["write"]
        assert self.kinds("s := 'x\n := 1';") == []


# --- 29 -------------------------------------------------------------------
class TestReplaceTextNeedsNewText:
    def test_the_handler_refuses_a_missing_new_text(self, use):
        obj = use(Obj(impl="X := 1;\nY := 2;"))
        with pytest.raises(RuntimeError, match="'new_text' is required"):
            pou_h.op_replace_text({"target": "P", "old_text": "X := 1;"})
        assert obj.textual_implementation.written == []

    def test_an_empty_string_deletes(self, use):
        obj = use(Obj(impl="X := 1;\nY := 2;"))
        pou_h.op_replace_text({"target": "P", "old_text": "X := 1;\n", "new_text": ""})
        assert obj.textual_implementation.text == "Y := 2;"

    def test_a_batch_checks_each_call_before_running_any(self):
        ran = []

        async def call_one(name, arguments):
            ran.append(name)
            return []
        calls = {"calls": [
            {"tool": "codesys.pou.find", "arguments": {"target": "P"}},
            {"tool": "codesys.pou.replace_text",
             "arguments": {"target": "P", "old_text": "X := 1;"}},
        ]}
        out = json.loads(asyncio.run(run_batch(calls, call_one)))
        assert out["status"] == "error" and out["error_kind"] == "ValidationError"
        assert "Call 2" in out["error"] and "new_text" in out["error"]
        assert ran == []

    def test_a_batch_with_complete_calls_runs(self):
        ran = []

        class Content:
            text = '{"status": "ok"}'

        async def call_one(name, arguments):
            ran.append(name)
            return [Content()]
        calls = {"calls": [{"tool": "codesys.pou.replace_text", "arguments": {
            "target": "P", "old_text": "X := 1;", "new_text": ""}}]}
        out = json.loads(asyncio.run(run_batch(calls, call_one)))
        assert out["status"] == "ok" and ran == ["codesys.pou.replace_text"]


# --- 30 -------------------------------------------------------------------
class TestSetText:
    def test_no_implementation_is_refused_before_the_declaration_changes(self, use):
        obj = use(Obj(decl="VAR_GLOBAL\n\tx : INT;\nEND_VAR"))
        with pytest.raises(RuntimeError, match="Nothing was changed"):
            pou_h.op_set_text({"target": "P", "declaration": "VAR_GLOBAL\n\ty : BOOL;\nEND_VAR",
                               "implementation": "y := TRUE;"})
        assert obj.textual_declaration.written == []

    def test_a_failed_second_write_puts_the_declaration_back(self, use):
        obj = use(Obj(decl="OLD", impl=Text("old", read_only=True)))
        with pytest.raises(RuntimeError, match="was put back"):
            pou_h.op_set_text({"target": "P", "declaration": "NEW", "implementation": "new"})
        assert obj.textual_declaration.text == "OLD"

    def test_both_parts_are_written(self, use):
        obj = use(Obj(decl="OLD", impl="old"))
        out = pou_h.op_set_text({"target": "P", "declaration": "NEW", "implementation": "new"})
        assert out["declaration_set"] and out["implementation_set"]
        assert (obj.textual_declaration.text, obj.textual_implementation.text) == ("NEW", "new")


# --- 28, 31 ---------------------------------------------------------------
@pytest.fixture
def export(monkeypatch):
    def run(proj, out_dir, **more):
        monkeypatch.setattr(project_h.h, "resolve_project", lambda args: proj)
        return project_h.op_mirror_export(dict({"out_dir": str(out_dir)}, **more))
    return run


class TestMirrorExport:
    def test_a_hand_written_file_survives_a_clean(self, tmp_path, export):
        (tmp_path / "Manual.st").write_text("mine")
        out = export(Obj("", children=[]), tmp_path, clean=True)
        assert (tmp_path / "Manual.st").read_text() == "mine"
        assert out["old_files_removed"] == 0
        assert "no record of an earlier export" in out["clean_note"]

    def test_clean_removes_what_the_last_export_wrote(self, tmp_path, export):
        (tmp_path / "Manual.st").write_text("mine")
        export(Obj("", children=[Obj("A", impl="a;"), Obj("B", impl="b;")]), tmp_path)
        assert sorted(json.loads((tmp_path / project_h.MIRROR_MANIFEST).read_text())["files"]) \
            == ["A.st", "B.st"]
        out = export(Obj("", children=[Obj("A", impl="a2;")]), tmp_path, clean=True)
        assert out["old_files_removed"] == 1
        assert sorted(p.name for p in tmp_path.glob("*.st")) == ["A.st", "Manual.st"]
        assert (tmp_path / "A.st").read_text().strip().endswith("a2;")

    def test_a_tree_that_cannot_be_read_is_an_error(self, tmp_path, export):
        (tmp_path / "Old.st").write_text("x")
        (tmp_path / project_h.MIRROR_MANIFEST).write_text('{"files": ["Old.st"]}')
        with pytest.raises(RuntimeError, match="could not be read.*IDE unavailable"):
            export(Obj("", fail_children=True), tmp_path, clean=True)
        assert (tmp_path / "Old.st").exists()

    def test_an_unreadable_part_makes_the_export_incomplete(self, tmp_path, export):
        (tmp_path / "Old.st").write_text("x")
        (tmp_path / project_h.MIRROR_MANIFEST).write_text('{"files": ["Old.st"]}')
        bad = Obj("Folder", fail_children=True)
        bad.is_folder = True
        proj = Obj("", children=[Obj("A", impl="a;"), bad])
        bad.parent = proj
        out = export(proj, tmp_path, clean=True)
        assert out["incomplete"] is True and out["file_count"] == 1
        assert out["unread"][0]["error"] == "IDE unavailable"
        assert "Folder" in out["unread"][0]["object"]
        assert out["old_files_removed"] == 0 and (tmp_path / "Old.st").exists()
        # The record keeps the earlier file and gains the one just written.
        assert json.loads((tmp_path / project_h.MIRROR_MANIFEST).read_text()) == {
            "files": ["A.st", "Old.st"]}

    def test_an_empty_project_is_still_fine(self, tmp_path, export):
        out = export(Obj("", children=[]), tmp_path)
        assert out["file_count"] == 0 and "incomplete" not in out


# --- 32 -------------------------------------------------------------------
def _cache(root, company, library, version):
    folder = root / company / library / version
    folder.mkdir(parents=True)
    path = folder / libdocs.CACHE_NAME
    path.write_text('<Library Name="%s, %s (%s)">\n</Library>\n' % (library, version, company),
                    encoding="utf-8")
    return path


class TestLibraryVendor:
    def test_a_vendor_that_is_not_installed_matches_nothing(self, tmp_path):
        caches = [_cache(tmp_path, "A", "Motion", "1.0"), _cache(tmp_path, "B", "Motion", "1.0")]
        assert libdocs.choose_library(caches, "Motion, 1.0 (C)", "1.0") == (None, [])

    def test_a_vendor_that_is_installed_is_the_one_returned(self, tmp_path):
        caches = [_cache(tmp_path, "A", "Motion", "1.0"), _cache(tmp_path, "B", "Motion", "1.0")]
        path, _ = libdocs.choose_library(caches, "Motion, 1.0 (B)")
        assert path == caches[1]

    def test_two_vendors_with_a_version_given_are_ambiguous(self, tmp_path):
        caches = [_cache(tmp_path, "A", "Motion", "1.0"), _cache(tmp_path, "B", "Motion", "1.0")]
        path, candidates = libdocs.choose_library(caches, "Motion", "1.0")
        assert path is None
        assert candidates == ["Motion, 1.0 (A)", "Motion, 1.0 (B)"]

    def test_the_tool_reports_both(self, tmp_path):
        _cache(tmp_path, "A", "Motion", "1.0")
        _cache(tmp_path, "B", "Motion", "1.0")
        handler = REGISTRY.get("codesys.library.contents").handler
        ctx = ToolContext(None, None, None)
        missing = json.loads(asyncio.run(handler(ctx, {
            "library": "Motion, 1.0 (C)", "version": "1.0", "search_paths": [str(tmp_path)]})))
        assert missing["error_kind"] == "NotFound"
        both = json.loads(asyncio.run(handler(ctx, {
            "library": "Motion", "version": "1.0", "search_paths": [str(tmp_path)]})))
        assert both["error_kind"] == "Ambiguous" and len(both["candidates"]) == 2


# --- 34 -------------------------------------------------------------------
class TestDiff:
    def run(self, **args):
        handler = REGISTRY.get("codesys.project.diff").handler
        return json.loads(asyncio.run(handler(ToolContext(None, None, None), args)))

    def test_a_file_is_not_a_mirror_folder(self, tmp_path):
        (tmp_path / "Manual.st").write_text("x")
        out = self.run(base_dir=str(tmp_path), compare_dir=str(tmp_path / "Manual.st"))
        assert out["status"] == "error" and "compare_dir" in json.dumps(out)
        out = self.run(base_dir=str(tmp_path / "Manual.st"), compare_dir=str(tmp_path))
        assert out["status"] == "error" and "base_dir" in json.dumps(out)

    def test_an_empty_folder_is_valid(self, tmp_path):
        (tmp_path / "a").mkdir()
        (tmp_path / "a" / "Manual.st").write_text("x")
        (tmp_path / "b").mkdir()
        out = self.run(base_dir=str(tmp_path / "a"), compare_dir=str(tmp_path / "b"))
        assert out["status"] == "ok" and out["removed"] == ["Manual.st"]

"""Symbol pragma parsing and editing: pure text, shared with the watcher."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def _load():
    spec = importlib.util.spec_from_file_location(
        "_codesys_helpers_symbols", SCRIPTS / "_codesys_helpers.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


h = _load()

GVL = """{attribute 'qualified_only'}
VAR_GLOBAL
\t{attribute 'symbol' := 'read'}
\trSpeed : REAL := 1.5;
\txRun, xStop : BOOL;
\tiCount AT %MW0 : INT;
END_VAR"""


class TestRead:
    def test_variable_pragmas_are_found(self):
        assert h.symbol_pragmas(GVL) == {"object": None, "variables": {"rSpeed": "read"}}

    def test_a_pragma_above_the_header_is_the_whole_object(self):
        text = "{attribute 'symbol' := 'readwrite'}\nPROGRAM PLC_PRG\nVAR\n\ti : INT;\nEND_VAR"
        assert h.symbol_pragmas(text) == {"object": "readwrite", "variables": {}}

    def test_other_pragmas_between_do_not_hide_it(self):
        text = "VAR\n\t{attribute 'symbol' := 'write'}\n\t{attribute 'hide'}\n\ti : INT;\nEND_VAR"
        assert h.symbol_pragmas(text)["variables"] == {"i": "write"}

    def test_a_pragma_covers_every_name_on_the_line(self):
        text = "VAR\n\t{attribute 'symbol' := 'read'}\n\ta, b : BOOL;\nEND_VAR"
        assert h.symbol_pragmas(text)["variables"] == {"a": "read", "b": "read"}

    def test_an_assignment_is_not_a_declaration(self):
        assert h.symbol_pragmas("{attribute 'symbol' := 'read'}\ni := 1;")["variables"] == {}

    def test_empty_text(self):
        assert h.symbol_pragmas("") == {"object": None, "variables": {}}
        assert h.symbol_pragmas(None) == {"object": None, "variables": {}}


class TestSet:
    def test_adding_keeps_the_indent_and_the_rest(self):
        text, before, changed = h.set_symbol_pragma(GVL, "iCount", "readwrite")
        assert (before, changed) == (None, True)
        assert "\t{attribute 'symbol' := 'readwrite'}\n\tiCount AT %MW0 : INT;" in text
        assert text.replace("\t{attribute 'symbol' := 'readwrite'}\n", "") == GVL

    def test_changing_replaces_instead_of_stacking(self):
        text, before, changed = h.set_symbol_pragma(GVL, "rSpeed", "write")
        assert (before, changed) == ("read", True)
        assert text.count("'symbol'") == 1
        assert h.symbol_pragmas(text)["variables"] == {"rSpeed": "write"}

    def test_setting_the_same_access_changes_nothing(self):
        text, before, changed = h.set_symbol_pragma(GVL, "rSpeed", "read")
        assert (text, before, changed) == (GVL, "read", False)

    def test_removing(self):
        text, before, changed = h.set_symbol_pragma(GVL, "rSpeed", None)
        assert (before, changed) == ("read", True)
        assert "'symbol'" not in text and "rSpeed : REAL := 1.5;" in text

    def test_removing_what_is_not_there_changes_nothing(self):
        text, before, changed = h.set_symbol_pragma(GVL, "iCount", None)
        assert (text, before, changed) == (GVL, None, False)

    def test_one_name_of_a_shared_line_is_refused(self):
        # The pragma would mark xRun as well, which nobody asked for.
        with pytest.raises(RuntimeError, match="shares its declaration line with xRun"):
            h.set_symbol_pragma(GVL, "xStop", "read")

    def test_a_shared_line_with_every_name_asked_for(self):
        text, _, changed = h.set_symbol_pragma(GVL, "xStop", "read", ["xRun", "xStop"])
        assert changed
        assert h.symbol_pragmas(text)["variables"]["xStop"] == "read"
        assert h.symbol_pragmas(text)["variables"]["xRun"] == "read"

    def test_whole_object_goes_above_the_header_not_the_other_pragma(self):
        text, before, changed = h.set_symbol_pragma(GVL, None, "readwrite")
        assert changed and before is None
        assert text.startswith("{attribute 'qualified_only'}\n{attribute 'symbol' := 'readwrite'}\nVAR_GLOBAL")
        assert h.symbol_pragmas(text)["object"] == "readwrite"

    def test_crlf_text_stays_crlf(self):
        text, _, _ = h.set_symbol_pragma(GVL.replace("\n", "\r\n"), "iCount", "read")
        assert "\r\n" in text and "\n" not in text.replace("\r\n", "")

    def test_an_unknown_variable_is_an_error(self):
        with pytest.raises(RuntimeError, match="not declared"):
            h.set_symbol_pragma(GVL, "nope", "read")

    def test_an_unknown_access_is_an_error(self):
        with pytest.raises(RuntimeError, match="read, write, readwrite, none"):
            h.set_symbol_pragma(GVL, "rSpeed", "sometimes")

    def test_a_prefix_of_a_name_does_not_match(self):
        with pytest.raises(RuntimeError):
            h.set_symbol_pragma(GVL, "rSpee", "read")


class TestSameIecValue:
    """Does a write change anything? Used by the online dry run."""

    @pytest.mark.parametrize("current,new,same", [
        ("INT#1", "1", True),
        ("INT#1", 0, False),
        ("TRUE", "true", True),
        ("FALSE", True, False),
        ("REAL#1.5", "1.50", True),
        ("T#1s", "T#1s", True),
        ("T#1s", "T#2s", False),
        ("'abc'", "'abc'", True),
        ("'a#b'", "b", False),
        ("16#FF", "16#ff", True),
    ])
    def test_compare(self, current, new, same):
        assert h.same_iec_value(current, new) is same


class TestParsePosition:
    @pytest.mark.parametrize("text,expected", [
        ("Line 4, Column 2 (Impl)", (4, 2, "impl")),
        ("Line 1, Column 1 (Decl)", (1, 1, "decl")),
        ("Zeile 12, Spalte 7 (Impl)", (12, 7, "impl")),
        ("Line 3", (3, 1, None)),
        ("", None),
        (None, None),
    ])
    def test_parse(self, text, expected):
        assert h.parse_position(text) == expected

    def test_source_line(self):
        text = "a := 1;\r\nb := 2;\nc := 3;"
        assert h.source_line(text, 2) == "b := 2;"
        assert h.source_line(text, 3) == "c := 3;"
        assert h.source_line(text, 4) is None
        assert h.source_line(text, 0) is None


CODE = """i := i + 1; // i is the counter
(* i is
   also here *)
IF GVL.xRun THEN
\tsText := 'i := 2';
\tfb(i := 3, q => iOut);
\tarr[i] := iMax;
\tiMax := 10;
END_IF"""


class TestFindIdentifier:
    def test_comments_and_strings_keep_their_place(self):
        blanked = h.blank_comments_and_strings(CODE)
        assert len(blanked) == len(CODE)
        assert blanked.count("\n") == CODE.count("\n")
        assert "counter" not in blanked and "also here" not in blanked
        assert "'i := 2'" not in blanked

    def test_nested_block_comment(self):
        assert h.blank_comments_and_strings("a (* x (* y *) z *) b").split() == ["a", "b"]

    def test_string_escape_does_not_end_the_string(self):
        assert h.blank_comments_and_strings("s := 'a$'b'; i").strip().endswith("i")

    def test_reads_and_writes_are_told_apart(self):
        hits = h.find_identifier(CODE, "i")
        assert [(x["line"], x["column"], x["kind"]) for x in hits] == [
            (1, 1, "write"), (1, 6, "read"), (6, 5, "read"), (7, 6, "read"),
        ]

    def test_a_call_argument_is_not_a_write(self):
        assert [x["kind"] for x in h.find_identifier("fb(i := 3);", "i")] == ["read"]

    def test_an_array_element_assignment_is_a_write(self):
        assert [x["kind"] for x in h.find_identifier("arr[i] := 1;", "arr")] == ["write"]

    def test_whole_words_only_and_case_insensitive(self):
        hits = h.find_identifier(CODE, "IMAX")
        assert [(x["line"], x["kind"]) for x in hits] == [(7, "read"), (8, "write")]
        assert h.find_identifier(CODE, "Max") == []

    def test_a_qualified_name(self):
        hits = h.find_identifier(CODE, "GVL.xRun")
        assert [(x["line"], x["column"]) for x in hits] == [(4, 4)]

    def test_a_qualified_use_is_found_and_marked(self):
        # Missing these made a count of 0 look like "safe to rename".
        hits = h.find_identifier("a := GVL.xRun;", "xRun")
        assert [(x["kind"], x.get("qualified")) for x in hits] == [("read", True)]
        assert "qualified" not in h.find_identifier("a := xRun;", "xRun")[0]

    def test_other_ways_of_writing(self):
        def kinds(code, name):
            return [x["kind"] for x in h.find_identifier(code, name)]
        assert kinds("r REF= v;", "r") == ["write"]
        assert kinds("fb(Q => xDone);", "xDone") == ["write"]
        assert kinds("st.a := 1;", "st") == ["write"]
        assert kinds("a[b[1]] := 2;", "a") == ["write"]
        assert kinds("a[b[1]] := 2;", "b") == ["read"]
        assert kinds("p^ := 3;", "p") == ["write"]

    def test_a_named_parameter_on_its_own_line_is_not_a_write(self):
        code = "fb(\n\tIN := x,\n\tPT := T#1S);\nIN := 5;"
        assert [(x["line"], x["kind"]) for x in h.find_identifier(code, "IN")] == [
            (2, "read"), (4, "write")]

    def test_declaration(self):
        decl = "VAR\n\ti, j : INT;\n\tk : INT := i;\nEND_VAR"
        hits = h.find_identifier(decl, "i", "decl")
        assert [(x["line"], x["kind"]) for x in hits] == [(2, "declaration"), (3, "read")]

    def test_the_line_text_is_the_original(self):
        assert h.find_identifier(CODE, "i")[0]["text"] == "i := i + 1; // i is the counter"

    def test_empty(self):
        assert h.find_identifier("", "i") == [] and h.find_identifier(CODE, "") == []


class TestSeries:
    @pytest.mark.parametrize("value,number", [
        ("INT#5", 5.0), ("REAL#1.5", 1.5), ("TRUE", 1.0), ("FALSE", 0.0),
        ("16#FF", 255.0), ("'abc'", None), ("T#1s", None), ("-3", -3.0),
    ])
    def test_iec_number(self, value, number):
        assert h.iec_number(value) == number

    def test_numeric_series(self):
        assert h.series_summary(["INT#1", "INT#1", "INT#4", "INT#2"]) == {
            "samples": 4, "first": "INT#1", "last": "INT#2", "changes": 2,
            "min": 1.0, "max": 4.0,
        }

    def test_text_series_has_no_min_max(self):
        out = h.series_summary(["'a'", "'b'"])
        assert out["changes"] == 1 and "min" not in out

    def test_empty_series(self):
        assert h.series_summary([]) == {"samples": 0}


class TestPragmaPlacement:
    def test_a_header_word_inside_a_comment_is_not_the_header(self):
        # The pragma used to land inside the comment, the call said it had
        # changed something, and nothing was exported.
        text = "(*\n Program for pump control\n*)\nPROGRAM PLC_PRG\nVAR\nEND_VAR"
        new, previous, changed = h.set_symbol_pragma(text, None, "read")
        assert changed and previous is None
        lines = new.split("\n")
        assert lines[3] == "{attribute 'symbol' := 'read'}" and lines[4] == "PROGRAM PLC_PRG"
        assert h.symbol_pragmas(new)["object"] == "read"

    def test_a_commented_out_declaration_is_not_a_declaration(self):
        text = "VAR\n\t// xOld : BOOL;\n\txNew : BOOL;\nEND_VAR"
        with pytest.raises(RuntimeError):
            h.set_symbol_pragma(text, "xOld", "read")

    def test_a_pragma_with_a_trailing_comment_is_replaced_not_doubled(self):
        text = "VAR\n\t{attribute 'symbol' := 'read'} // for the HMI\n\tx : BOOL;\nEND_VAR"
        assert h.symbol_pragmas(text)["variables"] == {"x": "read"}
        new, previous, changed = h.set_symbol_pragma(text, "x", "readwrite")
        assert previous == "read" and changed
        assert new.count("attribute 'symbol'") == 1


class TestSameValue:
    def test_strings_differ_by_case(self):
        # A preview must not say "no change" for 'Start' -> 'START'.
        assert not h.same_iec_value("'Start'", "'START'")
        assert not h.same_iec_value("'Start'", "START")
        assert h.same_iec_value("'Start'", "Start")
        assert h.same_iec_value("'Start'", "'Start'")

    def test_large_whole_numbers_are_not_rounded_together(self):
        assert not h.same_iec_value("LINT#9007199254740993", "9007199254740992")
        assert h.same_iec_value("LINT#9007199254740993", "9007199254740993")

    def test_the_rest_is_as_before(self):
        assert h.same_iec_value("INT#1", "1")
        assert h.same_iec_value("TRUE", "true")
        assert h.same_iec_value("REAL#1.5", 1.5)
        assert h.same_iec_value("INT#1", "1.0")
        assert not h.same_iec_value("INT#1", "2")


DECL = """PROGRAM PLC_PRG
VAR CONSTANT
\tcMax : INT := 10;
END_VAR
VAR RETAIN
\trTotal : REAL;
END_VAR
VAR
\ta, b : INT;
\ts AT %IX0.0 : BOOL;
\tmsg : STRING := 'a; b';
\t// old : INT;
END_VAR"""


class TestVariableDeclarations:
    def test_every_variable_is_listed(self):
        # `a, b : INT;` and `s AT %IX0.0 : BOOL;` used to be left out.
        got = h.parse_var_declarations(DECL)
        assert [v["name"] for v in got] == ["cMax", "rTotal", "a", "b", "s", "msg"]
        by_name = dict((v["name"], v) for v in got)
        assert by_name["cMax"]["qualifiers"] == ["CONSTANT"] and by_name["cMax"]["init"] == "10"
        assert by_name["rTotal"]["qualifiers"] == ["RETAIN"]
        assert "qualifiers" not in by_name["a"] and by_name["b"]["type"] == "INT"
        assert by_name["s"]["address"] == "%IX0.0" and by_name["s"]["type"] == "BOOL"
        assert by_name["msg"]["init"] == "'a; b'"

    def test_a_plain_variable_does_not_land_in_a_constant_block(self):
        # The first block that started with VAR was used, CONSTANT or not.
        new, section, created = h.add_variable_to_declaration(DECL, "n", "INT")
        assert section == "VAR" and created is False
        lines = new.split("\n")
        assert lines.index("\tn : INT;") > lines.index("\ta, b : INT;")
        assert [v for v in h.parse_var_declarations(new) if v["name"] == "n"][0].get(
            "qualifiers") is None

    def test_a_qualified_section_can_be_asked_for(self):
        new, section, _ = h.add_variable_to_declaration(DECL, "cMin", "INT", "var constant", 1)
        assert section == "VAR CONSTANT"
        added = [v for v in h.parse_var_declarations(new) if v["name"] == "cMin"][0]
        assert added["qualifiers"] == ["CONSTANT"] and added["init"] == "1"

    def test_a_name_that_exists_is_refused(self):
        with pytest.raises(RuntimeError) as err:
            h.add_variable_to_declaration(DECL, "B", "BOOL")
        assert "already declared" in str(err.value)

    def test_a_global_variable_list_defaults_to_var_global(self):
        new, section, created = h.add_variable_to_declaration(GVL, "xNew", "BOOL")
        assert section == "VAR_GLOBAL" and created is False
        assert "VAR\n" not in new.replace("VAR_GLOBAL", "")

    def test_a_missing_section_is_created(self):
        new, section, created = h.add_variable_to_declaration(
            "PROGRAM P\nVAR\nEND_VAR", "i", "INT", "VAR_INPUT", comment="in")
        assert created and new.endswith("VAR_INPUT\n\ti : INT;  // in\nEND_VAR")

    def test_an_unknown_section_is_refused(self):
        with pytest.raises(RuntimeError):
            h.add_variable_to_declaration(DECL, "x", "INT", "VAR NONSENSE")

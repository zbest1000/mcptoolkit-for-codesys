"""Search, targeted replace, globs and identifier renaming: pure text
helpers shared with the watcher."""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
spec = importlib.util.spec_from_file_location("_codesys_helpers_edit", SCRIPTS / "_codesys_helpers.py")
h = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h)

BODY = "iCycle := iCycle + 1;\nfbMotor(xStart := TRUE);\n// FB_Motor is called above\ns := 'FB_Motor';"


class TestSearch:
    def test_matching_lines_with_position(self):
        assert h.search_text(BODY, r"xStart\s*:=") == [
            {"line": 2, "column": 9, "text": "fbMotor(xStart := TRUE);"}]

    def test_case(self):
        assert len(h.search_text(BODY, "fb_motor")) == 0
        assert [x["line"] for x in h.search_text(BODY, "fb_motor", True)] == [3, 4]

    def test_a_bad_pattern_is_a_readable_error(self):
        with pytest.raises(RuntimeError) as err:
            h.search_text(BODY, "(")
        assert "regular expression" in str(err.value)

    def test_empty_text(self):
        assert h.search_text("", "x") == [] and h.search_text(None, "x") == []


class TestReplace:
    def test_one_exact_match_is_replaced(self):
        new, count = h.replace_in_text(BODY, "fbMotor(xStart := TRUE);", "fbMotor(xStart := FALSE);")
        assert count == 1 and "FALSE" in new and new.count("\n") == BODY.count("\n")

    def test_more_matches_than_expected_change_nothing(self):
        # A guess about which one was meant is how edits go to the wrong place.
        with pytest.raises(RuntimeError) as err:
            h.replace_in_text(BODY, "iCycle", "x")
        assert "occurs 2 times, expected 1" in str(err.value)

    def test_the_expected_count_can_be_given(self):
        new, count = h.replace_in_text(BODY, "iCycle", "n", expected=2)
        assert count == 2 and new.startswith("n := n + 1;")
        new, count = h.replace_in_text(BODY, "iCycle", "n", expected=0)
        assert count == 2

    def test_not_found(self):
        with pytest.raises(RuntimeError) as err:
            h.replace_in_text(BODY, "nothere", "x")
        assert "not found" in str(err.value)
        with pytest.raises(RuntimeError):
            h.replace_in_text(BODY, "", "x")

    def test_line_endings_of_the_original_are_kept(self):
        crlf = BODY.replace("\n", "\r\n")
        new, _ = h.replace_in_text(crlf, "+ 1;\nfbMotor", "+ 2;\nfbMotor")
        assert "\r\n" in new and "\n" not in new.replace("\r\n", "")
        assert new.startswith("iCycle := iCycle + 2;\r\nfbMotor")

    def test_the_replacement_is_literal(self):
        new, _ = h.replace_in_text("a := 1;", "1", r"\1 $x \g<0>")
        assert new == r"a := \1 $x \g<0>;"

    def test_regex(self):
        new, count = h.replace_in_text("T#5S; T#10S;", r"T#(\d+)S", r"T#\1MS", expected=2, regex=True)
        assert new == "T#5MS; T#10MS;" and count == 2

    def test_a_delete(self):
        new, _ = h.replace_in_text(BODY, "\n// FB_Motor is called above", "")
        assert "called above" not in new


class TestLines:
    def test_a_range(self):
        assert h.slice_lines(BODY, 2, 3) == ("fbMotor(xStart := TRUE);\n// FB_Motor is called above", 4)

    def test_open_ended_and_out_of_range(self):
        assert h.slice_lines(BODY, 4)[0] == "s := 'FB_Motor';"
        assert h.slice_lines(BODY, None, 1)[0] == "iCycle := iCycle + 1;"
        assert h.slice_lines(BODY, 9, 12) == ("", 4)
        assert h.slice_lines(BODY) == (BODY, 4)


class TestGlob:
    @pytest.mark.parametrize("path,pattern,expected", [
        ("Device/Plc Logic/Application/PLC_PRG", "PLC_PRG", True),
        ("Device/Plc Logic/Application/PLC_PRG", "plc_*", True),
        ("Device/Plc Logic/Application/FB_Motor", "FB_*", True),
        ("Device/Plc Logic/Application/FB_Motor/Start", "FB_*", False),
        ("Device/Plc Logic/Application/PLC_PRG", "*/Application/*", False),
        ("Device/Plc Logic/Application/PLC_PRG", "**/Application/*", True),
        ("Device/Plc Logic/Application/POUs/FB_A", "**/Application/*", False),
        ("Device/Plc Logic/Application/POUs/FB_A", "**/Application/**", True),
        ("Device/Plc Logic/Application/POUs/FB_A", "Device/**/FB_?", True),
        ("FB_Motor", "**/FB_*", True),
        ("GVL(1)", "GVL(1)", True),
        ("GVL", "", False),
    ])
    def test_match(self, path, pattern, expected):
        assert h.glob_match(path, pattern) is expected


class TestRenameIdentifier:
    def test_code_is_renamed_and_text_is_not(self):
        new, hits = h.replace_identifier(
            "fb : FB_Motor; // FB_Motor here\ns := 'FB_Motor';\nFB_MotorX := 1;", "FB_Motor", "FB_Drive", "decl")
        assert new == "fb : FB_Drive; // FB_Motor here\ns := 'FB_Motor';\nFB_MotorX := 1;"
        assert len(hits) == 1

    def test_several_on_a_line_and_another_length(self):
        new, hits = h.replace_identifier("i := i + i;", "i", "iCount")
        assert new == "iCount := iCount + iCount;" and len(hits) == 3

    def test_case_insensitive_like_iec(self):
        assert h.replace_identifier("FB_MOTOR();", "fb_motor", "FB_Drive")[0] == "FB_Drive();"

    def test_qualified_uses_can_be_left_out(self):
        text = "a := GVL.xRun;\nxRun := TRUE;"
        assert h.replace_identifier(text, "xRun", "xGo")[0] == "a := GVL.xGo;\nxGo := TRUE;"
        assert h.replace_identifier(text, "xRun", "xGo", include_qualified=False)[0] == \
            "a := GVL.xRun;\nxGo := TRUE;"

    def test_nothing_to_do(self):
        assert h.replace_identifier("a := 1;", "b", "c") == ("a := 1;", [])


class TestRenameAtExactPlaces:
    TEXT = "i := i + 1; // i counts\nfb(n := i);\nx := 'i';"

    def test_only_the_named_places_change(self):
        new, problems = h.rename_at(self.TEXT, "i", "iMain", [(1, 1), (1, 6), (2, 9)])
        assert problems == []
        assert new == "iMain := iMain + 1; // i counts\nfb(n := iMain);\nx := 'i';"

    def test_a_place_that_does_not_hold_the_name_changes_nothing(self):
        new, problems = h.rename_at(self.TEXT, "i", "iMain", [(1, 1), (2, 4)])
        assert new == self.TEXT
        assert problems == ["line 2, column 4 holds 'n', not 'i'"]
        assert h.rename_at(self.TEXT, "i", "k", [(9, 1)])[1] == ["line 9 does not exist"]

    def test_a_declaration_is_named_by_its_line_alone(self):
        decl = "VAR\n\ti : INT; // i\n\tii : INT;\nEND_VAR"
        new, problems = h.rename_at(decl, "i", "iMain", [(2, None)], "decl")
        assert problems == [] and new == "VAR\n\tiMain : INT; // i\n\tii : INT;\nEND_VAR"
        assert h.rename_at(decl, "i", "k", [(3, None)], "decl")[1] == [
            "'i' was not found on line 3"]

    def test_the_same_place_twice_is_one_edit_and_case_is_ignored(self):
        new, problems = h.rename_at("I := 1;", "i", "iMain", [(1, 1), (1, 1)])
        assert (new, problems) == ("iMain := 1;", [])

    def test_line_endings_are_kept(self):
        new, _ = h.rename_at("i := 1;\r\ni := 2;", "i", "k", [(2, 1)])
        assert new == "i := 1;\r\nk := 2;"

    @pytest.mark.parametrize("text,expected", [
        ("Line 2, Column 5 (Impl)", (2, 5)),
        ("Line 3 (Decl)", (3, None)),
        ("Zeile 12, Spalte 1 (Impl)", (12, 1)),
        ("", (None, None)), (None, (None, None)),
    ])
    def test_the_ide_location_text_in_any_language(self, text, expected):
        assert h.parse_location(text) == expected

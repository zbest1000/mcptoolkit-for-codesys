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

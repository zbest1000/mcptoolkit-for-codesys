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

    def test_one_name_of_a_shared_line(self):
        text, _, changed = h.set_symbol_pragma(GVL, "xStop", "read")
        assert changed
        assert h.symbol_pragmas(text)["variables"]["xStop"] == "read"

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

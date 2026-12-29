"""Checkpoints never store or write back text they could not read, a failed
checkpoint write keeps the old one, and build errors that arrive as plain
text are not reported as a clean build."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import _codesys_helpers as h  # noqa: E402
from handlers import build_h, checkpoint_h  # noqa: E402

from mcptoolkit_for_codesys.ipc import Result  # noqa: E402
from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext  # noqa: E402


class Text:
    def __init__(self, text, broken=False):
        self._text = text
        self.broken = broken
        self.written = []

    @property
    def text(self):
        if self.broken:
            raise RuntimeError("read failed")
        return self._text

    def replace(self, new):
        self.written.append(new)
        self._text = new


class Pou:
    guid = "GUID-MAIN"

    def __init__(self, impl):
        self.textual_declaration = Text("PROGRAM Main\nVAR\nEND_VAR")
        self.textual_implementation = impl


@pytest.fixture
def project(tmp_path, monkeypatch):
    pou = Pou(Text("x := 1;"))
    proj = type("Project", (), {"path": str(tmp_path / "demo.project")})()
    monkeypatch.setattr(h, "walk_textual", lambda p, unread=None: [("Application/Main", pou)])
    monkeypatch.setattr(h, "resolve_project", lambda args: proj)
    monkeypatch.setattr(h, "find_object", lambda p, target: pou)
    monkeypatch.setattr(h, "tree_path", lambda obj: "Application/Main")
    monkeypatch.setattr(h, "_safe_name", lambda obj: "Main")
    monkeypatch.setattr(checkpoint_h, "_file", lambda p: str(tmp_path / "cp.json"))
    return pou, tmp_path / "cp.json"


class TestCheckpointReadFailure:
    def test_a_failed_read_stops_the_checkpoint_and_names_the_object(self, project):
        pou, file = project
        checkpoint_h.op_checkpoint({})
        before = file.read_bytes()
        pou.textual_implementation.broken = True
        with pytest.raises(RuntimeError) as err:
            checkpoint_h.op_checkpoint({})
        assert "implementation of Application/Main" in str(err.value)
        assert file.read_bytes() == before

    def test_revert_does_not_write_when_the_current_text_cannot_be_read(self, project):
        pou, _ = project
        checkpoint_h.op_checkpoint({})
        pou.textual_implementation.broken = True
        with pytest.raises(RuntimeError):
            checkpoint_h.op_revert_object({"target": "Main"})
        assert pou.textual_implementation.written == []

    def test_the_case_from_the_report_no_longer_erases_code(self, project):
        pou, file = project
        pou.textual_implementation.broken = True
        with pytest.raises(RuntimeError):
            checkpoint_h.op_checkpoint({})
        assert not file.exists()
        pou.textual_implementation.broken = False
        with pytest.raises(RuntimeError, match="No checkpoint"):
            checkpoint_h.op_revert_object({"target": "Main"})
        assert pou.textual_implementation.text == "x := 1;"

    def test_an_empty_implementation_still_round_trips(self, project):
        pou, _ = project
        pou.textual_implementation = Text("")
        checkpoint_h.op_checkpoint({})
        pou.textual_implementation.replace("x := 2;")
        out = checkpoint_h.op_revert_object({"target": "Main"})
        assert out["restored"] == ["implementation"]
        assert pou.textual_implementation.text == ""

    def test_get_text_is_used_when_the_text_property_fails(self):
        class Old:
            @property
            def text(self):
                raise RuntimeError("no property")

            def get_text(self):
                return "code"

        assert h.read_text_object(Old()) == "code"
        assert h.read_text_object(None) == ""


class TestCheckpointWriteFailure:
    def test_a_write_that_fails_at_once_keeps_the_old_checkpoint(self, project, monkeypatch):
        pou, file = project
        checkpoint_h.op_checkpoint({})
        before = file.read_bytes()

        def fail(data, f):
            raise OSError("disk full")

        monkeypatch.setattr(checkpoint_h.json, "dump", fail)
        with pytest.raises(OSError):
            checkpoint_h.op_checkpoint({})
        assert file.read_bytes() == before
        assert os.listdir(str(file.parent)) == ["cp.json"]

    def test_a_write_that_fails_partway_keeps_the_old_checkpoint(self, project, monkeypatch):
        pou, file = project
        checkpoint_h.op_checkpoint({})
        before = file.read_bytes()

        def fail(data, f):
            f.write('{"taken": "half')
            raise OSError("disk full")

        monkeypatch.setattr(checkpoint_h.json, "dump", fail)
        with pytest.raises(OSError):
            checkpoint_h.op_checkpoint({})
        assert file.read_bytes() == before
        monkeypatch.undo()

    def test_a_good_second_checkpoint_replaces_the_first(self, project):
        pou, file = project
        checkpoint_h.op_checkpoint({})
        pou.textual_implementation.replace("x := 5;")
        out = checkpoint_h.op_checkpoint({})
        assert out["replaced_earlier_checkpoint"] is True
        stored = json.loads(file.read_text(encoding="utf-8"))
        assert stored["objects"]["guid-main"]["implementation"] == "x := 5;"

    def test_replace_file_without_os_replace_restores_the_old_file(self, tmp_path, monkeypatch):
        """The IronPython 2.7 path: no os.replace, and a rename that fails."""
        old, tmp = tmp_path / "cp.json", tmp_path / "cp.json.tmp"
        old.write_text("old", encoding="utf-8")
        tmp.write_text("new", encoding="utf-8")
        monkeypatch.delattr(os, "replace")
        h.replace_file(str(tmp), str(old))
        assert old.read_text(encoding="utf-8") == "new"
        assert not (tmp_path / "cp.json.bak").exists()

        tmp.write_text("newer", encoding="utf-8")
        real = os.rename

        def rename(src, dst):
            if src.endswith(".tmp"):
                raise OSError("locked")
            real(src, dst)

        monkeypatch.setattr(os, "rename", rename)
        with pytest.raises(OSError):
            h.replace_file(str(tmp), str(old))
        assert old.read_text(encoding="utf-8") == "new"


class TestPlainTextBuildMessages:
    @pytest.mark.parametrize("text, kind", [
        ("Error C0001: bad syntax", "error"),
        ("[ERROR] Main: C0032: Cannot convert type", "error"),
        ("Main [Device: PLC Logic: Application]: error C0046: Identifier 'x' not defined", "error"),
        ("Fatal error: out of memory", "error"),
        ("Warning C0373: unused variable", "warning"),
        ("[WARNING] Main: implicit conversion", "warning"),
        ("------ Build started: Application: Device.Application ------", "info"),
        ("Compile complete -- 0 errors, 0 warnings", "info"),
        ("Build complete -- 2 errors, 1 warnings : no download possible", "info"),
        ("Error handling is enabled for this task", "info"),
        ("typify code...", "info"),
    ])
    def test_severity_is_read_from_the_text(self, text, kind):
        assert h.text_message_severity(text) == kind

    def test_totals_come_from_the_closing_line(self):
        assert h.text_message_totals("Compile complete -- 0 errors, 0 warnings") == (0, 0)
        assert h.text_message_totals("Build complete -- 2 error(s), 1 warning(s)") == (2, 1)
        assert h.text_message_totals("typify code...") == (None, None)

    def test_a_plain_text_error_counts(self):
        out = build_h._build_summary(["Error C0001: bad syntax"])
        assert out["errors"] == 1
        assert out["messages"][0]["severity"] == "error"
        assert out["diagnostics"] == "text"

    def test_the_closing_count_wins_over_unrecognized_lines(self):
        out = build_h._build_summary(
            ["something odd happened", "Build complete -- 3 errors, 0 warnings"])
        assert out["errors"] == 3
        assert out["severity_confirmed"] is True

    def test_structured_messages_are_unchanged(self):
        class Msg:
            severity = "Error"
            text = "bad"

        out = build_h._build_summary([Msg()])
        assert out["errors"] == 1
        assert "diagnostics" not in out


class _Ipc:
    def __init__(self, build):
        self.build = build

    async def call(self, op, args, timeout_s=None):
        if op == "build.build":
            return Result(id="1", status="ok", data=self.build)
        return Result(id="2", status="ok", data={"missing": []})


async def _validate(build):
    ctx = ToolContext(ipc=_Ipc(build), install=object(), manager=object())
    return json.loads(await REGISTRY.get("codesys.build.validate").handler(ctx, {}))


class TestValidateVerdict:
    async def test_the_case_from_the_report_is_an_error_verdict(self):
        out = await _validate(build_h._build_summary(["Error C0001: bad syntax"]))
        assert out["verdict"] == "errors"
        assert out["errors"] == 1
        assert out["first_errors"][0]["text"] == "Error C0001: bad syntax"

    async def test_text_without_a_closing_count_is_not_called_clean(self):
        out = await _validate(build_h._build_summary(["something odd happened"]))
        assert out["verdict"] == "unverified"
        assert out["messages"] == ["something odd happened"]
        assert "note" in out

    async def test_text_with_a_zero_count_is_clean(self):
        out = await _validate(build_h._build_summary(
            ["typify code...", "Compile complete -- 0 errors, 0 warnings"]))
        assert out["verdict"] == "clean"

    async def test_a_stated_error_count_without_a_recognized_line_is_errors(self):
        out = await _validate(build_h._build_summary(
            ["odd line", "Build complete -- 2 errors, 0 warnings"]))
        assert out["verdict"] == "errors"
        assert out["errors"] == 2

    async def test_no_messages_at_all_is_still_clean(self):
        out = await _validate({"errors": 0, "warnings": 0, "messages": []})
        assert out["verdict"] == "clean"

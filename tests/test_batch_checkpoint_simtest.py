"""Batch calls, checkpoints and the value comparison of simulation tests."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext, annotations_for
from mcptoolkit_for_codesys.tools.batch import run_batch

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
spec = importlib.util.spec_from_file_location("_codesys_helpers_bcs", SCRIPTS / "_codesys_helpers.py")
h = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h)


class TestValuesMatch:
    @pytest.mark.parametrize("actual,expected", [
        ("INT#5", 5), ("INT#5", "5"), ("5", "INT#5"), ("REAL#1.5", 1.5),
        ("TRUE", True), ("BOOL#TRUE", "true"), ("FALSE", False), ("TRUE", 1),
        ("16#FF", 255), ("WORD#16#FF", 255), ("'abc'", "abc"), ("T#1S500MS", "t#1s500ms"),
        ("INT#-3", -3), ("1_000", 1000),
    ])
    def test_equal(self, actual, expected):
        assert h.values_match(actual, expected)

    @pytest.mark.parametrize("actual,expected", [
        ("INT#5", 6), ("TRUE", False), ("'abc'", "abd"), ("T#1S", "T#2S"), ("abc", 5),
    ])
    def test_different(self, actual, expected):
        assert not h.values_match(actual, expected)

    def test_tolerance(self):
        assert h.values_match("REAL#1.004", 1.0, 0.01)
        assert not h.values_match("REAL#1.02", 1.0, 0.01)


class TestCheckpointCompare:
    BEFORE = {
        "a": {"path": "App/PLC_PRG", "declaration": "d1", "implementation": "i1"},
        "b": {"path": "App/FB_Old", "declaration": "d", "implementation": "i"},
        "c": {"path": "App/GVL", "declaration": "g"},
        "d": {"path": "App/FB_Gone", "declaration": "x", "implementation": "y"},
    }

    def test_added_removed_changed_renamed(self):
        now = {
            "a": {"path": "App/PLC_PRG", "declaration": "d1", "implementation": "i2"},
            "b": {"path": "App/FB_New", "declaration": "d", "implementation": "i"},
            "c": {"path": "App/GVL", "declaration": "g"},
            "e": {"path": "App/FB_Added", "declaration": "n", "implementation": ""},
        }
        rows = h.compare_snapshots(self.BEFORE, now)
        assert [(r["change"], r["object"]) for r in rows] == [
            ("added", "App/FB_Added"), ("removed", "App/FB_Gone"),
            ("renamed", "App/FB_New"), ("changed", "App/PLC_PRG")]
        assert rows[3]["parts"] == ["implementation"]
        assert rows[2]["was"] == "App/FB_Old"

    def test_nothing_changed(self):
        assert h.compare_snapshots(self.BEFORE, dict(self.BEFORE)) == []


class _Content:
    def __init__(self, payload):
        self.text = json.dumps(payload)


class TestBatch:
    @staticmethod
    def _runner(fail_on=None):
        seen = []

        async def call_one(name, arguments):
            seen.append((name, arguments))
            if name == fail_on:
                return [_Content({"status": "error", "error": "boom"})]
            # A watcher result carries the error fields even when it is fine.
            return [_Content({"status": "ok", "data": {"n": len(seen)},
                              "error": None, "error_kind": None})]
        return seen, call_one

    async def test_calls_run_in_order_through_the_normal_door(self):
        seen, call_one = self._runner()
        out = json.loads(await run_batch({"calls": [
            {"tool": "codesys.pou.create", "arguments": {"name": "A"}},
            {"tool": "codesys_build_build"},
        ]}, call_one))
        assert out["status"] == "ok" and out["ran"] == 2 and out["failed"] == 0
        assert seen == [("codesys.pou.create", {"name": "A"}), ("codesys_build_build", {})]
        assert out["results"][1]["result"]["data"] == {"n": 2}

    async def test_it_stops_at_the_first_failure(self):
        seen, call_one = self._runner(fail_on="codesys.build.build")
        calls = [{"tool": "codesys.ping"}, {"tool": "codesys.build.build"}, {"tool": "codesys.ping"}]
        out = json.loads(await run_batch({"calls": calls}, call_one))
        assert (out["status"], out["ran"], out["failed"], out["not_run"]) == ("error", 2, 1, 1)
        assert len(seen) == 2

    async def test_or_goes_on_when_asked(self):
        seen, call_one = self._runner(fail_on="codesys.build.build")
        calls = [{"tool": "codesys.build.build"}, {"tool": "codesys.ping"}]
        out = json.loads(await run_batch({"calls": calls, "stop_on_error": False}, call_one))
        assert (out["ran"], out["failed"], out["not_run"]) == (2, 1, 0)

    async def test_a_confirmation_refusal_counts_as_a_failure(self):
        async def call_one(name, arguments):
            return [_Content({"error_kind": "ConfirmationRequired", "error": "x"})]
        out = json.loads(await run_batch({"calls": [{"tool": "codesys.online.start"}]}, call_one))
        assert out["failed"] == 1 and out["results"][0]["ok"] is False

    @pytest.mark.parametrize("calls,needle", [
        ([], "required"),
        ([{"tool": "codesys.nope"}], "no known tool"),
        ([{"tool": "codesys.ping"}, {"tool": "codesys.batch", "arguments": {"calls": []}}],
         "batch inside a batch"),
        ([{"tool": "codesys.ping"}] * 51, "At most 50"),
    ])
    async def test_a_bad_batch_runs_nothing(self, calls, needle):
        seen, call_one = self._runner()
        out = json.loads(await run_batch({"calls": calls}, call_one))
        assert needle in out["error"] and seen == []

    def test_batch_is_not_marked_read_only(self):
        assert annotations_for("codesys.batch").readOnlyHint is not True
        assert REGISTRY.get("codesys.batch").needs_watcher is False


class _Result:
    status = "ok"
    error = None

    def __init__(self, data):
        self.data = data


class _Ipc:
    def __init__(self, data):
        self._data = data

    async def call(self, op, args, timeout_s=None):
        self.args = args
        return _Result(self._data)


async def test_changes_turns_texts_into_diffs():
    ipc = _Ipc({"since": "t", "label": "", "count": 2, "changes": [
        {"change": "changed", "object": "App/PLC_PRG", "parts": ["implementation"],
         "before": {"path": "App/PLC_PRG", "implementation": "a := 1;\nb := 2;"},
         "after": {"path": "App/PLC_PRG", "implementation": "a := 1;\nb := 3;\nc := 4;"}},
        {"change": "added", "object": "App/FB_New", "after": {"path": "App/FB_New"}},
    ]})
    ctx = ToolContext(ipc=ipc, install=None, manager=None)
    out = json.loads(await REGISTRY.get("codesys.project.changes").handler(ctx, {}))["data"]
    assert out["summary"] == {"changed": 1, "added": 1}
    part = out["changes"][0]["parts"]["implementation"]
    assert (part["lines_added"], part["lines_removed"]) == (2, 1)
    assert "-b := 2;" in part["diff"] and "+c := 4;" in part["diff"]
    assert "before" not in out["changes"][0]            # the raw texts are not passed on
    assert "include_diff" not in ipc.args
    out = json.loads(await REGISTRY.get("codesys.project.changes").handler(
        ctx, {"include_diff": False}))["data"]
    assert "diff" not in out["changes"][0]["parts"]["implementation"]

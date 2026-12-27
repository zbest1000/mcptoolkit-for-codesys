"""The folder whitelist, and the reference resources."""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from mcptoolkit_for_codesys import resources
from mcptoolkit_for_codesys.file_access import (
    FILE_ARGS, NOT_FILE_ARGS, WRITES, FileAccess, parse_allowed)
from mcptoolkit_for_codesys.tools import REGISTRY


class TestWhitelist:
    def test_off_by_default(self, tmp_path):
        access = FileAccess()
        assert access.restricted is False
        assert access.check("codesys.project.open", {"path": str(tmp_path / "a.project")}) is None

    def test_inside_is_fine_outside_is_refused(self, tmp_path):
        ok, other = tmp_path / "work", tmp_path / "other"
        access = FileAccess([ok])
        assert access.check("codesys.project.open", {"path": str(ok / "sub" / "a.project")}) is None
        denied = access.check("codesys.project.open", {"path": str(other / "a.project")})
        assert denied and "--allow-dir" in denied and "path" in denied

    def test_a_sibling_with_the_same_prefix_is_outside(self, tmp_path):
        access = FileAccess([tmp_path / "work"])
        assert access.check("codesys.project.open", {"path": str(tmp_path / "work2" / "a.project")})

    def test_dot_dot_does_not_get_out(self, tmp_path):
        access = FileAccess([tmp_path / "work"])
        sneaky = str(tmp_path / "work" / ".." / "other" / "a.project")
        assert access.check("codesys.project.open", {"path": sneaky})

    def test_every_path_of_a_list_is_checked(self, tmp_path):
        access = FileAccess([tmp_path / "work"])
        files = [str(tmp_path / "work" / "a.xml"), str(tmp_path / "x" / "b.xml")]
        assert access.check("codesys.device.install_description", {"files": files})
        assert access.check("codesys.device.install_description", {"files": files[:1]}) is None

    def test_arguments_that_are_not_files_are_left_alone(self, tmp_path):
        access = FileAccess([tmp_path / "work"])
        assert access.check("codesys.project.search", {"pattern": "x", "path": "**/FB_*"}) is None
        assert access.check("codesys.pou.get_text", {"target": "A/B"}) is None
        assert access.check("codesys.library.contents", {"library": "Standard"}) is None

    def test_writing_tools_never_write_into_protected_folders(self, tmp_path):
        install = tmp_path / "CODESYS"
        access = FileAccess(protected=[install])
        assert access.check("codesys.project.create", {"path": str(install / "x.project")})
        assert access.check("codesys.project.open", {"path": str(install / "x.project")}) is None

    def test_folders_from_arguments_and_environment(self, tmp_path):
        a, b = str(tmp_path / "a"), str(tmp_path / "b")
        got = parse_allowed([a, a], os.pathsep.join([b, "", a]))
        assert [str(p) for p in got] == [a, b]
        assert parse_allowed(None, None) == []


class TestEveryFileArgumentIsCovered:
    def test_no_tool_has_a_path_argument_the_whitelist_does_not_know(self):
        # A new tool with a file argument would otherwise slip past it.
        looks_like_a_path = re.compile(r"path|dir|file|folder")
        missed = []
        for spec in REGISTRY.specs():
            for arg in (spec.input_schema or {}).get("properties", {}):
                if arg == "project_path" or not looks_like_a_path.search(arg):
                    continue
                if arg in FILE_ARGS.get(spec.name, ()) or (spec.name, arg) in NOT_FILE_ARGS:
                    continue
                missed.append((spec.name, arg))
        assert missed == []

    def test_the_tables_name_real_tools_and_arguments(self):
        for name, args in FILE_ARGS.items():
            props = REGISTRY.get(name).input_schema["properties"]
            assert set(args) <= set(props), name
        assert WRITES <= set(FILE_ARGS)


class TestResources:
    def test_both_are_listed_and_readable(self):
        listed = {str(r.uri): r for r in resources.listing()}
        assert set(listed) == set(resources.RESOURCES)
        for uri, res in listed.items():
            assert res.mimeType == "text/markdown" and res.description
            assert len(resources.text(uri)) > 1500

    def test_the_reference_says_the_things_models_get_wrong(self):
        text = resources.text("codesys://reference/structured-text")
        for needed in ("END_IF", "ELSIF", ":=", "<>", "VAR_IN_OUT", "T#", "REF=", "=>"):
            assert needed in text

    def test_an_unknown_resource_is_an_error(self):
        with pytest.raises(ValueError):
            resources.text("codesys://nope")

    def test_the_safety_guide_names_only_real_tools(self):
        text = resources.text("codesys://guide/working-safely")
        names = {s.name for s in REGISTRY.specs()}
        for short in re.findall(r"`([a-z]+\.[a-z_]+)`", text):
            full = short if short.startswith("codesys.") else "codesys." + short
            assert full in names, short


class _Ipc:
    def __init__(self):
        self.calls = []

    async def call(self, op, args, timeout_s=None):
        self.calls.append((op, dict(args)))

        class R:
            status, data, error, id = "ok", {"done": True}, None, "x"
            warnings = errors = None

            def to_dict(self):
                return {"status": "ok", "data": self.data}
        return R()


class TestConfirmGates:
    @pytest.mark.parametrize("name,args", [
        ("codesys.online.single_cycle", {"cycles": 2}),
        ("codesys.device.uninstall_description", {"type": 1, "id": "a", "version": "1"}),
    ])
    async def test_without_confirm_nothing_reaches_codesys(self, name, args):
        import json
        from mcptoolkit_for_codesys.tools import ToolContext
        ipc = _Ipc()
        ctx = ToolContext(ipc=ipc, install=None, manager=None)
        out = json.loads(await REGISTRY.get(name).handler(ctx, dict(args)))
        assert out["error_kind"] == "ConfirmationRequired" and ipc.calls == []
        out = json.loads(await REGISTRY.get(name).handler(ctx, dict(args, confirm=False)))
        assert out["error_kind"] == "ConfirmationRequired" and ipc.calls == []
        await REGISTRY.get(name).handler(ctx, dict(args, confirm=True))
        assert len(ipc.calls) == 1 and "confirm" not in ipc.calls[0][1]

    def test_the_risky_new_tools_are_marked(self):
        from mcptoolkit_for_codesys.tools import annotations_for
        for name in ("codesys.online.single_cycle", "codesys.device.unplug",
                     "codesys.device.uninstall_description"):
            assert annotations_for(name).destructiveHint is True
        for name in ("codesys.project.search", "codesys.device.io_channels",
                     "codesys.library.contents"):
            assert annotations_for(name).readOnlyHint is True


class TestDebugGates:
    @pytest.mark.parametrize("name,args", [
        ("codesys.online.set_breakpoint", {"target": "PLC_PRG", "line": 2}),
        ("codesys.online.step", {"kind": "over"}),
    ])
    async def test_halting_or_stepping_needs_confirm(self, name, args):
        import json
        from mcptoolkit_for_codesys.tools import ToolContext, annotations_for
        ipc = _Ipc()
        ctx = ToolContext(ipc=ipc, install=None, manager=None)
        out = json.loads(await REGISTRY.get(name).handler(ctx, dict(args)))
        assert out["error_kind"] == "ConfirmationRequired" and ipc.calls == []
        await REGISTRY.get(name).handler(ctx, dict(args, confirm=True))
        assert len(ipc.calls) == 1 and "confirm" not in ipc.calls[0][1]
        assert annotations_for(name).destructiveHint is True

    def test_looking_is_read_only(self):
        from mcptoolkit_for_codesys.tools import annotations_for
        for name in ("codesys.online.where", "codesys.online.breakpoints",
                     "codesys.online.device_log", "codesys.library.signature",
                     "codesys.project.selection"):
            assert annotations_for(name).readOnlyHint is True

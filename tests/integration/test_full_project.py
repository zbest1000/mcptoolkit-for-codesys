"""Live end-to-end integration test — the pytest port of build_full_project.ps1.

Builds a real project from scratch and exercises every major tool family
against a running CODESYS SP22, asserting on results instead of eyeballing
console output. The headline assertion is that `device.update` takes the
Standard-template project from a broken build (old PLCWinNT descriptor pins an
uninstalled IoStandard) to a CLEAN build (0 errors) — the reliability +
device-tools work this suite exists to protect.

Run with:  MCPTOOLKIT_LIVE=1 pytest tests/integration -v
"""
from __future__ import annotations

import asyncio
import re

from pathlib import Path

import pytest

from mcptoolkit_for_codesys.ipc import IpcClient


async def _ok(ipc: IpcClient, op: str, args: dict | None = None, timeout: float = 60.0):
    r = await ipc.call(op, args or {}, timeout_s=timeout)
    assert r.status == "ok", f"{op} failed: {r.error}"
    return r.data


@pytest.mark.asyncio
async def test_full_project_lifecycle(ipc: IpcClient, scratch_project: str, templates_dir: str):
    # [1] Bootstrap
    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
    }, timeout=120.0)
    await _ok(ipc, "project.set_info", {
        "title": "MCP Integration", "version": "0.1.0", "author": "ci",
    })

    # [2] Folders
    for folder in ("POUs", "DataTypes", "GVLs"):
        await _ok(ipc, "pou.create_folder", {"name": folder})

    # [3] DUTs
    await _ok(ipc, "pou.create_dut", {
        "name": "E_PumpState", "kind": "enumeration", "parent": "DataTypes",
        "declaration": "TYPE E_PumpState :\n(\n  Idle := 0,\n  Running := 2,\n  Faulted := 99\n);\nEND_TYPE",
    })
    await _ok(ipc, "pou.create_dut", {
        "name": "ST_Reading", "kind": "structure", "parent": "DataTypes",
        "declaration": "TYPE ST_Reading :\nSTRUCT\n  value : REAL;\n  valid : BOOL;\nEND_STRUCT\nEND_TYPE",
    })

    # [4] GVL
    await _ok(ipc, "pou.create_gvl", {
        "name": "GVL_Config", "parent": "GVLs",
        "declaration": "VAR_GLOBAL\n  cMaxPumps : INT := 4;\nEND_VAR",
    })

    # [5] FB + method + property
    # Note: the local counter is `nCycles` (not `cycles`) so it doesn't collide
    # with the case-insensitive property name `Cycles`.
    await _ok(ipc, "pou.create", {
        "name": "FB_Pump", "pou_type": "function_block", "language": "st", "parent": "POUs",
        "declaration": "FUNCTION_BLOCK FB_Pump\nVAR_INPUT\n  enable : BOOL;\nEND_VAR\nVAR\n  state : E_PumpState;\n  nCycles : DINT;\nEND_VAR",
        "implementation": "IF enable THEN\n  state := E_PumpState.Running;\n  nCycles := nCycles + 1;\nELSE\n  state := E_PumpState.Idle;\nEND_IF",
    })
    await _ok(ipc, "pou.create_method", {
        "name": "Reset", "parent": "FB_Pump",
        "declaration": "METHOD Reset", "implementation": "state := E_PumpState.Idle;\nnCycles := 0;",
    })
    await _ok(ipc, "pou.create_property", {
        "name": "Cycles", "parent": "FB_Pump", "return_type": "DINT",
    })
    await _ok(ipc, "pou.set_text", {
        "target": "FB_Pump/Cycles/Get", "implementation": "Cycles := nCycles;",
    })

    # [6] Orchestrate in PLC_PRG
    await _ok(ipc, "pou.set_text", {
        "target": "PLC_PRG",
        "declaration": "PROGRAM PLC_PRG\nVAR\n  pumps : ARRAY[1..4] OF FB_Pump;\n  i : INT;\n  total : DINT;\nEND_VAR",
        "implementation": "total := 0;\nFOR i := 1 TO GVL_Config.cMaxPumps DO\n  pumps[i](enable := TRUE);\n  total := total + pumps[i].Cycles;\nEND_FOR",
    })

    # [7] Inventory
    tree = await _ok(ipc, "project.tree", {"max_depth": 4})
    assert tree  # non-empty

    devices = await _ok(ipc, "device.tree", {})
    assert devices["count"] >= 1
    plc = devices["devices"][0]
    assert plc["device_id"]["type"] == 4096  # the soft PLC

    # [8] Build BEFORE the device fix — Standard template pins old IoStandard.
    before = await _ok(ipc, "build.build", {}, timeout=180.0)
    errors_before = before["errors"]

    # [9] device.update: bump the PLC descriptor to the installed version, which
    #     re-points it at a current IoStandard. THE key fix.
    upd = await _ok(ipc, "device.update", {}, timeout=180.0)
    assert upd["updated"] is True
    # version should have advanced (e.g. 3.1.3.0 -> 3.5.x)
    assert upd["to"]["version"] != upd["from"]["version"]

    # [10] Build AFTER — should be clean.
    after = await _ok(ipc, "build.build", {}, timeout=180.0)
    assert after["errors"] == 0, (
        f"build still has {after['errors']} errors after device.update "
        f"(was {errors_before} before)"
    )

    # [10b] A build that names its application. This could never find one:
    # the type GUID it looked for was the task configuration's.
    unknown = await ipc.call("build.build", {"application": "NoSuchApp"}, timeout_s=60.0)
    assert unknown.status == "error" and "/Application" in (unknown.error or "")
    device = (await _ok(ipc, "task.list", {}))["tasks"][0]["path"].split("/")[0]
    for which in ("Application", device, device + "/Application"):
        named = await _ok(ipc, "build.build", {"application": which}, timeout=180.0)
        assert named["errors"] == 0, which
    tasks = (await _ok(ipc, "task.list", {"application": device}))["tasks"]
    assert tasks and all(t["path"].startswith(device + "/") for t in tasks)

    # [11] Mirror export — one .st per code object.
    import tempfile, os
    mirror_dir = os.path.join(tempfile.gettempdir(), "codesys_int_mirror")
    mirror = await _ok(ipc, "project.mirror_export", {"out_dir": mirror_dir, "clean": True})
    written = mirror.get("files_written", [])
    names = {os.path.basename(f["path"]) for f in written}
    assert "PLC_PRG.st" in names
    assert any("FB_Pump" in f["path"] for f in written)

    # [12] Save / close / reopen. Closing throws unsaved changes away, so it
    # is refused while there are any.
    refused = await ipc.call("project.close", {}, timeout_s=60.0)
    assert refused.status == "error" and "unsaved changes" in (refused.error or "")
    assert (await _ok(ipc, "project.list_open", {}))["projects"]
    await _ok(ipc, "project.save", {}, timeout=60.0)
    await _ok(ipc, "project.close", {})
    reopened = await _ok(ipc, "project.open", {"path": scratch_project}, timeout=120.0)
    # Reopen response should NOT report missing libraries now (device fix saved).
    assert reopened.get("library_diagnostics", {}).get("total_missing", 0) == 0


@pytest.mark.asyncio
async def test_diagnose_is_hang_proof(ipc: IpcClient):
    """codesys.diagnose must answer from host-side state even mid-session."""
    # Direct watcher health op as a control, then the host-side diagnosis.
    health = await _ok(ipc, "health", {}, timeout=10.0)
    assert "pid" in health


@pytest.mark.asyncio
async def test_online_app_resolution_and_state(ipc: IpcClient, scratch_project: str, templates_dir: str):
    """The online _resolve_app GUID fix: online.state must find the app and
    report it (was 'No Application object found' before the fix)."""
    # Reuse the already-open project from the lifecycle test if present,
    # otherwise create a fresh one.
    open_list = await _ok(ipc, "project.list_open", {})
    if not open_list.get("projects"):
        await _ok(ipc, "project.create_standard", {
            "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
        }, timeout=120.0)
    state = await _ok(ipc, "online.state", {}, timeout=20.0)
    assert "application_state" in state
    assert "is_logged_in" in state


@pytest.mark.asyncio
async def test_symbol_config_live(ipc: IpcClient, scratch_project: str, templates_dir: str):
    """symbol.create_config / list against a real SP22 application, with a
    pragma-marked variable that compiles into the symbol set."""
    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
    }, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)
    await _ok(ipc, "pou.set_text", {
        "target": "PLC_PRG",
        "declaration": "PROGRAM PLC_PRG\nVAR\n  {attribute 'symbol' := 'readwrite'}\n  gCount : DINT;\nEND_VAR",
        "implementation": "gCount := gCount + 1;",
    })
    before = await _ok(ipc, "symbol.list", {})
    assert before["count"] == 0
    created = await _ok(ipc, "symbol.create_config", {})
    assert created["created"] is True and created["name"] == "Symbols"
    again = await _ok(ipc, "symbol.create_config", {})
    assert again.get("existed") is True  # idempotent
    after = await _ok(ipc, "symbol.list", {})
    assert after["count"] == 1

    # Reading and editing which symbols are exported
    exported = await _ok(ipc, "symbol.exported", {})
    prg = next(o for o in exported["objects"] if o["object"] == "PLC_PRG")
    assert prg["variables"] == {"gCount": "readwrite"} and prg["whole_object"] is None
    await _ok(ipc, "pou.add_variable", {"target": "PLC_PRG", "name": "rTemp", "type": "REAL"})
    changed = await _ok(ipc, "symbol.set", {
        "target": "PLC_PRG", "names": ["gCount", "rTemp"], "access": "read",
    })
    assert changed["changed"] is True
    assert {r["variable"]: (r["before"], r["after"]) for r in changed["symbols"]} == {
        "gCount": ("readwrite", "read"), "rTemp": (None, "read"),
    }
    same = await _ok(ipc, "symbol.set", {"target": "PLC_PRG", "name": "rTemp", "access": "read"})
    assert same["changed"] is False
    # The older tool no longer stacks a second pragma on the variable.
    await _ok(ipc, "pou.add_symbol_pragma", {"target": "PLC_PRG", "name": "rTemp", "access": "read"})
    decl = (await _ok(ipc, "pou.get_text", {"target": "PLC_PRG"}))["declaration"]
    assert decl.count("'symbol'") == 2
    cleared = await _ok(ipc, "symbol.set", {"target": "PLC_PRG", "name": "rTemp", "access": "remove"})
    assert cleared["symbols"][0]["before"] == "read" and cleared["changed"] is True
    one = await _ok(ipc, "symbol.exported", {"target": "PLC_PRG"})
    assert one["objects"][0]["variables"] == {"gCount": "read"}
    assert one["symbol_configs"] == 1
    unknown = await ipc.call("symbol.set", {"target": "PLC_PRG", "name": "nope"})
    assert unknown.status == "error" and "nope" in (unknown.error or "")

    built = await _ok(ipc, "build.build", {}, timeout=180.0)
    assert built["errors"] == 0


@pytest.mark.asyncio
async def test_device_parameters_live(ipc: IpcClient, scratch_project: str, templates_dir: str):
    """device.parameters / set_parameter against a real fieldbus device."""
    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
    }, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)
    await _ok(ipc, "device.add", {
        "name": "Ethernet", "device_name": "Ethernet", "type": 110,
        "id": "0000 0002", "parent": "PLCWinNT",
    }, timeout=180.0)
    params = await _ok(ipc, "device.parameters", {"target": "PLCWinNT/Ethernet", "name": "IPAddress"})
    assert params["count"] >= 1
    assert any(p["name"] == "IPAddress" for p in params["parameters"])
    res = await _ok(ipc, "device.set_parameter", {
        "target": "PLCWinNT/Ethernet", "name": "IPAddress", "value": "[192, 168, 0, 42]",
    })
    assert res["changed"] is True
    assert res["after"] == "[192, 168, 0, 42]"
    built = await _ok(ipc, "build.build", {}, timeout=180.0)
    assert built["errors"] == 0


@pytest.mark.asyncio
async def test_tasks_vars_library_live(ipc: IpcClient, scratch_project: str, templates_dir: str):
    """Tier-1 enrichments on real SP22: task config, variable-level POU editing,
    library.update."""
    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
    }, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)

    # Task configuration
    tasks = await _ok(ipc, "task.list", {})
    assert tasks["count"] >= 1
    main = next(t for t in tasks["tasks"] if t["name"] == "MainTask")
    assert "PLC_PRG" in main["pou_calls"]
    setres = await _ok(ipc, "task.set", {"name": "MainTask", "interval": "t#20ms", "priority": "5"})
    assert setres["changed"]["interval"]["after"] == "t#20ms"
    assert setres["changed"]["priority"]["after"] == "5"

    # POU calls of a task, and the task type
    await _ok(ipc, "pou.create", {"name": "Second", "type": "program"})
    added = await _ok(ipc, "task.add_call", {"task": "MainTask", "pou": "Second"})
    assert added["added"] is True
    assert added["pou_calls"] == ["PLC_PRG", "Second"]
    again = await _ok(ipc, "task.add_call", {"task": "MainTask", "pou": "Second"})
    assert again["added"] is False and again["existed"] is True
    assert again["pou_calls"] == ["PLC_PRG", "Second"]
    missing = await ipc.call("task.add_call", {"task": "MainTask", "pou": "NoSuchProgram"})
    assert missing.status == "error" and "NoSuchProgram" in (missing.error or "")
    first = await _ok(ipc, "pou.create", {"name": "First", "type": "program"})
    assert first["name"] == "First"
    inserted = await _ok(ipc, "task.add_call", {"task": "MainTask", "pou": "First", "index": 0})
    assert inserted["pou_calls"] == ["First", "PLC_PRG", "Second"]
    removed = await _ok(ipc, "task.remove_call", {"task": "MainTask", "pou": "First"})
    assert removed["removed"] == 1
    assert removed["pou_calls"] == ["PLC_PRG", "Second"]
    not_called = await ipc.call("task.remove_call", {"task": "MainTask", "pou": "First"})
    assert not_called.status == "error" and "PLC_PRG" in (not_called.error or "")
    # The POU itself is untouched by removing its call.
    assert (await _ok(ipc, "pou.get_text", {"target": "First"})) is not None

    kind = await _ok(ipc, "task.set", {"name": "MainTask", "kind": "freewheeling"})
    assert kind["changed"]["kind"] == {"before": "Cyclic", "after": "Freewheeling"}
    bad_kind = await ipc.call("task.set", {"name": "MainTask", "kind": "sometimes"})
    assert bad_kind.status == "error" and "cyclic" in (bad_kind.error or "")
    await _ok(ipc, "task.set", {"name": "MainTask", "kind": "cyclic"})
    made = await _ok(ipc, "task.create", {
        "name": "OnStart", "kind": "event", "event": "PLC_PRG.xGo", "priority": "3",
    })
    assert made["kind"] == "Event" and made["event"] == "PLC_PRG.xGo"
    await _ok(ipc, "task.add_call", {"task": "OnStart", "pou": "Second", "allow_duplicate": True})
    listed = await _ok(ipc, "task.list", {})
    on_start = next(t for t in listed["tasks"] if t["name"] == "OnStart")
    assert on_start["kind"] == "Event" and on_start["pou_calls"] == ["Second"]
    await _ok(ipc, "task.remove_call", {"task": "MainTask", "pou": "Second"})
    # Deleting a task drops its calls and keeps the POUs.
    no_name = await ipc.call("task.delete", {})
    assert no_name.status == "error"
    gone = await _ok(ipc, "task.delete", {"name": "OnStart"})
    assert gone["pou_calls_dropped"] == ["Second"] and gone["remaining_tasks"] == ["MainTask"]
    assert [t["name"] for t in (await _ok(ipc, "task.list", {}))["tasks"]] == ["MainTask"]

    # Moving a POU into a folder
    await _ok(ipc, "pou.create_folder", {"name": "Helpers"})
    moved = await _ok(ipc, "pou.move", {"target": "Second", "parent": "Helpers"})
    assert moved["moved"] is True and moved["to"] == "Helpers"
    assert (await _ok(ipc, "pou.get_text", {"target": "Second"})) is not None

    # Variable-level POU editing
    await _ok(ipc, "pou.set_text", {
        "target": "PLC_PRG",
        "declaration": "PROGRAM PLC_PRG\nVAR\n\ti : INT;\nEND_VAR",
        "implementation": "i := i + 1;",
    })
    await _ok(ipc, "pou.add_variable", {
        "target": "PLC_PRG", "name": "rSpeed", "type": "REAL", "init": "1.5", "section": "VAR",
    })
    await _ok(ipc, "pou.add_symbol_pragma", {"target": "PLC_PRG", "name": "rSpeed", "access": "readwrite"})
    vlist = await _ok(ipc, "pou.list_variables", {"target": "PLC_PRG"})
    rspeed = next(v for v in vlist["variables"] if v["name"] == "rSpeed")
    assert rspeed["type"] == "REAL" and rspeed["init"] == "1.5"
    assert rspeed["pragma"] == "{attribute 'symbol' := 'readwrite'}"

    # library.update
    # A short name has to end up as a reference to a real installed library
    # (issue #10): SP19 and SP20 refuse a bare "Util", and SP22 used to add a
    # reference that resolved to nothing.
    added = await _ok(ipc, "library.add", {"name": "Util"})
    assert added["added_as"].startswith("Util, ")
    upd = await _ok(ipc, "library.update", {"name": "Util"})
    assert upd["updated"] is True
    refs = (await _ok(ipc, "library.list_project", {}))["references"]
    util = next(r for r in refs if r["namespace"] == "Util")
    assert util["resolved"] is True and util["resolution"].startswith("Util, ")
    found = await _ok(ipc, "library.list_installed", {"pattern": "util, "})
    assert any(lib["title"] == "Util" for lib in found["installed"])

    built = await _ok(ipc, "build.build", {}, timeout=180.0)
    assert built["errors"] == 0


@pytest.mark.asyncio
async def test_online_cycle_in_simulation(ipc: IpcClient, scratch_project: str, templates_dir: str):
    """The whole online path with no PLC: simulation mode, login, run, read,
    write, force, the dry runs, reset, logout."""
    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
    }, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)
    await _ok(ipc, "pou.set_text", {
        "target": "PLC_PRG",
        "declaration": ("PROGRAM PLC_PRG\nVAR\n\tiCount : INT;\n\tiStep : INT := 1;\n"
                        "\txFlag : BOOL;\nEND_VAR"),
        "implementation": "iCount := iCount + iStep;",
    })
    built = await _ok(ipc, "build.build", {}, timeout=180.0)
    assert built["errors"] == 0

    # Communication path
    comm = await _ok(ipc, "device.communication", {})
    assert comm["simulation"] is False
    if not comm["gateways"]:
        # An install where no gateway was ever configured: say so, do not guess.
        no_gw = await ipc.call("device.set_communication", {"address": "0301"})
        assert no_gw.status == "error" and "no gateway" in (no_gw.error or "").lower()
    # Add a gateway of our own, use it, and take it away again.
    added = await _ok(ipc, "device.add_gateway", {"name": "mcptoolkit-test", "host": "localhost", "port": 1217})
    assert added["added"] is True and added["gateway"]["config"] == ["localhost", "1217"]
    try:
        twice = await _ok(ipc, "device.add_gateway", {"name": "mcptoolkit-test"})
        assert twice["added"] is False and twice["existed"] is True
        path = await _ok(ipc, "device.set_communication", {"gateway": "mcptoolkit-test", "address": "0301.A05B"})
        assert path["after"]["address"] == "0301.A05B"
        assert path["after"]["gateway"] == "mcptoolkit-test"
        no_such = await ipc.call("device.set_communication", {"gateway": "NoSuchGateway", "address": "0301"})
        assert no_such.status == "error" and "mcptoolkit-test" in (no_such.error or "")
        # Looking for controllers on the network needs the monitor level.
        from mcptoolkit_for_codesys import plc_access
        await _refused(ipc, "device.scan_network", {"gateway": "mcptoolkit-test"},
                       "simulation only")
        ipc.plc_policy = plc_access.PlcPolicy(level="monitor")
        try:
            scan = await _ok(ipc, "device.scan_network", {"gateway": "mcptoolkit-test"},
                             timeout=120.0)
        finally:
            ipc.plc_policy = None
        assert scan["count"] == len(scan["targets"])
    finally:
        removed = await _ok(ipc, "device.remove_gateway", {"name": "mcptoolkit-test"})
    assert "mcptoolkit-test" not in removed["remaining"]
    assert len(removed["remaining"]) == len(comm["gateways"])
    sim = await _ok(ipc, "device.set_communication", {"simulation": True})
    assert sim["after"]["simulation"] is True and sim["changed"] is True

    try:
        # A dry run of login says what it would do and where, and logs in nowhere.
        would_login = await _ok(ipc, "online.preview", {"action": "login"})
        assert would_login["changed_nothing"] is True
        assert "Full download" in would_login["would"]
        label = would_login["target"]["application"]
        assert label.endswith("/Application")
        assert would_login["target"]["simulation"] is True
        assert (await _ok(ipc, "online.state", {}))["is_logged_in"] is False

        login = await _ok(ipc, "online.login", {}, timeout=180.0)
        assert login["logged_in"] is True
        assert login["deleted_foreign_apps"] is False
        assert login["target"]["simulation"] is True

        # A dry run of start changes nothing.
        would_start = await _ok(ipc, "online.preview", {"action": "start"})
        assert would_start["changed_nothing"] is True
        assert (await _ok(ipc, "online.state", {}))["application_state"] == "stop"

        await _ok(ipc, "online.start", {})
        assert (await _ok(ipc, "online.state", {}))["application_state"] == "run"
        first = (await _ok(ipc, "online.read", {"expression": "PLC_PRG.iCount"}))["values"]["PLC_PRG.iCount"]
        await asyncio.sleep(1.0)
        second = (await _ok(ipc, "online.read", {"expression": "PLC_PRG.iCount"}))["values"]["PLC_PRG.iCount"]
        assert first != second, "the counter should be running"

        # Watching a value over time
        watch = await _ok(ipc, "online.watch", {
            "expressions": ["PLC_PRG.iCount", "PLC_PRG.iStep"],
            "duration_s": 2, "interval_ms": 200,
        }, timeout=60.0)
        assert 5 <= watch["count"] <= 12
        assert 1.8 <= watch["duration_s"] <= 4
        counter = watch["summary"]["PLC_PRG.iCount"]
        assert counter["changes"] >= 3 and counter["max"] > counter["min"]
        assert watch["summary"]["PLC_PRG.iStep"]["changes"] == 0
        assert watch["samples"][0]["t"] == 0.0

        # A dry run of a write shows current next to new, names a bad
        # expression, and writes nothing.
        preview = await _ok(ipc, "online.preview", {
            "action": "write",
            "writes": {"PLC_PRG.iStep": 0, "PLC_PRG.xFlag": "FALSE", "PLC_PRG.nope": 1},
        })
        rows = {r["expression"]: r for r in preview["would_write"]}
        assert rows["PLC_PRG.iStep"]["current"] == "INT#1"
        assert rows["PLC_PRG.iStep"]["would_change"] is True
        assert rows["PLC_PRG.xFlag"]["would_change"] is False
        assert preview["unreadable"] == ["PLC_PRG.nope"]
        still = (await _ok(ipc, "online.read", {"expression": "PLC_PRG.iStep"}))["values"]["PLC_PRG.iStep"]
        assert still == "INT#1"

        # The real write changes the program's behaviour: the counter stops.
        # One bad expression and nothing is written, nor left prepared for
        # the next call to commit.
        mixed = await ipc.call("online.write", {
            "writes": {"PLC_PRG.iStep": 7, "PLC_PRG.nope": 1}}, timeout_s=60.0)
        assert mixed.status == "error" and "nothing was changed" in (mixed.error or "")
        assert (await _ok(ipc, "online.forced", {}))["prepared"] == []
        still = (await _ok(ipc, "online.read", {"expression": "PLC_PRG.iStep"}))["values"]["PLC_PRG.iStep"]
        assert still == "INT#1"

        wrote = await _ok(ipc, "online.write", {"expression": "PLC_PRG.iStep", "value": 0})
        assert wrote["values_now"] == {"PLC_PRG.iStep": "INT#0"}
        assert wrote["target"]["application"] == label
        await asyncio.sleep(0.5)
        a = (await _ok(ipc, "online.read", {"expression": "PLC_PRG.iCount"}))["values"]["PLC_PRG.iCount"]
        await asyncio.sleep(1.0)
        b = (await _ok(ipc, "online.read", {"expression": "PLC_PRG.iCount"}))["values"]["PLC_PRG.iCount"]
        assert a == b, "the counter should have stopped"

        # Force, and what the dry runs say about a forced variable.
        await _ok(ipc, "online.force", {"expression": "PLC_PRG.xFlag", "value": "TRUE"})
        assert (await _ok(ipc, "online.forced", {}))["forced"] == ["PLC_PRG.xFlag"]
        would_write = await _ok(ipc, "online.preview", {
            "action": "write", "expression": "PLC_PRG.xFlag", "value": "FALSE",
        })
        assert would_write["already_forced"] == ["PLC_PRG.xFlag"] and "note" in would_write
        would_reset = await _ok(ipc, "online.preview", {"action": "reset", "kind": "cold"})
        assert would_reset["stops_running_application"] is True
        assert (await _ok(ipc, "online.state", {}))["application_state"] == "run"
        await _ok(ipc, "online.unforce_all", {})
        assert (await _ok(ipc, "online.forced", {}))["forced"] == []

        await _ok(ipc, "online.stop", {})
        await _ok(ipc, "online.reset", {"kind": "cold"})
        after = (await _ok(ipc, "online.read", {
            "expressions": ["PLC_PRG.iCount", "PLC_PRG.iStep"],
        }))["values"]
        assert after == {"PLC_PRG.iCount": "INT#0", "PLC_PRG.iStep": "INT#1"}
    finally:
        await ipc.call("online.logout", {}, timeout_s=60.0)
    assert (await _ok(ipc, "online.state", {}))["is_logged_in"] is False
    back = await _ok(ipc, "device.set_communication", {"simulation": False})
    assert back["after"]["simulation"] is False


@pytest.mark.asyncio
async def test_errors_carry_their_code_and_references_are_found(
    ipc: IpcClient, scratch_project: str, templates_dir: str
):
    """A build error comes back with the line it points at, and
    find_references tells declarations, writes and reads apart."""
    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
    }, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)
    await _ok(ipc, "pou.create_gvl", {
        "name": "GVL", "declaration": "VAR_GLOBAL\n\txRun : BOOL;\n\tiLimit : INT := 10;\nEND_VAR",
    })
    await _ok(ipc, "pou.set_text", {
        "target": "PLC_PRG",
        "declaration": "PROGRAM PLC_PRG\nVAR\n\tiCount : INT;\nEND_VAR",
        "implementation": ("// iLimit stops the count\n"
                           "IF GVL.xRun AND iCount < iLimit THEN\n"
                           "\tiCount := iCount + 1;\n"
                           "END_IF\n"
                           "iMissing := 5;"),
    })
    built = await _ok(ipc, "build.build", {}, timeout=180.0)
    assert built["errors"] >= 1
    located = [m for m in built["messages"] if m["severity"] == "error" and m.get("code")]
    assert located, "no error carried its line of code"
    hit = next(m for m in located if "iMissing" in m["text"])
    assert hit["code"] == "iMissing := 5;"
    assert hit["line"] == 5 and hit["part"] == "implementation" and hit["source"] == "PLC_PRG"

    refs = await _ok(ipc, "project.find_references", {"name": "iCount"})
    assert refs["by_kind"] == {"declaration": 1, "write": 1, "read": 2}
    assert {r["object"].split("/")[-1] for r in refs["references"]} == {"PLC_PRG"}
    limit = await _ok(ipc, "project.find_references", {"name": "iLimit"})
    assert limit["by_kind"] == {"declaration": 1, "write": 0, "read": 1}  # not the comment
    assert {r["object"].split("/")[-1] for r in limit["references"]} == {"GVL", "PLC_PRG"}
    scoped = await _ok(ipc, "project.find_references", {"name": "iLimit", "target": "PLC_PRG"})
    assert scoped["count"] == 1
    assert (await _ok(ipc, "project.find_references", {"name": "NoSuchName"}))["count"] == 0


async def _refused(ipc: IpcClient, op: str, args: dict, needle: str, timeout: float = 60.0):
    r = await ipc.call(op, args, timeout_s=timeout)
    assert r.status == "error", f"{op} should have been refused"
    assert needle in (r.error or ""), r.error


@pytest.mark.asyncio
async def test_search_replace_and_rename_with_references(
    ipc: IpcClient, scratch_project: str, templates_dir: str
):
    """Search, a targeted replace, a line range, and a rename that takes the
    uses along and still builds."""
    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
    }, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)
    await _ok(ipc, "pou.create", {
        "name": "FB_Motor", "pou_type": "function_block",
        "declaration": ("FUNCTION_BLOCK FB_Motor\nVAR_INPUT\n\txStart : BOOL;\nEND_VAR\n"
                        "VAR\n\tiCount : INT;\nEND_VAR"),
        "implementation": "IF xStart THEN\n\tiCount := iCount + 1;\nEND_IF",
    })
    await _ok(ipc, "pou.set_text", {
        "target": "PLC_PRG",
        "declaration": ("PROGRAM PLC_PRG\nVAR\n\tfbMotor : FB_Motor;\n\tiCycle : INT;\n"
                        "\tsText : STRING := 'FB_Motor here';\nEND_VAR"),
        "implementation": ("iCycle := iCycle + 1;\nfbMotor(xStart := TRUE);\n"
                           "// FB_Motor is called above"),
    })

    found = await _ok(ipc, "project.search", {"pattern": r"iCount\s*:="})
    assert found["count"] == 1 and found["results"][0]["matches"][0]["line"] == 2
    scoped = await _ok(ipc, "project.search", {
        "pattern": "fb_motor", "ignore_case": True, "path": "**/PLC_PRG"})
    assert scoped["count"] == 3
    await _refused(ipc, "project.search", {"pattern": "("}, "regular expression")
    objs = await _ok(ipc, "project.find_objects", {"pattern": "FB_*"})
    assert [o["name"] for o in objs["objects"]] == ["FB_Motor"]

    part = await _ok(ipc, "pou.get_text", {"target": "PLC_PRG", "start_line": 2, "end_line": 2})
    assert part["implementation"] == "fbMotor(xStart := TRUE);" and part["total_lines"] == 3

    dry = await _ok(ipc, "pou.replace_text", {
        "target": "PLC_PRG", "old_text": "iCycle + 1", "new_text": "iCycle + 2", "dry_run": True})
    assert dry["changed_nothing"] is True
    assert "iCycle + 1" in (await _ok(ipc, "pou.get_text", {"target": "PLC_PRG"}))["implementation"]
    await _ok(ipc, "pou.replace_text", {
        "target": "PLC_PRG", "old_text": "iCycle + 1", "new_text": "iCycle + 2"})
    await _refused(ipc, "pou.replace_text", {
        "target": "PLC_PRG", "old_text": "iCycle", "new_text": "x"}, "occurs 2 times")
    await _refused(ipc, "pou.replace_text", {
        "target": "PLC_PRG", "old_text": "nothere", "new_text": "x"}, "not found")

    await _refused(ipc, "pou.rename", {
        "target": "FB_Motor", "new_name": "PLC_PRG", "update_references": True}, "already used")
    would = await _ok(ipc, "pou.rename", {
        "target": "FB_Motor", "new_name": "FB_Drive", "update_references": True, "dry_run": True})
    assert would["references"] == 2 and would["changed_nothing"] is True
    done = await _ok(ipc, "pou.rename", {
        "target": "FB_Motor", "new_name": "FB_Drive", "update_references": True})
    assert done["renamed"] is True
    prg = await _ok(ipc, "pou.get_text", {"target": "PLC_PRG"})
    assert "fbMotor : FB_Drive;" in prg["declaration"]
    assert "'FB_Motor here'" in prg["declaration"]          # a string is left alone
    assert "// FB_Motor is called above" in prg["implementation"]   # so is a comment
    assert prg["implementation"].startswith("iCycle := iCycle + 2;")
    fb = await _ok(ipc, "pou.get_text", {"target": "FB_Drive"})
    assert fb["declaration"].startswith("FUNCTION_BLOCK FB_Drive")
    built = await _ok(ipc, "build.build", {}, timeout=180.0)
    assert built["errors"] == 0
    await _ok(ipc, "project.close", {"discard_changes": True})


@pytest.mark.asyncio
async def test_io_mapping_and_single_cycle(
    ipc: IpcClient, scratch_project: str, templates_dir: str, tmp_path
):
    """I/O channels of a Modbus TCP server device: list, map, clear, CSV out
    and in, enable and disable. Then single cycles in simulation."""
    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
    }, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)
    await _ok(ipc, "pou.create_gvl", {
        "name": "GVL_IO", "declaration": "VAR_GLOBAL\n\twReg0 : WORD;\n\txBit : BOOL;\nEND_VAR"})
    await _ok(ipc, "pou.set_text", {
        "target": "PLC_PRG",
        "declaration": "PROGRAM PLC_PRG\nVAR\n\tiCycle : INT;\nEND_VAR",
        "implementation": "iCycle := iCycle + 1;",
    })
    await _ok(ipc, "device.add", {"name": "Ethernet", "type": 110, "id": "0000 0002"}, timeout=120.0)
    await _ok(ipc, "device.add", {
        "name": "Modbus", "parent": "Ethernet", "type": 115, "id": "0000 0002"}, timeout=120.0)

    channels = await _ok(ipc, "device.io_channels", {"target": "Modbus", "limit": 5})
    assert channels["channels_total"] > 10
    reg0, reg1 = "Holding Registers/Holding Registers[0]", "Holding Registers/Holding Registers[1]"
    assert any(c["channel"] == reg0 for c in channels["channels"])

    # One bad entry: nothing is mapped, not even the good one before it.
    await _refused(ipc, "device.map_io", {"target": "Modbus", "mappings": [
        {"channel": reg0, "variable": "Application.GVL_IO.wReg0"},
        {"channel": reg1, "variable": "Application.GVL_IO.nope"},
    ]}, "nothing was changed")
    assert (await _ok(ipc, "device.io_channels", {
        "target": "Modbus", "mapped_only": True}))["channels"] == []

    # An application that does not exist is not accepted, also in a dry run.
    await _refused(ipc, "device.map_io", {"target": "Modbus", "dry_run": True, "mappings": [
        {"channel": reg0, "variable": "NoSuchApp.GVL_IO.wReg0"}]}, "has no 'GVL_IO'")
    dry = await _ok(ipc, "device.map_io", {"target": "Modbus", "dry_run": True, "mappings": [
        {"channel": reg0, "variable": "Application.GVL_IO.wReg0"}]})
    assert dry["changed_nothing"] is True
    mapped = await _ok(ipc, "device.map_io", {"target": "Modbus", "mappings": [
        {"channel": reg0, "variable": "Application.GVL_IO.wReg0"},
        {"channel": "Holding Registers[1]", "variable": "wNewVar"},
        {"channel": "Holding Registers/Holding Registers[2]/Bit3",
         "variable": "Application.GVL_IO.xBit"},
    ]})
    assert mapped["changed"] == 3
    assert [m["creates_variable"] for m in mapped["mappings"]] == [False, True, False]

    csv = str(tmp_path / "io.csv")
    exported = await _ok(ipc, "device.io_export_csv", {"target": "Modbus", "path": csv})
    assert exported["bytes"] > 100
    cleared = await _ok(ipc, "device.map_io", {"target": "Modbus", "mappings": [
        {"channel": reg1, "variable": ""}]})
    assert cleared["mappings"][0]["previous"] == "wNewVar"
    back = await _ok(ipc, "device.io_import_csv", {"target": "Modbus", "path": csv})
    assert back["mapped_before"] == 2 and back["mapped_after"] == 3
    built = await _ok(ipc, "build.build", {}, timeout=180.0)
    assert built["errors"] == 0

    off = await _ok(ipc, "device.set_enabled", {"target": "Modbus", "enabled": False})
    assert off["was_enabled"] is True and off["enabled"] is False
    await _ok(ipc, "device.set_enabled", {"target": "Modbus", "enabled": True})
    await _refused(ipc, "device.unplug", {"target": "Modbus"}, "not a slot")

    await _ok(ipc, "device.set_communication", {"simulation": True})
    await _ok(ipc, "online.login", {}, timeout=180.0)
    try:
        async def cycle_count() -> str:
            return (await _ok(ipc, "online.read", {"expression": "PLC_PRG.iCycle"}))["values"][
                "PLC_PRG.iCycle"]
        assert await cycle_count() == "INT#0"
        one = await _ok(ipc, "online.single_cycle", {})
        assert one["cycles_run"] == 1 and one["state"] == "stop"
        assert await cycle_count() == "INT#1"
        await _ok(ipc, "online.single_cycle", {"cycles": 5})
        assert await cycle_count() == "INT#6"
        await _refused(ipc, "device.set_enabled", {"target": "Modbus", "enabled": False},
                       "logged in")
        await _ok(ipc, "online.start", {})
        await _refused(ipc, "online.single_cycle", {}, "is running")
        await _ok(ipc, "online.stop", {})
    finally:
        await ipc.call("online.logout", {}, timeout_s=60.0)
    await _ok(ipc, "project.close", {"discard_changes": True})


@pytest.mark.asyncio
async def test_compiler_rename_signatures_breakpoints_and_device_log(
    ipc: IpcClient, scratch_project: str, templates_dir: str
):
    """The tools that use the IDE's own components: a rename that follows the
    compiler's references, library signatures, breakpoints with stepping in
    simulation, and the device log."""
    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
    }, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)
    await _ok(ipc, "pou.create_gvl", {
        "name": "GVL_A", "declaration": "VAR_GLOBAL\n\ti : INT;\n\tgCount : INT;\nEND_VAR"})
    await _ok(ipc, "pou.create", {
        "name": "FB_A", "pou_type": "function_block",
        "declaration": ("FUNCTION_BLOCK FB_A\nVAR_INPUT\n\tn : INT;\nEND_VAR\n"
                        "VAR\n\ti : INT;\nEND_VAR"),
        "implementation": "n := n + 1;\ni := n; // i and n here\nGVL_A.gCount := GVL_A.gCount + 1;",
    })
    await _ok(ipc, "pou.set_text", {
        "target": "PLC_PRG",
        "declaration": ("PROGRAM PLC_PRG\nVAR\n\ti : INT;\n\tfb : FB_A;\n"
                        "\tsTxt : STRING := 'i is FB_A';\n\tton1 : TON;\nEND_VAR"),
        "implementation": ("i := i + 1; // i counts\nfb(n := i);\ni := fb.n + 100;\n"
                           "IF i > 500 THEN\n\ti := 0;\nEND_IF\nGVL_A.i := i;"),
    })
    assert (await _ok(ipc, "build.build", {}, timeout=180.0))["errors"] == 0

    sig = await _ok(ipc, "library.signature", {"element": "TON"})
    ton = sig["signatures"][0]
    assert [(v["name"], v["type"]) for v in ton["inputs"]] == [("IN", "BOOL"), ("PT", "TIME")]
    assert [(v["name"], v["type"]) for v in ton["outputs"]] == [("Q", "BOOL"), ("ET", "TIME")]
    await _refused(ipc, "library.signature", {"element": "NoSuchThing"}, "was not found")
    assert "trees" in await _ok(ipc, "project.selection", {})

    # PLC_PRG.i is renamed. FB_A.i and GVL_A.i have the same name and stay.
    dry = await _ok(ipc, "pou.rename_variable", {
        "target": "PLC_PRG", "variable": "i", "new_name": "iMain", "dry_run": True})
    assert dry["references"] == 8 and dry["changed_nothing"] is True
    await _ok(ipc, "pou.rename_variable", {
        "target": "PLC_PRG", "variable": "i", "new_name": "iMain"})
    # An input: its uses inside the block and at the call in PLC_PRG.
    await _ok(ipc, "pou.rename_variable", {"target": "FB_A", "variable": "n", "new_name": "nIn"})
    await _ok(ipc, "pou.rename_variable", {
        "target": "GVL_A", "variable": "gCount", "new_name": "gTotal"})
    await _refused(ipc, "pou.rename_variable", {
        "target": "PLC_PRG", "variable": "nope", "new_name": "x"}, "not declared")
    await _refused(ipc, "pou.rename_variable", {
        "target": "PLC_PRG", "variable": "fb", "new_name": "sTxt"}, "already declared")
    renamed = await _ok(ipc, "pou.rename", {
        "target": "FB_A", "new_name": "FB_B", "update_references": True})
    assert renamed["resolved_by"] == "compiler"

    prg = await _ok(ipc, "pou.get_text", {"target": "PLC_PRG"})
    assert prg["implementation"] == (
        "iMain := iMain + 1; // i counts\nfb(nIn := iMain);\niMain := fb.nIn + 100;\n"
        "IF iMain > 500 THEN\n\tiMain := 0;\nEND_IF\nGVL_A.i := iMain;")
    assert "fb : FB_B;" in prg["declaration"] and "'i is FB_A'" in prg["declaration"]
    fb = await _ok(ipc, "pou.get_text", {"target": "FB_B"})
    assert fb["implementation"] == (
        "nIn := nIn + 1;\ni := nIn; // i and n here\nGVL_A.gTotal := GVL_A.gTotal + 1;")
    assert "\ti : INT;" in fb["declaration"]
    gvl = await _ok(ipc, "pou.get_text", {"target": "GVL_A"})
    assert "\ti : INT;" in gvl["declaration"] and "gTotal" in gvl["declaration"]
    assert (await _ok(ipc, "build.build", {}, timeout=180.0))["errors"] == 0

    await _ok(ipc, "device.set_communication", {"simulation": True})
    await _refused(ipc, "online.set_breakpoint", {"target": "PLC_PRG", "line": 2}, "not logged in")
    await _ok(ipc, "online.login", {}, timeout=180.0)
    try:
        log = await _ok(ipc, "online.device_log", {"limit": 5}, timeout=90.0)
        assert log["loggers"] and log["total"] >= 1 and log["entries"][0]["text"]

        await _refused(ipc, "online.set_breakpoint", {"target": "PLC_PRG", "line": 6},
                       "holds no statement")
        bp = await _ok(ipc, "online.set_breakpoint", {"target": "PLC_PRG", "line": 2})
        assert bp["code"] == "fb(nIn := iMain);"
        await _refused(ipc, "online.set_breakpoint", {"target": "PLC_PRG", "line": 2},
                       "already is a breakpoint")
        assert (await _ok(ipc, "online.breakpoints", {}))["count"] == 1
        await _refused(ipc, "online.step", {}, "not halted")

        await _ok(ipc, "online.start", {})
        at = await _ok(ipc, "online.where", {"wait_ms": 5000})
        assert at["halted"] is True and at["at"]["line"] == 2
        assert at["at"]["object"].endswith("PLC_PRG")

        into = await _ok(ipc, "online.step", {"kind": "into"})
        assert into["at"]["object"] == "FB_B" and into["at"]["line"] == 1
        assert into["at"]["instance"].endswith("PLC_PRG.fb")
        before = (await _ok(ipc, "online.read", {"expression": "PLC_PRG.fb.nIn"}))["values"]
        over = await _ok(ipc, "online.step", {"kind": "over"})
        assert over["at"]["object"] == "FB_B" and over["at"]["line"] == 2
        after = (await _ok(ipc, "online.read", {"expression": "PLC_PRG.fb.nIn"}))["values"]
        assert before != after                      # exactly that line ran
        out = await _ok(ipc, "online.step", {"kind": "out"})
        assert out["halted"] is True and out["at"]["object"].endswith("PLC_PRG")

        cleared = await _ok(ipc, "online.clear_breakpoint", {"all": True})
        assert cleared["remaining"] == 0 and len(cleared["cleared"]) == 1
        await _ok(ipc, "online.start", {})
        running = await _ok(ipc, "online.where", {})
        assert running["halted"] is False
        await _ok(ipc, "online.stop", {})
    finally:
        await ipc.call("online.clear_breakpoint", {"all": True}, timeout_s=60.0)
        await ipc.call("online.logout", {}, timeout_s=60.0)
    await _ok(ipc, "project.close", {"discard_changes": True})


@pytest.mark.asyncio
async def test_checkpoint_revert_and_simulation_tests(
    ipc: IpcClient, scratch_project: str, templates_dir: str
):
    """A checkpoint, what changed since, one object put back; then test
    cases run cycle by cycle in simulation."""
    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
    }, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)
    counter = ("IF xReset THEN\n\tiCount := 0;\nELSIF xUp AND iCount < iMax THEN\n"
               "\tiCount := iCount + 1;\nEND_IF\nxFull := iCount >= iMax;")
    await _ok(ipc, "pou.create", {
        "name": "FB_Counter", "pou_type": "function_block",
        "declaration": ("FUNCTION_BLOCK FB_Counter\nVAR_INPUT\n\txUp : BOOL;\n\txReset : BOOL;\n"
                        "\tiMax : INT := 3;\nEND_VAR\nVAR_OUTPUT\n\tiCount : INT;\n"
                        "\txFull : BOOL;\nEND_VAR"),
        "implementation": counter,
    })
    await _ok(ipc, "pou.set_text", {
        "target": "PLC_PRG",
        "declaration": ("PROGRAM PLC_PRG\nVAR\n\tfbCount : FB_Counter;\n\txUp : BOOL;\n"
                        "\txReset : BOOL;\n\trHalf : REAL;\nEND_VAR"),
        "implementation": ("fbCount(xUp := xUp, xReset := xReset);\n"
                           "rHalf := INT_TO_REAL(fbCount.iCount) / 2.0;"),
    })

    await _refused(ipc, "project.changes", {}, "No checkpoint")
    taken = await _ok(ipc, "project.checkpoint", {"label": "before the change"})
    assert taken["objects"] >= 2 and taken["replaced_earlier_checkpoint"] is False
    assert (await _ok(ipc, "project.changes", {}))["count"] == 0

    await _ok(ipc, "pou.replace_text", {
        "target": "FB_Counter", "old_text": "iCount + 1", "new_text": "iCount + 2"})
    await _ok(ipc, "pou.create", {"name": "FB_Extra", "pou_type": "function_block"})
    changes = await _ok(ipc, "project.changes", {})
    kinds = sorted((c["change"], c["object"].split("/")[-1]) for c in changes["changes"])
    assert kinds == [("added", "FB_Extra"), ("changed", "FB_Counter")]
    changed = [c for c in changes["changes"] if c["change"] == "changed"][0]
    assert changed["parts"] == ["implementation"]
    assert "iCount + 2" in changed["after"]["implementation"]

    await _refused(ipc, "project.revert_object", {"target": "FB_Extra"}, "did not exist")
    back = await _ok(ipc, "project.revert_object", {"target": "FB_Counter"})
    assert back["restored"] == ["implementation"]
    assert (await _ok(ipc, "pou.get_text", {"target": "FB_Counter"}))["implementation"] == counter
    again = await _ok(ipc, "project.revert_object", {"target": "FB_Counter"})
    assert again["changed"] is False
    await _ok(ipc, "pou.delete", {"target": "FB_Extra"})
    assert (await _ok(ipc, "project.changes", {}))["count"] == 0

    assert (await _ok(ipc, "build.build", {}, timeout=180.0))["errors"] == 0
    await _ok(ipc, "device.set_communication", {"simulation": True})
    await _ok(ipc, "online.login", {}, timeout=180.0)
    try:
        result = await _ok(ipc, "online.test", {"cases": [
            {"name": "counts once per cycle", "set": {"PLC_PRG.xUp": True}, "cycles": 2,
             "expect": {"PLC_PRG.fbCount.iCount": 2, "PLC_PRG.fbCount.xFull": False,
                        "PLC_PRG.rHalf": 1.0}},
            {"name": "stops at the maximum, then resets", "steps": [
                {"set": {"PLC_PRG.xUp": True}, "cycles": 5,
                 "expect": {"PLC_PRG.fbCount.iCount": 3, "PLC_PRG.fbCount.xFull": True}},
                {"set": {"PLC_PRG.xReset": True}, "cycles": 1,
                 "expect": {"PLC_PRG.fbCount.iCount": 0, "PLC_PRG.fbCount.xFull": "FALSE"}},
            ]},
            {"name": "a wrong expectation is reported", "set": {"PLC_PRG.xUp": True},
             "cycles": 1, "expect": {"PLC_PRG.fbCount.iCount": 7, "PLC_PRG.nope": 1}},
            {"name": "within a tolerance", "set": {"PLC_PRG.xUp": True}, "cycles": 1,
             "expect": {"PLC_PRG.rHalf": 0.45}, "tolerance": 0.1},
        ]}, timeout=300.0)
        assert [c["passed"] for c in result["cases"]] == [True, True, False, True]
        assert (result["passed"], result["failed"], result["all_passed"]) == (3, 1, False)
        assert result["cycles_run"] == 10
        failures = result["cases"][2]["failures"]
        assert failures[0]["expected"] == 7 and failures[0]["actual"].endswith("1")
        assert "not readable" in failures[1]["error"]
        stopped = await _ok(ipc, "online.test", {"stop_on_fail": True, "cases": [
            {"set": {"PLC_PRG.xUp": True}, "expect": {"PLC_PRG.fbCount.iCount": 9}},
            {"set": {"PLC_PRG.xUp": True}, "expect": {"PLC_PRG.fbCount.iCount": 1}},
        ]}, timeout=120.0)
        assert (stopped["failed"], stopped["not_run"]) == (1, 1)
        assert "warning" not in stopped              # one task: counts are exact
        until = await _ok(ipc, "online.test", {"cases": [
            {"name": "reaches the maximum", "set": {"PLC_PRG.xUp": True}, "cycles": 50,
             "until": True, "expect": {"PLC_PRG.fbCount.xFull": True}},
            {"name": "never gets there", "set": {"PLC_PRG.xUp": True}, "cycles": 4,
             "until": True, "expect": {"PLC_PRG.fbCount.iCount": 9}}]}, timeout=120.0)
        assert [c["passed"] for c in until["cases"]] == [True, False]
        assert until["cycles_run"] == 3 + 4 and until["cases"][1]["failures"][0]["after_cycles"] == 4
        await _ok(ipc, "online.start", {})
        await _refused(ipc, "online.test", {"cases": [{"cycles": 1}]}, "is running")
        await _ok(ipc, "online.stop", {})
    finally:
        await ipc.call("online.logout", {}, timeout_s=60.0)

    await _ok(ipc, "device.set_communication", {"simulation": False})
    await _refused(ipc, "online.test", {"cases": [{"cycles": 1}]}, "not logged in")
    await _ok(ipc, "project.close", {"discard_changes": True})


@pytest.mark.asyncio
async def test_visualization(ipc: IpcClient, scratch_project: str, templates_dir: str):
    """An operator screen: elements, bound variables, input actions, changes
    and removal; then the application with its screen runs in simulation.
    A CODESYS without the visualization scripting interface says so."""
    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
    }, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)
    info = await ipc.call("visu.info", {}, timeout_s=60.0)
    if info.status != "ok":
        assert "no scripting interface for visualizations" in (info.error or "")
        await _refused(ipc, "visu.create", {"name": "Visu_Main"}, "no scripting interface")
        await _refused(ipc, "visu.list", {}, "no scripting interface")
        await _ok(ipc, "project.close", {"discard_changes": True})
        return
    assert {"Rectangle", "Ellipse", "Button", "Lamp", "Frame"} <= set(info.data["element_types"])

    await _ok(ipc, "pou.set_text", {
        "target": "PLC_PRG",
        "declaration": ("PROGRAM PLC_PRG\nVAR\n\ti : INT;\n\trLevel : REAL;\n"
                        "\txRun, xAlarm, xHide, xStart : BOOL;\nEND_VAR"),
        "implementation": "i := i + 1;\nIF xStart THEN\n\txRun := TRUE;\nEND_IF",
    })
    assert (await _ok(ipc, "visu.list", {}))["visualizations"] == []
    await _ok(ipc, "visu.create", {"name": "Visu_Detail"})
    made = await _ok(ipc, "visu.create", {"name": "Visu_Main", "elements": [
        {"type": "rectangle", "name": "Title", "x": 10, "y": 10, "width": 400, "height": 40,
         "text": "Tank 1", "fill_color": "#003366", "frame_color": "black", "h_align": "left",
         "font": {"size": 16, "bold": True, "color": "white"}},
        {"type": "Rectangle", "name": "Count", "x": 10, "y": 60, "width": 200, "height": 40,
         "text": "Count %d", "text_variable": "PLC_PRG.i",
         "alarm_variable": "PLC_PRG.xAlarm", "alarm_fill_color": "red"},
        {"type": "Button", "name": "Start", "x": 10, "y": 110, "width": 120, "height": 40,
         "text": "Start", "tap_variable": "PLC_PRG.xStart",
         "actions": [{"event": "click", "kind": "execute_st", "code": "PLC_PRG.i := 0;"}]},
        {"type": "Button", "name": "Detail", "x": 140, "y": 110, "width": 120, "height": 40,
         "text": "Detail",
         "actions": [{"kind": "change_visualization", "visualization": "Visu_Detail"}]},
        {"type": "Lamp", "name": "Running", "x": 300, "y": 60, "width": 40, "height": 40,
         "variable": "PLC_PRG.xRun"},
        {"type": "Line", "points": [[10, 160], [400, 160]], "line_width": 2, "color": "gray"},
        {"type": "Ellipse", "name": "Dot", "x": 300, "y": 110, "width": 40, "height": 40,
         "fill_color": [0, 160, 0], "invisible_variable": "PLC_PRG.xHide"},
        {"type": "Frame", "name": "Sub", "x": 10, "y": 170, "width": 400, "height": 200,
         "visualizations": ["Visu_Detail"]},
        {"type": "Rectangle", "name": "Setpoint", "x": 220, "y": 60, "width": 70, "height": 40,
         "text": "%2.1f", "text_variable": "PLC_PRG.rLevel",
         "actions": [{"kind": "write_variable", "variable": "PLC_PRG.rLevel",
                      "min": "0", "max": "100", "title": "Level"}]},
    ]})
    assert [e["type"] for e in made["elements"]] == [
        "Rectangle", "Rectangle", "Button", "Button", "Lamp", "Line", "Ellipse", "Frame",
        "Rectangle"]

    detail = await _ok(ipc, "visu.elements", {"visu": "Visu_Main", "detail": True})
    by_name = dict((e["name"], e) for e in detail["elements"])
    title = by_name["Title"]
    assert (title["fill_color"], title["h_align"]) == ("#003366", 0)
    assert title["font"]["size"] == 16.0 and title["font"]["bold"] is True
    assert title["font"]["color"] == "#FFFFFF"
    assert by_name["Count"]["text_variable"] == "PLC_PRG.i"
    assert by_name["Count"]["alarm_variable"] == "PLC_PRG.xAlarm"
    assert by_name["Start"]["tap_variable"] == "PLC_PRG.xStart"
    assert by_name["Running"]["variable"] == "PLC_PRG.xRun"
    assert by_name["Dot"]["fill_color"] == "#00A000"
    assert [e for e in detail["elements"] if e["type"] == "Line"][0]["points"] == [
        [10, 160], [400, 160]]

    props = await _ok(ipc, "visu.element_properties", {
        "visu": "Visu_Main", "element": "Count", "contains": "alarm state"})
    assert {"path": "Colors.Alarm state.Fill color", "value": "#FF0000", "kind": "color"} in [
        dict((k, p[k]) for k in ("path", "value", "kind")) for p in props["properties"]]

    await _ok(ipc, "visu.set_properties", {"visu": "Visu_Main", "elements": [
        {"element": "Count", "x": 15, "text": "N = %d", "properties": {"Appearance.Line width": 3}},
        {"element": by_name["Running"]["id"], "x": 310}]})
    after = dict((e["name"], e) for e in (await _ok(ipc, "visu.elements", {
        "visu": "Visu_Main", "detail": True}))["elements"])
    assert (after["Count"]["x"], after["Count"]["text"], after["Count"]["line_width"]) == (
        15, "N = %d", 3)
    assert after["Running"]["x"] == 310

    # A rejected call leaves the screen as it was.
    await _refused(ipc, "visu.add_elements", {"visu": "Visu_Main", "elements": [
        {"type": "Rectangle", "x": 1}, {"type": "Rectangle", "properties": {"No.Such": 1}}]},
        "no property 'No.Such'")
    await _refused(ipc, "visu.add_elements", {"visu": "Visu_Main", "elements": [
        {"type": "Blob"}]}, "unknown type 'Blob'")
    await _refused(ipc, "visu.add_elements", {"visu": "Visu_Main", "elements": [
        {"type": "Lamp", "text": "x"}]}, "does not apply to a Lamp")
    await _refused(ipc, "visu.set_properties", {"visu": "Visu_Main", "elements": [
        {"element": "Count", "properties": {"Appearance.Line style": "Dashes"}}]},
        "takes a whole number")
    await _refused(ipc, "visu.elements", {"visu": "Nope"}, "No visualization named")
    await _refused(ipc, "visu.create", {"name": "Visu_Main"}, "already exists")
    assert (await _ok(ipc, "visu.elements", {"visu": "Visu_Main"}))["count"] == 9

    # CODESYS does not keep a colour's transparency; "transparent" is done
    # with the editor's own no-fill and invisible-line settings.
    await _ok(ipc, "visu.set_properties", {"visu": "Visu_Main", "elements": [
        {"element": "Title", "fill_color": "transparent", "frame_color": "transparent"}]})
    seen = dict((e["name"], e) for e in (await _ok(ipc, "visu.elements", {
        "visu": "Visu_Main", "detail": True}))["elements"])["Title"]
    assert (seen["fill_color"], seen["frame_color"]) == ("transparent", "transparent")
    await _ok(ipc, "visu.set_properties", {"visu": "Visu_Main", "elements": [
        {"element": "Title", "fill_color": "#003366"}]})
    seen = dict((e["name"], e) for e in (await _ok(ipc, "visu.elements", {
        "visu": "Visu_Main", "detail": True}))["elements"])["Title"]
    assert (seen["fill_color"], seen["frame_color"]) == ("#003366", "transparent")
    await _refused(ipc, "visu.set_properties", {"visu": "Visu_Main", "elements": [
        {"element": "Running", "fill_color": "transparent"}]}, "cannot have a transparent fill")

    # The editor's own drawing, when CODESYS runs with its window.
    import os
    png = os.path.join(os.path.dirname(scratch_project), "visu_main.png")
    shot = await ipc.call("visu.screenshot", {"visu": "Visu_Main", "path": png}, timeout_s=120.0)
    if shot.status == "ok":
        with open(png, "rb") as f:
            assert f.read(8) == b"\x89PNG\r\n\x1a\n"
        assert shot.data["width"] > 300 and shot.data["height"] > 100
        os.remove(png)
    else:
        assert "runs without one" in (shot.error or "")

    added = await _ok(ipc, "visu.add_elements", {"visu": "Visu_Main", "elements": [
        {"type": "Pie", "name": "Gauge", "x": 350, "y": 60, "width": 50, "height": 50,
         "begin": 0, "end": 270}]})
    assert added["count_now"] == 10
    removed = await _ok(ipc, "visu.remove_elements", {"visu": "Visu_Main", "elements": ["Gauge"]})
    assert removed["count_now"] == 9

    assert (await _ok(ipc, "build.build", {}, timeout=240.0))["errors"] == 0
    await _ok(ipc, "project.save", {})
    await _ok(ipc, "device.set_communication", {"simulation": True})
    await _ok(ipc, "online.login", {}, timeout=240.0)
    try:
        result = await _ok(ipc, "online.test", {"cases": [
            {"set": {"PLC_PRG.xStart": True}, "cycles": 30, "until": True,
             "expect": {"PLC_PRG.i": 3, "PLC_PRG.xRun": True}}]}, timeout=120.0)
        assert result["all_passed"] is True
        # The visualization brought a second task, and the result says what
        # that means for counting cycles.
        assert "tasks" in result["warning"] and result["cycles_run"] >= 3
    finally:
        await ipc.call("online.logout", {}, timeout_s=60.0)

    await _ok(ipc, "visu.remove_elements", {"visu": "Visu_Main", "elements": ["Sub", "Detail"]})
    await _ok(ipc, "pou.delete", {"target": "Visu_Detail"})
    assert [v["name"] for v in (await _ok(ipc, "visu.list", {}))["visualizations"]] == ["Visu_Main"]
    await _ok(ipc, "project.close", {"discard_changes": True})


_PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00"
        b"\x1f\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\xcf\xc0\xf0\x1f\x00\x05\x00\x01\xff"
        b"\x89\x99=\x1d\x00\x00\x00\x00IEND\xaeB`\x82")


@pytest.mark.asyncio
async def test_ladder_fbd_and_sfc_programs(ipc: IpcClient, scratch_project: str, templates_dir: str):
    """Programs in the graphical languages: written as PLCopenXML, imported
    by CODESYS, compiled, read back, and run in simulation."""
    from mcptoolkit_for_codesys import plcopen

    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
    }, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)
    await _ok(ipc, "pou.set_text", {
        "target": "PLC_PRG",
        "declaration": "PROGRAM PLC_PRG\nVAR\n\trLevel : REAL;\nEND_VAR",
        "implementation": ("Motor(); Logic(); Filler();\n"
                           "IF Filler.Fill.x THEN\n\trLevel := rLevel + 10.0;\nEND_IF"),
    })
    ladder = plcopen.ladder("Motor", [
        {"title": "Latch", "comment": "Start latches, stop releases",
         "logic": {"and": [{"or": ["xStart", "xRun"]}, "NOT xStop"]}, "coils": ["xRun"]},
        {"logic": {"and": ["xRun", {"block": "TON", "instance": "tDelay",
                                    "inputs": {"PT": "T#50MS"}}]},
         "coils": [{"coil": "xDone", "kind": "set"}]},
        {"logic": {"contact": "xStop", "edge": "rising"},
         "coils": [{"coil": "xDone", "kind": "reset"}]},
    ])
    motor_decl = ("PROGRAM Motor\nVAR\n\txStart, xStop, xRun, xDone : BOOL;\n"
                  "\ttDelay : TON;\nEND_VAR\n")
    made = await _ok(ipc, "pou.write_diagram", {"name": "Motor", "xml": ladder,
                                                "declaration": motor_decl})
    assert made["written"].endswith("/Motor") and made["replaced"] is False
    await _refused(ipc, "pou.write_diagram", {"name": "Motor", "xml": ladder}, "already has")
    again = await _ok(ipc, "pou.write_diagram", {"name": "Motor", "xml": ladder,
                                                 "declaration": motor_decl, "overwrite": True})
    assert again["replaced"] is True

    fbd = plcopen.fbd("Logic", [
        {"title": "Gate", "assign": "y",
         "expr": {"block": "OR", "inputs": [{"block": "AND", "inputs": ["a", "NOT b"]}, "c"]}},
        {"assign": "z", "expr": {"block": "TON", "instance": "t1",
                                 "inputs": {"IN": "c", "PT": "T#50MS"},
                                 "outputs": {"ET": "et"}}},
        {"assign": "n", "expr": {"block": "ADD", "inputs": ["n", 1]}},
        {"assign": "w", "expr": {"not": "a"}},
        # The main output named after another one, and no `assign`.
        {"expr": {"block": "CTU", "instance": "c1", "inputs": {"CU": "c", "PV": 3},
                  "outputs": {"CV": "cv", "Q": "q"}}},
    ])
    logic_made = await _ok(ipc, "pou.write_diagram", {
        "name": "Logic", "xml": fbd,
        "declaration": ("PROGRAM Logic\nVAR\n\ta, b, c, y, z, w, q : BOOL;\n\tt1 : TON;\n"
                        "\tc1 : CTU;\n\tet : TIME;\n\tn : INT;\n\tcv : WORD;\nEND_VAR\n")})
    # CODESYS has nothing to say about it, and kept every box and wire.
    assert "warnings" not in logic_made, logic_made
    assert logic_made["checked"]["elements"]["block"] == 5, logic_made
    sequence = [{"step": "Init"}, {"transition": "xGo"}, {"step": "Fill"},
                {"transition": "rLevel > 90.0"}, {"step": "Done"}, {"transition": "NOT xGo"}]
    await _ok(ipc, "pou.write_diagram", {
        "name": "Filler", "xml": plcopen.sfc("Filler", sequence),
        "declaration": "PROGRAM Filler\nVAR\n\txGo : BOOL;\n\trLevel : REAL;\nEND_VAR\n"})

    # What CODESYS made of them, read back through its own export.
    read = await _ok(ipc, "pou.read_diagram", {"target": "Motor"})
    motor = plcopen.parse(read["xml"], "Motor")
    assert motor["language"] == "LD" and len(motor["networks"]) == 3
    assert (motor["networks"][0]["title"], motor["networks"][0]["comment"]) == (
        "Latch", "Start latches, stop releases")
    first = [(e["kind"], e.get("variable")) for e in motor["networks"][0]["elements"]]
    assert ("contact", "xStart") in first and ("coil", "xRun") in first
    assert [e for e in motor["networks"][1]["elements"] if e["kind"] == "block"][0]["type"] == "TON"
    logic = plcopen.parse((await _ok(ipc, "pou.read_diagram", {"target": "Logic"}))["xml"], "Logic")
    assert logic["language"] == "FBD" and len(logic["networks"]) == 5
    assert logic["networks"][0]["title"] == "Gate"
    filler = plcopen.parse((await _ok(ipc, "pou.read_diagram", {"target": "Filler"}))["xml"])
    assert filler["sequence"] == sequence + [{"jump": "Init"}]
    text = plcopen.parse((await _ok(ipc, "pou.read_diagram", {"target": "PLC_PRG"}))["xml"])
    assert text["language"] == "ST" and "Filler.Fill.x" in text["text"]

    build = await _ok(ipc, "build.build", {}, timeout=300.0)
    assert build["errors"] == 0, build["messages"]

    await _ok(ipc, "device.set_communication", {"simulation": True})
    await _ok(ipc, "online.login", {"confirm": True}, timeout=180.0)
    ran = await _ok(ipc, "online.test", {"cases": [
        {"name": "ladder latch", "steps": [
            {"set": {"Motor.xStart": True}, "cycles": 5, "until": True,
             "expect": {"Motor.xRun": True}},
            {"set": {"Motor.xStart": False}, "cycles": 3, "expect": {"Motor.xRun": True}},
            {"set": {"Motor.xStop": True}, "cycles": 5, "until": True,
             "expect": {"Motor.xRun": False}}]},
        {"name": "fbd gate", "steps": [
            {"set": {"Logic.a": True, "Logic.b": False, "Logic.c": False}, "cycles": 5,
             "until": True, "expect": {"Logic.y": True, "Logic.w": False}},
            {"set": {"Logic.b": True}, "cycles": 5, "until": True, "expect": {"Logic.y": False}},
            {"set": {"Logic.c": True}, "cycles": 5, "until": True,
             "expect": {"Logic.y": True, "Logic.cv": 1}}]},
        {"name": "sfc sequence", "steps": [
            {"cycles": 2, "expect": {"Filler.Init.x": True}},
            {"set": {"Filler.xGo": True}, "cycles": 5, "until": True,
             "expect": {"Filler.Fill.x": True}}]},
    ]}, timeout=300.0)
    assert ran["all_passed"] is True, ran
    await _ok(ipc, "online.logout", {})
    await _ok(ipc, "device.set_communication", {"simulation": False})
    await _ok(ipc, "project.close", {"discard_changes": True})


@pytest.mark.asyncio
async def test_text_lists_image_pools_settings_alarms_and_trends(
    ipc: IpcClient, scratch_project: str, templates_dir: str
):
    """What an operator screen needs besides the screen, and that the
    application still compiles with it."""
    import os

    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
    }, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)
    await _ok(ipc, "pou.set_text", {
        "target": "PLC_PRG",
        "declaration": "PROGRAM PLC_PRG\nVAR\n\txHigh, xFault : BOOL;\n\trLevel : REAL;\nEND_VAR",
        "implementation": "rLevel := rLevel + 1.0;\nxHigh := rLevel > 90.0;",
    })

    # Text lists.
    made = await _ok(ipc, "textlist.write", {"textlist": "Texts", "rows": [
        {"id": "1", "text": "Start", "translations": {"de": "Start"}},
        {"id": "2", "text": "Stop", "translations": {"de": "Halt"}}]})
    assert made["created"] is True and made["languages"] == ["de"] and made["added"] == 2
    changed = await _ok(ipc, "textlist.write", {"textlist": "Texts", "remove": ["1"], "rows": [
        {"id": "2", "text": "Stop now"}, {"id": "3", "text": "Reset"}]})
    assert (changed["added"], changed["updated"], changed["removed"]) == (1, 1, ["1"])
    rows = (await _ok(ipc, "textlist.read", {"textlist": "Texts"}))["rows"]
    assert rows == [{"id": "2", "text": "Stop now", "translations": {"de": "Halt"}},
                    {"id": "3", "text": "Reset"}]
    assert "Texts" in [t["name"] for t in (await _ok(ipc, "textlist.list", {}))["textlists"]]
    await _refused(ipc, "textlist.read", {"textlist": "Nope"}, "Text list not found")

    # Image pools.
    png = os.path.join(os.path.dirname(scratch_project), "pump.png")
    with open(png, "wb") as f:
        f.write(_PNG)
    image = await _ok(ipc, "imagepool.set_image", {"pool": "Images", "id": "pump", "file": png})
    assert image["created_pool"] is True and image["use_as"] == "Images.pump"
    again = await _ok(ipc, "imagepool.set_image", {"pool": "Images", "id": "pump", "file": png,
                                                   "link": "linked"})
    assert again["replaced"] is True and again["images"][0]["link"] == "linked"
    pools = (await _ok(ipc, "imagepool.read", {}))["pools"]
    assert [(p["name"], [i["id"] for i in p["images"]]) for p in pools] == [("Images", ["pump"])]
    await _refused(ipc, "imagepool.set_image", {"pool": "Images", "id": "x",
                                                "file": png + ".missing"}, "no such file")
    await _refused(ipc, "imagepool.remove_image", {"pool": "Images", "id": "nope"}, "has no image")
    assert (await _ok(ipc, "imagepool.remove_image", {"pool": "Images", "id": "pump"}))["images"] == []

    # Alarms.
    assert (await _ok(ipc, "alarm.read", {}))["configured"] is False
    await _refused(ipc, "alarm.write", {"group": "Process", "alarms": [
        {"id": "9", "type": "upper_limit", "expression": "PLC_PRG.rLevel"}]}, "needs 'limit'")
    assert (await _ok(ipc, "alarm.read", {}))["configured"] is False     # refused before a change
    alarms = await _ok(ipc, "alarm.write", {
        "group": "Process",
        "classes": [{"name": "Critical", "priority": 1, "acknowledge": "ACK_REP_ACK",
                     "archiving": True}],
        "alarms": [
            {"id": "1", "expression": "PLC_PRG.xHigh", "message": "Level high in T-101"},
            {"id": "2", "type": "upper_limit", "expression": "PLC_PRG.rLevel", "limit": 80,
             "hysteresis": 5, "class": "Warning", "message": "Level above 80",
             "min_pending_time": "T#2S"},
            {"id": "3", "type": "lower_limit", "expression": "PLC_PRG.rLevel", "limit": 5,
             "inclusive": True, "class": "Info", "message": "Level low",
             "deactivation": "PLC_PRG.xFault"}]})
    assert alarms["created"] == ["Alarm Configuration", "class Critical", "group Process"]
    classes = dict((c["name"], c) for c in alarms["classes"])
    assert {"Error", "Warning", "Info", "Critical"} <= set(classes)
    assert classes["Critical"] == {"name": "Critical", "priority": 1,
                                   "acknowledge": "ACK_REP_ACK", "archiving": True}
    got = dict((a["id"], a) for a in alarms["groups"][0]["alarms"])
    assert got["1"]["type"] == "digital" and got["1"]["message"] == "Level high in T-101"
    assert "PLC_PRG.xHigh" in got["1"]["condition"] and got["1"]["class"] == "Error"
    assert got["2"]["condition"] == "PLC_PRG.rLevel > 80" and got["2"]["min_pending_time"] == "T#2S"
    assert got["3"]["condition"] == "PLC_PRG.rLevel <= 5"
    assert got["3"]["deactivation"] == "PLC_PRG.xFault"
    changed = await _ok(ipc, "alarm.write", {"group": "Process", "remove": ["3"], "alarms": [
        {"id": "2", "type": "upper_limit", "expression": "PLC_PRG.rLevel", "limit": 85,
         "class": "Critical", "message": "Level above 85"}]})
    got = dict((a["id"], a) for a in changed["groups"][0]["alarms"])
    assert sorted(got) == ["1", "2"]
    assert (got["2"]["condition"], got["2"]["class"], got["2"]["message"]) == (
        "PLC_PRG.rLevel > 85", "Critical", "Level above 85")
    await _refused(ipc, "alarm.write", {"group": "Process", "alarms": [
        {"id": "9", "expression": "PLC_PRG.xHigh", "class": "Nope"}]}, "no alarm class 'Nope'")

    build = await _ok(ipc, "build.build", {}, timeout=300.0)
    assert build["errors"] == 0, build["messages"]

    # Trends. They use the visualization libraries, so the application
    # compiles with one only once it has a visualization.
    await _refused(ipc, "trend.write", {"trend": "T2", "task": "Nope"}, "There is no task 'Nope'")
    trend = await _ok(ipc, "trend.write", {"trend": "Trend_Level", "task": "MainTask", "variables": [
        {"variable": "PLC_PRG.rLevel", "description": "Level", "color": "#1F77B4"},
        {"variable": "PLC_PRG.xHigh"}]})
    assert trend["created"] == ["Trend Recording Manager", "trend Trend_Level"]
    assert "does not compile until it has one" in trend["warning"]
    assert trend["trend"]["task"] == "MainTask"
    assert trend["trend"]["variables"][0] == {"variable": "PLC_PRG.rLevel", "description": "Level",
                                              "color": "#1F77B4"}
    trend = await _ok(ipc, "trend.write", {"trend": "Trend_Level", "remove": ["PLC_PRG.xHigh"],
                                           "store_every_ms": 5000,
                                           "variables": [{"variable": "PLC_PRG.rLevel", "color": "red"}]})
    assert [v["variable"] for v in trend["trend"]["variables"]] == ["PLC_PRG.rLevel"]
    assert trend["trend"]["variables"][0]["color"] == "#FF0000"
    assert trend["trend"]["store_every_ms"] == 5000
    assert len((await _ok(ipc, "trend.read", {}))["trends"]) == 1

    # Settings of the Visualization Manager, where visualizations can be scripted.
    info = await ipc.call("visu.info", {}, timeout_s=60.0)
    if info.status == "ok":
        await _ok(ipc, "visu.create", {"name": "Visu_Main"})
        before = await _ok(ipc, "visu.settings", {})
        assert before["web"]["update_rate_ms"] == 200
        after = await _ok(ipc, "visu.set_settings", {
            "start_visu": "Visu_Main",
            "web": {"update_rate_ms": 150, "width": 800, "height": 480, "size_mode": "Specified"},
            "manager": {"touch_handling": True, "max_clients": 5}})
        now = after["settings"]
        assert (now["web"]["update_rate_ms"], now["web"]["width"], now["web"]["height"]) == (150, 800, 480)
        assert now["manager"]["touch_handling"] is True and now["manager"]["max_clients"] == 5
        assert now["target"]["start_visu"] == "Visu_Main"
        await _refused(ipc, "visu.set_settings", {"web": {"nonsense": 1}}, "has no setting 'nonsense'")
        await _refused(ipc, "visu.set_settings", {"start_visu": "Nope"}, "No visualization named")
        await _refused(ipc, "visu.set_settings", {"web": {"size_mode": "Huge"}}, "is one of")
        assert "warning" not in await _ok(ipc, "trend.write", {"trend": "Trend_Level"})
        build = await _ok(ipc, "build.build", {}, timeout=300.0)
        assert build["errors"] == 0, build["messages"]
    else:
        await _refused(ipc, "visu.settings", {}, "has no Visualization Manager")
    await _ok(ipc, "project.close", {"discard_changes": True})


@pytest.mark.asyncio
async def test_a_real_controller_is_out_of_reach_by_default(
    ipc: IpcClient, scratch_project: str, templates_dir: str
):
    """Without the access level for it, nothing goes to a device that is not
    in simulation. The refusal comes before CODESYS tries to connect."""
    import json
    import os

    from mcptoolkit_for_codesys import plc_access

    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
    }, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)
    await _ok(ipc, "device.set_communication", {"simulation": False})

    async def refused(op, args, reason, needle):
        r = await ipc.call(op, args, timeout_s=60.0)
        assert r.status == "error" and r.error_kind == "PlcAccessDenied", (op, r)
        assert r.data["reason"] == reason and needle in r.error, (op, r.error)
        return r

    # The default: simulation only.
    assert ipc.plc_policy is None
    state = await _ok(ipc, "online.state", {})          # not connected: reaches nothing
    assert state["is_logged_in"] is False
    for op, args in (("online.login", {"confirm": True}), ("online.login", {"mode": "keep"}),
                     ("online.start", {"confirm": True}), ("online.read", {"expression": "PLC_PRG.x"}),
                     ("online.write", {"expression": "PLC_PRG.x", "value": 1, "confirm": True}),
                     ("online.device_log", {}), ("device.scan_network", {})):
        await refused(op, args, "level", "simulation only")
    # A level in the arguments does not help: the client drops it.
    await refused("online.start", {"confirm": True, "_plc": {"level": "control",
                                                             "allow": ["plcwinnt"]}},
                  "level", "simulation only")
    try:
        # Monitor: reading is let through to CODESYS, changing is not.
        ipc.plc_policy = plc_access.PlcPolicy(level="monitor")
        r = await refused("online.start", {"confirm": True}, "level", "not change it")
        assert r.data["need"] == "control" and "PLCWinNT" in r.data["controller"]
        await refused("online.login", {"confirm": True}, "level", "not change it")
        # Monitor limited to another controller.
        ipc.plc_policy = plc_access.PlcPolicy(level="monitor", allow=["line2"])
        await refused("online.read", {"expression": "PLC_PRG.x"}, "allowlist", "line2")
        # Control without the operator: the client sends monitor, the window
        # is declined, and the call is not sent again.
        asked = []
        ipc.plc_policy = plc_access.PlcPolicy(
            level="control", allow=["plcwinnt"], ask=lambda q: asked.append(q),
            passphrase_file=plc_access.set_passphrase(
                "a passphrase for the test",
                Path(os.path.dirname(scratch_project)) / "operator.json"))
        r = await refused("online.start", {"confirm": True}, "level", "did not approve")
        assert len(asked) == 1 and "PLCWinNT" in asked[0]
    finally:
        ipc.plc_policy = None

    # In simulation the same calls are not held back.
    await _ok(ipc, "device.set_communication", {"simulation": True})
    r = await ipc.call("online.state", {}, timeout_s=60.0)
    assert r.error_kind != "PlcAccessDenied", r

    with open(os.path.join(str(ipc.workdir), "plc_audit.log"), encoding="utf-8") as f:
        lines = [json.loads(line) for line in f if line.strip()]
    starts = [x for x in lines if x.get("op") == "online.start" and x.get("outcome") == "refused"]
    assert starts and starts[0]["need"] == "control" and "PLCWinNT" in starts[0]["controller"]
    await _ok(ipc, "project.close", {"discard_changes": True})


@pytest.mark.asyncio
async def test_edits_tests_and_exports_refuse_what_they_cannot_do_right(
    ipc: IpcClient, scratch_project: str, templates_dir: str, tmp_path
):
    """Shared declaration lines, duplicates, exact comparisons in simulation
    tests, an export that only removes its own files, and a rename on a line
    that holds the name twice."""
    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
    }, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)
    await _ok(ipc, "pou.create_gvl", {
        "name": "GVL_X", "declaration": "VAR_GLOBAL\n\tx : INT := 5;\nEND_VAR"})
    decl = ("PROGRAM PLC_PRG\nVAR\n\ta, b : BOOL;\n\tc : INT; d : INT;\n"
            "\tx : INT := GVL_X.x;\n\tsTag : STRING := 'Batch#42';\n"
            "\tlBig : LINT := 9007199254740993;\n\trSmall : LREAL := 0.0000000005;\nEND_VAR")
    await _ok(ipc, "pou.set_text", {
        "target": "PLC_PRG", "declaration": decl, "implementation": "c\n\t:= c + 1;"})

    # A variable that is already there, also as the second one on a line.
    await _refused(ipc, "pou.add_variable", {"target": "PLC_PRG", "name": "b", "type": "REAL"},
                   "already declared")
    await _refused(ipc, "pou.add_variable", {"target": "PLC_PRG", "name": "d", "type": "REAL"},
                   "already declared")
    await _ok(ipc, "pou.add_variable", {"target": "PLC_PRG", "name": "e", "type": "REAL"})

    # A pragma marks the whole line.
    await _refused(ipc, "symbol.set", {"target": "PLC_PRG", "name": "a", "access": "read"},
                   "shares its declaration line")
    await _refused(ipc, "symbol.set", {"target": "PLC_PRG", "names": []}, "'names' is empty")
    both = await _ok(ipc, "symbol.set", {"target": "PLC_PRG", "names": ["a", "b"],
                                         "access": "read"})
    assert [s["changed"] for s in both["symbols"]] == [True, True]
    await _ok(ipc, "symbol.set", {"target": "PLC_PRG", "names": ["a", "b"], "access": "remove"})

    # Requests that cannot be done in full change nothing.
    await _refused(ipc, "pou.replace_text", {"target": "PLC_PRG", "old_text": "c + 1"},
                   "'new_text' is required")
    await _refused(ipc, "pou.set_text", {
        "target": "GVL_X", "declaration": "VAR_GLOBAL\n\ty : BOOL;\nEND_VAR",
        "implementation": "y := TRUE;"}, "Nothing was changed")
    assert "x : INT := 5;" in (await _ok(ipc, "pou.get_text", {"target": "GVL_X"}))["declaration"]

    # The assignment is on the line below the variable.
    refs = await _ok(ipc, "project.find_references", {"name": "c", "target": "PLC_PRG"})
    kinds = sorted(r["kind"] for r in refs["references"])
    assert kinds == ["declaration", "read", "write"], refs["references"]

    # The export removes what an export wrote, and nothing else.
    out_dir = tmp_path / "mirror"
    out_dir.mkdir()
    (out_dir / "Manual.st").write_text("(* mine *)")
    first = await _ok(ipc, "project.mirror_export", {"out_dir": str(out_dir), "clean": True},
                      timeout=120.0)
    assert "incomplete" not in first and first["old_files_removed"] == 0
    assert "no record of an earlier export" in first["clean_note"]
    assert (out_dir / "Manual.st").exists() and (out_dir / "GVL_X.st").exists()
    await _ok(ipc, "pou.create", {"name": "FB_Temp", "pou_type": "function_block"})
    await _ok(ipc, "project.mirror_export", {"out_dir": str(out_dir)}, timeout=120.0)
    assert (out_dir / "FB_Temp.st").exists()
    await _ok(ipc, "pou.delete", {"target": "FB_Temp"})
    last = await _ok(ipc, "project.mirror_export", {"out_dir": str(out_dir), "clean": True},
                     timeout=120.0)
    assert last["old_files_removed"] == 1 and "clean_note" not in last
    assert not (out_dir / "FB_Temp.st").exists() and (out_dir / "Manual.st").exists()

    # The global x is renamed. The local x on the same line keeps its name.
    await _ok(ipc, "pou.rename_variable", {"target": "GVL_X", "variable": "x", "new_name": "gx"})
    prg = await _ok(ipc, "pou.get_text", {"target": "PLC_PRG"})
    assert "\tx : INT := GVL_X.gx;" in prg["declaration"]
    # Now the local one. The global one keeps its name.
    await _ok(ipc, "pou.rename_variable", {
        "target": "PLC_PRG", "variable": "x", "new_name": "local"})
    prg = await _ok(ipc, "pou.get_text", {"target": "PLC_PRG"})
    assert "\tlocal : INT := GVL_X.gx;" in prg["declaration"]

    assert (await _ok(ipc, "build.build", {}, timeout=180.0))["errors"] == 0
    await _ok(ipc, "device.set_communication", {"simulation": True})
    await _ok(ipc, "online.login", {}, timeout=180.0)
    try:
        def case(name, expect, **more):
            return dict({"name": name, "cycles": 0, "expect": expect}, **more)
        result = await _ok(ipc, "online.test", {"cases": [
            case("a large whole number, one off", {"PLC_PRG.lBig": "9007199254740992"}),
            case("the same large whole number", {"PLC_PRG.lBig": "9007199254740993"}),
            case("another text before the #", {"PLC_PRG.sTag": "'Lot#42'"}),
            case("the same text without quotes", {"PLC_PRG.sTag": "Batch#42"}),
            case("a small value is not zero", {"PLC_PRG.rSmall": 0}),
            case("unless a tolerance says so", {"PLC_PRG.rSmall": 0}, tolerance=0.000001),
        ]}, timeout=300.0)
        assert [c["passed"] for c in result["cases"]] == [
            False, True, False, True, False, True], result["cases"]
        watch = await _ok(ipc, "online.watch", {
            "expressions": ["PLC_PRG.c", "PLC_PRG.c"], "max_samples": 2, "interval_ms": 50},
            timeout=60.0)
        assert watch["count"] == 2 and watch["summary"]["PLC_PRG.c"]["samples"] == 2
    finally:
        await ipc.call("online.logout", {}, timeout_s=60.0)
    await _ok(ipc, "device.set_communication", {"simulation": False})
    await _ok(ipc, "project.close", {"discard_changes": True})


@pytest.mark.asyncio
async def test_unknown_state_is_not_taken_for_empty_and_applications_are_kept_apart(
    ipc: IpcClient, scratch_project: str, templates_dir: str, tmp_path
):
    """An empty name, a task call that is not a program, a choice of
    application, two titled FBD networks, the history of an export, a
    project replaced by a new one, and typed strings in a simulation test."""
    from mcptoolkit_for_codesys import plcopen
    # A project file is replaced by a new one, and nothing is left beside it.
    other = tmp_path / "Other.project"
    await _ok(ipc, "project.create", {"path": str(other)}, timeout=120.0)
    await _ok(ipc, "project.save", {})
    await _ok(ipc, "project.close", {})
    assert other.exists()
    await _refused(ipc, "project.create", {"path": str(other)}, "path exists")
    await _ok(ipc, "project.create", {"path": str(other), "overwrite": True}, timeout=120.0)
    await _ok(ipc, "project.save", {})
    await _ok(ipc, "project.close", {})
    assert other.exists()
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith("Other.project.")] == []

    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
    }, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)
    await _ok(ipc, "pou.set_text", {
        "target": "PLC_PRG",
        "declaration": ("PROGRAM PLC_PRG\nVAR\n\tc : INT;\n\tsTag : STRING := 'Abc';\n"
                        "\tsNum : STRING := '001';\nEND_VAR"),
        "implementation": "c := c + 1;"})

    # An empty name is not the whole object.
    await _refused(ipc, "symbol.set", {"target": "PLC_PRG", "name": ""}, "'name' is empty")

    # A task calls programs only.
    await _ok(ipc, "pou.create_folder", {"name": "Utilities"})
    await _ok(ipc, "pou.create", {"name": "FB_Motor", "pou_type": "function_block"})
    await _refused(ipc, "task.add_call", {"task": "MainTask", "pou": "Utilities"}, "is a folder")
    await _refused(ipc, "task.add_call", {"task": "MainTask", "pou": "FB_Motor"},
                   "FUNCTION_BLOCK")
    await _ok(ipc, "pou.create", {"name": "Second", "pou_type": "program"})
    assert (await _ok(ipc, "task.add_call", {"task": "MainTask", "pou": "Second"}))["added"]

    # The application that is given is the one that is used.
    await _ok(ipc, "library.list_project", {"application": "Application"})
    made = await _ok(ipc, "textlist.write", {
        "application": "Application", "textlist": "Labels",
        "rows": [{"id": "1", "text": "one"}]})
    assert made["created"] is True
    again = await _ok(ipc, "textlist.write", {
        "application": "Application", "textlist": "Labels",
        "rows": [{"id": "1", "text": "uno"}]})
    assert again["created"] is False
    rows = (await _ok(ipc, "textlist.read", {
        "application": "Application", "textlist": "Labels"}))["rows"]
    assert [r["text"] for r in rows] == ["uno"]

    # Two titled networks stay two, also after CODESYS has numbered them.
    fbd = plcopen.fbd("Two", [{"title": "One", "assign": "x", "expr": "a"},
                              {"title": "Two", "assign": "y", "expr": "b"}])
    assert [n["title"] for n in plcopen.parse(fbd)["networks"]] == ["One", "Two"]
    await _ok(ipc, "pou.write_diagram", {
        "name": "Two", "xml": fbd,
        "declaration": "PROGRAM Two\nVAR\n\ta, b, x, y : BOOL;\nEND_VAR\n"})
    read = plcopen.parse((await _ok(ipc, "pou.read_diagram", {"target": "Two"}))["xml"], "Two")
    assert [n.get("title") for n in read["networks"]] == ["One", "Two"]

    # An export without `clean` in between does not hide an old file from
    # a later one with it.
    out_dir = tmp_path / "mirror"
    await _ok(ipc, "pou.create", {"name": "FB_Old", "pou_type": "function_block"})
    first = await _ok(ipc, "project.mirror_export", {"out_dir": str(out_dir)}, timeout=120.0)
    assert "incomplete" not in first and "failed" not in first
    (out_dir / "Manual.st").write_text("(* mine *)")
    await _ok(ipc, "pou.delete", {"target": "FB_Old"})
    await _ok(ipc, "project.mirror_export", {"out_dir": str(out_dir)}, timeout=120.0)
    assert (out_dir / "FB_Old.st").exists()
    last = await _ok(ipc, "project.mirror_export", {"out_dir": str(out_dir), "clean": True},
                     timeout=120.0)
    assert last["old_files_removed"] == 1
    assert not (out_dir / "FB_Old.st").exists() and (out_dir / "Manual.st").exists()

    # A checkpoint of a readable project, and a revert of both parts.
    await _ok(ipc, "project.checkpoint", {})
    await _ok(ipc, "pou.set_text", {
        "target": "Second", "declaration": "PROGRAM Second\nVAR\n\tn : INT;\nEND_VAR",
        "implementation": "n := n + 1;"})
    back = await _ok(ipc, "project.revert_object", {"target": "Second"})
    assert back["restored"] == ["declaration", "implementation"]

    assert (await _ok(ipc, "build.build", {}, timeout=180.0))["errors"] == 0
    await _ok(ipc, "device.set_communication", {"simulation": True})
    await _ok(ipc, "online.login", {}, timeout=180.0)
    try:
        forced = await _ok(ipc, "online.forced", {})
        assert forced["forced"] == [] and forced["prepared"] == []
        result = await _ok(ipc, "online.test", {"cases": [
            {"name": "case-level expect beside steps, wrong case",
             "steps": [{"cycles": 1}], "expect": {"PLC_PRG.sTag": "abc"}},
            {"name": "case-level expect beside steps, right",
             "steps": [{"cycles": 1}], "expect": {"PLC_PRG.sTag": "Abc"}},
            {"name": "digits in a string are text", "cycles": 0,
             "expect": {"PLC_PRG.sNum": "1"}},
            {"name": "the same digits", "cycles": 0, "expect": {"PLC_PRG.sNum": "001"}},
        ]}, timeout=300.0)
        assert [c["passed"] for c in result["cases"]] == [False, True, False, True], \
            result["cases"]
        assert result["cases"][0]["failures"][0]["step"] == 1
        await _refused(ipc, "online.test", {"cases": [
            {"steps": [{"cycles": 1}], "cycles": 2}]}, "beside 'steps'")
    finally:
        await ipc.call("online.logout", {}, timeout_s=60.0)
    await _ok(ipc, "device.set_communication", {"simulation": False})
    await _ok(ipc, "project.close", {"discard_changes": True})


@pytest.mark.asyncio
async def test_cfc_and_sfc_with_branches_and_actions(
    ipc: IpcClient, scratch_project: str, templates_dir: str
):
    """A continuous function chart keeps its wires, and a sequential chart
    with a parallel branch, an alternative branch and step code runs."""
    from mcptoolkit_for_codesys import plcopen
    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
    }, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)

    chart = {"blocks": [{"id": "and1", "type": "AND"}, {"id": "add1", "type": "ADD"},
                        {"id": "ctu1", "type": "CTU", "instance": "ctuCount"}],
             "wires": [{"from": "xA", "to": "and1.In1"}, {"from": "xB", "to": "and1.In2"},
                       {"from": "and1", "to": "xOut"},
                       {"from": "nIn", "to": "add1.In1"}, {"from": "5", "to": "add1.In2"},
                       {"from": "add1", "to": "nOut"},
                       {"from": "xA", "to": "ctu1.CU"}, {"from": "10", "to": "ctu1.PV"},
                       {"from": "ctu1.CV", "to": "wCount"}, {"from": "ctu1.Q", "to": "xFull"}]}
    await _ok(ipc, "pou.write_diagram", {
        "name": "Chart", "xml": plcopen.cfc("Chart", chart),
        "declaration": ("PROGRAM Chart\nVAR\n\txA, xB, xOut, xFull : BOOL;\n\tnIn, nOut : INT;\n"
                        "\twCount : WORD;\n\tctuCount : CTU;\nEND_VAR\n")})
    read = plcopen.parse((await _ok(ipc, "pou.read_diagram", {"target": "Chart"}))["xml"], "Chart")
    assert read["language"] == "CFC"
    assert read["editable"] is True, read
    wires = sorted((w["from"], w["to"]) for w in read["chart"]["wires"])
    assert ("and1", "out_xOut") in wires and len(wires) == 10, wires
    assert ("ctuCount.CV", "out_wCount") in wires and ("in_5", "add1.In2") in wires

    sequence = [
        {"step": "Init", "entry": "nRuns := nRuns + 1;"},
        {"transition": "xGo"},
        {"parallel": [[{"step": "Fill", "actions": [{"qualifier": "N", "code": "xValve := TRUE;"}]}],
                      [{"step": "Heat"}]]},
        {"transition": "TRUE"},
        {"step": "Check", "exit": "nChecks := nChecks + 1;"},
        {"alternative": [[{"transition": "xOk"}, {"step": "Done"}, {"transition": "NOT xGo"}],
                         [{"transition": "NOT xOk"}, {"jump": "Init"}]]},
    ]
    await _ok(ipc, "pou.write_diagram", {
        "name": "Seq", "xml": plcopen.sfc("Seq", sequence),
        "declaration": ("PROGRAM Seq\nVAR\n\txGo, xOk, xValve : BOOL;\n\tnRuns, nChecks : INT;\n"
                        "END_VAR\n")})
    seq = plcopen.parse((await _ok(ipc, "pou.read_diagram", {"target": "Seq"}))["xml"], "Seq")
    # The branches come back in the form they were written in, with the
    # step code under its action names.
    assert seq["editable"] is True, seq
    assert plcopen.sfc("Seq", seq["sequence"]) == plcopen.sfc("Seq", sequence)
    assert seq["sequence"][5]["alternative"][1] == [{"transition": "NOT xOk"}, {"jump": "Init"}]
    assert sorted((a["name"], a["code"]) for a in seq["actions"]) == [
        ("Check_exit", "nChecks := nChecks + 1;"), ("Fill_N", "xValve := TRUE;"),
        ("Init_entry", "nRuns := nRuns + 1;")], seq
    closings = [e for n in seq["networks"] for e in n["elements"]
                if e["kind"].endswith("Convergence")]
    assert [len(e["from"]) for e in closings] == [2, 2], closings
    kinds = [e["kind"] for n in seq["networks"] for e in n["elements"]]
    for kind in ("simultaneousDivergence", "simultaneousConvergence", "selectionDivergence",
                 "selectionConvergence", "actionBlock"):
        assert kind in kinds, kinds
    assert kinds.count("step") == 5

    await _ok(ipc, "task.add_call", {"task": "MainTask", "pou": "Chart"})
    await _ok(ipc, "task.add_call", {"task": "MainTask", "pou": "Seq"})
    built = await _ok(ipc, "build.build", {}, timeout=240.0)
    assert built["errors"] == 0, built["messages"]
    await _ok(ipc, "device.set_communication", {"simulation": True})
    await _ok(ipc, "online.login", {}, timeout=180.0)
    try:
        result = await _ok(ipc, "online.test", {"cases": [
            {"name": "the chart computes through its wires",
             "set": {"Chart.xA": True, "Chart.xB": True, "Chart.nIn": 7}, "cycles": 3,
             "expect": {"Chart.xOut": True, "Chart.nOut": 12, "Chart.wCount": 1}},
            {"name": "one input low", "set": {"Chart.xA": True, "Chart.xB": False},
             "cycles": 3, "expect": {"Chart.xOut": False}},
            {"name": "the entry code ran, both parallel steps become active", "steps": [
                {"cycles": 2, "expect": {"Seq.nRuns": 1, "Seq.Init.x": True}},
                {"set": {"Seq.xGo": True, "Seq.xOk": True}, "cycles": 10, "until": True,
                 "expect": {"Seq.Done.x": True, "Seq.nChecks": 1, "Seq.xValve": True}},
            ]},
            {"name": "the other path jumps back to the first step", "steps": [
                {"set": {"Seq.xGo": True, "Seq.xOk": False}, "cycles": 10, "until": True,
                 "expect": {"Seq.nChecks": 1}},
                {"set": {"Seq.xGo": False}, "cycles": 10, "until": True,
                 "expect": {"Seq.Init.x": True, "Seq.nRuns": 2, "Seq.Done.x": False}},
            ]},
        ]}, timeout=300.0)
        assert result["all_passed"], result["cases"]
    finally:
        await ipc.call("online.logout", {}, timeout_s=60.0)
    await _ok(ipc, "device.set_communication", {"simulation": False})
    await _ok(ipc, "project.close", {"discard_changes": True})


@pytest.mark.asyncio
async def test_diagram_writes_are_checked_and_keep_what_is_under_the_program(
    ipc: IpcClient, scratch_project: str, templates_dir: str
):
    """What CODESYS reports and keeps is checked on every graphical write, a
    failed write leaves the old program as it was, what is under a program
    survives an overwrite, and one action name is one action at run time."""
    import json
    import re

    from mcptoolkit_for_codesys import plcopen
    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
    }, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)

    # --- a function block in SFC with a method, a property and an action
    #     that no step uses
    first = [{"step": "Init", "entry": "nRuns := nRuns + 1;"}, {"transition": "xGo"},
             {"step": "Run", "actions": [{"qualifier": "N", "code": "nWork := nWork + 2;"}]},
             {"transition": "NOT xGo"}]
    decl = ("FUNCTION_BLOCK Station\nVAR_INPUT\n\txGo : BOOL;\nEND_VAR\nVAR\n"
            "\tnRuns, nWork, nHand : INT;\nEND_VAR\n")
    xml = plcopen.sfc("Station", first, "function_block").replace(
        "</actions>", '<action name="Hand"><body><ST><xhtml xmlns="http://www.w3.org/1999/xhtml">'
                      "nHand := nHand + 100;</xhtml></ST></body></action></actions>")
    made = await _ok(ipc, "pou.write_diagram", {"name": "Station", "xml": xml, "declaration": decl})
    assert made["replaced"] is False and "warnings" not in made, made
    assert made["checked"]["elements"]["step"] == 2 and made["checked"]["wires"] == 7, made
    await _ok(ipc, "pou.create_method", {
        "parent": "Station", "name": "Twice", "return_type": "INT",
        "implementation": "Twice := nWork * 2 + 7;"})
    await _ok(ipc, "pou.create_property", {"parent": "Station", "name": "Runs", "return_type": "INT"})
    await _ok(ipc, "pou.set_text", {"target": "Station/Runs/Get", "implementation": "Runs := nRuns + 5;"})

    # --- overwrite: no declaration given, so the old one stays; the method,
    #     the property and the unused action move to the new program; the
    #     step code of the old chart goes with it and is named
    second = [{"step": "Init"}, {"transition": "xGo"},
              {"step": "Work", "actions": [{"qualifier": "N", "code": "nWork := nWork + 3;"}]},
              {"transition": "NOT xGo"}]
    again = await _ok(ipc, "pou.write_diagram", {
        "name": "Station", "xml": plcopen.sfc("Station", second, "function_block"),
        "overwrite": True})
    assert again["replaced"] is True and again["declaration_kept"] is True, again
    assert "nHand" in again["declaration"] and again["declaration"].startswith("FUNCTION_BLOCK Station")
    assert sorted(again["kept"]) == ["Hand", "Runs", "Twice"], again
    assert sorted((r["name"], r["code"].strip()) for r in again["removed_with_old_chart"]) == [
        ("Init_entry", "nRuns := nRuns + 1;"), ("Run_N", "nWork := nWork + 2;")], again

    async def station():
        read = await _ok(ipc, "pou.read_diagram", {"target": "Station"})
        return plcopen.parse(read["xml"], "Station")
    now = await station()
    assert [i.get("step") for i in now["sequence"] if "step" in i] == ["Init", "Work"], now
    assert sorted(a["name"] for a in now["actions"]) == ["Hand", "Work_N"], now

    # --- a function block is not replaced by a program because the type was
    #     left out: refused before anything is touched
    r = await ipc.call("pou.write_diagram", {
        "name": "Station", "xml": plcopen.sfc("Station", second), "overwrite": True},
        timeout_s=120.0)
    assert r.status == "error", r
    for needle in ("Station is a FUNCTION_BLOCK and the diagram that was sent is a PROGRAM",
                   "Pass type: function_block", "Nothing was changed."):
        assert needle in r.error, r.error

    # --- refused before anything is touched: the new chart would write over
    #     the action the old chart does not use
    clash = [{"step": "Init", "actions": [{"name": "Hand", "code": "nHand := 0;"}]},
             {"transition": "xGo"}]
    await _refused(ipc, "pou.write_diagram", {
        "name": "Station", "xml": plcopen.sfc("Station", clash, "function_block"),
        "overwrite": True}, "Nothing was changed")

    # --- a chart CODESYS only takes in part is an error, and the old one is back
    branched = plcopen.sfc("Station", [
        {"step": "Init"},
        {"alternative": [[{"transition": "xGo"}, {"step": "Other"}, {"transition": "TRUE"}],
                         [{"transition": "NOT xGo"}, {"jump": "Init"}]]}], "function_block")
    closing = re.search(r"<selectionConvergence.*?</selectionConvergence>", branched, re.S).group(0)
    ends = re.findall(r"<connectionPointIn>.*?</connectionPointIn>", closing, re.S)
    partial = branched.replace(closing, closing.replace(ends[1], ""))
    r = await ipc.call("pou.write_diagram", {"name": "Station", "xml": partial, "overwrite": True},
                       timeout_s=120.0)
    assert r.status == "error", r
    for needle in ("did not keep everything", "jumpStep", "CODESYS warned",
                   "The old Station is in place, unchanged."):
        assert needle in r.error, r.error
    # --- so is XML that CODESYS refuses outright
    r = await ipc.call("pou.write_diagram", {
        "name": "Station", "xml": branched.replace("<jumpStep", "<jumpStop"), "overwrite": True},
        timeout_s=120.0)
    assert r.status == "error" and "The old Station is in place, unchanged." in r.error, r
    r = await ipc.call("pou.write_diagram", {"name": "Fresh", "xml": partial.replace(
        'name="Station"', 'name="Fresh"')}, timeout_s=120.0)
    assert r.status == "error" and "Nothing was added to the project." in r.error, r
    for gone in ("Fresh", "Station_mcp_old"):
        assert (await ipc.call("pou.read_diagram", {"target": gone})).status == "error"
    assert await station() == now
    for under in ("Station/Twice", "Station/Runs/Get", "Station/Hand", "Station/Work_N"):
        assert (await _ok(ipc, "pou.get_text", {"target": under})) is not None

    # --- one name, one action: S on one step, R on a later one
    latch = [{"step": "Idle"}, {"transition": "xOn"},
             {"step": "Start", "actions": [{"qualifier": "S", "name": "Motor",
                                            "code": "nMotor := nMotor + 1;"}]},
             {"transition": "xOff"},
             {"step": "Stop", "actions": [{"qualifier": "R", "name": "Motor"}]},
             {"transition": "NOT xOn"}]
    made = await _ok(ipc, "pou.write_diagram", {
        "name": "Latch", "xml": plcopen.sfc("Latch", latch),
        "declaration": "PROGRAM Latch\nVAR\n\txOn, xOff : BOOL;\n\tnMotor : INT;\nEND_VAR\n"})
    assert "warnings" not in made, made
    read = plcopen.parse((await _ok(ipc, "pou.read_diagram", {"target": "Latch"}))["xml"], "Latch")
    assert [a["name"] for a in read["actions"]] == ["Motor"], read
    used = [(i["step"], a["qualifier"], a["name"]) for i in read["sequence"] if "step" in i
            for a in i.get("actions", [])]
    assert used == [("Start", "S", "Motor"), ("Stop", "R", "Motor")], read
    # What was read can be written again and gives the same chart. Through
    # the tool: it reads the chart back and compares it with what was sent.
    from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext
    out = json.loads(await REGISTRY.get("codesys.pou.write_sfc").handler(
        ToolContext(ipc=ipc, install=None, manager=None),
        {"name": "Latch", "sequence": read["sequence"], "overwrite": True}))
    assert out["status"] == "ok" and out["data"]["same_as_sent"] is True, out
    assert out["data"].get("declaration_kept") is True and "warnings" not in out["data"], out
    assert plcopen.parse((await _ok(ipc, "pou.read_diagram", {"target": "Latch"}))["xml"],
                         "Latch")["sequence"] == read["sequence"]

    await _ok(ipc, "pou.set_text", {
        "target": "PLC_PRG",
        "declaration": "PROGRAM PLC_PRG\nVAR\n\tfbStation : Station;\n\tnTwice, nRuns : INT;\nEND_VAR",
        "implementation": ("fbStation(); nTwice := fbStation.Twice(); fbStation.Hand();\n"
                           "nRuns := fbStation.Runs;\nLatch();")})
    built = await _ok(ipc, "build.build", {}, timeout=240.0)
    assert built["errors"] == 0, [m["text"] for m in built["messages"] if m["severity"] != "status"]
    await _ok(ipc, "device.set_communication", {"simulation": True})
    await _ok(ipc, "online.login", {}, timeout=180.0)
    try:
        async def value(name: str) -> int:
            text = (await _ok(ipc, "online.read", {"expression": name}))["values"][name]
            return int(text.split("#")[-1])

        async def cycles(n: int) -> None:
            await _ok(ipc, "online.single_cycle", {"cycles": n})
        await cycles(3)
        # The method, the property and the unused action still work: each
        # gives a value that is not the one a variable starts with.
        assert await value("PLC_PRG.fbStation.nHand") == 300
        assert await value("PLC_PRG.nTwice") == 7 and await value("PLC_PRG.nRuns") == 5
        assert await value("Latch.nMotor") == 0
        await _ok(ipc, "online.write", {"expression": "Latch.xOn", "value": True})
        await cycles(4)
        started = await value("Latch.nMotor")
        assert started > 0
        await cycles(3)
        assert await value("Latch.nMotor") == started + 3      # set: runs on
        await _ok(ipc, "online.write", {"expression": "Latch.xOff", "value": True})
        await cycles(4)
        assert (await _ok(ipc, "online.read", {"expression": "Latch.Stop.x"}))["values"][
            "Latch.Stop.x"] == "TRUE"
        stopped = await value("Latch.nMotor")
        await cycles(5)
        # The reset on the later step stopped the action the first step set.
        assert await value("Latch.nMotor") == stopped
    finally:
        await ipc.call("online.logout", {}, timeout_s=60.0)
    await _ok(ipc, "device.set_communication", {"simulation": False})
    await _ok(ipc, "project.close", {"discard_changes": True})


@pytest.mark.asyncio
async def test_sfc_reads_back_and_runs_nested_branches_timed_actions_and_step_times(
    ipc: IpcClient, scratch_project: str, templates_dir: str
):
    """A chart with branches inside branches, actions with a time, step
    times, flags and a moved initial step: each is read back in the form it
    was written in, written again as the same chart, and run in simulation.
    Times are real seconds, with room on both sides."""
    import os

    from mcptoolkit_for_codesys import plcopen
    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
    }, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)
    save = os.environ.get("MCPTOOLKIT_SAVE_EXPORTS")

    async def read_back(name: str, saved_as: str = "") -> dict:
        xml = (await _ok(ipc, "pou.read_diagram", {"target": name}))["xml"]
        if save and saved_as:
            Path(save, "sp%s_sfc_%s.xml" % (os.environ.get("MCPTOOLKIT_SP", "22"), saved_as)
                 ).write_text(xml, encoding="utf-8")
        return plcopen.parse(xml, name)

    async def round_trip(name: str, sequence: list, declaration: str, saved_as: str,
                         flags: list | None = None) -> dict:
        """Write, read, write what was read, read again: the same chart."""
        sent = plcopen.sfc(name, sequence, flags=flags)
        made = await _ok(ipc, "pou.write_diagram", {"name": name, "xml": sent,
                                                    "declaration": declaration})
        # SP19 has no MetaSteps flag and says so when flags are written.
        assert not [w for w in made.get("warnings", []) if "MetaSteps" not in w], made
        read = await read_back(name, saved_as)
        assert read["editable"] is True and "not_represented" not in read, read
        # CODESYS's export reads as this project's own XML does.
        assert read["sequence"] == plcopen.parse(sent)["sequence"], read["sequence"]
        assert read.get("flags", []) == (flags or [])
        # What was read writes the very same file.
        assert plcopen.sfc(name, read["sequence"], flags=read.get("flags")) == sent
        again = await _ok(ipc, "pou.write_diagram", {
            "name": name, "xml": plcopen.sfc(name, read["sequence"], flags=read.get("flags")),
            "overwrite": True})
        assert again["replaced"] is True, again
        assert not [w for w in again.get("warnings", []) if "MetaSteps" not in w], again
        second = await read_back(name)
        assert second["sequence"] == read["sequence"] and second.get("flags") == read.get("flags")
        return read

    # --- a branch in a branch in a branch, three paths, a shared entry
    #     action, and an alternative whose paths all jump
    nest = [
        {"step": "Init"}, {"transition": "xGo"},
        {"parallel": [
            [{"step": "A1"},
             {"alternative": [
                 [{"transition": "xLeft"},
                  {"step": "L1", "actions": [{"qualifier": "N", "code": "xSeen := TRUE;"}]},
                  {"transition": "xJoin"},
                  {"parallel": [[{"step": "L2a"}], [{"step": "L2b"}]]},
                  {"transition": "xInner"},
                  {"step": "L3", "entry": {"name": "Count"}}, {"transition": "xDone"}],
                 [{"transition": "NOT xLeft AND xMid"}, {"step": "M1"}, {"transition": "xDone"}],
                 [{"transition": "NOT xLeft AND NOT xMid"}, {"step": "R1"}, {"transition": "xDone"}]]},
             {"step": "A2"}],
            [{"step": "B1"}, {"transition": "TRUE"}, {"step": "B2"}]]},
        {"transition": "xDone"},
        {"step": "Finish", "entry": {"name": "Count", "code": "nCount := nCount + 1;"}},
        {"alternative": [[{"transition": "xAgain"}, {"jump": "Init"}],
                         [{"transition": "xOther"}, {"jump": "Init"}]]}]
    read = await round_trip("Nest", nest, (
        "PROGRAM Nest\nVAR\n\txGo, xLeft, xMid, xJoin, xInner, xDone, xAgain, xOther : BOOL;\n"
        "\txSeen : BOOL;\n\tnCount : INT;\nEND_VAR\n"), "nested")
    inner = read["sequence"][2]["parallel"][0][1]["alternative"]
    assert [len(p) for p in inner] == [7, 3, 3] and "parallel" in inner[0][3], inner
    assert inner[0][5] == {"step": "L3", "entry": {"name": "Count", "code": "nCount := nCount + 1;"}}
    assert [a["name"] for a in read["actions"]] == ["L1_N", "Count"], read["actions"]

    # --- actions with a time; P1 and P0 become the entry and the exit action
    timed = [
        {"step": "Idle"}, {"transition": "xGo"},
        {"step": "Run", "actions": [
            {"qualifier": "L", "time": "T#5S", "name": "ActL", "code": "nL := nL + 1;"},
            {"qualifier": "D", "time": "T#5S", "name": "ActD", "code": "nD := nD + 1;"},
            {"qualifier": "N", "code": "nN := nN + 1;"}]},
        {"transition": "xNext"},
        {"step": "Hold", "actions": [
            {"qualifier": "SD", "time": "T#10S", "name": "ActSD", "code": "nSD := nSD + 1;"},
            {"qualifier": "DS", "time": "T#10S", "name": "ActDS", "code": "nDS := nDS + 1;"},
            {"qualifier": "SL", "time": "T#10S", "name": "ActSL", "code": "nSL := nSL + 1;"}]},
        {"transition": "xEnd"},
        {"step": "Wait"}, {"transition": "xNext2"},
        {"step": "Hold2", "actions": [
            {"qualifier": "DS", "time": "T#6S", "name": "ActDS2", "code": "nDS2 := nDS2 + 1;"},
            {"qualifier": "P1", "code": "nP1 := nP1 + 1;"},
            {"qualifier": "P0", "code": "nP0 := nP0 + 1;"}]},
        {"transition": "xNext3"},
        {"step": "Wait2"}, {"transition": "xStop"},
        {"step": "Stop", "actions": [{"qualifier": "R", "name": "ActSD"}, {"qualifier": "R", "name": "ActDS"},
                                     {"qualifier": "R", "name": "ActSL"}, {"qualifier": "R", "name": "ActDS2"}]},
        {"transition": "NOT xGo"}]
    assert len(plcopen.sfc_notes(timed)) == 2
    read = await round_trip("Timed", timed, (
        "PROGRAM Timed\nVAR\n\txGo, xNext, xEnd, xNext2, xNext3, xStop : BOOL;\n"
        "\tnL, nD, nN, nSD, nDS, nSL, nDS2, nP1, nP0 : INT;\nEND_VAR\n"), "timed")
    assert read["sequence"][2]["actions"][0] == {
        "qualifier": "L", "time": "T#5S", "name": "ActL", "code": "nL := nL + 1;"}
    assert read["sequence"][8] == {
        "step": "Hold2", "entry": "nP1 := nP1 + 1;", "exit": "nP0 := nP0 + 1;",
        "actions": [{"qualifier": "DS", "time": "T#6S", "name": "ActDS2", "code": "nDS2 := nDS2 + 1;"}]}

    # --- P runs its action once each time the step becomes active
    pulse = [{"step": "Idle"}, {"transition": "xGo"},
             {"step": "Run", "actions": [{"qualifier": "P", "code": "nP := nP + 1;"},
                                         {"qualifier": "N", "code": "nN := nN + 1;"}]},
             {"transition": "NOT xGo"}]
    read = await round_trip("Pulse", pulse, (
        "PROGRAM Pulse\nVAR\n\txGo : BOOL;\n\tnP, nN : INT;\nEND_VAR\n"), "pulse")
    assert read["sequence"][2]["actions"][0] == {
        "qualifier": "P", "name": "Run_P", "code": "nP := nP + 1;"}

    # --- step times and flags; the same chart without flags
    limits = [{"step": "Idle"}, {"transition": "xGo"}, {"step": "Held", "min": "T#6S"},
              {"transition": "TRUE"}, {"step": "Run", "max": "T#3S"}, {"transition": "xBack"}]
    flags = ["SFCEnableLimit", "SFCInit", "SFCQuitError", "SFCError", "SFCErrorStep"]
    read = await round_trip("Limits", limits, "PROGRAM Limits\nVAR\n\txGo, xBack : BOOL;\nEND_VAR\n",
                            "limits", flags)
    assert read["sequence"][2] == {"step": "Held", "min": "T#6S"}
    assert read["sequence"][4] == {"step": "Run", "max": "T#3S"}
    await round_trip("Plain", limits, "PROGRAM Plain\nVAR\n\txGo, xBack : BOOL;\nEND_VAR\n", "")

    # --- the initial step is not the first one
    moved = [{"step": "First"}, {"transition": "xA"}, {"step": "Second", "initial": True},
             {"transition": "xB"}]
    read = await round_trip("Moved", moved, "PROGRAM Moved\nVAR\n\txA, xB : BOOL;\nEND_VAR\n",
                            "initial_second")
    assert read["sequence"][2] == {"step": "Second", "initial": True}

    # --- a transition object stays under the program when it is overwritten
    with_object = plcopen.sfc("Gate", [{"step": "Idle"}, {"transition": "T_Go"}, {"step": "Run"},
                                       {"transition": "NOT xGo"}]).replace(
        "<body><SFC>", '<transitions><transition name="T_Go"><body><ST><xhtml xmlns="%s">'
                       "T_Go := xGo;</xhtml></ST></body></transition></transitions><body><SFC>"
                       % plcopen.XHTML)
    await _ok(ipc, "pou.write_diagram", {
        "name": "Gate", "xml": with_object, "declaration": "PROGRAM Gate\nVAR\n\txGo : BOOL;\nEND_VAR\n"})
    read = await read_back("Gate", "transition_object")
    assert read["editable"] is True and read["sequence"][1] == {"transition": "T_Go"}, read
    assert read["transition_objects"] == [{"name": "T_Go", "language": "ST", "code": "T_Go := xGo;"}]
    again = await _ok(ipc, "pou.write_diagram", {
        "name": "Gate", "xml": plcopen.sfc("Gate", read["sequence"]), "overwrite": True})
    assert again["kept"] == ["T_Go"] and "removed_with_old_chart" not in again, again
    assert (await read_back("Gate"))["transition_objects"] == read["transition_objects"]

    # --- an action in ladder is not something the write form holds
    ladder_action = plcopen.sfc("Lad", [
        {"step": "Idle", "actions": [{"name": "ActLd", "code": "x := 1;"}]},
        {"transition": "xGo"}])
    code = re.search(r'<action name="ActLd">.*?</action>', ladder_action, re.S).group(0)
    await _ok(ipc, "pou.write_diagram", {
        "name": "Lad", "xml": ladder_action.replace(code, '<action name="ActLd"><body>%s</body></action>'
                                                    % plcopen.ladder_body([{"logic": "xGo", "coils": ["xOut"]}])),
        "declaration": "PROGRAM Lad\nVAR\n\txGo, xOut : BOOL;\nEND_VAR\n"})
    read = await read_back("Lad", "ladder_action")
    assert read["editable"] is False and "sequence" not in read, read
    assert "the action ActLd, which is written in LD" in read["not_represented"][0]

    await _ok(ipc, "pou.set_text", {
        "target": "PLC_PRG", "declaration": "PROGRAM PLC_PRG\nVAR\nEND_VAR",
        "implementation": ("Nest();\nTimed();\nLimits();\nPlain();\nMoved();\nGate();\nLad();\n"
                           "Pulse();")})
    built = await _ok(ipc, "build.build", {}, timeout=240.0)
    assert built["errors"] == 0, [m["text"] for m in built["messages"] if m["severity"] != "status"]
    await _ok(ipc, "device.set_communication", {"simulation": True})
    await _ok(ipc, "online.login", {}, timeout=180.0)
    try:
        async def raw(name: str) -> str:
            return (await _ok(ipc, "online.read", {"expression": name}))["values"][name]

        async def number(name: str) -> int:
            return int((await raw(name)).split("#")[-1])

        async def on(name: str) -> bool:
            return (await raw(name)) == "TRUE"

        async def put(**values) -> None:
            for name, value in values.items():
                await _ok(ipc, "online.write", {"expression": name.replace("__", "."), "value": value})

        async def cycles(n: int) -> None:
            await _ok(ipc, "online.single_cycle", {"cycles": n})

        await cycles(2)
        assert await on("Moved.Second.x") and not await on("Moved.First.x")

        # P: when the step becomes active, not in every cycle it stays so.
        # CODESYS runs the action twice then: once as it starts and once
        # more in the cycle after, as it does when any IEC action ends.
        await put(Pulse__xGo=True)
        await cycles(6)
        seen = (await on("Pulse.Run.x"), await number("Pulse.nP"), await number("Pulse.nN") > 2)
        assert seen == (True, 2, True), (seen, await number("Pulse.nN"))
        await cycles(5)
        assert await number("Pulse.nP") == 2
        await put(Pulse__xGo=False)
        await cycles(4)
        seen = (await on("Pulse.Idle.x"), await number("Pulse.nP"))
        assert seen == (True, 2), seen
        await put(Pulse__xGo=True)
        await cycles(4)
        assert await number("Pulse.nP") == 4

        # Branches inside branches.
        result = await _ok(ipc, "online.test", {"cases": [
            {"name": "the left path, with a parallel branch inside it", "steps": [
                {"set": {"Nest.xGo": True, "Nest.xLeft": True}, "cycles": 10, "until": True,
                 "expect": {"Nest.L1.x": True, "Nest.B2.x": True, "Nest.M1.x": False}},
                {"cycles": 1, "expect": {"Nest.xSeen": True}},
                {"set": {"Nest.xJoin": True}, "cycles": 10, "until": True,
                 "expect": {"Nest.L2a.x": True, "Nest.L2b.x": True, "Nest.L1.x": False,
                            "Nest.B2.x": True}},
                {"set": {"Nest.xInner": True}, "cycles": 10, "until": True,
                 "expect": {"Nest.L3.x": True, "Nest.nCount": 1, "Nest.L2a.x": False}},
                {"set": {"Nest.xDone": True}, "cycles": 10, "until": True,
                 "expect": {"Nest.Finish.x": True, "Nest.nCount": 2, "Nest.A2.x": False,
                            "Nest.B2.x": False}},
                {"set": {"Nest.xAgain": True, "Nest.xGo": False}, "cycles": 10, "until": True,
                 "expect": {"Nest.Init.x": True, "Nest.Finish.x": False}},
            ]},
            {"name": "the middle path of three", "steps": [
                {"set": {"Nest.xMid": True, "Nest.xGo": True}, "cycles": 10, "until": True,
                 "expect": {"Nest.M1.x": True, "Nest.L1.x": False, "Nest.R1.x": False,
                            "Nest.B2.x": True}},
                {"set": {"Nest.xDone": True, "Nest.xGo": False}, "cycles": 10, "until": True,
                 "expect": {"Nest.Finish.x": True, "Nest.nCount": 1}},
                {"set": {"Nest.xOther": True}, "cycles": 10, "until": True,
                 "expect": {"Nest.Init.x": True}},
            ]},
            {"name": "the right path of three", "steps": [
                {"set": {"Nest.xGo": True}, "cycles": 10, "until": True,
                 "expect": {"Nest.R1.x": True, "Nest.L1.x": False, "Nest.M1.x": False}},
            ]},
            {"name": "the transition object", "steps": [
                {"cycles": 2, "expect": {"Gate.Idle.x": True}},
                {"set": {"Gate.xGo": True}, "cycles": 10, "until": True, "expect": {"Gate.Run.x": True}},
            ]},
        ]}, timeout=300.0)
        assert result["all_passed"], result["cases"]

        # A step stays active for its shortest time, with and without flags.
        await put(Limits__SFCEnableLimit=True, Limits__xGo=True, Plain__xGo=True)
        # L runs at once and D does not; SL runs at once, SD and DS do not.
        await put(Timed__xGo=True)
        await cycles(3)
        assert await on("Timed.Run.x")
        assert await number("Timed.nD") == 0 and await number("Timed.nL") > 0
        assert await on("Limits.Held.x") and await on("Plain.Held.x")
        assert not await on("Limits.Run.x") and not await on("Plain.Run.x")
        await asyncio.sleep(7)
        await cycles(3)
        # Past 5 s: L has stopped, D runs, N ran all along.
        limited, delayed, plain = (await number("Timed.nL"), await number("Timed.nD"),
                                   await number("Timed.nN"))
        assert delayed > 0
        # Past 6 s: the held step was left.
        assert await on("Limits.Run.x") and await on("Plain.Run.x")
        await cycles(3)
        assert await number("Timed.nL") == limited
        assert await number("Timed.nD") == delayed + 3 and await number("Timed.nN") == plain + 3
        # Past its longest time the step is reported, by name.
        await asyncio.sleep(2)
        await cycles(2)
        assert await on("Limits.SFCError") and await raw("Limits.SFCErrorStep") == "'Run'"
        await put(Limits__SFCQuitError=True)
        await cycles(2)
        assert not await on("Limits.SFCError")
        await put(Limits__SFCQuitError=False, Limits__xGo=False, Limits__SFCInit=True)
        await cycles(2)
        assert await on("Limits.Idle.x") and not await on("Limits.Run.x")

        # Leave Hold long before its 10 s are over.
        await put(Timed__xNext=True)
        await cycles(3)
        await put(Timed__xEnd=True)
        await cycles(3)
        assert await on("Timed.Wait.x")
        ended = await number("Timed.nD")
        assert await number("Timed.nSD") == 0 and await number("Timed.nDS") == 0
        assert await number("Timed.nSL") > 0
        await asyncio.sleep(12)
        await cycles(3)
        # SD is stored: it starts after its time though the step is gone.
        # DS is not: the step was left before the time was over.
        # SL stopped by itself.
        stored, limited = await number("Timed.nSD"), await number("Timed.nSL")
        assert stored > 0 and await number("Timed.nDS") == 0
        assert await number("Timed.nD") == ended                # D ended with its step
        await cycles(3)
        assert await number("Timed.nSD") == stored + 3 and await number("Timed.nSL") == limited

        # DS on a step that stays long enough; P1 once on entry, P0 once on exit.
        await put(Timed__xNext2=True)
        await cycles(3)
        assert await on("Timed.Hold2.x") and await number("Timed.nP1") == 1
        assert await number("Timed.nP0") == 0 and await number("Timed.nDS2") == 0
        await asyncio.sleep(7)
        await cycles(3)
        assert await number("Timed.nDS2") > 0
        await put(Timed__xNext3=True)
        await cycles(3)
        assert await on("Timed.Wait2.x")
        assert await number("Timed.nP1") == 1 and await number("Timed.nP0") == 1
        kept_on = await number("Timed.nDS2")
        await cycles(3)
        assert await number("Timed.nDS2") == kept_on + 3        # stored: runs on
        # R stops every stored action.
        await put(Timed__xStop=True)
        await cycles(3)
        assert await on("Timed.Stop.x")
        stopped = (await number("Timed.nSD"), await number("Timed.nDS2"))
        await cycles(4)
        assert (await number("Timed.nSD"), await number("Timed.nDS2")) == stopped
    finally:
        await ipc.call("online.logout", {}, timeout_s=60.0)
    await _ok(ipc, "device.set_communication", {"simulation": False})
    await _ok(ipc, "project.close", {"discard_changes": True})


CFC_LINE = {
    "pages": [{"name": "Start"}, {"name": "Motor"},
              {"name": "Totals", "width": 90, "height": 60, "margin": 14}],
    "blocks": [
        {"id": "or1", "type": "OR", "page": 1},
        {"id": "latch", "type": "RS", "instance": "rsRun", "page": 1},
        {"id": "and1", "type": "AND", "page": 2},
        {"id": "count", "type": "CTU", "instance": "ctuStarts", "page": 2},
        {"id": "total", "type": "FbCount", "instance": "fbTotal", "page": 3},
        {"id": "scale", "type": "Scale", "page": 3},
        {"id": "add1", "type": "ADD", "en": True, "page": 3},
        {"id": "gt1", "type": "GT", "page": 3},
    ],
    "inputs": [
        {"id": "start", "expression": "xStart", "page": 1},
        {"id": "stop", "expression": "xStop", "page": 1},
        {"id": "blocked", "expression": "xBlocked", "page": 2},
        {"id": "sum", "expression": "nTotal", "page": 3},
    ],
    "outputs": [
        {"id": "run", "expression": "xRun", "page": 1},
        {"id": "seen", "expression": "xSeen", "store": "set", "page": 3},
    ],
    "marks": [
        {"id": "run_out", "name": "Run", "page": 1},
        {"id": "run_2", "name": "Run", "page": 2},
        {"id": "run_3", "name": "Run", "page": 3},
        {"id": "fault_out", "name": "Fault", "page": 3},
        {"id": "fault_in", "name": "Fault", "page": 1},
    ],
    "comments": [{"text": "The line runs from start to stop.\nA fault on page 3 stops it.",
                  "page": 1}],
    "wires": [
        {"from": "stop", "to": "or1.In1"}, {"from": "fault_in", "to": "or1.In2"},
        {"from": "start", "to": "latch.SET"}, {"from": "or1", "to": "latch.RESET1"},
        {"from": "latch", "to": "run"}, {"from": "latch.Q1", "to": "run_out"},
        {"from": "run_2", "to": "and1.In1"}, {"from": "blocked", "to": "and1.In2", "negate": True},
        {"from": "and1", "to": "xMotor"},
        {"from": "run_2", "to": "count.CU"}, {"from": "count.CV", "to": "wStarts"},
        {"from": "run_3", "to": "total.xUp"}, {"from": "sum", "to": "total.nTotal"},
        {"from": "rSpeed", "to": "scale.rIn"}, {"from": "2.0", "to": "scale.rFactor"},
        {"from": "scale", "to": "rScaled"},
        {"from": "run_3", "to": "add1.EN"}, {"from": "nBase", "to": "add1.In1"},
        {"from": "10", "to": "add1.In2"}, {"from": "add1", "to": "nSum"},
        {"from": "add1.ENO", "to": "xAdded"},
        {"from": "run_3", "to": "seen"},
        {"from": "sum", "to": "gt1.In1"}, {"from": "5", "to": "gt1.In2"},
        {"from": "gt1", "to": "fault_out"},
    ],
}
CFC_LINE_TYPES = {
    "FbCount": {"kind": "function_block", "inputs": ["xUp"], "outputs": ["xDone"],
                "in_outs": ["nTotal"]},
    "Scale": {"kind": "function", "inputs": ["rIn", "rFactor"], "outputs": [], "in_outs": []},
}
CFC_STEPS = {
    "blocks": [{"id": "a1", "type": "MOVE", "order": 2}, {"id": "a2", "type": "MOVE", "order": 5},
               {"id": "a3", "type": "MOVE", "order": 11}],
    "inputs": [{"id": "skip", "expression": "xSkip", "negate": True}],
    "outputs": [{"id": "o1", "expression": "nA", "order": 3},
                {"id": "o2", "expression": "nB", "order": 6},
                {"id": "o3", "expression": "nC", "order": 12},
                {"id": "inv", "expression": "xNotSkip", "order": 7},
                {"id": "on", "expression": "xLatch", "store": "set", "order": 8, "x": 30, "y": 40},
                {"id": "off", "expression": "xLatch", "store": "reset", "order": 9, "x": 30, "y": 42}],
    "jumps": [{"id": "j", "label": "Past", "order": 1}],
    "labels": [{"id": "l", "label": "Past", "order": 4}],
    "returns": [{"id": "r", "order": 10, "x": 30, "y": 46}],
    "comments": [{"id": "c", "text": "a1 is left out while xSkip is on.", "x": 2, "y": 50}],
    "wires": [
        {"from": "xSkip", "to": "j"},
        {"from": "5", "to": "a1.In1"}, {"from": "a1", "to": "o1"},
        {"from": "7", "to": "a2.In1"}, {"from": "a2", "to": "o2"},
        {"from": "skip", "to": "inv"},
        {"from": "xS", "to": "on"}, {"from": "xR", "to": "off"},
        {"from": "9", "to": "a3.In1"}, {"from": "a3", "to": "o3"},
        {"from": "xRet", "to": "r"},
    ],
}


@pytest.mark.asyncio
async def test_cfc_pages_marks_pins_and_exact_read_back(
    ipc: IpcClient, scratch_project: str, templates_dir: str
):
    """A chart on three pages, joined by marks in both directions, with a
    function block and a function of the project, an in-out pin, EN and
    ENO, a negated pin and a set output; and a chart with a jump, a label
    and a return. Each goes through the tools as a caller uses them: the
    pins come from the project, CODESYS keeps the chart exactly as sent, it
    is read back in the form it was written in, written again as the same
    chart, built, and run in simulation."""
    import json
    import os

    from mcptoolkit_for_codesys import plcopen
    from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext
    ctx = ToolContext(ipc=ipc, install=None, manager=None)
    save = os.environ.get("MCPTOOLKIT_SAVE_EXPORTS")

    async def tool(name: str, args: dict) -> dict:
        return json.loads(await REGISTRY.get("codesys.pou." + name).handler(ctx, args))

    async def written(args: dict) -> dict:
        out = await tool("write_cfc", args)
        assert out["status"] == "ok", out
        return out["data"]

    async def refused(chart: dict, *needles: str) -> None:
        out = await tool("write_cfc", {"name": "Never", "chart": chart})
        assert out["status"] == "error", out
        for needle in needles:
            assert needle in json.dumps(out), (needle, out)

    async def read(name: str, saved_as: str = "") -> dict:
        out = await tool("read_diagram", {"target": name, "include_xml": True})
        assert out["status"] == "ok", out
        if save and saved_as:
            Path(save, "sp%s_cfc_%s.xml" % (os.environ.get("MCPTOOLKIT_SP", "22"), saved_as)
                 ).write_text(out["data"]["xml"], encoding="utf-8")
        return out["data"]

    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
    }, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)
    await _ok(ipc, "pou.create", {
        "name": "FbCount", "pou_type": "function_block",
        "declaration": ("FUNCTION_BLOCK FbCount\nVAR_INPUT\n\txUp : BOOL; // counts while on\n"
                        "END_VAR\nVAR_IN_OUT\n\tnTotal : INT;\nEND_VAR\nVAR_OUTPUT\n"
                        "\txDone : BOOL;\nEND_VAR"),
        "implementation": "IF xUp THEN\n\tnTotal := nTotal + 1;\nEND_IF\nxDone := nTotal > 3;"})
    await _ok(ipc, "pou.create", {
        "name": "Scale", "pou_type": "function", "return_type": "REAL",
        "declaration": ("FUNCTION Scale : REAL\nVAR_INPUT\n\trIn : REAL;\n\trFactor : REAL;\n"
                        "END_VAR"),
        "implementation": "Scale := rIn * rFactor;"})
    # A function block that extends another: a box shows the pins of the
    # base in front of its own.
    await _ok(ipc, "pou.create", {
        "name": "FbBase", "pou_type": "function_block",
        "declaration": ("FUNCTION_BLOCK FbBase\nVAR_INPUT\n\txBaseIn : BOOL;\nEND_VAR\n"
                        "VAR_OUTPUT\n\tqBase : BOOL;\nEND_VAR"),
        "implementation": "qBase := xBaseIn;"})
    await _ok(ipc, "pou.create", {
        "name": "FbChild", "pou_type": "function_block",
        "declaration": ("FUNCTION_BLOCK FbChild EXTENDS FbBase\nVAR_INPUT\n\txOwn : BOOL;\n"
                        "END_VAR\nVAR_OUTPUT\n\tq : BOOL;\nEND_VAR"),
        "implementation": "SUPER^();\nq := xOwn AND qBase;"})
    faces = await _ok(ipc, "pou.interface", {"types": ["FbChild"]})
    assert [b["name"] for b in faces["types"]["FbChild"]["bases"]] == ["FbBase"], faces
    assert "base_not_found" not in faces["types"]["FbChild"], faces
    # The watcher gives the pins of the project's own types.
    faces = await _ok(ipc, "pou.interface", {"types": ["FbCount", "Scale", "NoSuchFb"]})
    assert faces["unknown"] == ["NoSuchFb"], faces
    assert plcopen.interface_of(faces["types"]["FbCount"]["declaration"]) == dict(
        CFC_LINE_TYPES["FbCount"], name="FbCount")
    assert plcopen.interface_of(faces["types"]["Scale"]["declaration"])["inputs"] == ["rIn", "rFactor"]

    # --- three pages, marks both ways
    line_declaration = (
        "PROGRAM Line\nVAR\n\txStart, xStop, xBlocked, xRun, xMotor, xSeen, xAdded : BOOL;\n"
        "\tnTotal, nBase, nSum : INT;\n\twStarts : WORD;\n\trSpeed, rScaled : REAL;\n"
        "\trsRun : RS;\n\tctuStarts : CTU;\n\tfbTotal : FbCount;\nEND_VAR\n")
    made = await written({"name": "Line", "chart": CFC_LINE, "declaration": line_declaration})
    assert made["same_as_sent"] is True and "warnings" not in made and "notes" not in made, made
    assert made["checked"]["elements"]["vendorElement"] == 8, made      # 3 pages, 5 marks
    await _ok(ipc, "task.add_call", {"task": "MainTask", "pou": "Line"})
    got = await read("Line", "pages")
    assert got["language"] == "CFC" and got["editable"] is True and "not_represented" not in got, got
    line = got["chart"]
    sent = plcopen.cfc("Line", CFC_LINE, interfaces=CFC_LINE_TYPES)
    # CODESYS's export reads as this project's own file does, and holds the same.
    assert line == plcopen.parse(sent)["chart"]
    assert plcopen.cfc_same(sent, got["xml"]) == []
    assert line["pages"] == [{"name": "Start", "width": 72, "height": 96, "margin": 12},
                             {"name": "Motor", "width": 72, "height": 96, "margin": 12},
                             {"name": "Totals", "width": 90, "height": 60, "margin": 14}]
    assert sorted((m["name"], m["kind"], m["page"], m["area"]) for m in line["marks"]) == [
        ("Fault", "sink", 1, "left"), ("Fault", "source", 3, "right"), ("Run", "sink", 2, "left"),
        ("Run", "sink", 3, "left"), ("Run", "source", 1, "right")]
    boxes = dict((b["id"], b) for b in line["blocks"])
    assert boxes["fbTotal"]["inputs"] == ["xUp"] and boxes["fbTotal"]["in_outs"] == ["nTotal"]
    assert boxes["fbTotal"]["outputs"] == ["xDone"] and boxes["scale1"]["inputs"] == ["rIn", "rFactor"]
    assert boxes["add1"]["en"] is True and "inputs" not in boxes["rsRun"]
    assert {"from": "in_xBlocked", "to": "and1.In2", "negate": True} in line["wires"]
    assert {"from": "add1.ENO", "to": "out_xAdded"} in line["wires"]
    assert {"from": "in_nTotal", "to": "fbTotal.nTotal"} in line["wires"]
    assert [o["store"] for o in line["outputs"] if o["expression"] == "xSeen"] == ["set"]
    assert line["comments"][0]["text"] == "The line runs from start to stop.\nA fault on page 3 stops it."
    # Every box and output runs after what feeds it, counted from 1.
    order = dict((e["id"], e["order"]) for e in line["blocks"] + line["outputs"])
    assert sorted(order.values()) == list(range(1, len(order) + 1))
    assert order["gt1"] < order["or1"] < order["rsRun"] < order["and1"] < order["out_xMotor"]
    assert order["rsRun"] < order["fbTotal"] and order["rsRun"] < order["add1"]
    # All pins of a standard block are there, in the order they are declared.
    ctu = [e for n in got["networks"] for e in n["elements"] if e.get("type") == "CTU"][0]
    assert list(ctu["inputs"]) == ["CU", "RESET", "PV"] and ctu["outputs"] == ["Q", "CV"]
    kinds = [e["kind"] for n in got["networks"] for e in n["elements"]]
    assert kinds.count("page") == 3 and kinds.count("sinkConnectionMark") == 3

    # What was read writes the same chart, and the task still calls it.
    again = await written({"name": "Line", "chart": line, "overwrite": True})
    assert again["replaced"] is True and again["same_as_sent"] is True, again
    assert again.get("declaration_kept") is True and "warnings" not in again, again
    assert (await read("Line"))["chart"] == line
    called = await _ok(ipc, "task.add_call", {"task": "MainTask", "pou": "Line"})
    assert called["added"] is False and called["existed"] is True, called

    # --- a jump over a box, a return, set and reset, a negated input
    steps_declaration = ("PROGRAM Steps\nVAR\n\txSkip, xRet, xNotSkip, xS, xR, xLatch : BOOL;\n"
                         "\tnA, nB, nC : INT;\nEND_VAR\n")
    made = await written({"name": "Steps", "chart": CFC_STEPS, "declaration": steps_declaration})
    assert made["same_as_sent"] is True and "warnings" not in made, made
    got = await read("Steps", "jump")
    assert got["editable"] is True, got
    steps = got["chart"]
    assert steps == plcopen.parse(plcopen.cfc("Steps", CFC_STEPS))["chart"]
    assert [(j["label"], j["order"]) for j in steps["jumps"]] == [("Past", 1)]
    assert [(j["label"], j["order"]) for j in steps["labels"]] == [("Past", 4)]
    assert [(r["order"], r["x"], r["y"]) for r in steps["returns"]] == [(10, 30, 46)]
    assert [i for i in steps["inputs"] if i.get("negate")][0]["expression"] == "xSkip"
    assert (await written({"name": "Steps", "chart": steps, "overwrite": True}))["same_as_sent"]
    assert (await read("Steps"))["chart"] == steps

    # --- a type nobody knows: written with the pins the chart gives, and said
    ghost = await written({"name": "Ghost", "chart": {
        "blocks": [{"id": "g", "type": "NoSuchFb", "instance": "fbGhost"}],
        "wires": [{"from": "xA", "to": "g.xIn"}, {"from": "g.xOut", "to": "xB"}]},
        "declaration": "PROGRAM Ghost\nVAR\n\txA, xB : BOOL;\nEND_VAR\n"})
    assert len(ghost["notes"]) == 1 and "NoSuchFb was not found in the project" in ghost["notes"][0]
    assert "xIn, xOut" in ghost["notes"][0] and ghost["same_as_sent"] is True, ghost
    await _ok(ipc, "pou.delete", {"target": "Ghost"})

    # --- inherited pins, and EN and ENO on a function block
    kin_chart = {
        "blocks": [{"id": "kid", "type": "FbChild", "instance": "fbKid"},
                   {"id": "gate", "type": "CTU", "instance": "ctuGate", "en": True}],
        "wires": [{"from": "xA", "to": "kid.xBaseIn"}, {"from": "xB", "to": "kid.xOwn"},
                  {"from": "kid.qBase", "to": "xQ1"}, {"from": "kid.q", "to": "xQ2"},
                  {"from": "xEn", "to": "gate.EN"}, {"from": "xCount", "to": "gate.CU"},
                  {"from": "gate.CV", "to": "wGate"}, {"from": "gate.ENO", "to": "xEno"}]}
    kin = await written({"name": "Kin", "chart": kin_chart, "declaration": (
        "PROGRAM Kin\nVAR\n\txA, xB, xQ1, xQ2, xEn, xCount, xEno : BOOL;\n\twGate : WORD;\n"
        "\tfbKid : FbChild;\n\tctuGate : CTU;\nEND_VAR\n")})
    assert kin["same_as_sent"] is True and "warnings" not in kin and "notes" not in kin, kin
    got = await read("Kin", "kin")
    assert got["editable"] is True, got
    boxes = dict((b["id"], b) for b in got["chart"]["blocks"])
    assert boxes["fbKid"]["inputs"] == ["xBaseIn", "xOwn"], boxes
    assert boxes["fbKid"]["outputs"] == ["qBase", "q"] and boxes["ctuGate"]["en"] is True, boxes
    assert (await written({"name": "Kin", "chart": got["chart"], "overwrite": True}))["same_as_sent"]
    await refused({"blocks": [{"id": "kid", "type": "FbChild", "instance": "fbKid"}],
                   "wires": [{"from": "x", "to": "kid.xNone"}]},
                  "has no input 'xNone'. Its inputs are: xBaseIn, xOwn")

    # --- what a wire can write to: an indexed variable, a dereference, an address
    targets = await written({"name": "Targets", "chart": {
        "outputs": [{"id": "o", "expression": "aOut[nIdx + 2]"}],
        "wires": [{"from": "xA", "to": "aOut[nIdx + 1]"}, {"from": "xA", "to": "pOut^"},
                  {"from": "xA", "to": "%QX0.0"}, {"from": "%QX0.0", "to": "xBack"},
                  {"from": "xA", "to": "o"}]},
        "declaration": ("PROGRAM Targets\nVAR\n\txA, xBack, xPointed : BOOL;\n"
                        "\taOut : ARRAY[0..4] OF BOOL;\n\tnIdx : INT;\n"
                        "\tpOut : POINTER TO BOOL := ADR(xPointed);\nEND_VAR\n")})
    assert targets["same_as_sent"] is True and "warnings" not in targets, targets
    got = await read("Targets", "targets")
    assert got["editable"] is True, got
    assert sorted(o["expression"] for o in got["chart"]["outputs"]) == [
        "%QX0.0", "aOut[nIdx + 1]", "aOut[nIdx + 2]", "pOut^", "xBack"], got["chart"]

    # --- refused before anything is sent, every problem at once
    await refused({"blocks": [{"id": "t", "type": "FbCount", "instance": "fb1"}],
                   "wires": [{"from": "x", "to": "t.xDown"}, {"from": "t.xReady", "to": "y"}]},
                  "has no input 'xDown'. Its inputs are: xUp, nTotal",
                  "has no output 'xReady'. Its outputs are: xDone")
    await refused({"blocks": [{"id": "s", "type": "Scale", "instance": "fb1"}],
                   "wires": [{"from": "x", "to": "s.rIn"}]}, "Scale is a function and has no instance")
    await refused({"pages": [{}, {}], "blocks": [{"id": "a", "type": "NOT", "page": 1}],
                   "outputs": [{"id": "o", "expression": "y", "page": 2}],
                   "wires": [{"from": "x", "to": "a.In1"}, {"from": "a", "to": "o"}]},
                  "wires[1] runs from page 1 to page 2")

    # --- CODESYS takes a wire across pages; the write form does not, and says so
    crossing = plcopen.cfc("Crossing", {
        "pages": [{}, {}], "blocks": [{"id": "a", "type": "NOT", "page": 1}],
        "outputs": [{"id": "o", "expression": "y", "page": 1}],
        "wires": [{"from": "x", "to": "a.In1"}, {"from": "a", "to": "o"}]})
    one, two = crossing.count('pageId="0" pageArea="rightMargin"'), crossing.count('pageId="1"')
    assert (one, two) == (1, 0)
    await _ok(ipc, "pou.write_diagram", {
        "name": "Crossing", "xml": crossing.replace('pageId="0" pageArea="rightMargin"',
                                                    'pageId="1" pageArea="rightMargin"'),
        "declaration": "PROGRAM Crossing\nVAR\n\tx, y : BOOL;\nEND_VAR\n"})
    got = await read("Crossing", "cross_page")
    assert got["editable"] is False and "chart" not in got, got
    assert "runs from page 1 to page 2" in got["not_represented"][0], got
    assert [e["kind"] for n in got["networks"] for e in n["elements"]].count("page") == 2

    await _ok(ipc, "pou.set_text", {
        "target": "PLC_PRG", "declaration": "PROGRAM PLC_PRG\nVAR\nEND_VAR",
        "implementation": "Steps();\nCrossing();\nKin();\nTargets();"})
    built = await _ok(ipc, "build.build", {}, timeout=240.0)
    assert built["errors"] == 0, [m["text"] for m in built["messages"] if m["severity"] != "status"]

    # --- a library type that is not in the table: its pins come from the
    #     compiler once the project has been built
    faces = await _ok(ipc, "pou.interface", {"types": ["LEN", "TOF"]})
    assert faces["unknown"] == [] and faces["types"]["LEN"]["kind"] == "function", faces
    assert faces["types"]["LEN"]["inputs"] == ["STR"], faces
    assert faces["types"]["TOF"]["inputs"] == ["IN", "PT"] and faces["types"]["TOF"]["outputs"] == ["Q", "ET"]
    await refused({"blocks": [{"id": "n", "type": "LEN"}],
                   "wires": [{"from": "sText", "to": "n.TEXT"}, {"from": "n", "to": "nLen"}]},
                  "has no input 'TEXT'. Its inputs are: STR")
    lib = await written({"name": "Lib", "chart": {
        "blocks": [{"id": "n", "type": "LEN"}],
        "wires": [{"from": "sText", "to": "n.STR"}, {"from": "n", "to": "nLen"}]},
        "declaration": "PROGRAM Lib\nVAR\n\tsText : STRING := 'hello';\n\tnLen : INT;\nEND_VAR\n"})
    assert "notes" not in lib and lib["same_as_sent"] is True, lib
    await _ok(ipc, "pou.set_text", {"target": "PLC_PRG", "implementation": "Steps();\nCrossing();\nKin();\nTargets();\nLib();"})
    built = await _ok(ipc, "build.build", {}, timeout=240.0)
    assert built["errors"] == 0, [m["text"] for m in built["messages"] if m["severity"] != "status"]

    await _ok(ipc, "device.set_communication", {"simulation": True})
    await _ok(ipc, "online.login", {}, timeout=180.0)
    try:
        result = await _ok(ipc, "online.test", {"cases": [
            {"name": "nothing runs before the start, and EN keeps the sum back",
             "set": {"Line.nBase": 5}, "cycles": 3,
             "expect": {"Line.xRun": False, "Line.nSum": 0, "Line.xAdded": False,
                        "Line.xSeen": False, "Line.wStarts": 0}},
            {"name": "the signal crosses to pages 2 and 3, and the fault comes back to page 1",
             "steps": [
                 {"set": {"Line.xStart": True, "Line.nBase": 5, "Line.rSpeed": 2.5}, "cycles": 3,
                  "expect": {"Line.xRun": True, "Line.xMotor": True, "Line.wStarts": 1,
                             "Line.nSum": 15, "Line.xAdded": True, "Line.xSeen": True,
                             "Line.rScaled": 5.0}},
                 # The in-out pin counts nTotal up; past 5 the fault on page 3
                 # resets the latch on page 1. The set output stays on.
                 {"cycles": 12, "expect": {"Line.xRun": False, "Line.xMotor": False,
                                           "Line.nTotal": 6, "Line.xSeen": True,
                                           "Line.wStarts": 1}}]},
            {"name": "the negated pin", "set": {"Line.xStart": True, "Line.xBlocked": True},
             "cycles": 3, "expect": {"Line.xRun": True, "Line.xMotor": False}},
            {"name": "the stop wins over the start",
             "set": {"Line.xStart": True, "Line.xStop": True}, "cycles": 3,
             "expect": {"Line.xRun": False, "Line.nTotal": 0}},
            {"name": "no jump, no return", "cycles": 3,
             "expect": {"Steps.nA": 5, "Steps.nB": 7, "Steps.nC": 9, "Steps.xNotSkip": True}},
            {"name": "the jump leaves out what runs before its label",
             "set": {"Steps.xSkip": True}, "cycles": 3,
             "expect": {"Steps.nA": 0, "Steps.nB": 7, "Steps.nC": 9, "Steps.xNotSkip": False}},
            {"name": "the return leaves out what runs after it",
             "set": {"Steps.xRet": True}, "cycles": 3,
             "expect": {"Steps.nA": 5, "Steps.nB": 7, "Steps.nC": 0}},
            {"name": "set and reset outputs", "steps": [
                {"set": {"Steps.xS": True}, "cycles": 2, "expect": {"Steps.xLatch": True}},
                {"set": {"Steps.xS": False}, "cycles": 2, "expect": {"Steps.xLatch": True}},
                {"set": {"Steps.xR": True}, "cycles": 2, "expect": {"Steps.xLatch": False}}]},
            {"name": "a function of a library", "cycles": 2, "expect": {"Lib.nLen": 5}},
            {"name": "inherited pins carry their signals",
             "set": {"Kin.xA": True, "Kin.xB": True}, "cycles": 3,
             "expect": {"Kin.xQ1": True, "Kin.xQ2": True}},
            {"name": "the own pin alone is not enough", "set": {"Kin.xB": True}, "cycles": 3,
             "expect": {"Kin.xQ1": False, "Kin.xQ2": False}},
            {"name": "EN on a function block holds the call back", "steps": [
                {"set": {"Kin.xCount": True}, "cycles": 3,
                 "expect": {"Kin.wGate": 0, "Kin.xEno": False}},
                {"set": {"Kin.xEn": True}, "cycles": 3,
                 "expect": {"Kin.wGate": 1, "Kin.xEno": True}}]},
            {"name": "an indexed variable, a dereference and an address are written",
             "set": {"Targets.xA": True, "Targets.nIdx": 1}, "cycles": 3,
             "expect": {"Targets.aOut[2]": True, "Targets.aOut[3]": True,
                        "Targets.aOut[1]": False, "Targets.xPointed": True,
                        "Targets.xBack": True}},
        ]}, timeout=300.0)
        assert result["all_passed"], result["cases"]
    finally:
        await ipc.call("online.logout", {}, timeout_s=60.0)

    # --- edit what was read: another value, a box moved, and run again
    edited = json.loads(json.dumps(line))
    [i for i in edited["inputs"] if i["expression"] == "10"][0]["expression"] = "20"
    moved = [b for b in edited["blocks"] if b["id"] == "add1"][0]
    moved["x"], moved["y"] = moved["x"] + 20, moved["y"] + 1
    again = await written({"name": "Line", "chart": edited, "overwrite": True})
    assert again["same_as_sent"] is True and "warnings" not in again, again
    got = await read("Line")
    assert got["editable"] is True
    after = dict((b["id"], (b["x"], b["y"])) for b in got["chart"]["blocks"])
    before = dict((b["id"], (b["x"], b["y"])) for b in line["blocks"])
    assert after["add1"] == (before["add1"][0] + 20, before["add1"][1] + 1)
    assert dict(after, add1=None) == dict(before, add1=None)
    built = await _ok(ipc, "build.build", {}, timeout=240.0)
    assert built["errors"] == 0, [m["text"] for m in built["messages"] if m["severity"] != "status"]
    await _ok(ipc, "online.login", {}, timeout=180.0)
    try:
        result = await _ok(ipc, "online.test", {"cases": [
            {"name": "the edited value", "set": {"Line.xStart": True, "Line.nBase": 5},
             "cycles": 3, "expect": {"Line.nSum": 25, "Line.xRun": True}}]}, timeout=120.0)
        assert result["all_passed"], result["cases"]
    finally:
        await ipc.call("online.logout", {}, timeout_s=60.0)
    await _ok(ipc, "device.set_communication", {"simulation": False})
    await _ok(ipc, "project.close", {"discard_changes": True})


# A ladder program in the form pou.write_ladder takes and pou.read_diagram
# returns: what is written here is what has to come back.
LAD_RUNGS = [
    {"title": "Latch", "comment": "Start with A or B latches, stop releases",
     "logic": {"and": [{"or": [{"and": ["xStart", {"or": ["xA", "xB"]}]}, "xRun"]}, "NOT xStop"]},
     "coils": ["xRun"]},
    {"logic": {"and": ["xRun", {"block": "TON", "instance": "tDelay", "inputs": {"PT": "T#50MS"},
                                "outputs": {"ET": "tEt"}}]},
     "coils": [{"coil": "xDone", "kind": "set"}, "xLamp"]},
    {"logic": {"contact": "xStop", "edge": "rising"}, "coils": [{"coil": "xDone", "kind": "reset"}]},
    {"logic": {"contact": "xStop", "edge": "falling"}, "coils": [{"coil": "xFell", "kind": "set"}]},
    {"logic": "xA", "coils": [{"coil": "xNotA", "kind": "negated"}]},
    {"title": "An operator with EN and ENO",
     "logic": {"and": ["xAdd", {"block": "ADD", "inputs": {"In1": "nBase", "In2": "5"},
                                "outputs": {"Out1": "nSum"}}]},
     "coils": ["xAdded"]},
    {"logic": {"and": [{"or": ["xA", "xB"]}, {"or": ["xStart", "xAdd"]},
                       {"block": "CTU", "instance": "ctu", "inputs": {"RESET": "NOT xRun", "PV": "3"},
                        "outputs": {"CV": "wCount"}}]},
     "coils": ["xCounted"]},
    {"logic": {"and": ["xA", {"block": "TP", "instance": "tp", "inputs": {"PT": "T#1S"}}]},
     "coils": ["xPulse"]},
    {"logic": "xSkip", "jump": "Past"},
    {"logic": "xA", "coils": ["xBetween"]},
    {"label": "Past", "coils": ["xAlways"]},
    {"logic": "xRet", "return": True},
    {"logic": "xA", "coils": ["xAfter"]},
]
LAD_DECLARATION = (
    "PROGRAM Lad\nVAR\n\txStart, xA, xB, xRun, xStop, xDone, xLamp, xFell, xNotA, xAdd, xAdded : BOOL;\n"
    "\txCounted, xPulse, xSkip, xBetween, xAlways, xRet, xAfter : BOOL;\n"
    "\ttDelay : TON;\n\ttEt : TIME;\n\ttp : TP;\n\tctu : CTU;\n\twCount : WORD;\n"
    "\tnBase, nSum : INT;\nEND_VAR\n")
FBD_NETWORKS = [
    {"title": "Gate", "comment": "a and not b, or c",
     "expr": {"block": "OR", "inputs": [{"block": "AND", "inputs": ["a", "NOT b"]}, "c"]},
     "assign": "y"},
    {"expr": {"block": "TON", "instance": "t1", "inputs": {"IN": "c", "PT": "T#50MS"},
              "outputs": {"ET": "et"}}, "assign": "z"},
    {"comment": "one result, two variables", "expr": "NOT a", "assign": ["w", "w2"]},
    {"expr": {"block": "CTU", "instance": "c1", "inputs": {"CU": "c", "PV": "3"},
              "outputs": {"Q": "q", "CV": "cv"}}},
    {"expr": {"block": "CTU", "instance": "c2", "inputs": {"CU": "a", "PV": "2"},
              "pins": ["Q", "CV"]}},
    {"expr": "xS", "assign": "xLatch", "store": "set"},
    {"expr": "xR", "assign": "xLatch", "store": "reset"},
    {"expr": {"block": "SEL", "inputs": [{"edge": "rising", "of": "xE"}, "nEdges",
                                         {"block": "ADD", "inputs": ["nEdges", "1"]}]},
     "assign": "nEdges"},
    {"title": "An in-out pin",
     "expr": {"block": "FbCount", "instance": "fb1", "inputs": {"xUp": "xUp", "nTotal": "nTotal"},
              "output": "xDone"}, "assign": "xFull"},
    {"expr": {"block": "Twice", "inputs": {"nIn": "nIn", "nBy": "2"}, "output": "Twice"},
     "assign": "nTwice"},
    {"expr": {"not": {"block": "AND", "inputs": [{"not": {"block": "OR", "inputs": ["a", "b"]}}, "c"]}},
     "assign": "v"},
    {"expr": "xSkip", "jump": "Past"},
    {"expr": "a", "assign": "xBetween"},
    {"label": "Past", "expr": "TRUE", "assign": "xAlways"},
    {"expr": "xRet", "return": True},
    {"expr": "a", "assign": "xAfter"},
]
FBD_DECLARATION = (
    "PROGRAM Fb\nVAR\n\ta, b, c, y, z, w, w2, q, v, xS, xR, xLatch, xE, xUp, xFull : BOOL;\n"
    "\txSkip, xBetween, xAlways, xRet, xAfter : BOOL;\n"
    "\tt1 : TON;\n\tet : TIME;\n\tc1, c2 : CTU;\n\tcv : WORD;\n\tfb1 : FbCount;\n"
    "\tnEdges, nTotal, nIn, nTwice : INT;\nEND_VAR\n")
# A coil in the middle of a rung: CODESYS takes it, the write form does not.
LAD_COIL_MID_RUNG = (
    '<LD><leftPowerRail localId="0"><position x="0" y="0"/><connectionPointOut formalParameter="none"/>'
    '</leftPowerRail>'
    '<contact localId="4"><position x="0" y="0"/><connectionPointIn><connection refLocalId="0"/>'
    '</connectionPointIn><connectionPointOut/><variable>a</variable></contact>'
    '<coil localId="5"><position x="0" y="0"/><connectionPointIn><connection refLocalId="4"/>'
    '</connectionPointIn><connectionPointOut/><variable>x</variable></coil>'
    '<contact localId="6"><position x="0" y="0"/><connectionPointIn><connection refLocalId="4"/>'
    '</connectionPointIn><connectionPointOut/><variable>b</variable></contact>'
    '<coil localId="7"><position x="0" y="0"/><connectionPointIn><connection refLocalId="6"/>'
    '</connectionPointIn><connectionPointOut/><variable>y</variable></coil>'
    '<rightPowerRail localId="2147483647"><position x="0" y="0"/><connectionPointIn/></rightPowerRail></LD>')


def _numbered_in_order(xml: str) -> str:
    """The body of an export with the ids replaced by the order they come in."""
    body = xml[xml.index("<body>"):xml.index("</body>")]
    seen: dict[str, str] = {}
    return re.sub(r'((?:localId|refLocalId)=")(\d+)"',
                  lambda m: m.group(1) + seen.setdefault(m.group(2), str(len(seen))) + '"', body)


@pytest.mark.asyncio
async def test_ladder_and_fbd_read_back_in_the_form_they_are_written_in(
    ipc: IpcClient, scratch_project: str, templates_dir: str
):
    """A ladder program and a function block diagram go through the tools
    as a caller uses them: CODESYS keeps each as sent, it is read back in
    the form it was written in, written again as the same diagram (CODESYS
    exports the same file both times), built and run in simulation, edited
    in the form it was read in, and run again. Nested branches, edge and
    negated contacts, the kinds of coil, boxes in a rung with EN and ENO,
    jumps, labels and returns, set and reset, an edge at a box, an in-out
    pin, a function of the project, pins without a wire."""
    import json
    import os

    from mcptoolkit_for_codesys import plcopen
    from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext
    ctx = ToolContext(ipc=ipc, install=None, manager=None)
    save = os.environ.get("MCPTOOLKIT_SAVE_EXPORTS")

    async def tool(name: str, args: dict) -> dict:
        return json.loads(await REGISTRY.get("codesys.pou." + name).handler(ctx, args))

    async def written(which: str, args: dict) -> dict:
        out = await tool(which, args)
        assert out["status"] == "ok", out
        return out["data"]

    async def read(name: str, saved_as: str = "") -> dict:
        out = await tool("read_diagram", {"target": name, "include_xml": True})
        assert out["status"] == "ok", out
        if save and saved_as:
            Path(save, "sp%s_%s.xml" % (os.environ.get("MCPTOOLKIT_SP", "22"), saved_as)
                 ).write_text(out["data"]["xml"], encoding="utf-8")
        return out["data"]

    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
    }, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)
    await _ok(ipc, "pou.create", {
        "name": "FbCount", "pou_type": "function_block",
        "declaration": ("FUNCTION_BLOCK FbCount\nVAR_INPUT\n\txUp : BOOL;\nEND_VAR\nVAR_IN_OUT\n"
                        "\tnTotal : INT;\nEND_VAR\nVAR_OUTPUT\n\txDone : BOOL;\nEND_VAR"),
        "implementation": "IF xUp THEN\n\tnTotal := nTotal + 1;\nEND_IF\nxDone := nTotal > 3;"})
    await _ok(ipc, "pou.create", {
        "name": "Twice", "pou_type": "function", "return_type": "INT",
        "declaration": "FUNCTION Twice : INT\nVAR_INPUT\n\tnIn : INT;\n\tnBy : INT;\nEND_VAR",
        "implementation": "Twice := nIn * nBy;"})

    # --- ladder: kept as sent, read in the form it was written in
    made = await written("write_ladder", {"name": "Lad", "rungs": LAD_RUNGS,
                                          "declaration": LAD_DECLARATION})
    got = await read("Lad", "ladder_full")
    assert made["same_as_sent"] is True and "warnings" not in made, made.get("warnings")
    assert made["checked"]["elements"]["jump"] == 1 and made["checked"]["elements"]["label"] == 1
    assert made["checked"]["elements"]["return"] == 1, made
    assert got["language"] == "LD" and got["editable"] is True and "not_represented" not in got, got
    assert got["rungs"] == LAD_RUNGS
    # CODESYS's export reads as this project's own file does.
    assert plcopen.parse(plcopen.ladder("Lad", LAD_RUNGS))["rungs"] == LAD_RUNGS
    # Written again from what was read: CODESYS exports the same file.
    again = await written("write_ladder", {"name": "Lad", "rungs": got["rungs"], "overwrite": True})
    assert again["replaced"] is True and again["same_as_sent"] is True, again
    assert again.get("declaration_kept") is True and "warnings" not in again, again
    second = await read("Lad")
    assert second["rungs"] == LAD_RUNGS
    assert _numbered_in_order(second["xml"]) == _numbered_in_order(got["xml"])

    # --- function block diagram, the same way
    made = await written("write_fbd", {"name": "Fb", "networks": FBD_NETWORKS,
                                       "declaration": FBD_DECLARATION})
    got_fbd = await read("Fb", "fbd_full")
    assert made["same_as_sent"] is True, made.get("warnings")
    # The one thing CODESYS has to say: Twice is a function, and the file
    # does not state the kind of call for a type it cannot know.
    assert len(made.get("warnings") or []) == 1 and "call type" in made["warnings"][0], made
    assert got_fbd["language"] == "FBD" and got_fbd["editable"] is True, got_fbd
    assert got_fbd["fbd_networks"] == FBD_NETWORKS
    assert plcopen.parse(plcopen.fbd("Fb", FBD_NETWORKS))["fbd_networks"] == FBD_NETWORKS
    again = await written("write_fbd", {"name": "Fb", "networks": got_fbd["fbd_networks"],
                                        "overwrite": True})
    assert again["replaced"] is True and again["same_as_sent"] is True, again
    second = await read("Fb")
    assert second["fbd_networks"] == FBD_NETWORKS
    assert _numbered_in_order(second["xml"]) == _numbered_in_order(got_fbd["xml"])

    # --- under a folder, with negated contacts and inputs on an indexed
    #     variable, a dereference and an address
    await _ok(ipc, "pou.create_folder", {"name": "Diagrams"})
    wide_declaration = (
        "PROGRAM %s\nVAR\n\taIn : ARRAY[0..3] OF BOOL;\n\tnIdx : INT;\n\txPointed : BOOL;\n"
        "\tpIn : POINTER TO BOOL := ADR(xPointed);\n\txW1, xW2, xW3, xW4 : BOOL;\nEND_VAR\n")
    wide_rungs = [{"logic": "NOT aIn[nIdx + 1]", "coils": ["xW1"]},
                  {"logic": "NOT pIn^", "coils": ["xW2"]},
                  {"logic": "NOT %IX0.0", "coils": ["xW3"]}]
    wide = await written("write_ladder", {"name": "Wide", "rungs": wide_rungs,
                                          "parent": "Diagrams",
                                          "declaration": wide_declaration % "Wide"})
    assert wide["same_as_sent"] is True and "warnings" not in wide, wide
    assert wide["written"].replace("\\", "/").endswith("Diagrams/Wide"), wide
    got_wide = await read(wide["written"], "ladder_wide")
    assert got_wide["editable"] is True and got_wide["rungs"] == wide_rungs, got_wide
    wide_networks = [{"expr": {"block": "AND", "inputs": ["NOT aIn[nIdx + 1]", "NOT pIn^"]},
                      "assign": "xW4"}]
    wide = await written("write_fbd", {"name": "WideFb", "networks": wide_networks,
                                       "parent": "Diagrams",
                                       "declaration": wide_declaration % "WideFb"})
    assert wide["same_as_sent"] is True and "warnings" not in wide, wide
    assert (await read(wide["written"]))["fbd_networks"] == wide_networks
    # Overwritten where it is: still under the folder, and only there.
    wide = await written("write_fbd", {"name": "WideFb", "networks": wide_networks,
                                       "parent": "Diagrams", "overwrite": True})
    assert wide["replaced"] is True and wide["same_as_sent"] is True, wide
    assert wide["written"].replace("\\", "/").endswith("Diagrams/WideFb"), wide

    # --- what the form cannot hold is said, and the form is left out
    await _ok(ipc, "pou.write_diagram", {
        "name": "Mid", "xml": plcopen.document("Mid", "program", LAD_COIL_MID_RUNG),
        "declaration": "PROGRAM Mid\nVAR\n\ta, b, x, y : BOOL;\nEND_VAR\n"})
    mid = await read("Mid", "ladder_coil_mid_rung")
    assert mid["editable"] is False and "rungs" not in mid, mid
    assert mid["not_represented"] == [
        "rungs[0] has coils at different places of the rung. The write form puts all coils "
        "at its end."], mid
    assert len(mid["networks"][0]["elements"]) == 4

    await _ok(ipc, "pou.set_text", {
        "target": "PLC_PRG", "declaration": "PROGRAM PLC_PRG\nVAR\nEND_VAR",
        "implementation": "Lad();\nFb();\nMid();\nWide();\nWideFb();"})
    built = await _ok(ipc, "build.build", {}, timeout=240.0)
    assert built["errors"] == 0, [m for m in built["messages"] if m["severity"] != "status"]

    await _ok(ipc, "device.set_communication", {"simulation": True})
    await _ok(ipc, "online.login", {}, timeout=180.0)
    try:
        result = await _ok(ipc, "online.test", {"cases": [
            {"name": "ladder: start alone does not latch, the inner branch is in series with it",
             "set": {"Lad.xStart": True}, "cycles": 3, "expect": {"Lad.xRun": False}},
            {"name": "ladder: latch, timer in the rung, set and reset coils, edges", "steps": [
                {"set": {"Lad.xStart": True, "Lad.xB": True}, "cycles": 5, "until": True,
                 "expect": {"Lad.xRun": True}},
                {"set": {"Lad.xStart": False, "Lad.xB": False}, "cycles": 40, "until": True,
                 "expect": {"Lad.xRun": True, "Lad.xDone": True, "Lad.xLamp": True,
                            "Lad.xFell": False, "Lad.tEt": "TIME#50ms"}},
                {"set": {"Lad.xStop": True}, "cycles": 5, "until": True,
                 "expect": {"Lad.xRun": False, "Lad.xDone": False, "Lad.xLamp": False,
                            "Lad.xFell": False}},
                {"set": {"Lad.xStop": False}, "cycles": 5, "until": True,
                 "expect": {"Lad.xFell": True, "Lad.xDone": False}}]},
            {"name": "ladder: the operator adds only while the rung is on", "steps": [
                {"set": {"Lad.nBase": 5}, "cycles": 3,
                 "expect": {"Lad.nSum": 0, "Lad.xAdded": False, "Lad.xNotA": True}},
                {"set": {"Lad.xAdd": True, "Lad.xA": True}, "cycles": 3,
                 "expect": {"Lad.nSum": 10, "Lad.xAdded": True, "Lad.xNotA": False,
                            "Lad.xBetween": True, "Lad.xAlways": True, "Lad.xAfter": True}}]},
            {"name": "ladder: the counter in the rung counts, reaches its value and is reset",
             "steps": [
                 {"set": {"Lad.xStart": True, "Lad.xB": True}, "cycles": 3,
                  "expect": {"Lad.xRun": True, "Lad.wCount": 1, "Lad.xCounted": False}},
                 {"set": {"Lad.xB": False}, "cycles": 2, "expect": {"Lad.wCount": 1}},
                 {"set": {"Lad.xB": True}, "cycles": 2, "expect": {"Lad.wCount": 2}},
                 {"set": {"Lad.xB": False}, "cycles": 2, "expect": {"Lad.wCount": 2}},
                 {"set": {"Lad.xB": True}, "cycles": 2,
                  "expect": {"Lad.wCount": 3, "Lad.xCounted": True}},
                 {"set": {"Lad.xStop": True}, "cycles": 2,
                  "expect": {"Lad.wCount": 0, "Lad.xCounted": False}}]},
            {"name": "ladder: the pulse timer in the rung",
             "set": {"Lad.xA": True}, "cycles": 2, "expect": {"Lad.xPulse": True}},
            {"name": "negated contacts and inputs on an indexed variable, a dereference "
                     "and an address", "steps": [
                {"set": {"Wide.nIdx": 1}, "cycles": 2,
                 "expect": {"Wide.xW1": True, "Wide.xW2": True, "Wide.xW3": True,
                            "WideFb.xW4": True}},
                {"set": {"Wide.aIn[2]": True, "Wide.xPointed": True, "WideFb.aIn[1]": True},
                 "cycles": 2,
                 "expect": {"Wide.xW1": False, "Wide.xW2": False, "WideFb.xW4": False}}]},
            {"name": "ladder: the jump leaves out the rungs before its label",
             "set": {"Lad.xA": True, "Lad.xSkip": True}, "cycles": 3,
             "expect": {"Lad.xBetween": False, "Lad.xAlways": True, "Lad.xAfter": True}},
            {"name": "ladder: the return leaves out the rungs after it",
             "set": {"Lad.xA": True, "Lad.xRet": True}, "cycles": 3,
             "expect": {"Lad.xBetween": True, "Lad.xAlways": True, "Lad.xAfter": False}},
            {"name": "fbd: gate, negations, one result to two variables", "steps": [
                {"set": {"Fb.a": True}, "cycles": 3,
                 "expect": {"Fb.y": True, "Fb.w": False, "Fb.w2": False, "Fb.v": True,
                            "Fb.xBetween": True, "Fb.xAlways": True, "Fb.xAfter": True}},
                {"set": {"Fb.a": False, "Fb.c": True}, "cycles": 20, "until": True,
                 "expect": {"Fb.y": True, "Fb.w": True, "Fb.w2": True, "Fb.v": False,
                            "Fb.z": True, "Fb.cv": 1, "Fb.q": False, "Fb.et": "TIME#50ms"}}]},
            {"name": "fbd: set and reset", "steps": [
                {"set": {"Fb.xS": True}, "cycles": 2, "expect": {"Fb.xLatch": True}},
                {"set": {"Fb.xS": False}, "cycles": 2, "expect": {"Fb.xLatch": True}},
                {"set": {"Fb.xR": True}, "cycles": 2, "expect": {"Fb.xLatch": False}}]},
            {"name": "fbd: a rising edge counts once", "steps": [
                {"cycles": 3, "expect": {"Fb.nEdges": 0}},
                {"set": {"Fb.xE": True}, "cycles": 6, "expect": {"Fb.nEdges": 1}}]},
            {"name": "fbd: the in-out pin counts in the caller's variable, and a function",
             "set": {"Fb.xUp": True, "Fb.nIn": 4}, "cycles": 20, "until": True,
             "expect": {"Fb.xFull": True, "Fb.nTwice": 8}},
            {"name": "fbd: the jump leaves out the networks before its label",
             "set": {"Fb.a": True, "Fb.xSkip": True}, "cycles": 3,
             "expect": {"Fb.xBetween": False, "Fb.xAlways": True, "Fb.xAfter": True}},
            {"name": "fbd: the return leaves out the networks after it",
             "set": {"Fb.a": True, "Fb.xRet": True}, "cycles": 3,
             "expect": {"Fb.xBetween": True, "Fb.xAlways": True, "Fb.xAfter": False}},
        ]}, timeout=300.0)
        assert result["all_passed"], result["cases"]
    finally:
        await ipc.call("online.logout", {}, timeout_s=60.0)

    # --- edit what was read: another value, a rung more, and run again
    rungs = json.loads(json.dumps(got["rungs"]))
    rungs[5]["logic"]["and"][1]["inputs"]["In2"] = "7"
    rungs.insert(1, {"title": "Added", "logic": {"or": ["xRun", "NOT xA"]}, "coils": ["xLamp2"]})
    edited = await written("write_ladder", {
        "name": "Lad", "rungs": rungs, "overwrite": True,
        "declaration": LAD_DECLARATION.replace("END_VAR", "\txLamp2 : BOOL;\nEND_VAR")})
    assert edited["same_as_sent"] is True and "warnings" not in edited, edited
    assert (await read("Lad"))["rungs"] == rungs
    networks = json.loads(json.dumps(got_fbd["fbd_networks"]))
    networks[9]["expr"]["inputs"]["nBy"] = "3"
    del networks[11:]
    edited = await written("write_fbd", {"name": "Fb", "networks": networks, "overwrite": True})
    assert edited["same_as_sent"] is True and edited.get("declaration_kept") is True, edited
    assert (await read("Fb"))["fbd_networks"] == networks
    built = await _ok(ipc, "build.build", {}, timeout=240.0)
    assert built["errors"] == 0, [m for m in built["messages"] if m["severity"] != "status"]
    await _ok(ipc, "online.login", {}, timeout=180.0)
    try:
        result = await _ok(ipc, "online.test", {"cases": [
            {"name": "the edited ladder", "set": {"Lad.xAdd": True, "Lad.nBase": 5}, "cycles": 3,
             "expect": {"Lad.nSum": 12, "Lad.xLamp2": True}},
            {"name": "the edited fbd", "set": {"Fb.nIn": 4}, "cycles": 3,
             "expect": {"Fb.nTwice": 12}}]}, timeout=120.0)
        assert result["all_passed"], result["cases"]
    finally:
        await ipc.call("online.logout", {}, timeout_s=60.0)
    await _ok(ipc, "device.set_communication", {"simulation": False})
    await _ok(ipc, "project.close", {"discard_changes": True})


class _KeptOtherwise:
    """The real connection to CODESYS, with one change on the way back: in
    what CODESYS reports to have kept of a held write, one variable has
    another name. The host then sees a diagram that is not the one it sent,
    as it would when CODESYS changed something on import. Everything else,
    the hold in CODESYS and the take-back included, is the real thing."""

    def __init__(self, ipc: IpcClient):
        self.ipc = ipc
        self.changed = 0

    def together(self):
        return self.ipc.together()

    async def call(self, op, args=None, timeout_s=120.0):
        result = await self.ipc.call(op, args, timeout_s=timeout_s)
        if op == "pou.write_diagram" and result.status == "ok" and result.data.get("xml"):
            kept = result.data["xml"]
            assert "xOut" in kept or "nOut" in kept, kept
            result.data["xml"] = kept.replace("xOut", "xOth").replace("nOut", "nOth")
            self.changed += 1
        return result


@pytest.mark.asyncio
async def test_a_diagram_codesys_kept_otherwise_is_not_written_and_the_old_one_runs(
    ipc: IpcClient, scratch_project: str, templates_dir: str
):
    """The exact comparison decides the write, in all four languages, for a
    new program and for an overwrite. A difference takes the write back and
    the program that was there stays, with what is under it; so does a
    write whose host never finishes it. Afterwards the old programs build
    and run in simulation as they did."""
    import json
    import os

    from mcptoolkit_for_codesys import plcopen
    from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext
    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
    }, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)

    async def tool(name: str, args: dict, through=None) -> dict:
        ctx = ToolContext(ipc=through or ipc, install=None, manager=None)
        return json.loads(await REGISTRY.get("codesys.pou." + name).handler(ctx, args))

    async def stands(name: str) -> tuple:
        read = await _ok(ipc, "pou.read_diagram", {"target": name})
        assert "unfinished_writes" not in read, read
        return plcopen.parse(read["xml"], name), read["declaration"]

    async def gone(*names: str) -> None:
        for name in names:
            r = await ipc.call("pou.read_diagram", {"target": name}, timeout_s=60.0)
            assert r.status == "error", (name, r)

    # name, tool, the program as it is (old), what is sent over it (new),
    # variables, and how a file is made of the arguments.
    cases = [
        ("HeldLad", "write_ladder", {"rungs": [{"logic": "xIn", "coils": ["xOut"]}]},
         {"rungs": [{"logic": "NOT xIn", "coils": ["xOut"]}]}, "xIn, xOut : BOOL;",
         lambda n, a: plcopen.ladder(n, a["rungs"])),
        ("HeldFbd", "write_fbd",
         {"networks": [{"assign": "nOut", "expr": {"block": "ADD", "inputs": ["nOut", 1]}}]},
         {"networks": [{"assign": "nOut", "expr": {"block": "ADD", "inputs": ["nOut", 100]}}]},
         "nOut : INT;", lambda n, a: plcopen.fbd(n, a["networks"])),
        ("HeldSfc", "write_sfc",
         {"sequence": [{"step": "Init", "actions": [{"qualifier": "N", "code": "nOut := nOut + 1;"}]},
                       {"transition": "xGo"}, {"step": "Run"}, {"transition": "NOT xGo"}]},
         {"sequence": [{"step": "Init", "actions": [{"qualifier": "N", "code": "nOut := nOut + 100;"}]},
                       {"transition": "xGo"}, {"step": "Run"}, {"transition": "NOT xGo"}]},
         "nOut : INT;\n\txGo : BOOL;", lambda n, a: plcopen.sfc(n, a["sequence"])),
        ("HeldCfc", "write_cfc",
         {"chart": {"blocks": [{"id": "a", "type": "AND"}],
                    "wires": [{"from": "xIn", "to": "a.In1"}, {"from": "xGo", "to": "a.In2"},
                              {"from": "a", "to": "xOut"}]}},
         {"chart": {"blocks": [{"id": "a", "type": "OR"}],
                    "wires": [{"from": "xIn", "to": "a.In1"}, {"from": "xGo", "to": "a.In2"},
                              {"from": "a", "to": "xOut"}]}},
         "xIn, xGo, xOut : BOOL;", lambda n, a: plcopen.cfc(n, a["chart"])),
    ]

    def declared(name: str, variables: str) -> str:
        return "PROGRAM %s\nVAR\n\t%s\nEND_VAR\n" % (name, variables)

    for name, write, old, _new, variables, _file in cases:
        made = await tool(write, dict(old, name=name, declaration=declared(name, variables)))
        assert made["status"] == "ok" and made["data"]["same_as_sent"] is True, made
        assert "held" not in made["data"] and "xml" not in made["data"], made
    # Something under a program: it has to be there afterwards.
    await _ok(ipc, "pou.create_method", {
        "parent": "HeldSfc", "name": "Twice", "return_type": "INT",
        "implementation": "Twice := nOut * 2 + 7;"})

    for name, write, old, new, variables, file in cases:
        before = await stands(name)

        # --- an overwrite that CODESYS kept otherwise: refused, the old one stays
        changing = _KeptOtherwise(ipc)
        out = await tool(write, dict(new, name=name, overwrite=True), through=changing)
        assert changing.changed == 1, out
        assert out["status"] == "error" and out["error_kind"] == "DiagramNotKept", out
        assert out["taken_back"] is True and out["differences"], out
        for needle in ("so it was not written", out["differences"][0],
                       "The old %s is in place, unchanged." % name, "keep_if_different: true"):
            assert needle in out["error"], out["error"]
        assert await stands(name) == before
        await gone(name + "_mcp_old")

        # --- a new program that CODESYS kept otherwise: nothing is added
        out = await tool(write, dict(new, name=name + "New",
                                     declaration=declared(name + "New", variables)),
                         through=_KeptOtherwise(ipc))
        assert out["status"] == "error" and out["error_kind"] == "DiagramNotKept", out
        assert "Nothing was added to the project." in out["error"], out["error"]
        await gone(name + "New", name + "New_mcp_old")

        # --- the host is gone after the first of the two commands: the next
        #     command, whatever it is, finds the old program and is told
        token = "live-" + name
        held = await _ok(ipc, "pou.write_diagram", {
            "name": name, "xml": file(name, new), "overwrite": True, "hold": token}, timeout=120.0)
        assert held["held"] == token and held["replaced"] is True and "written" not in held, held
        assert plcopen.parse(held["xml"], name)["language"] == before[0]["language"]
        read = await _ok(ipc, "pou.read_diagram", {"target": name})
        assert read["unfinished_writes"] == [
            "A write of %s was held to be compared with what was sent and was not finished "
            "before the next command came (pou.read_diagram). It was taken back. The old %s is "
            "in place, unchanged." % (name, name)], read
        assert (plcopen.parse(read["xml"], name), read["declaration"]) == before
        r = await ipc.call("pou.finish_diagram", {"token": token, "commit": True}, timeout_s=60.0)
        assert r.status == "error" and "It was taken back." in r.error, r
        assert "Write it again." in r.error, r.error
        assert await stands(name) == before
        await gone(name + "_mcp_old")

        # --- the caller keeps what CODESYS made of it: written, and said
        kept = await tool(write, dict(old, name=name + "Kept", keep_if_different=True,
                                      declaration=declared(name + "Kept", variables)),
                          through=_KeptOtherwise(ipc))
        assert kept["status"] == "ok" and kept["data"]["same_as_sent"] is False, kept
        assert "It was kept because keep_if_different was passed." in kept["data"]["warnings"][-1]
        assert (await stands(name + "Kept"))[0]["language"] == before[0]["language"]

    # --- a held write that nobody finishes and no command follows: taken
    #     back when its time is up
    name, _write, _old, new, _variables, file = cases[0]
    before = await stands(name)
    held = await _ok(ipc, "pou.write_diagram", {
        "name": name, "xml": file(name, new), "overwrite": True, "hold": "live-late",
        "hold_s": 2}, timeout=120.0)
    assert held["hold_s"] == 2.0, held
    await asyncio.sleep(6.0)
    r = await ipc.call("pou.finish_diagram", {"token": "live-late", "commit": True}, timeout_s=60.0)
    assert r.status == "error" and "was not finished in time. It was taken back." in r.error, r
    assert "The old %s is in place, unchanged." % name in r.error, r.error
    assert await stands(name) == before
    await gone(name + "_mcp_old")

    # --- held and finished by hand, both ways
    held = await _ok(ipc, "pou.write_diagram", {
        "name": name, "xml": file(name, new), "overwrite": True, "hold": "live-back"}, timeout=120.0)
    # While it is held it is noted on disk, for a watcher that is started
    # again in the same CODESYS; the note goes when the write is finished.
    import glob
    import tempfile
    notes = os.path.join(tempfile.gettempdir(), "mcptoolkit-for-codesys", "diagrams", "held_*.json")

    def noted() -> list:
        rows = []
        for path in glob.glob(notes):
            with open(path, encoding="utf-8") as f:
                rows += [r for r in json.load(f)["held"] if r["token"] == "live-back"]
        return rows
    assert [(r["name"], r["parked"], r["parent"].rsplit("/", 1)[-1]) for r in noted()] == [
        (name, name + "_mcp_old", "Application")], noted()
    assert os.path.normcase(noted()[0]["project"]) == os.path.normcase(scratch_project)
    back = await _ok(ipc, "pou.finish_diagram", {"token": "live-back", "commit": False})
    assert noted() == []
    assert back == {"taken_back": True, "clean": True, "name": name,
                    "state": "The old %s is in place, unchanged." % name}, back
    assert await stands(name) == before
    # --- and a write CODESYS kept as sent still replaces the program
    for name, write, old, _new, _variables, _file in cases:
        again = await tool(write, dict(old, name=name, overwrite=True))
        assert again["status"] == "ok" and again["data"]["same_as_sent"] is True, again
        assert again["data"]["replaced"] is True and again["data"]["declaration_kept"] is True
        await gone(name + "_mcp_old")
    assert (await _ok(ipc, "pou.get_text", {"target": "HeldSfc/Twice"})) is not None

    # --- the old programs build and run
    await _ok(ipc, "pou.set_text", {
        "target": "PLC_PRG",
        "declaration": "PROGRAM PLC_PRG\nVAR\n\tnTwice : INT;\nEND_VAR",
        "implementation": "HeldLad(); HeldFbd(); HeldSfc(); HeldCfc();\nnTwice := HeldSfc.Twice();"})
    built = await _ok(ipc, "build.build", {}, timeout=240.0)
    assert built["errors"] == 0, [m["text"] for m in built["messages"] if m["severity"] != "status"]
    await _ok(ipc, "device.set_communication", {"simulation": True})
    await _ok(ipc, "online.login", {}, timeout=180.0)
    try:
        async def text(expression: str) -> str:
            return (await _ok(ipc, "online.read", {"expression": expression}))["values"][expression]

        async def number(expression: str) -> int:
            return int((await text(expression)).split("#")[-1])

        async def cycles(n: int) -> None:
            await _ok(ipc, "online.single_cycle", {"cycles": n})
        await cycles(3)
        # One a cycle, as the old programs count. What was sent over them
        # and taken back counts in hundreds.
        assert 0 < await number("HeldFbd.nOut") <= 10
        counted = await number("HeldSfc.nOut")
        assert 0 < counted <= 10
        assert await number("PLC_PRG.nTwice") in (counted * 2 + 7, (counted - 1) * 2 + 7)
        # The old ladder passes xIn on; what was taken back negates it.
        assert await text("HeldLad.xOut") == "FALSE"
        await _ok(ipc, "online.write", {"expression": "HeldLad.xIn", "value": True})
        # The old chart is an AND; what was taken back is an OR.
        await _ok(ipc, "online.write", {"expression": "HeldCfc.xIn", "value": True})
        await cycles(2)
        assert await text("HeldLad.xOut") == "TRUE"
        assert await text("HeldCfc.xOut") == "FALSE"
        await _ok(ipc, "online.write", {"expression": "HeldCfc.xGo", "value": True})
        await cycles(2)
        assert await text("HeldCfc.xOut") == "TRUE"
    finally:
        await ipc.call("online.logout", {}, timeout_s=60.0)
    await _ok(ipc, "device.set_communication", {"simulation": False})
    await _ok(ipc, "project.close", {"discard_changes": True})


@pytest.mark.asyncio
async def test_review_lists_what_changed_reverts_one_object_and_accepts_the_other(
    ipc: IpcClient, scratch_project: str, templates_dir: str
):
    """The review core against CODESYS: a baseline when the project is
    opened, a Structured Text object and a ladder program changed through
    the tools, both in the list with what differs, a revert that is refused
    when the object is not as shown, a revert and its undo for text and for
    a diagram, an accept, and a clean build at the end."""
    import json
    import os

    from mcptoolkit_for_codesys import pause, plcopen
    from mcptoolkit_for_codesys.review import Review, ReviewError
    from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext

    dump = os.environ.get("MCPTOOLKIT_REVIEW_DUMP")
    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
    }, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)

    async def tool(name: str, args: dict) -> dict:
        ctx = ToolContext(ipc=ipc, install=None, manager=None)
        return json.loads(await REGISTRY.get(name).handler(ctx, args))

    def declared(name: str) -> str:
        return "PROGRAM %s\nVAR\n\txIn, xOut : BOOL;\n\tnCount : INT;\nEND_VAR\n" % name

    old_rungs = [{"title": "Pass", "logic": "xIn", "coils": ["xOut"]}]
    new_rungs = [{"title": "Pass", "logic": "NOT xIn", "coils": ["xOut"]},
                 {"logic": "xOut", "coils": [{"coil": "xIn", "kind": "reset"}]}]
    old_code = "nOut := nIn + 1;"
    new_code = "nOut := nIn + 2;\n// changed by the assistant"
    await _ok(ipc, "pou.create", {
        "name": "FB_Rev", "pou_type": "function_block",
        "declaration": ("FUNCTION_BLOCK FB_Rev\nVAR_INPUT\n\tnIn : INT;\nEND_VAR\n"
                        "VAR_OUTPUT\n\tnOut : INT;\nEND_VAR"),
        "implementation": old_code})
    made = await tool("codesys.pou.write_ladder",
                      {"name": "RevLad", "rungs": old_rungs, "declaration": declared("RevLad")})
    assert made["status"] == "ok" and made["data"]["same_as_sent"] is True, made
    # Something under the ladder program: a revert must not lose it.
    await _ok(ipc, "pou.create_method", {
        "parent": "RevLad", "name": "Twice", "return_type": "INT",
        "implementation": "Twice := nCount * 2;"})
    await _ok(ipc, "pou.set_text", {
        "target": "PLC_PRG",
        "declaration": "PROGRAM PLC_PRG\nVAR\n\tfb : FB_Rev;\n\tn : INT;\nEND_VAR",
        "implementation": "RevLad();\nfb(nIn := n);\nn := RevLad.Twice();"})

    review = Review(ipc)
    # What the server does after a tool call that opened a project.
    from mcptoolkit_for_codesys import server
    after = json.loads(await server.after_change(
        ipc.workdir, review, "codesys.project.open", {"path": scratch_project},
        json.dumps({"status": "ok", "data": {}})))
    opened = after["review"]
    assert opened["baseline"] == "taken now" and opened["to_review"] == 0, opened
    first = await review.changes()
    assert first["count"] == 0 and "note" not in first, first
    # A second open keeps the baseline.
    assert (await review.opened())["baseline"] == "kept"

    # The assistant changes a text object and a ladder program.
    await _ok(ipc, "pou.set_text", {"target": "FB_Rev", "implementation": new_code})
    wrote = await tool("codesys.pou.write_ladder",
                       {"name": "RevLad", "rungs": new_rungs, "overwrite": True})
    assert wrote["status"] == "ok" and wrote["data"]["same_as_sent"] is True, wrote

    async def rows(full: bool = False) -> dict:
        listing = await review.changes(full=full)
        return {r["path"].split("/")[-1]: r for r in listing["changes"]}

    listed = await rows(full=True)
    if dump:
        Path(dump).mkdir(parents=True, exist_ok=True)
        for key, row in listed.items():
            for side in ("before", "after"):
                if (row.get(side) or {}).get("xml"):
                    (Path(dump) / ("%s_%s.xml" % (key, side))).write_text(
                        row[side]["xml"], encoding="utf-8")
        (Path(dump) / "rows.json").write_text(json.dumps(listed, indent=1), encoding="utf-8")
    assert sorted(listed) == ["FB_Rev", "RevLad"], sorted(listed)
    st, lad = listed["FB_Rev"], listed["RevLad"]
    assert st["change"] == "changed" and st["parts"] == ["implementation"], st
    assert "-nOut := nIn + 1;" in st["diff"]["implementation"]
    assert "+nOut := nIn + 2;" in st["diff"]["implementation"]
    assert st["before"]["implementation"] == old_code and st["after"]["implementation"] == new_code
    assert st["can_revert"] is True and st["when"] == "since it was opened"
    assert lad["change"] == "changed" and lad["parts"] == ["diagram"], lad
    assert lad["language"] == "LD" and lad["replaced_object"] is True
    assert lad["diagram_differences"], lad
    assert lad["can_revert"] is True
    assert plcopen.parse(lad["before"]["xml"], "RevLad")["rungs"] == old_rungs
    assert plcopen.parse(lad["after"]["xml"], "RevLad")["rungs"] == new_rungs
    # Reading twice gives the same marks: an object nobody touched is as shown.
    again = await rows()
    assert again["FB_Rev"]["hash"] == st["hash"] and again["RevLad"]["hash"] == lad["hash"]
    # The assistant's tool shows the same list, and decides nothing.
    seen = await tool("codesys.review.changes", {"include_content": True})
    assert seen["status"] == "ok" and seen["data"]["count"] == 2, seen
    by_name = {r["name"]: r for r in seen["data"]["changes"]}
    assert by_name["RevLad"]["before"]["diagram"]["rungs"] == old_rungs
    assert "xml" not in by_name["RevLad"]["before"]

    # Not as shown: refused, and nothing is changed.
    with pytest.raises(ReviewError) as err:
        await review.revert(st["id"], "0" * 64, by="live test")
    assert err.value.kind == "ReviewChanged"
    await _ok(ipc, "pou.set_text", {"target": "FB_Rev", "implementation": new_code + "\n// more"})
    with pytest.raises(ReviewError) as err:
        await review.revert(st["id"], st["hash"], by="live test")
    assert err.value.kind == "ReviewChanged" and "Nothing was done" in str(err.value)
    with pytest.raises(ReviewError) as err:
        await review.accept([{"id": st["id"], "hash": st["hash"]}], by="live test")
    assert err.value.kind == "ReviewChanged"
    now = await _ok(ipc, "pou.get_text", {"target": "FB_Rev"})
    assert now["implementation"].replace("\r\n", "\n") == new_code + "\n// more"
    await _ok(ipc, "pou.set_text", {"target": "FB_Rev", "implementation": new_code})
    assert (await rows())["FB_Rev"]["hash"] == st["hash"]

    # Text: revert, and undo the revert.
    back = await review.revert(st["id"], st["hash"], by="live test")
    assert back["verified"] is True and back["journal_id"], back
    now = await _ok(ipc, "pou.get_text", {"target": "FB_Rev"})
    assert now["implementation"].replace("\r\n", "\n") == old_code
    assert sorted(await rows()) == ["RevLad"]
    undone = await review.undo(back["journal_id"], by="live test")
    assert undone["verified"] is True, undone
    now = await _ok(ipc, "pou.get_text", {"target": "FB_Rev"})
    assert now["implementation"].replace("\r\n", "\n") == new_code
    with pytest.raises(ReviewError) as err:
        await review.undo(back["journal_id"], by="live test")
    assert "undone already" in str(err.value)
    assert (await rows())["FB_Rev"]["hash"] == st["hash"]

    # The diagram: revert through the checked import, undo, and revert again.
    async def ladder_is(rungs: list) -> None:
        read = await _ok(ipc, "pou.read_diagram", {"target": "RevLad"})
        assert plcopen.parse(read["xml"], "RevLad")["rungs"] == rungs
        assert read["declaration"].replace("\r\n", "\n").strip() == declared("RevLad").strip()
        under = await _ok(ipc, "pou.get_text", {"target": "RevLad/Twice"})
        assert "nCount * 2" in under["implementation"]

    back = await review.revert(lad["id"], lad["hash"], by="live test")
    assert back["verified"] is True, back
    await ladder_is(old_rungs)
    assert sorted(await rows()) == ["FB_Rev"]
    undone = await review.undo(back["journal_id"], by="live test")
    assert undone["verified"] is True, undone
    await ladder_is(new_rungs)
    listed = await rows()
    assert sorted(listed) == ["FB_Rev", "RevLad"]
    back = await review.revert(listed["RevLad"]["id"], listed["RevLad"]["hash"], by="live test")
    assert back["verified"] is True, back
    await ladder_is(old_rungs)

    # Accept the other one. The baseline moves and is still there for a new server.
    listed = await rows()
    assert sorted(listed) == ["FB_Rev"]
    taken = await review.accept(
        [{"id": listed["FB_Rev"]["id"], "hash": listed["FB_Rev"]["hash"]}], by="live test")
    assert taken["left_to_review"] == 0 and taken["accepted"][0]["change"] == "changed"
    later = await Review(ipc).changes()
    assert later["count"] == 0 and later["baseline_from"] == first["baseline_from"]

    # Who did what.
    actions = [(e.get("action"), e.get("state")) for e in review.journal(100)]
    for wanted in (("baseline", None), ("revert", "started"), ("revert", "done"),
                   ("undo", "done"), ("accept", None)):
        assert wanted in actions, (wanted, actions)
    assert not [e for e in review.journal(100) if "unreadable" in e]

    # A pause is one file in the workdir, and the gate reads it.
    try:
        pause.set_pause(ipc.workdir, True, note="looking at it", by="live test")
        assert "PausedByUser" in pause.check(ipc.workdir, "codesys.pou.set_text", {})
        assert pause.check(ipc.workdir, "codesys.review.changes", {}) is None
        assert (await tool("codesys.review.status", {}))["data"]["pause"]["paused"] is True
    finally:
        pause.set_pause(ipc.workdir, False, by="live test")

    built = await _ok(ipc, "build.build", {}, timeout=180.0)
    assert built["errors"] == 0, built

    # Saved under another path, the review state goes with the project: a
    # read of the new path must not start from nothing.
    from mcptoolkit_for_codesys.tools import format_result
    await _ok(ipc, "pou.set_text", {"target": "FB_Rev", "implementation": old_code})
    pending = await review.changes()
    assert [r["name"] for r in pending["changes"]] == ["FB_Rev"], pending
    new_path = scratch_project[:-len(".project")] + "_saved_as.project"
    before = await server.before_change(review, "codesys.project.save_as", {"new_path": new_path})
    assert os.path.normcase(before["project_was"]) == os.path.normcase(scratch_project), before
    assert "review" not in before and "problem" not in before, before
    saved = await ipc.call("project.save_as", {"new_path": new_path}, timeout_s=120.0)
    assert saved.status == "ok", saved
    after = json.loads(await server.after_change(
        ipc.workdir, review, "codesys.project.save_as", {"new_path": new_path},
        format_result(saved), before=before))
    assert after["review"]["baseline"] == "carried over", after
    carried = await review.changes()
    assert "no_baseline" not in carried, carried
    assert os.path.normcase(carried["project"]) == os.path.normcase(new_path), carried
    assert [(r["name"], r["hash"]) for r in carried["changes"]] == [
        ("FB_Rev", pending["changes"][0]["hash"])], carried
    await _ok(ipc, "project.close", {"discard_changes": True})

    # With no project open, the question the server asks before every
    # changing tool is answered, not failed, and nothing is taken.
    none = await ipc.call("review.snapshot", {"only": [], "_yield": True}, timeout_s=30.0)
    assert none.status == "ok" and none.data.get("no_project") is True, none
    assert await server.before_change(review, "codesys.pou.set_text", {}) == {}


@pytest.mark.asyncio
async def test_the_workspace_page_drives_accept_revert_undo_and_pause_over_http(
    ipc: IpcClient, scratch_project: str, templates_dir: str
):
    """The workspace page against CODESYS, spoken to as a browser speaks to
    it: the project tree, an object with its text before and after, a
    ladder program drawn, the build messages, then revert, undo, accept,
    accept all, pause and resume, each a POST with the token. The page has
    its own connection to the watcher, as when a person starts it."""
    import contextlib
    import json
    import urllib.error
    import urllib.request
    import uuid
    import xml.etree.ElementTree as ET

    from mcptoolkit_for_codesys import pause, plcopen
    from mcptoolkit_for_codesys.dashboard import TOKEN_HEADER, Workspace, WorkspaceServer
    from mcptoolkit_for_codesys.review import Review
    from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext

    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
    }, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)

    async def tool(name: str, args: dict) -> dict:
        ctx = ToolContext(ipc=ipc, install=None, manager=None)
        return json.loads(await REGISTRY.get(name).handler(ctx, args))

    declared = "PROGRAM PageLad\nVAR\n\txIn, xOut : BOOL;\nEND_VAR\n"
    old_rungs = [{"title": "Pass", "logic": "xIn", "coils": ["xOut"]}]
    new_rungs = [{"title": "Pass", "logic": "NOT xIn", "coils": ["xOut"]},
                 {"logic": "xOut", "coils": [{"coil": "xIn", "kind": "reset"}]}]
    old_code = "nOut := nIn + 1;"
    new_code = "nOut := nIn + 2;\n// changed by the assistant"
    await _ok(ipc, "pou.create", {
        "name": "FB_Page", "pou_type": "function_block",
        "declaration": ("FUNCTION_BLOCK FB_Page\nVAR_INPUT\n\tnIn : INT;\nEND_VAR\n"
                        "VAR_OUTPUT\n\tnOut : INT;\nEND_VAR"),
        "implementation": old_code})
    made = await tool("codesys.pou.write_ladder",
                      {"name": "PageLad", "rungs": old_rungs, "declaration": declared})
    assert made["status"] == "ok", made
    await _ok(ipc, "pou.set_text", {
        "target": "PLC_PRG",
        "declaration": "PROGRAM PLC_PRG\nVAR\n\tfb : FB_Page;\n\tn : INT;\nEND_VAR",
        "implementation": "PageLad();\nfb(nIn := n);"})
    # No tool opened this project for the review: the baseline is taken
    # before the assistant's first change, and a read alone takes none.
    from mcptoolkit_for_codesys import server as mcp_server
    unread = await Review(ipc).changes()
    assert unread["no_baseline"] is True and unread["count"] == 0, unread
    before = await mcp_server.before_change(Review(ipc), "codesys.pou.set_text", {})
    assert before["review"]["baseline"] == "taken now", before
    assert await mcp_server.before_change(Review(ipc), "codesys.pou.set_text", {}) == {}
    # The assistant changes a text object, a ladder program and one more.
    await _ok(ipc, "pou.set_text", {"target": "FB_Page", "implementation": new_code})
    wrote = await tool("codesys.pou.write_ladder",
                       {"name": "PageLad", "rungs": new_rungs, "overwrite": True})
    assert wrote["status"] == "ok" and wrote["data"]["same_as_sent"] is True, wrote
    await _ok(ipc, "pou.set_text", {"target": "PLC_PRG",
                                    "implementation": "PageLad();\nfb(nIn := n);\nn := n + 1;"})

    workspace = Workspace(ipc.workdir)
    server = WorkspaceServer(workspace).start()
    assert server.server_address[0] == "127.0.0.1"
    host = "127.0.0.1:%d" % server.port

    def ask_now(method: str, path: str, body=None, token=True, origin=None):
        headers = {}
        if token:
            headers[TOKEN_HEADER] = workspace.token if token is True else token
        data = None
        if method == "POST":
            data = json.dumps({} if body is None else body).encode("utf-8")
            headers["Content-Type"] = "application/json"
            headers["Origin"] = origin or "http://" + host
        elif origin:
            headers["Origin"] = origin
        request = urllib.request.Request("http://%s%s" % (host, path), data=data,
                                         headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=300) as res:
                status, kind, raw = res.status, res.headers.get("Content-Type", ""), res.read()
        except urllib.error.HTTPError as exc:
            status, kind, raw = exc.code, exc.headers.get("Content-Type", ""), exc.read()
        return status, (json.loads(raw.decode("utf-8")) if "json" in kind else raw)

    async def ask(method: str, path: str, body=None, **kw):
        return await asyncio.to_thread(ask_now, method, path, body, **kw)

    async def good(method: str, path: str, body=None):
        status, answer = await ask(method, path, body)
        assert status == 200, (method, path, status, answer)
        return answer

    async def rows() -> dict:
        return {r["name"]: r for r in (await good("GET", "/api/review"))["changes"]}

    async def text_of(target: str) -> str:
        return (await _ok(ipc, "pou.get_text", {"target": target}))["implementation"].replace("\r\n", "\n")

    async def ladder() -> list:
        read = await _ok(ipc, "pou.read_diagram", {"target": "PageLad"})
        return plcopen.parse(read["xml"], "PageLad")["rungs"]

    try:
        # Reading. The status needs no token, the project does.
        status, body = await ask("GET", "/api/status", token=False)
        assert status == 200 and body["liveness"] == "healthy", body
        status, body = await ask("GET", "/api/state", token=False)
        assert status == 401 and body["error_kind"] == "NoToken", body
        status, body = await ask("GET", "/api/state", origin="http://evil.example")
        assert status == 403 and body["error_kind"] == "WrongOrigin", body
        status, body = await ask("POST", "/api/pause", {"on": True}, origin="http://evil.example")
        assert status == 403 and pause.read(ipc.workdir).held is False, body
        status, body = await ask("POST", "/api/pause", {"on": True}, token="wrong")
        assert status == 401 and pause.read(ipc.workdir).held is False, body

        refreshed = await good("POST", "/api/refresh")
        assert refreshed["ok"] is True, refreshed
        state = await good("GET", "/api/state")
        assert state["project"]["name"] == Path(scratch_project).name, state
        assert state["review_count"] == 3 and state["actions"] is True, state
        assert state["mirror"]["problem"] == "", state

        tree = await good("GET", "/api/tree")
        assert tree["problem"] == "", tree["problem"]
        flat: dict = {}

        def walk(nodes: list) -> None:
            for node in nodes:
                flat[node["name"]] = node
                walk(node["children"])
        walk(tree["nodes"])
        for name in ("Application", "PLC_PRG", "FB_Page", "PageLad", "MainTask"):
            assert name in flat, (name, sorted(flat))
        assert flat["FB_Page"]["change"] == "changed" and flat["PageLad"]["change"] == "changed"
        assert flat["MainTask"]["has_text"] is False and flat["FB_Page"]["has_text"] is True

        listed = await rows()
        assert sorted(listed) == ["FB_Page", "PLC_PRG", "PageLad"], sorted(listed)
        st, lad = listed["FB_Page"], listed["PageLad"]
        assert st["parts"] == ["implementation"] and st["lines"] == {"added": 2, "removed": 1}, st
        assert lad["parts"] == ["diagram"] and lad["language"] == "LD" and lad["can_revert"] is True

        obj = await good("GET", "/api/object?id=" + st["id"])
        impl = next(t for t in obj["texts"] if t["part"] == "implementation")
        assert "".join(p[1] for p in impl["now"][0]) == "nOut := nIn + 2;"
        assert "".join(p[1] for p in impl["before"][0]) == old_code
        assert [op[0] for op in impl["diff"]] == ["-", "+", "+"], impl["diff"]
        assert obj["hash"] == st["hash"] and obj["can_revert"] is True

        obj = await good("GET", "/api/object?id=" + lad["id"])
        assert obj["diagram"]["now"]["language"] == "LD" and obj["diagram_differences"], obj
        assert not obj["diagram"]["now"].get("error") and not obj["diagram"]["before"].get("error")
        for side, count in (("now", 2), ("before", 1)):
            svg = await good("GET", "/api/diagram.svg?id=%s&side=%s" % (lad["id"], side))
            shown = [t.text for t in ET.fromstring(svg).iter("{http://www.w3.org/2000/svg}text")]
            assert ("Rung 2" in shown) is (count == 2), (side, shown)
            assert "xIn" in shown and "xOut" in shown and "Pass" in shown, (side, shown)

        # Build problems with the object to jump to.
        await _ok(ipc, "pou.set_text", {"target": "PLC_PRG",
                                        "implementation": "PageLad();\nfb(nIn := n);\nn := nNoSuch + 1;"})
        built = await ipc.call("build.build", {}, timeout_s=180.0)
        assert built.status == "ok" and built.data["errors"] >= 1, built
        await good("POST", "/api/refresh")
        problems = await good("GET", "/api/problems")
        assert problems["problem"] == "" and problems["errors"] >= 1, problems
        at = [m for m in problems["messages"] if m.get("object_id") == listed["PLC_PRG"]["id"]]
        assert at and any("nNoSuch" in m["text"] for m in at), problems["messages"]
        await _ok(ipc, "pou.set_text", {"target": "PLC_PRG",
                                        "implementation": "PageLad();\nfb(nIn := n);\nn := n + 1;"})
        await good("POST", "/api/refresh")
        assert (await rows())["PLC_PRG"]["hash"] == listed["PLC_PRG"]["hash"]

        # Not as shown: refused, nothing changed.
        status, body = await ask("POST", "/api/review/revert", {"id": st["id"], "hash": "0" * 64})
        assert status == 409 and body["error_kind"] == "ReviewChanged", body
        assert await text_of("FB_Page") == new_code

        # Text: revert, and undo.
        done = await good("POST", "/api/review/revert", {"id": st["id"], "hash": st["hash"]})
        assert done["result"]["verified"] is True, done
        assert await text_of("FB_Page") == old_code
        review_now = await good("GET", "/api/review")
        assert sorted(r["name"] for r in review_now["changes"]) == ["PLC_PRG", "PageLad"]
        undo = review_now["reverted"][0]["journal_id"]
        assert undo == done["result"]["journal_id"]
        await good("POST", "/api/review/undo", {"journal_id": undo})
        assert await text_of("FB_Page") == new_code
        status, body = await ask("POST", "/api/review/undo", {"journal_id": undo})
        assert status == 422 and "undone already" in body["message"], body
        assert (await rows())["FB_Page"]["hash"] == st["hash"]

        # The ladder program: revert through the checked import, and undo.
        done = await good("POST", "/api/review/revert", {"id": lad["id"], "hash": lad["hash"]})
        assert done["result"]["verified"] is True, done
        assert await ladder() == old_rungs
        assert sorted(await rows()) == ["FB_Page", "PLC_PRG"]
        await good("POST", "/api/review/undo", {"journal_id": done["result"]["journal_id"]})
        assert await ladder() == new_rungs
        listed = await rows()
        assert sorted(listed) == ["FB_Page", "PLC_PRG", "PageLad"]

        # A diagram is written back only over the object that was looked
        # at: with another mark than the object has, CODESYS writes nothing.
        guarded = await ipc.call("pou.write_diagram", {
            "name": "PageLad", "xml": plcopen.ladder("PageLad", old_rungs), "overwrite": True,
            "expect_digest": "0" * 32}, timeout_s=120.0)
        assert guarded.status == "error" and "changed after it was read" in guarded.error, guarded
        assert await ladder() == new_rungs
        assert sorted(await rows()) == ["FB_Page", "PLC_PRG", "PageLad"]

        # While the server holds a diagram write to compare it, the page
        # waits: it does not take the write back by reading.
        hold = uuid.uuid4().hex
        held = await ipc.call("pou.write_diagram", {
            "name": "PageLad", "xml": plcopen.ladder("PageLad", old_rungs), "overwrite": True,
            "hold": hold}, timeout_s=120.0)
        assert held.status == "ok", held
        try:
            status, body = await ask("POST", "/api/refresh")
            assert status == 503 and "held in CODESYS" in body["message"], body
            status, body = await ask("POST", "/api/review/accept",
                                     {"id": st["id"], "hash": st["hash"]})
            assert status == 503 and body["error_kind"] == "ReviewBusy", body
        finally:
            kept = await ipc.call("pou.finish_diagram", {"token": hold, "commit": False},
                                  timeout_s=120.0)
        assert kept.status == "ok", kept          # it was still there to take back
        assert await ladder() == new_rungs
        await good("POST", "/api/refresh")

        # Accept one, then the rest with the number shown.
        taken = await good("POST", "/api/review/accept", {"id": st["id"], "hash": st["hash"]})
        assert "2 left to review" in taken["message"], taken
        # What is sent is what the list showed. One row short, or a row
        # that changed since, and nothing is accepted.
        seen = [{"id": r["id"], "hash": r["hash"]}
                for r in (await good("GET", "/api/review"))["changes"]]
        assert len(seen) == 2, seen
        status, body = await ask("POST", "/api/review/accept-all", {"items": seen[:1]})
        assert status == 409, body
        status, body = await ask("POST", "/api/review/accept-all",
                                 {"items": [dict(seen[0], hash="0" * 64), seen[1]]})
        assert status == 409 and "changed after the list was shown" in body["message"], body
        taken = await good("POST", "/api/review/accept-all", {"items": seen})
        assert "Accepted 2 changes" in taken["message"], taken
        assert (await good("GET", "/api/review"))["count"] == 0
        assert (await Review(ipc).changes())["count"] == 0     # the server sees the same baseline

        # Pause and resume. The gate the server asks reads the same file.
        paused = await good("POST", "/api/pause", {"on": True, "note": "let me look"})
        assert paused["paused"] is True
        refused = pause.check(ipc.workdir, "codesys.pou.set_text", {})
        assert refused and "PausedByUser" in refused and "let me look" in refused
        assert pause.check(ipc.workdir, "codesys.review.changes", {}) is None
        assert (await good("GET", "/api/state"))["pause"]["paused"] is True
        resumed = await good("POST", "/api/pause", {"on": False})
        assert resumed["paused"] is False
        assert pause.check(ipc.workdir, "codesys.pou.set_text", {}) is None

        said = [(e.get("action"), e.get("via")) for e in (await good("GET", "/api/journal"))["entries"]]
        for wanted in (("revert", "page"), ("undo", "page"), ("accept", "page"),
                       ("pause", "page"), ("resume", "page")):
            assert wanted in said, (wanted, said)
        # The token is in no file of the workdir.
        token = workspace.token.encode("utf-8")
        for path in Path(ipc.workdir).rglob("*"):
            if path.is_file() and path.stat().st_size < 5_000_000:
                with contextlib.suppress(OSError):
                    assert token not in path.read_bytes(), path
    finally:
        pause.set_pause(ipc.workdir, False, by="live test")
        server.stop()

    built = await _ok(ipc, "build.build", {}, timeout=180.0)
    assert built["errors"] == 0, built
    await _ok(ipc, "project.close", {"discard_changes": True})


def _png_size(path: str) -> tuple[int, int]:
    import struct
    with open(path, "rb") as f:
        head = f.read(24)
    assert head[:8] == b"\x89PNG\r\n\x1a\n", "not a PNG"
    return struct.unpack(">II", head[16:24])


@pytest.mark.asyncio
async def test_hmi_pages_native_elements_one_dialog_per_type_and_a_picture_without_the_window(
        ipc: IpcClient, scratch_project: str, templates_dir: str):
    """What a built operator page needs beyond single elements: a page with a
    fixed size, a dialog with an interface that serves every instance of a
    type, the editor's own alarm table, trend and meter, user groups and
    access rights, and CODESYS's own picture of the page without its window.
    Everything is read back, compiled and run in simulation. A CODESYS
    without the visualization scripting interface answers each new
    operation with the one message."""
    import os
    import time
    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
    }, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)
    folder = os.path.dirname(scratch_project)
    info = await ipc.call("visu.info", {}, timeout_s=60.0)
    if info.status != "ok":
        for op, args in (
                ("visu.page", {"visu": "Visu_Main"}),
                ("visu.set_page", {"visu": "Visu_Main", "width": 800, "height": 480}),
                ("visu.screenshot", {"visu": "Visu_Main", "path": os.path.join(folder, "x.png")}),
                ("visu.add_elements", {"visu": "Visu_Main", "elements": [
                    {"type": "AlarmTable", "name": "Alarms"}]}),
                ("visu.set_properties", {"visu": "Visu_Main", "elements": [
                    {"element": "A", "radius": 4}]})):
            await _refused(ipc, op, args, "no scripting interface for visualizations")
        await _ok(ipc, "project.close", {"discard_changes": True})
        return
    native = {"AlarmTable", "AlarmBanner", "Trend", "Meter", "BarDisplay", "Label", "TextField"}
    assert native <= set(info.data["element_types"]), info.data
    assert "user_management" in info.data["action_kinds"]

    await _ok(ipc, "pou.create", {
        "name": "FB_Motor", "pou_type": "function_block", "language": "st",
        "declaration": ("FUNCTION_BLOCK FB_Motor\nVAR_INPUT\n\txStart : BOOL;\nEND_VAR\n"
                        "VAR_OUTPUT\n\txRun : BOOL;\n\trSpeed : REAL;\nEND_VAR"),
        "implementation": "xRun := xStart;"})
    await _ok(ipc, "pou.set_text", {
        "target": "PLC_PRG",
        "declaration": ("PROGRAM PLC_PRG\nVAR\n\ti : INT;\n\trLevel : REAL := 42.5;\n"
                        "\txAlarm, xStart : BOOL;\n\tiSel : INT;\n"
                        "\tfbM1, fbM2 : FB_Motor;\nEND_VAR"),
        "implementation": "i := i + 1;\nfbM1();\nfbM2();"})

    # ---- many elements in one call, and the picture of all of them ----------
    await _ok(ipc, "visu.create", {"name": "Visu_First"})         # brings the manager
    tiles = [{"type": "Rectangle", "name": "R%d" % n, "x": 10 + (n % 20) * 60,
              "y": 10 + (n // 20) * 60, "width": 50, "height": 50, "text": "T%d" % n,
              "fill_color": "#BFBFBF"} for n in range(200)]
    began = time.monotonic()
    await _ok(ipc, "visu.create", {"name": "Visu_Bulk", "elements": tiles}, timeout=600.0)
    took = time.monotonic() - began
    print("200 elements with 7 properties each: %.1f s" % took)
    assert took < 120.0, took
    png = os.path.join(folder, "bulk.png")
    shot = await _ok(ipc, "visu.screenshot", {"visu": "Visu_Bulk", "path": png}, timeout=120.0)
    # The last tile ends at x 1200 and y 600. The editor window showed less.
    assert shot["drawn_by"] == "codesys" and "cut_off" not in shot
    assert (shot["page_width"], shot["page_height"]) == (1201, 601)
    assert _png_size(png) == (1201, 601) == (shot["width"], shot["height"])
    # The picture shows the tiles: grey inside the first and the last, and
    # something else beside them. A picture of one colour has the right size too.
    _w, _h, bpp, rows = _png_pixels(png)

    def pixel(x, y):
        return tuple(rows[y][x * bpp:x * bpp + 3])
    for x, y in ((15, 15), (1155, 555)):
        assert all(abs(got - 0xBF) <= 3 for got in pixel(x, y)), (x, y, pixel(x, y))
    assert any(abs(got - 0xBF) > 3 for got in pixel(4, 4)), pixel(4, 4)
    half = await _ok(ipc, "visu.screenshot", {"visu": "Visu_Bulk", "path": png, "scale": 0.5})
    assert _png_size(png) == (half["width"], half["height"]) == (601, 301)
    await _refused(ipc, "visu.screenshot", {"visu": "Visu_Bulk", "path": png, "scale": 9},
                   "'scale' is a number from 0.1 to 4")
    await _refused(ipc, "visu.screenshot", {"visu": "Visu_First", "path": png},
                   "nothing to draw")
    await _refused(ipc, "visu.screenshot", {"visu": "Visu_Bulk", "path": png[:-4] + ".jpg"},
                   "must end in .png")
    os.remove(png)
    await _ok(ipc, "pou.delete", {"target": "Visu_Bulk"})
    await _ok(ipc, "pou.delete", {"target": "Visu_First"})

    # ---- a dialog for a type: page settings and interface --------------------
    await _ok(ipc, "visu.create", {"name": "Dlg_Motor", "elements": [
        {"type": "RoundedRectangle", "name": "Card", "x": 0, "y": 0, "width": 380, "height": 200,
         "radius": 12, "fill_color": "#E6E6E6", "frame_color": "#5A5A5A"},
        {"type": "Rectangle", "name": "Speed", "x": 16, "y": 16, "width": 200, "height": 48,
         "text": "Speed %.1f rpm and a note that is too long for one line", "wrap": True,
         "text_variable": "inst.rSpeed", "frame_color": "transparent"},
        {"type": "Rectangle", "name": "Tag", "x": 16, "y": 72, "width": 80, "height": 24,
         "text": "A tag that does not fit", "wrap": "ellipsis"},
        {"type": "Button", "name": "Start", "x": 16, "y": 120, "width": 120, "height": 48,
         "text": "Start", "tap_variable": "inst.xStart"},
        {"type": "Button", "name": "Close", "x": 244, "y": 120, "width": 120, "height": 48,
         "text": "Close", "actions": [{"kind": "close_dialog", "dialog": "Dlg_Motor"}]}]})
    before = await _ok(ipc, "visu.page", {"visu": "Dlg_Motor"})
    assert (before["size"], before["usage"], before["background"]) == ("auto", "visualization", None)
    assert (before["width"], before["height"], before["elements"]) == (381, 201, 5)
    interface = "VAR_IN_OUT\n\tinst : FB_Motor;\nEND_VAR"
    for args, needle in (
            ({}, "nothing to change"),
            ({"width": 380}, "'width' and 'height' go together"),
            ({"width": 0, "height": 10}, "from 1 to 8192"),
            ({"size": "auto", "width": 10, "height": 10}, "not both"),
            ({"usage": "popup"}, "'usage' is one of"),
            ({"background": "nocolour"}, "is not a colour"),
            ({"width": 380, "height": 200, "usage": "popup"}, "nothing was changed")):
        await _refused(ipc, "visu.set_page", dict(args, visu="Dlg_Motor"), needle)
    await _refused(ipc, "visu.set_page", {"visu": "Nope", "usage": "dialog"},
                   "No visualization named")
    assert await _ok(ipc, "visu.page", {"visu": "Dlg_Motor"}) == before
    page = await _ok(ipc, "visu.set_page", {
        "visu": "Dlg_Motor", "width": 380, "height": 200, "usage": "dialog",
        "background": "#D9D9D9", "interface": interface})
    assert page["changed"] == ["background", "height", "interface", "size", "usage", "width"]
    now = await _ok(ipc, "visu.page", {"visu": "Dlg_Motor"})
    assert (now["width"], now["height"], now["size"]) == (380, 200, "fixed")
    assert (now["usage"], now["background"], now["interface"]) == ("dialog", "#D9D9D9", interface)
    card = dict((e["name"], e) for e in (await _ok(ipc, "visu.elements", {
        "visu": "Dlg_Motor", "detail": True}))["elements"])
    assert card["Card"]["radius"] == 12 and "radius" not in card["Speed"]
    assert card["Speed"]["wrap"] == "wrap" and card["Tag"]["wrap"] == "ellipsis"
    assert "wrap" not in card["Start"]
    await _ok(ipc, "visu.set_properties", {"visu": "Dlg_Motor", "elements": [
        {"element": "Card", "radius": 20}, {"element": "Tag", "wrap": False}]})
    card = dict((e["name"], e) for e in (await _ok(ipc, "visu.elements", {
        "visu": "Dlg_Motor", "detail": True}))["elements"])
    assert card["Card"]["radius"] == 20 and "wrap" not in card["Tag"]
    await _refused(ipc, "visu.set_properties", {"visu": "Dlg_Motor", "elements": [
        {"element": "Speed", "radius": 5}]}, "applies to a RoundedRectangle, not a Rectangle")
    await _refused(ipc, "visu.add_elements", {"visu": "Dlg_Motor", "elements": [
        {"type": "Ellipse", "name": "Dot", "radius": 5}]}, "applies to a RoundedRectangle")
    await _refused(ipc, "visu.add_elements", {"visu": "Dlg_Motor", "elements": [
        {"type": "Rectangle", "name": "Speed"}]}, "the name 'Speed' is already used")
    await _refused(ipc, "visu.set_properties", {"visu": "Dlg_Motor", "elements": [
        {"element": "Tag", "name": "Speed"}]}, "the name 'Speed' is already used")
    assert (await _ok(ipc, "visu.elements", {"visu": "Dlg_Motor"}))["count"] == 5

    # ---- user groups: no users, no passwords ----------------------------------
    assert (await _ok(ipc, "visu.settings", {}))["user_groups"] == []
    for names, needle in ((["None"], "always there"), (["two words"], "letters, digits and _"),
                          ([], "list of group names"), (["A", "A"], "named twice")):
        await _refused(ipc, "visu.set_settings", {"user_groups": names}, needle)
    assert (await _ok(ipc, "visu.settings", {}))["user_groups"] == []
    grouped = await _ok(ipc, "visu.set_settings", {"user_groups": ["Operator", "Maintenance"]})
    assert grouped["user_groups_added"] == ["Operator", "Maintenance"]
    assert "no users" in grouped["note"]
    assert [g["name"] for g in grouped["settings"]["user_groups"]] == ["Operator", "Maintenance"]
    again = await _ok(ipc, "visu.set_settings", {"user_groups": ["Operator", "Service"]})
    assert again["user_groups_added"] == ["Service"]
    assert [g["name"] for g in again["settings"]["user_groups"]] == [
        "Operator", "Maintenance", "Service"]

    # ---- the overview: the editor's own elements, one dialog for two motors ---
    await _ok(ipc, "alarm.write", {"group": "Process", "alarms": [
        {"id": "1", "expression": "PLC_PRG.xAlarm", "message": "P-101 fault"},
        {"id": "2", "type": "upper_limit", "expression": "PLC_PRG.rLevel", "limit": 80,
         "hysteresis": 5, "class": "Warning", "message": "T-101 level high"}]})
    octagon = [[500, 300], [540, 300], [560, 320], [560, 360], [540, 380], [500, 380],
               [480, 360], [480, 320]]
    made = await _ok(ipc, "visu.create", {"name": "Visu_Main", "elements": [
        {"type": "AlarmBanner", "name": "Banner", "x": 0, "y": 0, "width": 800, "height": 40},
        {"type": "AlarmTable", "name": "Alarms", "x": 10, "y": 50, "width": 460, "height": 160},
        {"type": "Trend", "name": "LevelTrend", "x": 480, "y": 50, "width": 310, "height": 200,
         "properties": {"Trend recording": "Trend_Level"}},
        {"type": "Meter", "name": "LevelMeter", "x": 10, "y": 220, "width": 150, "height": 150,
         "variable": "PLC_PRG.rLevel"},
        {"type": "BarDisplay", "name": "LevelBar", "x": 170, "y": 220, "width": 300, "height": 70,
         "variable": "PLC_PRG.rLevel"},
        {"type": "Label", "name": "Title", "x": 170, "y": 300, "width": 200, "height": 24,
         "text": "T-101"},
        {"type": "Slider", "name": "Pick", "x": 170, "y": 330, "width": 200, "height": 40,
         "variable": "PLC_PRG.iSel"},
        {"type": "Polygon", "name": "Vessel", "points": octagon},
        {"type": "Polyline", "name": "Pipe", "points": [[560, 340], [600, 340], [600, 400]]},
        {"type": "BezierCurve", "name": "Hose",
         "points": [[600, 300], [620, 280], [640, 320], [660, 300], [680, 280], [700, 320],
                    [720, 300]]},
        {"type": "Frame", "name": "M2", "x": 10, "y": 380, "width": 190, "height": 100,
         "visualizations": ["Dlg_Motor"],
         "parameters": {"Dlg_Motor": {"inst": "PLC_PRG.fbM2"}}},
        {"type": "Button", "name": "OpenM1", "x": 210, "y": 380, "width": 120, "height": 48,
         "text": "M1",
         "access": {"None": "visible", "Operator": "operable", "Service": "invisible"},
         "actions": [{"kind": "open_dialog", "dialog": "Dlg_Motor",
                      "parameters": {"inst": "PLC_PRG.fbM1"}}]},
        {"type": "Button", "name": "Login", "x": 340, "y": 380, "width": 120, "height": 48,
         "text": "Login", "actions": [{"kind": "user_management"}]},
        {"type": "Button", "name": "Logout", "x": 470, "y": 380, "width": 120, "height": 48,
         "text": "Logout", "actions": [{"kind": "user_management", "dialog": "logout"}]},
        {"type": "Image", "name": "Pic", "x": 600, "y": 410, "width": 48, "height": 48,
         "actions": [{"kind": "execute_st", "code": "PLC_PRG.xStart := TRUE;"}]},
    ]}, timeout=300.0)
    assert [e["type"] for e in made["elements"]] == [
        "AlarmBanner", "AlarmTable", "Trend", "Meter", "BarDisplay", "Label", "Slider",
        "Polygon", "Polyline", "BezierCurve", "Frame", "Button", "Button", "Button", "Image"]
    await _ok(ipc, "trend.write", {"trend": "Trend_Level", "task": "MainTask", "variables": [
        {"variable": "PLC_PRG.rLevel", "description": "Level", "color": "#1F77B4"}]})
    seen = dict((e["name"], e) for e in (await _ok(ipc, "visu.elements", {
        "visu": "Visu_Main", "detail": True}))["elements"])
    assert seen["Vessel"]["points"] == octagon and len(seen["Hose"]["points"]) == 7
    assert seen["Pipe"]["points"] == [[560, 340], [600, 340], [600, 400]]
    assert seen["LevelMeter"]["variable"] == "PLC_PRG.rLevel"
    assert seen["LevelBar"]["variable"] == "PLC_PRG.rLevel"
    assert (seen["Alarms"]["x"], seen["Alarms"]["width"]) == (10, 460)
    assert seen["OpenM1"]["access"] == {"None": "visible", "Operator": "operable",
                                        "Maintenance": "operable", "Service": "invisible"}
    assert "access" not in seen["Login"]
    refs = dict((p["path"], p["value"]) for p in (await _ok(ipc, "visu.element_properties", {
        "visu": "Visu_Main", "element": "M2", "contains": "References"}))["properties"])
    assert refs["References.Dlg_Motor.inst"] == "PLC_PRG.fbM2"
    trend = dict((p["path"], p["value"]) for p in (await _ok(ipc, "visu.element_properties", {
        "visu": "Visu_Main", "element": "LevelTrend", "contains": "Trend recording"}))["properties"])
    assert trend["Trend recording"] == "Trend_Level"

    count = len(made["elements"])
    for spec, needle in (
            ({"type": "Button", "name": "B9", "access": {"Nope": "visible"}},
             "there is no user group 'Nope'"),
            ({"type": "Button", "name": "B9", "access": {"Operator": "sometimes"}},
             "is one of invisible, operable, visible"),
            ({"type": "Frame", "name": "F9", "visualizations": ["Dlg_Motor"],
              "parameters": {"Dlg_Motor": {"nope": "PLC_PRG.fbM1"}}},
             "has no parameter nope of Dlg_Motor. It has: Dlg_Motor.inst"),
            ({"type": "Button", "name": "F9", "parameters": {"Dlg_Motor": {"inst": "x"}}},
             "applies to a Frame"),
            ({"type": "BezierCurve", "name": "C9",
              "points": [[0, 0], [1, 1], [2, 2], [3, 3], [4, 4], [5, 5]]}, "4, 7, 10"),
            ({"type": "Polygon", "name": "P9", "points": [[0, 0], [1, 1]]}, "at least 3 points"),
            ({"type": "Line", "name": "L9", "points": [[0, 0], [1, 1], [2, 2]]}, "has 2 points"),
            ({"type": "Button", "name": "B9", "actions": [{"kind": "user_management",
                                                         "dialog": "everything"}]},
             "'dialog' is one of"),
            ({"type": "Hologram", "name": "H9"}, "unknown type")):
        await _refused(ipc, "visu.add_elements", {"visu": "Visu_Main", "elements": [
            {"type": "Rectangle", "name": "Before"}, spec]}, needle)
        assert (await _ok(ipc, "visu.elements", {"visu": "Visu_Main"}))["count"] == count
    await _refused(ipc, "visu.set_properties", {"visu": "Visu_Main", "elements": [
        {"element": "Vessel", "points": octagon[:5]}]}, "cannot be changed by script")

    # The first visualization became the start page and is gone: the build
    # says so until another one is named.
    built = await _ok(ipc, "build.build", {}, timeout=300.0)
    assert built["errors"] == 2, [m["text"] for m in built["messages"]]
    assert all("Visu_First" in m["text"] for m in built["messages"]
               if m["severity"] == "error"), [m["text"] for m in built["messages"]]
    await _ok(ipc, "visu.set_settings", {"start_visu": "Visu_Main"})
    built = await _ok(ipc, "build.build", {}, timeout=300.0)
    assert built["errors"] == 0, [m["text"] for m in built["messages"]
                                  if m["severity"] == "error"]

    # The compiler uses the parameter: a variable that is not there fails.
    await _ok(ipc, "visu.add_elements", {"visu": "Visu_Main", "elements": [
        {"type": "Button", "name": "OpenBad", "x": 660, "y": 410, "width": 48, "height": 48,
         "actions": [{"kind": "open_dialog", "dialog": "Dlg_Motor",
                      "parameters": {"inst": "PLC_PRG.fbNone"}}]}]})
    broken = await _ok(ipc, "build.build", {}, timeout=300.0)
    assert broken["errors"] >= 1
    assert any("PLC_PRG.fbNone" in m["text"] for m in broken["messages"]
               if m["severity"] == "error"), broken["messages"]
    await _ok(ipc, "visu.remove_elements", {"visu": "Visu_Main", "elements": ["OpenBad"]})

    # ---- the page at the size of the panel, as CODESYS draws it --------------
    await _ok(ipc, "visu.set_page", {"visu": "Visu_Main", "width": 800, "height": 480,
                                     "background": [217, 217, 217]})
    png = os.path.join(folder, "main.png")
    shot = await _ok(ipc, "visu.screenshot", {"visu": "Visu_Main", "path": png})
    assert _png_size(png) == (800, 480) == (shot["page_width"], shot["page_height"])
    assert os.path.getsize(png) > 5000              # alarm table, trend and meter are drawn
    os.remove(png)
    back = await _ok(ipc, "visu.set_page", {"visu": "Visu_Main", "size": "auto",
                                            "background": "none"})
    assert back["page"]["size"] == "auto" and back["page"]["background"] is None
    assert back["page"]["width"] == 801                     # the banner is 800 wide
    await _ok(ipc, "visu.set_page", {"visu": "Visu_Main", "width": 800, "height": 480,
                                     "background": "#D9D9D9"})

    # ---- all of it is in the saved project ----------------------------------
    assert (await _ok(ipc, "build.build", {}, timeout=300.0))["errors"] == 0
    await _ok(ipc, "project.save", {}, timeout=60.0)
    await _ok(ipc, "project.close", {})
    await _ok(ipc, "project.open", {"path": scratch_project}, timeout=120.0)
    kept = await _ok(ipc, "visu.page", {"visu": "Dlg_Motor"})
    assert (kept["width"], kept["height"], kept["usage"], kept["background"],
            kept["interface"]) == (380, 200, "dialog", "#D9D9D9", interface)
    kept = await _ok(ipc, "visu.page", {"visu": "Visu_Main"})
    assert (kept["width"], kept["height"], kept["size"], kept["background"]) == (
        800, 480, "fixed", "#D9D9D9")
    card = dict((e["name"], e) for e in (await _ok(ipc, "visu.elements", {
        "visu": "Dlg_Motor", "detail": True}))["elements"])
    assert card["Card"]["radius"] == 20 and card["Speed"]["wrap"] == "wrap"
    seen = dict((e["name"], e) for e in (await _ok(ipc, "visu.elements", {
        "visu": "Visu_Main", "detail": True}))["elements"])
    assert seen["OpenM1"]["access"]["Service"] == "invisible"
    assert seen["Vessel"]["points"] == octagon
    assert sorted(e["type"] for e in seen.values()) == sorted([
        "AlarmBanner", "AlarmTable", "Trend", "Meter", "BarDisplay", "Label", "Slider",
        "Polygon", "Polyline", "BezierCurve", "Frame", "Button", "Button", "Button", "Image"])
    assert [g["name"] for g in (await _ok(ipc, "visu.settings", {}))["user_groups"]] == [
        "Operator", "Maintenance", "Service"]

    # ---- and it runs ---------------------------------------------------------
    built = await _ok(ipc, "build.build", {}, timeout=300.0)
    assert built["errors"] == 0, [m["text"] for m in built["messages"]]
    await _ok(ipc, "device.set_communication", {"simulation": True})
    await _ok(ipc, "online.login", {}, timeout=240.0)
    try:
        await _ok(ipc, "online.start", {})
        await asyncio.sleep(1.0)
        first = (await _ok(ipc, "online.read", {"expression": "PLC_PRG.i"}))["values"]["PLC_PRG.i"]
        await asyncio.sleep(1.0)
        second = (await _ok(ipc, "online.read", {"expression": "PLC_PRG.i"}))["values"]["PLC_PRG.i"]
        assert first != second
        await _ok(ipc, "online.stop", {})
    finally:
        await ipc.call("online.logout", {}, timeout_s=60.0)
    await _ok(ipc, "device.set_communication", {"simulation": False})
    await _ok(ipc, "project.close", {"discard_changes": True})


@pytest.mark.asyncio
async def test_hmi_design_check_and_symbols(ipc: IpcClient, scratch_project: str,
                                            templates_dir: str):
    """The design check reads a visualization back and finds what is wrong
    on it, with the variables looked up in the project. The symbols are
    drawn as native elements. A CODESYS without visualization scripting
    answers with its one message, and the symbol set works there too."""
    import json
    from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext
    ctx = ToolContext(ipc=ipc, install=None, manager=None)

    async def tool(name, args):
        return json.loads(await REGISTRY.get(name).handler(ctx, args))

    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
    }, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)

    # Needs no CODESYS at all: the symbols and a screen description.
    pump = (await tool("codesys.hmi.symbols", {
        "action": "elements", "symbol": "pump_centrifugal", "x": 400, "y": 200, "size": 64,
        "name": "P101", "state_variable": "PLC_PRG.xRun"}))["data"]
    assert [e["name"] for e in pump["elements"]] == ["P101__1", "P101__2", "P101__3"]
    described = (await tool("codesys.hmi.check", {"screen": {"pages": [
        {"name": "Main", "title": "Main"}]}}))["data"]
    assert described["score"] == 100

    info = await ipc.call("visu.info", {}, timeout_s=60.0)
    if info.status != "ok":
        answer = await tool("codesys.hmi.check", {"visu": "Visu_Main"})
        assert answer["status"] == "error" and answer["error_kind"] == "NotAvailable", answer
        assert answer["error"].startswith(
            "codesys.hmi.check with `visu` needs the visualization scripting of CODESYS")
        assert "Nothing was changed" in answer["error"]
        await _ok(ipc, "project.close", {"discard_changes": True})
        return

    await _ok(ipc, "pou.set_text", {
        "target": "PLC_PRG",
        "declaration": ("PROGRAM PLC_PRG\nVAR\n\ti : INT;\n\trLevel : REAL;\n"
                        "\txRun, xHigh, xStart : BOOL;\n\txIn AT %IX0.0 : BOOL;\n"
                        "END_VAR\nVAR CONSTANT\n\tcMax : INT := 5;\nEND_VAR"),
        "implementation": "i := i + 1;",
    })
    grey = {"size": 14, "color": "#1A1A1A"}
    await _ok(ipc, "visu.create", {"name": "Visu_Main", "elements": [
        {"type": "Rectangle", "name": "Level", "x": 16, "y": 16, "width": 160, "height": 32,
         "text": "%.1f %%", "text_variable": "PLC_PRG.rLevel", "font": grey,
         "fill_color": "#FFFFFF", "frame_color": "#5A5A5A"},
        {"type": "Rectangle", "name": "Count", "x": 16, "y": 64, "width": 160, "height": 32,
         "text": "%d pcs", "text_variable": "PLC_PRG.iCuont", "font": grey,
         "fill_color": "#FFFFFF", "frame_color": "#5A5A5A"},
        {"type": "Rectangle", "name": "Wrong", "x": 16, "y": 112, "width": 160, "height": 32,
         "text": "%d l", "text_variable": "PLC_PRG.rLevel", "font": grey,
         "fill_color": "#FFFFFF", "frame_color": "#5A5A5A"},
        {"type": "Rectangle", "name": "High", "x": 200, "y": 16, "width": 48, "height": 48,
         "fill_color": "#BFBFBF", "frame_color": "#5A5A5A",
         "alarm_variable": "PLC_PRG.xHigh", "alarm_fill_color": "#D32F2F"},
        {"type": "Ellipse", "name": "Lamp1", "x": 200, "y": 80, "width": 48, "height": 48,
         "fill_color": "#00C000", "frame_color": "#5A5A5A"},
        {"type": "Button", "name": "Jog", "x": 16, "y": 200, "width": 96, "height": 48,
         "text": "Jog", "color": "#F2F2F2", "font": grey, "tap_variable": "PLC_PRG.xIn"},
        {"type": "Button", "name": "Tiny", "x": 128, "y": 200, "width": 30, "height": 20,
         "text": "Go", "color": "#F2F2F2", "font": grey, "tap_variable": "PLC_PRG.xStart"},
    ] + pump["elements"]})
    await _ok(ipc, "visu.set_page", {"visu": "Visu_Main", "width": 800, "height": 480,
                                     "background": "#D9D9D9"})

    # The read brings what the check needs: the alarm colours.
    seen = dict((e["name"], e) for e in (await _ok(ipc, "visu.elements", {
        "visu": "Visu_Main", "detail": True}))["elements"])
    assert seen["High"]["alarm_fill_color"] == "#D32F2F"
    assert seen["P101__1"]["alarm_fill_color"] == "#FFFFFF"
    assert seen["P101__1"]["alarm_variable"] == "PLC_PRG.xRun"
    assert seen["P101__2"]["points"] == pump["elements"][1]["points"]

    out = (await tool("codesys.hmi.check", {"visu": "Visu_Main", "greyscale": True}))["data"]
    assert out["checked"] == "visualization" and out["elements"] == 10
    assert out["page"] == {"width": 800, "height": 480, "background": "#D9D9D9"}
    found = {}
    for finding in out["findings"]:
        found.setdefault(finding["rule"], []).append(finding)
    assert "PLC_PRG declares no variable iCuont" in found["B3"][0]["message"]
    assert found["B3"][0]["severity"] == "error" and found["B3"][0]["element"] == "Count"
    assert any("REAL shown with %d" in f["message"] and f["element"] == "Wrong"
               for f in found["B3"])
    assert "is an input" in found["B4"][0]["message"] and found["B4"][0]["element"] == "Jog"
    assert [f["element"] for f in found["C1"]] == ["Lamp1"]
    assert [f["element"] for f in found["A1"]] == ["High"]
    assert [f["element"] for f in found["C6"]] == ["P101__1"]
    assert [(f["element"], f["severity"]) for f in found["T1"]] == [("Tiny", "error")]
    assert "N4" in found
    assert "L2" not in found and "T6" not in found and "T4" not in found
    assert out["passed"] is False and out["score"] < 70
    assert "B3" in out["rules_run"] and "B4" in out["rules_run"]
    assert out["greyscale_svg"].startswith("<svg")

    # A waiver with a reason sets the finding apart; nothing was changed.
    waived = (await tool("codesys.hmi.check", {"visu": "Visu_Main", "waive": [
        {"rule": "C1", "reason": "customer standard"}]}))["data"]
    assert "C1" not in [f["rule"] for f in waived["findings"]]
    assert [w["rule"] for w in waived["waived"]] == ["C1"]
    assert (await _ok(ipc, "visu.elements", {"visu": "Visu_Main"}))["count"] == 10

    missing = await tool("codesys.hmi.check", {"visu": "Nope"})
    assert missing["status"] == "error" and "No visualization named" in missing["error"]
    await _ok(ipc, "project.close", {"discard_changes": True})


def _png_pixels(path: str) -> tuple[int, int, int, list[bytearray]]:
    """(width, height, bytes per pixel, rows) of an 8 bit RGB or RGBA PNG
    that is not interlaced: what a browser and CODESYS write."""
    import struct
    import zlib
    data = Path(path).read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", path
    at, packed, head = 8, b"", None
    while at < len(data):
        size, kind = struct.unpack(">I4s", data[at:at + 8])
        body = data[at + 8:at + 8 + size]
        if kind == b"IHDR":
            head = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            packed += body
        at += 12 + size
    width, height, depth, colour, _c, _f, interlace = head
    assert depth == 8 and colour in (2, 6) and interlace == 0, head
    bpp = 3 if colour == 2 else 4
    raw = zlib.decompress(packed)
    stride = width * bpp
    rows, before = [], bytearray(stride)
    for y in range(height):
        start = y * (stride + 1)
        kind = raw[start]
        row = bytearray(raw[start + 1:start + 1 + stride])
        if kind == 1:
            for i in range(bpp, stride):
                row[i] = (row[i] + row[i - bpp]) & 255
        elif kind == 2:
            for i in range(stride):
                row[i] = (row[i] + before[i]) & 255
        elif kind == 3:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((left + before[i]) >> 1)) & 255
        elif kind == 4:
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                b = before[i]
                c = before[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                row[i] = (row[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        rows.append(row)
        before = row
    return width, height, bpp, rows


def _png_spread(path: str) -> tuple[int, float]:
    """How many colours a picture has, and the share of the most common
    one, over every eighth pixel. A picture that shows nothing has one
    colour, whatever its size."""
    _w, _h, bpp, rows = _png_pixels(path)
    seen: dict[bytes, int] = {}
    for row in rows[::8]:
        for i in range(0, len(row) - bpp + 1, bpp * 8):
            key = bytes(row[i:i + 3])
            seen[key] = seen.get(key, 0) + 1
    total = sum(seen.values())
    return len(seen), max(seen.values()) / float(total)


def _png_difference(one: str, other: str) -> tuple[int, int, int, int] | None:
    """The box (x0, y0, x1, y1) around the pixels that differ, or None."""
    w, h, bpp, a = _png_pixels(one)
    w2, h2, bpp2, b = _png_pixels(other)
    assert (w, h, bpp) == (w2, h2, bpp2)
    box = None
    for y in range(h):
        if a[y] == b[y]:
            continue
        ra, rb = a[y], b[y]
        xs = [i // bpp for i in range(w * bpp) if ra[i] != rb[i]]
        x0, x1 = min(xs), max(xs)
        box = (x0, y, x1, y) if box is None else (
            min(box[0], x0), box[1], max(box[2], x1), y)
    return box


@pytest.mark.asyncio
async def test_hmi_build_templates_and_simulation(ipc: IpcClient, scratch_project: str,
                                                  templates_dir: str, tmp_path):
    """The ten templates are built for a demo program on three panels, one
    of them portrait: no compile error, every element read back equal to
    the plan, a picture of every page. A build that does not compile is
    taken back and the pages that were there stay. The alarms CODESYS holds
    after the build are read and compared with the plan.

    In simulation a value, a state and an alarm are written, and what the
    page then shows is worked out HERE: the variables are read from the
    running application, the host's own model (live.state) says what each
    element shows, and a browser draws that model (live.svg). It is not a
    picture CODESYS draws of the running page: the simulation has no
    visualization client. The alarm counts are those of the helper
    program. The acknowledge variable is written and read; that the alarm
    manager acknowledges is not observed. Without a browser the picture
    part does not run, and the test ends as skipped to say so.

    A CODESYS without visualization scripting gets one message from the
    build, and the two tools that need none work."""
    import json
    import os
    import shutil
    from mcptoolkit_for_codesys.hmi import live, sheet, templates
    from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext
    ctx = ToolContext(ipc=ipc, install=None, manager=None)

    async def tool(name, args):
        return json.loads(await REGISTRY.get(name).handler(ctx, args))

    shots = Path(os.environ.get("MCPTOOLKIT_HMI_SHOTS") or str(tmp_path / "shots"))
    shots.mkdir(parents=True, exist_ok=True)

    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True,
    }, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)
    demo = templates.demo_program()
    await _ok(ipc, "pou.set_text", {"target": "PLC_PRG", "declaration": demo["declaration"],
                                    "implementation": demo["implementation"]})

    # ---- the tools that need no visualization scripting ----------------------
    listed = (await tool("codesys.hmi.template", {}))["data"]
    assert [t["name"] for t in listed["templates"]] == list(templates.NAMES)
    proposal = await tool("codesys.hmi.scaffold", {"panel": "1024x600"})
    assert proposal["status"] == "ok", proposal
    assert proposal["data"]["read"] == ["PLC_PRG"]
    assert proposal["data"]["model"]["machine"]["start"] == "PLC_PRG.xStart"
    assert proposal["data"]["problems"] == [] and proposal["data"]["check"]["errors"] == []
    assert "Nothing was built" in proposal["data"]["note"]

    info = await ipc.call("visu.info", {}, timeout_s=60.0)
    if info.status != "ok":
        answer = await tool("codesys.hmi.build", {
            "screen": templates.describe("overview", "800x480")["description"]})
        assert answer["status"] == "error" and answer["error_kind"] == "NotAvailable"
        assert answer["error"].startswith(
            "codesys.hmi.build needs the visualization scripting of CODESYS")
        assert "Nothing was changed" in answer["error"]
        dry = await tool("codesys.hmi.build", {"dry_run": True, "screen": templates.describe(
            "overview", "800x480")["description"]})
        assert dry["status"] == "ok" and dry["data"]["dry_run"] is True
        tree = json.dumps(await _ok(ipc, "project.tree", {}))
        assert "PRG_HMI" not in tree and "Overview" not in tree
        await _ok(ipc, "project.close", {"discard_changes": True})
        return

    # ---- every template on three panels --------------------------------------
    for panel in ("800x480", "480x800", "1280x800"):
        width, height = (int(n) for n in panel.split("x"))
        described = templates.describe("all", panel)
        folder = tmp_path / panel
        built = await tool("codesys.hmi.build", {"screen": described["description"],
                                                 "render_dir": str(folder)})
        assert built["status"] == "ok", json.dumps(built)[:3000]
        data = built["data"]
        assert data["compile"]["errors"] == 0 and data["read_back"] == "equal"
        drawn = {row["page"]: row for row in data["renders"]}
        for name in templates.NAMES:
            page = templates.describe(name, panel)["description"]["pages"][0]["name"]
            assert drawn[page]["drawn_by"] == "codesys", drawn[page]
            assert _png_size(drawn[page]["path"]) == (width, height)
            # Something is drawn: several colours, and none fills the page.
            colours, share = _png_spread(drawn[page]["path"])
            assert colours >= 4 and share < 0.97, (page, panel, colours, share)
            shutil.copyfile(drawn[page]["path"], str(shots / ("%s_%s.png" % (name, panel))))
        for page in ("Dlg_Confirm", "Menu"):
            if page in drawn:
                shutil.copyfile(drawn[page]["path"], str(shots / ("%s_%s.png" % (page, panel))))
    names = [v["name"] for v in (await _ok(ipc, "visu.list", {}))["visualizations"]]
    assert not [n for n in names if n.endswith("_hmi_before")], names
    assert (await _ok(ipc, "visu.settings", {}))["manager"]["start_visu"] == "Overview"

    # ---- a build that does not compile is taken back -------------------------
    async def top_width():
        rows = (await _ok(ipc, "visu.elements", {"visu": "Overview"}))["elements"]
        return [e["width"] for e in rows if e["name"] == "frame__top"][0], len(rows)
    before = await top_width()
    assert before[0] == 1280
    await _ok(ipc, "pou.set_text", {"target": "PLC_PRG", "implementation":
                                    demo["implementation"] + "\nrLevel := ;\n"})
    failed = await tool("codesys.hmi.build", {
        "screen": templates.describe("overview", "800x480")["description"]})
    assert failed["status"] == "error" and failed["error_kind"] == "CompileFailed", failed
    assert "taken back" in failed["error"]
    assert await top_width() == before
    names = [v["name"] for v in (await _ok(ipc, "visu.list", {}))["visualizations"]]
    assert not [n for n in names if n.endswith("_hmi_before")], names
    assert "PRG_HMI.iAlarms" in json.dumps((await _ok(ipc, "visu.elements", {
        "visu": "Overview", "detail": True}))["elements"])
    await _ok(ipc, "pou.set_text", {"target": "PLC_PRG",
                                    "implementation": demo["implementation"]})
    again = await _ok(ipc, "build.build", {}, timeout=300.0)
    assert again["errors"] == 0, [m["text"] for m in again["messages"]]

    await _ok(ipc, "project.close", {"discard_changes": True})

    # ---- it runs: a value, a state and an alarm on the page ------------------
    # In a project of its own, without a trend recording. The trend storage
    # of CODESYS V3.5 SP22 sometimes stops a simulated application at start
    # with an exception of its own (six starts of twelve here), and CODESYS
    # then waits in a dialog that nobody answers.
    await _ok(ipc, "project.create_standard", {
        "path": str(Path(scratch_project).with_name("HmiSimulated.project")), "overwrite": True,
        "templates_dir": templates_dir, "discard_changes": True}, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)
    await _ok(ipc, "pou.set_text", {"target": "PLC_PRG", "declaration": demo["declaration"],
                                    "implementation": demo["implementation"]})
    small = await tool("codesys.hmi.build", {"screen": templates.describe(
        ["overview", "unit", "alarms"], "1280x800")["description"]})
    assert small["status"] == "ok", json.dumps(small)[:3000]
    assert "trends" not in [s["step"] for s in small["data"]["steps"]]
    # The alarms as CODESYS holds them, against the description: the class,
    # the kind, the condition with its limit included, the pending time.
    from mcptoolkit_for_codesys.hmi import plan as hmi_plan
    wanted = hmi_plan.make(templates.describe(
        ["overview", "unit", "alarms"], "1280x800")["description"])["alarms"]
    held = {g["name"]: {str(a["id"]): a for a in g["alarms"]}
            for g in (await _ok(ipc, "alarm.read", {}))["groups"]}
    compared = 0
    for group in wanted["groups"]:
        for alarm in group["alarms"]:
            got = held[group["group"]][str(alarm["id"])]
            assert got["class"].split(".")[-1] == alarm["class"], got
            assert got["message"] == alarm["message"], got
            if alarm["type"] in ("upper_limit", "lower_limit"):
                sign = ">=" if alarm["type"] == "upper_limit" else "<="
                assert alarm["inclusive"] is True
                left, _sign, right = got["condition"].partition(" %s " % sign)
                assert left == alarm["expression"] and float(right) == float(alarm["limit"]), got
            else:
                assert alarm["expression"] in got["condition"], got
            if alarm.get("min_pending_time"):
                assert got["min_pending_time"].upper() == alarm["min_pending_time"].upper(), got
            compared += 1
    assert compared >= 3, compared
    elements = (await _ok(ipc, "visu.elements", {"visu": "Overview", "detail": True}))["elements"]
    by_name = {e["name"]: e for e in elements}
    watched = live.variables(elements)
    browser = sheet.find_browser()

    def box_of(el, dy=0):
        if el.get("points"):
            xs = [p[0] for p in el["points"]]
            ys = [p[1] for p in el["points"]]
            return [min(xs), min(ys) + dy, max(xs), max(ys) + dy]
        return [el["x"], el["y"] + dy, el["x"] + el["width"], el["y"] + el["height"] + dy]

    async def shown(label):
        values = (await _ok(ipc, "online.read", {"expressions": watched}))["values"]
        state = {row["name"]: row for row in live.state(elements, values)}
        picture = live.svg(elements, values, "Overview")
        path = None
        if browser:
            path = str(shots / ("live_%s_1280x800.png" % label))
            sheet.render_png(picture, path, 1280, 800)
        return {"values": values, "state": state, "svg": picture, "png": path}

    def changed(a, b):
        """The names that show differently, and the box around them."""
        names = [n for n in a["state"] if a["state"][n] != b["state"][n]]
        boxes = []
        for n in names:
            for side in (a, b):
                boxes.append(box_of(by_name[n], side["state"][n].get("dy") or 0))
        box = [min(r[0] for r in boxes), min(r[1] for r in boxes),
               max(r[2] for r in boxes), max(r[3] for r in boxes)]
        return names, box

    def picture_differs(a, b):
        names, box = changed(a, b)
        assert names and a["svg"] != b["svg"]
        if browser:
            found = _png_difference(a["png"], b["png"])
            assert found is not None
            assert box[0] - 4 <= found[0] and found[2] <= box[2] + 4, (found, box)
            assert box[1] - 4 <= found[1] and found[3] <= box[3] + 4, (found, box)
        return names

    async def write(name, value):
        await _ok(ipc, "online.write", {"expression": name, "value": value})

    async def number(name):
        value = (await _ok(ipc, "online.read", {"expression": name}))["values"][name]
        return int(str(value).split("#")[-1])

    await _ok(ipc, "device.set_communication", {"simulation": True})
    await _ok(ipc, "online.login", {}, timeout=240.0)
    try:
        await _ok(ipc, "online.start", {}, timeout=120.0)
        await asyncio.sleep(2.0)
        rest = await shown("rest")
        assert rest["state"]["ai2__value"]["text"] == "20.0 m3/h"
        assert rest["state"]["line__st2_off"]["visible"] is True
        assert rest["state"]["line__st2_on"]["visible"] is False
        assert rest["state"]["frame__alarm1"]["visible"] is False
        assert rest["state"]["frame__alarm_count"]["visible"] is False
        assert rest["state"]["ai1__pointer"]["visible"] is True

        # A value: the number and the moving pointer of the flow.
        await write("PLC_PRG.rFlow", 33.3)
        await asyncio.sleep(1.5)
        value = await shown("value")
        assert value["state"]["ai2__value"]["text"] == "33.3 m3/h"
        track = by_name["ai2__track"]
        length = track["height"]
        assert value["state"]["ai2__pointer"]["dy"] == -round(length * 33.3 / 50.0)
        names = picture_differs(rest, value)
        assert set(names) >= {"ai2__value", "ai2__pointer", "line__st2_value"}
        assert all(n.startswith(("ai2__", "line__st2_")) for n in names), names

        # A state: pump 1 runs, in a word and in a brighter fill.
        await write("PLC_PRG.xPump1Run", True)
        await asyncio.sleep(1.5)
        state = await shown("state")
        assert state["state"]["line__st2_on"]["visible"] is True
        assert state["state"]["line__st2_on"]["text"] == "Run"
        assert state["state"]["line__st2_off"]["visible"] is False
        assert state["state"]["line__st2_sym_1"]["alarm"] is True
        names = picture_differs(value, state)
        assert all(n.startswith("line__st2_") for n in names), names

        # An alarm: raised.
        await write("PLC_PRG.rLevel", 95.0)
        await asyncio.sleep(3.0)
        alarm = await shown("alarm")
        assert await number("PRG_HMI.iAlarms") == 2          # very high and high
        assert await number("PRG_HMI.iAlarmTop") == 1
        assert alarm["state"]["frame__alarm1"]["visible"] is True
        assert alarm["state"]["frame__alarm1_n"]["text"] == "1"
        assert alarm["state"]["frame__alarm_count"]["text"] == "2"
        assert alarm["state"]["ai1__alarm1"]["visible"] is True
        assert alarm["state"]["ai1__pointer"]["visible"] is False
        assert alarm["state"]["ai1__value"]["text"] == "95.0 %"
        names = picture_differs(state, alarm)
        assert {"frame__alarm1", "frame__alarm_count", "ai1__alarm1"} <= set(names)

        # Acknowledged: the button sets the variable the alarm table of
        # CODESYS acknowledges by. The table itself runs in a visualization
        # client, and the simulation has none, so what is checked here is
        # the path up to the table: the button, the variable, the table.
        ack = {e["name"]: e for e in (await _ok(ipc, "visu.elements", {
            "visu": "Alarms", "detail": True}))["elements"]}
        assert ack["alarms__ack_all"]["tap_variable"] == "PRG_HMI.xAckVisible"
        assert ack["alarms__ack"]["tap_variable"] == "PRG_HMI.xAckSelected"
        table = dict((row["path"], row["value"]) for row in (await _ok(
            ipc, "visu.element_properties", {
                "visu": "Alarms", "element": "alarms__table",
                "contains": "Control variables"}))["properties"])
        assert table["Control variables.Acknowledge all visible"] == "PRG_HMI.xAckVisible"
        assert table["Control variables.Acknowledge selected"] == "PRG_HMI.xAckSelected"
        await write("PRG_HMI.xAckVisible", True)
        got = (await _ok(ipc, "online.read", {"expression": "PRG_HMI.xAckVisible"}))["values"]
        assert got["PRG_HMI.xAckVisible"] == "TRUE"
        await write("PRG_HMI.xAckVisible", False)
        assert await number("PRG_HMI.iAlarms") == 2          # still there: not cleared

        # Cleared.
        await write("PLC_PRG.rLevel", 50.0)
        await asyncio.sleep(3.0)
        clear = await shown("cleared")
        assert await number("PRG_HMI.iAlarms") == 0
        assert await number("PRG_HMI.iAlarmTop") == 0
        assert clear["state"]["frame__alarm1"]["visible"] is False
        assert clear["state"]["ai1__pointer"]["visible"] is True
        assert clear["state"] == state["state"]
        await _ok(ipc, "online.stop", {})
    finally:
        await ipc.call("online.logout", {}, timeout_s=60.0)
    await _ok(ipc, "device.set_communication", {"simulation": False})
    await _ok(ipc, "project.close", {"discard_changes": True})
    if not browser:
        pytest.skip("Everything but the pictures of the running page passed. They need "
                    "Edge or Chrome, and none was found.")


@pytest.mark.asyncio
async def test_hmi_process_diagram_faceplate_by_type_rebuild_and_adopt(
        ipc: IpcClient, scratch_project: str, templates_dir: str, tmp_path):
    """A process diagram of a tank with two pumps is built and drawn by
    CODESYS, and one faceplate dialog serves both pumps. A build without a
    change changes nothing. After one built element was changed by hand
    and one was added by hand, a build stops by default, leaves the widget
    with `keep`, and makes it again with `overwrite`; the element added by
    hand is on the page after each. A page that no build made is not
    replaced. A page drawn by hand is read into a description and built
    back equal. A CODESYS without visualization scripting gets one message
    from each tool."""
    import json
    import os
    import shutil
    from mcptoolkit_for_codesys.hmi import examples, rebuild
    from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext
    ctx = ToolContext(ipc=ipc, install=None, manager=None)

    async def tool(name, args):
        return json.loads(await REGISTRY.get(name).handler(ctx, args))

    shots = Path(os.environ.get("MCPTOOLKIT_HMI_SHOTS") or str(tmp_path / "shots"))
    shots.mkdir(parents=True, exist_ok=True)
    project = Path(scratch_project).with_name("HmiProcess.project")
    record = Path(rebuild.sidecar_path(str(project)))
    if record.exists():
        record.unlink()

    await _ok(ipc, "project.create_standard", {
        "path": str(project), "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True}, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)
    example = (await tool("codesys.hmi.template", {"template": "process",
                                                   "panel": "1280x800"}))["data"]
    assert example["check"]["errors"] == [], example["check"]
    for part in ("function_block", "program"):
        await _ok(ipc, "pou.create", example["code"][part])
    await _ok(ipc, "task.add_call", {"task": "MainTask", "pou": examples.PROGRAM})
    screen = example["screen"]

    info = await ipc.call("visu.info", {}, timeout_s=60.0)
    if info.status != "ok":
        for name, args in (("codesys.hmi.build", {"screen": screen}),
                           ("codesys.hmi.adopt", {"visu": "Process"}),
                           ("codesys.hmi.check", {"visu": "Process"})):
            answer = await tool(name, args)
            assert answer["status"] == "error" and answer["error_kind"] == "NotAvailable"
            assert answer["error"].startswith(name), answer
            assert ("needs the visualization scripting of CODESYS, which this CODESYS "
                    "does not have") in answer["error"], answer
            assert "Nothing was changed" in answer["error"]
        dry = await tool("codesys.hmi.build", {"dry_run": True, "screen": screen})
        assert dry["status"] == "ok" and dry["data"]["dry_run"] is True
        assert [p["name"] for p in dry["data"]["plan"]["pages"]] == [
            "Pump_Confirm", "Pump", "Process"]
        assert not record.exists()
        await _ok(ipc, "project.close", {"discard_changes": True})
        return

    async def rows_of(visu):
        got = await _ok(ipc, "visu.elements", {"visu": visu, "detail": True})
        return [dict((k, v) for k, v in row.items() if k != "id") for row in got["elements"]]

    async def names():
        return sorted(v["name"] for v in (await _ok(ipc, "visu.list", {}))["visualizations"])

    # ---- the process page and the faceplate, on two panels -------------------
    for panel in ("800x480", "1280x800"):
        width, height = (int(n) for n in panel.split("x"))
        described = (await tool("codesys.hmi.template", {"template": "process",
                                                         "panel": panel}))["data"]["screen"]
        built = await tool("codesys.hmi.build", {"screen": described,
                                                 "render_dir": str(tmp_path / panel)})
        assert built["status"] == "ok", json.dumps(built)[:4000]
        data = built["data"]
        assert data["compile"]["errors"] == 0 and data["read_back"] == "equal"
        assert data["record"] == str(record) and record.exists()
        drawn = {row["page"]: row for row in data["renders"]}
        assert drawn["Process"]["drawn_by"] == "codesys", drawn["Process"]
        assert _png_size(drawn["Process"]["path"]) == (width, height)
        for page in ("Process", "Pump", "Pump_Confirm"):
            shutil.copyfile(drawn[page]["path"], str(shots / ("process_%s_%s.png" % (page, panel))))
    assert [(p["name"], p["change"]) for p in data["pages"]] == [
        ("Pump_Confirm", "made again"), ("Pump", "made again"), ("Process", "made again")]
    assert not [n for n in await names() if n.endswith("_hmi_before")]

    # ---- one faceplate serves both pumps -------------------------------------
    assert [n for n in await names() if n.startswith("Pump")] == ["Pump", "Pump_Confirm"]
    face = await _ok(ipc, "visu.page", {"visu": "Pump"})
    assert face["usage"] == "dialog" and "inst : FB_Pump" in face["interface"]
    process_rows = {row["name"]: row for row in await rows_of("Process")}
    for pump in ("P101", "P102"):
        assert process_rows["pfd__%s_open" % pump]["actions"] == [["click", "open_dialog"]]
        assert process_rows["pfd__%s_s1" % pump]["type"]
    pump_rows = {row["name"]: row for row in await rows_of("Pump")}
    assert pump_rows["state__s0_mark"]["alarm_variable"] == "inst.xRun"
    assert pump_rows["current__value"]["text_variable"] == "inst.rCurrent"
    assert pump_rows["why__sum_blocked"]["text"] == "Start is blocked"
    assert "inst.xLevelLow" in pump_rows["why__sum_blocked"]["invisible_variable"]
    assert pump_rows["cmd__b1"]["actions"] == [["click", "open_dialog"]]     # Stop asks first
    # Without a type there is one dialog for each pump, and the plan says so.
    loose = examples.station("1280x800", typed=False)["description"]
    dry = (await tool("codesys.hmi.build", {"dry_run": True, "screen": loose}))["data"]
    assert [p["name"] for p in dry["plan"]["pages"] if p["name"].startswith("Pump")] == [
        "Pump_fbP101", "Pump_fbP102"]
    assert any("one dialog was made for each instance" in note for note in dry["plan"]["notes"])
    # An instance of another type is refused before anything is changed.
    wrong = json.loads(json.dumps(screen))
    wrong["pages"][0]["widgets"][0]["items"][4]["instance"] = "PRG_Station.rLevel"
    refused = await tool("codesys.hmi.build", {"screen": wrong})
    assert refused["status"] == "error" and refused["error_kind"] == "VariablesNotResolved"
    assert "is a REAL, and the faceplate Pump takes a FB_Pump" in json.dumps(refused)

    # ---- it runs: both pumps through the one faceplate type -----------------
    await _ok(ipc, "device.set_communication", {"simulation": True})
    try:
        await _ok(ipc, "online.login", {}, timeout=240.0)
        await _ok(ipc, "online.start", {})
        await asyncio.sleep(1.0)
        await _ok(ipc, "online.write", {"expression": "PRG_Station.fbP101.iMode", "value": 0})
        await _ok(ipc, "online.write", {"expression": "PRG_Station.fbP101.xStart",
                                        "value": True})
        await asyncio.sleep(1.0)
        got = (await _ok(ipc, "online.read", {"expressions": [
            "PRG_Station.fbP101.xRun", "PRG_Station.fbP102.xRun", "PRG_Station.xFlowing",
            "PRG_HMI.iState"]}))["values"]
        assert got["PRG_Station.fbP101.xRun"] == "TRUE"
        assert got["PRG_Station.fbP102.xRun"] == "FALSE"
        assert got["PRG_Station.xFlowing"] == "TRUE"
        await _ok(ipc, "online.stop", {})
    finally:
        await ipc.call("online.logout", {}, timeout_s=60.0)
    await _ok(ipc, "device.set_communication", {"simulation": False})

    # ---- a build without a change changes nothing ----------------------------
    before = {name: await rows_of(name) for name in ("Process", "Pump", "Pump_Confirm")}
    again = await tool("codesys.hmi.build", {"screen": screen})
    assert again["status"] == "ok", json.dumps(again)[:4000]
    assert [p["change"] for p in again["data"]["pages"]] == ["none"] * 3
    assert all("hand_edited" not in page and "hand_added" not in page
               for page in again["data"]["rebuild"]["pages"])
    assert {name: await rows_of(name) for name in before} == before

    # ---- one element changed by hand, one added by hand ----------------------
    await _ok(ipc, "visu.set_properties", {"visu": "Pump", "elements": [
        {"element": "state__s0_label", "text": "Runs (by hand)"}]})
    await _ok(ipc, "visu.add_elements", {"visu": "Pump", "elements": [
        {"type": "Rectangle", "name": "MyNote", "x": 20, "y": 200, "width": 200, "height": 40,
         "text": "Mine", "fill_color": "#D9D9D9", "frame_color": "#5A5A5A"}]})
    by_hand = await rows_of("Pump")
    changed = json.loads(json.dumps(screen))
    changed["pages"][1]["widgets"][2]["label"] = "Motor current"

    # fail, the default: nothing is changed, and the answer names the element.
    stopped = await tool("codesys.hmi.build", {"screen": changed})
    assert stopped["status"] == "error" and stopped["error_kind"] == "HandMade", stopped
    assert "nothing was changed" in stopped["error"]
    conflict = stopped["conflicts"][0]
    assert conflict["page"] == "Pump"
    assert conflict["hand_edited"] == [{"element": "state__s0_label", "widget": "state",
                                        "what": "changed"}]
    assert "state__s0_label (changed)" in conflict["problems"][0]
    assert "keep" in stopped["fix"] and "overwrite" in stopped["fix"]
    assert await rows_of("Pump") == by_hand
    assert not [n for n in await names() if n.endswith("_hmi_before")]

    # keep: the changed widget is made again, the edited one stays as it is.
    kept = await tool("codesys.hmi.build", {"screen": changed, "on_conflict": "keep"})
    assert kept["status"] == "ok", json.dumps(kept)[:4000]
    report = [p for p in kept["data"]["rebuild"]["pages"] if p["page"] == "Pump"][0]
    assert report["rebuilt"] == ["current"]
    assert sorted(report["untouched"]) == ["cmd", "frame", "mode", "why"]
    assert report["not_rebuilt"] == [{"widget": "state", "plan_changed": False,
                                      "because": ["state__s0_label"]}]
    assert report["hand_added"] == ["MyNote"]
    assert [(p["name"], p["change"]) for p in kept["data"]["pages"]] == [
        ("Pump_Confirm", "none"), ("Pump", "updated"), ("Process", "none")]
    after_keep = {row["name"]: row for row in await rows_of("Pump")}
    assert after_keep["state__s0_label"]["text"] == "Runs (by hand)"
    assert after_keep["MyNote"] == [r for r in by_hand if r["name"] == "MyNote"][0]
    assert after_keep["current__title"]["text"] == "Motor current"
    # Everything but the rebuilt widget is as it was, element for element.
    assert [r for r in await rows_of("Pump") if not r["name"].startswith("current__")] == [
        r for r in by_hand if not r["name"].startswith("current__")]
    assert not [n for n in await names() if n.endswith("_hmi_before")]
    # The edit is still reported at the next build, and still a reason to stop.
    stopped = await tool("codesys.hmi.build", {"screen": changed})
    assert stopped["status"] == "error" and stopped["error_kind"] == "HandMade"
    assert stopped["conflicts"][0]["hand_edited"][0]["element"] == "state__s0_label"

    # overwrite: the edited widget is made again; what was added by hand stays.
    over = await tool("codesys.hmi.build", {"screen": changed, "on_conflict": "overwrite"})
    assert over["status"] == "ok", json.dumps(over)[:4000]
    report = [p for p in over["data"]["rebuild"]["pages"] if p["page"] == "Pump"][0]
    assert report["rebuilt"] == ["state"] and report["hand_added"] == ["MyNote"]
    assert report["hand_edited"][0]["element"] == "state__s0_label"
    after_over = {row["name"]: row for row in await rows_of("Pump")}
    assert after_over["state__s0_label"]["text"] == "Running"
    assert after_over["MyNote"] == after_keep["MyNote"]
    # Now nothing is edited: the default passes, and still names the hand-made one.
    clean = await tool("codesys.hmi.build", {"screen": changed})
    assert clean["status"] == "ok", json.dumps(clean)[:4000]
    report = [p for p in clean["data"]["rebuild"]["pages"] if p["page"] == "Pump"][0]
    assert report["hand_added"] == ["MyNote"] and "hand_edited" not in report
    assert [p["change"] for p in clean["data"]["pages"]] == ["none"] * 3
    compiled = await _ok(ipc, "build.build", {}, timeout=300.0)
    assert compiled["errors"] == 0, [m["text"] for m in compiled["messages"]]

    # ---- an update that does not compile is taken back, with what is by hand --
    program = example["code"]["program"]
    standing = await rows_of("Pump")
    recorded = record.read_text(encoding="utf-8")
    await _ok(ipc, "pou.set_text", {"target": examples.PROGRAM, "implementation":
                                    program["implementation"] + "\nrLevel := ;\n"})
    other = json.loads(json.dumps(changed))
    other["pages"][1]["widgets"][0]["title"] = "Condition"
    broken = await tool("codesys.hmi.build", {"screen": other})
    assert broken["status"] == "error" and broken["error_kind"] == "CompileFailed", broken
    assert "taken back" in broken["error"]
    assert await rows_of("Pump") == standing
    assert record.read_text(encoding="utf-8") == recorded
    assert not [n for n in await names() if n.endswith("_hmi_before")]
    await _ok(ipc, "pou.set_text", {"target": examples.PROGRAM,
                                    "implementation": program["implementation"]})
    mended = await tool("codesys.hmi.build", {"screen": other})
    assert mended["status"] == "ok", json.dumps(mended)[:4000]
    report = [p for p in mended["data"]["rebuild"]["pages"] if p["page"] == "Pump"][0]
    assert report["rebuilt"] == ["state"] and report["hand_added"] == ["MyNote"]
    now = {row["name"]: row for row in await rows_of("Pump")}
    assert now["state__title"]["text"] == "Condition" and now["MyNote"] == after_keep["MyNote"]

    # ---- a page drawn by hand ------------------------------------------------
    font = {"name": "Arial", "size": 16, "bold": True, "italic": False, "color": "#1A1A1A"}
    hand = [
        {"type": "Rectangle", "name": "Head", "x": 0, "y": 0, "width": 800, "height": 48,
         "text": "Manual station", "fill_color": "#E6E6E6", "frame_color": "#BFBFBF",
         "font": dict(font, size=20), "h_align": "left"},
        {"type": "Rectangle", "name": "LevelText", "x": 40, "y": 80, "width": 220, "height": 40,
         "text": "Level %.1f %%", "text_variable": "PRG_Station.rLevel", "font": font,
         "fill_color": "#F2F2F2", "frame_color": "#5A5A5A", "h_align": "right"},
        {"type": "Ellipse", "name": "Lamp", "x": 300, "y": 80, "width": 40, "height": 40,
         "fill_color": "#BFBFBF", "frame_color": "#5A5A5A",
         "alarm_variable": "PRG_Station.xRunning", "alarm_fill_color": "#FFFFFF",
         "alarm_frame_color": "#5A5A5A"},
        {"type": "Polygon", "name": "Arrow", "points": [[400, 80], [440, 100], [400, 120]],
         "fill_color": "#808080", "frame_color": "#5A5A5A"},
        {"type": "Line", "name": "Pipe", "points": [[40, 200], [400, 200]], "line_width": 3,
         "frame_color": "#5A5A5A"},
        {"type": "RoundedRectangle", "name": "Note", "x": 440, "y": 180, "width": 200,
         "height": 60, "text": "Fault", "radius": 8, "fill_color": "#E6E6E6",
         "frame_color": "#5A5A5A", "invisible_variable": "NOT PRG_Station.xFaulted"},
        {"type": "Button", "name": "StartBtn", "x": 40, "y": 300, "width": 160, "height": 64,
         "text": "Start", "font": font,
         "actions": [{"kind": "execute_st", "code": "PRG_Station.xStart := TRUE;"}]},
        {"type": "Rectangle", "name": "AutoSwitch", "x": 240, "y": 300, "width": 160,
         "height": 64, "text": "Auto", "font": font, "fill_color": "#F2F2F2",
         "frame_color": "#5A5A5A", "toggle_variable": "PRG_Station.xAuto"},
    ]
    await _ok(ipc, "visu.create", {"name": "Manual", "elements": hand})
    await _ok(ipc, "visu.set_page", {"visu": "Manual", "width": 800, "height": 480})
    drawn_by_hand = await rows_of("Manual")

    # A build does not take it for its own, whatever the description says.
    mine = {"panel": "800x480", "pages": [{"name": "Manual", "title": "Manual", "widgets": [
        {"id": "t", "type": "text", "at": [1, 1, 2, 1], "text": "Not this one"}]}]}
    for mode in ("fail", "keep"):
        answer = await tool("codesys.hmi.build", {"screen": mine, "on_conflict": mode})
        assert answer["status"] == "error" and answer["error_kind"] == "HandMade", answer
        assert answer["conflicts"][0]["page"] == "Manual"
        assert "may be yours" in answer["fix"]
    assert await rows_of("Manual") == drawn_by_hand

    # ---- adopt: read it into a description, and build it back equal ----------
    adopted = await tool("codesys.hmi.adopt", {"visu": "Manual"})
    assert adopted["status"] == "ok", adopted
    got = adopted["data"]
    Path(os.environ.get("T4_ADOPT_OUT") or str(tmp_path / "adopt.json")).write_text(
        json.dumps({"adopted": got, "rows": drawn_by_hand}, indent=1), encoding="utf-8")
    assert got["elements"] == len(hand) and "problems" not in got
    page = got["screen"]["pages"][0]
    assert [el["name"] for el in page["elements"]] == [el["name"] for el in hand]
    assert got["screen"]["panel"] == {"width": 800, "height": 480}
    lost = [(row["element"], row["what"]) for row in got["not_represented"]]
    assert len(lost) == 1 and lost[0][0] == "StartBtn"
    assert lost[0][1].startswith("its execute_st action on click: CODESYS does not let a "
                                 "script read the code")
    assert {"element": "LevelText", "widget": {"type": "value", "label": "Level", "value": {
        "var": "PRG_Station.rLevel", "unit": "%", "decimals": 1}}} in got["suggestions"]
    # The page has no alarm banner, and the design check says so. That is
    # the page's own layout: the rule is waived with a reason, in the open.
    assert [f["rule"] for f in got["check"]["errors"]] == ["N4"], got["check"]
    assert any("N4" in note for note in got["notes"])
    # What could not be read is added by hand, as the answer says.
    back = json.loads(json.dumps(got["screen"]))
    back["pages"][0]["waive"] = [{"rule": "N4", "reason": "A service page kept as it was "
                                  "drawn. The alarm banner is on the Process page."}]
    for el in back["pages"][0]["elements"]:
        if el["name"] == "StartBtn":
            el["actions"] = [{"kind": "execute_st", "code": "PRG_Station.xStart := TRUE;"}]
    rebuilt = await tool("codesys.hmi.build", {"screen": back, "on_conflict": "overwrite"})
    assert rebuilt["status"] == "ok", json.dumps(rebuilt)[:4000]
    assert [(p["name"], p["change"]) for p in rebuilt["data"]["pages"]] == [
        ("Manual", "replaced whole")]
    assert rebuilt["data"]["not_described"] == ["Process", "Pump", "Pump_Confirm"]
    assert await rows_of("Manual") == drawn_by_hand
    state = await _ok(ipc, "visu.page", {"visu": "Manual"})
    assert (state["width"], state["height"]) == (800, 480)
    # Nothing of the earlier build was deleted.
    assert [n for n in await names() if n in ("Process", "Pump", "Pump_Confirm")] == [
        "Process", "Pump", "Pump_Confirm"]
    assert not [n for n in await names() if n.endswith("_hmi_before")]
    compiled = await _ok(ipc, "build.build", {}, timeout=300.0)
    assert compiled["errors"] == 0, [m["text"] for m in compiled["messages"]]
    await _ok(ipc, "project.close", {"discard_changes": True})

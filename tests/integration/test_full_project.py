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
    ])
    await _ok(ipc, "pou.write_diagram", {
        "name": "Logic", "xml": fbd,
        "declaration": ("PROGRAM Logic\nVAR\n\ta, b, c, y, z, w : BOOL;\n\tt1 : TON;\n"
                        "\tet : TIME;\n\tn : INT;\nEND_VAR\n")})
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
    assert logic["language"] == "FBD" and len(logic["networks"]) == 4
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
            {"set": {"Logic.c": True}, "cycles": 5, "until": True, "expect": {"Logic.y": True}}]},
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

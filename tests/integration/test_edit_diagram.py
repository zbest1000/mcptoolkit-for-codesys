"""Live: change one part of a ladder, a function block diagram and a chart.

Needs CODESYS, see conftest.py. The project is the scratch project of the
run. It is built and run in simulation only.
"""
from __future__ import annotations

import json
import re

import pytest

from mcptoolkit_for_codesys import diagram_edit
from mcptoolkit_for_codesys.ipc import IpcClient
from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext

DECLARATION = ("PROGRAM %s\nVAR\n\t// a free comment\n\txA, xB, xC, xQ, xR, xS : BOOL; (* kept *)\n"
               "\tt1 : TON;\n\tc1 : CTU;\n\tn, m, k : INT;\n\ttEt : TIME;\nEND_VAR\n"
               "// behind the block\n")
RUNGS = [
    {"title": "Gate", "comment": "either one", "logic": {"and": [{"or": ["xA", "xB"]}, "NOT xC"]},
     "coils": ["xQ"]},
    {"logic": {"and": ["xA", {"block": "TON", "instance": "t1", "inputs": {"PT": "T#60S"},
                              "outputs": {"ET": "tEt"}}]}, "coils": ["xR"]},
    {"label": "Count", "logic": {"and": ["xB", {"block": "CTU", "instance": "c1", "inputs": {
        "RESET": "xC", "PV": "2"}, "outputs": {"CV": "n"}}]}, "coils": ["xS"]}]
NETWORKS = [
    {"title": "Gate", "comment": "either one", "assign": "xQ", "expr": {"block": "AND", "inputs": [
        {"block": "OR", "inputs": ["xA", "xB"]}, "NOT xC"]}},
    {"assign": "xR", "expr": {"block": "TON", "instance": "t1", "inputs": {"IN": "xA", "PT": "T#60S"},
                              "outputs": {"ET": "tEt"}}},
    {"label": "Count", "assign": "xS", "expr": {"block": "CTU", "instance": "c1", "inputs": {
        "CU": "xB", "RESET": "xC", "PV": "2"}, "outputs": {"CV": "n"}}}]
CHART = {"blocks": [{"id": "gate", "type": "AND"}, {"id": "t", "type": "TON", "instance": "t1"}],
         "wires": [{"from": "xA", "to": "gate.In1"}, {"from": "xC", "to": "gate.In2", "negate": True},
                   {"from": "gate", "to": "xQ"}, {"from": "xA", "to": "t.IN"},
                   {"from": "T#60S", "to": "t.PT"}, {"from": "t.Q", "to": "xR"}],
         "comments": [{"text": "a note"}]}
STEP = ("FUNCTION_BLOCK FbStep\nVAR_INPUT\n\txUp : BOOL;\n\tnBy : INT;\nEND_VAR\n"
        "VAR_OUTPUT\n\txDone : BOOL;\n\tnNow : INT;\nEND_VAR")


async def _ok(ipc: IpcClient, op: str, args: dict | None = None, timeout: float = 60.0):
    r = await ipc.call(op, args or {}, timeout_s=timeout)
    assert r.status == "ok", "%s failed: %s" % (op, r.error)
    return r.data


@pytest.mark.asyncio
async def test_one_part_of_a_diagram_is_changed(ipc: IpcClient, scratch_project: str,
                                                templates_dir: str):
    ctx = ToolContext(ipc=ipc, install=None, manager=None)

    async def tool(which: str, **args) -> dict:
        return json.loads(await REGISTRY.get("codesys." + which).handler(ctx, args))

    async def good(which: str, **args) -> dict:
        out = await tool(which, **args)
        assert out["status"] == "ok", out
        return out["data"]

    async def change(target: str, *operations, **args) -> dict:
        out = await good("pou.edit_diagram", target=target, operations=list(operations), **args)
        assert out["same_as_sent"] is True and "warnings" not in out, out
        return out

    await _ok(ipc, "project.create_standard", {
        "path": scratch_project, "overwrite": True, "templates_dir": templates_dir,
        "discard_changes": True}, timeout=120.0)
    await _ok(ipc, "device.update", {"type": 4096, "id": "0000 0004"}, timeout=180.0)
    await _ok(ipc, "pou.create", {
        "name": "FbStep", "pou_type": "function_block", "declaration": STEP,
        "implementation": "IF xUp THEN\n\tnNow := nBy;\nEND_IF\nxDone := nNow > 3;"})
    await _ok(ipc, "pou.create_folder", {"name": "Diagrams"})
    # Lad_ ends in an underscore: set aside as Lad__mcp_old CODESYS would
    # refuse the name.
    await good("pou.write_ladder", name="Lad_", rungs=RUNGS, declaration=DECLARATION % "Lad_")
    await good("pou.write_fbd", name="Fb", networks=NETWORKS, parent="Diagrams",
               declaration=DECLARATION % "Fb")
    await good("pou.write_cfc", name="Ch", chart=CHART, declaration=DECLARATION % "Ch")
    await _ok(ipc, "pou.set_text", {
        "target": "PLC_PRG", "declaration": "PROGRAM PLC_PRG\nVAR\nEND_VAR",
        "implementation": "Lad_();\nFb();\nCh();"})
    # Built first: the compiler notes types at the variables of a diagram,
    # and that must not look like a change.
    built = await _ok(ipc, "build.build", {}, timeout=240.0)
    assert built["errors"] == 0, [m for m in built["messages"] if m["severity"] != "status"]

    for name, form in (("Lad_", "rungs"), ("Fb", "fbd_networks")):
        before = await good("pou.read_diagram", target=name)
        assert [n["number"] for n in before["networks"]] == [1, 2, 3]
        mark = before["fingerprint"]
        # A dry run and a refused operation change nothing.
        plan = await good("pou.edit_diagram", target=name, dry_run=True, fingerprint=mark, operations=[
            {"op": "delete_network", "network": 2}])
        assert plan["dry_run"] is True and len(plan["plan"]) == 1
        bad = await tool("pou.edit_diagram", target=name, operations=[
            {"op": "set_title", "network": 1, "title": "x"}, {"op": "delete_network", "network": 9}])
        assert bad["error_kind"] == "ValidationError" and "operations[1]" in bad["error"], bad
        assert (await good("pou.read_diagram", target=name))["fingerprint"] == mark

        out = await change(name, {"op": "bind", "block": "t1", "pin": "PT", "to": "T#50MS"},
                           fingerprint=mark)
        assert out["declaration_kept"] is True, out
        after = await good("pou.read_diagram", target=name)
        want = json.loads(json.dumps(before[form]).replace("T#60S", "T#50MS"))
        assert after["editable"] is True and after[form] == want, after
        assert after["declaration"] == before["declaration"]
        # The mark of before is of another diagram now.
        stale = await tool("pou.edit_diagram", target=name, fingerprint=mark, operations=[
            {"op": "delete_network", "network": 1}])
        assert stale["error_kind"] == "DiagramChanged", stale

        # Several operations as one change: a block with its instance in
        # front, a network moved, a title, a pin left open and bound again.
        block = {"op": "add_block", "type": "FbStep", "instance": "fbStep1", "at": 1, "title": "Step",
                 "inputs": {"xUp": "xA", "nBy": "5"}, "outputs": {"xDone": "xS", "nNow": "m"}}
        if name == "Lad_":
            block.update(input="xUp", output="xDone")
        out = await change(
            name, block, {"op": "move_network", "network": 4, "at": 2},
            {"op": "set_title", "network": 2, "title": "Count & reset"},
            {"op": "set_comment", "network": 2, "comment": "two\nlines"},
            {"op": "bind", "block": "c1", "pin": "RESET", "to": None},
            {"op": "bind", "block": "fbStep1", "pin": "nBy", "to": "7"})
        last = await good("pou.read_diagram", target=name)
        assert last[form][2:] == want[:2], last[form]
        assert last[form][1]["title"] == "Count & reset" and last[form][1]["comment"] == "two\nlines"
        assert last[form][1]["label"] == "Count" and last[form][0]["title"] == "Step"
        assert "RESET" not in json.dumps(last[form][1]) and "xS" in json.dumps(last[form][1])
        assert last["declaration"].replace("\r\n", "\n") == before["declaration"].replace(
            "\r\n", "\n").replace("tEt : TIME;\n", "tEt : TIME;\n\tfbStep1 : FbStep;\n")
        # A network for each place, one replaced, one taken out.
        new = {"logic": "NOT xA", "coils": ["xC"]} if name == "Lad_" else \
            {"assign": "xC", "expr": "NOT xA"}
        await change(name, {"op": "add_network", "at": 2, "content": new},
                     {"op": "delete_network", "network": 3})
        final = await good("pou.read_diagram", target=name)
        assert final[form][2:] == want[:2] and "NOT xA" in json.dumps(final[form][1]), final[form]

    # --- a chart
    before = await good("pou.read_diagram", target="Ch")
    await change("Ch", {"op": "bind", "block": "t1", "pin": "PT", "to": "T#50MS"},
                 {"op": "bind", "block": "t1", "pin": "ET", "to": "tEt"},
                 {"op": "add", "order": 1, "chart": {"blocks": [{"id": "either", "type": "OR"}], "wires": [
                     {"from": "xA", "to": "either.In1"}, {"from": "xB", "to": "either.In2"}]}},
                 {"op": "connect", "from": "either", "to": "t1.IN"},
                 {"op": "add_block", "type": "FbStep", "instance": "fbStep1",
                  "inputs": {"xUp": "xB", "nBy": "7"}, "outputs": {"nNow": "m"}},
                 fingerprint=before["fingerprint"])
    after = await good("pou.read_diagram", target="Ch")
    assert after["editable"] is True, after
    assert after["chart"]["comments"] == before["chart"]["comments"]
    assert [b for b in after["chart"]["blocks"] if b["type"] == "OR"][0]["order"] == 1
    there = [(b["type"], b["x"], b["y"]) for b in after["chart"]["blocks"]]
    assert all((b["type"], b["x"], b["y"]) in there for b in before["chart"]["blocks"])
    dangling = await tool("pou.edit_diagram", target="Ch", operations=[
        {"op": "remove", "element": "fbStep1"}])
    assert "would be left without the wire" in dangling["error"], dangling
    gone = [o["id"] for o in after["chart"]["outputs"] if o["expression"] == "xR"]
    await change("Ch", {"op": "remove", "element": gone[0]})
    chart = (await good("pou.read_diagram", target="Ch"))["chart"]
    assert [o["expression"] for o in chart["outputs"] if o["expression"] == "xR"] == []
    assert len(chart["blocks"]) == 4

    # --- what the export of CODESYS leaves out is refused, not lost: a
    # network that is commented out
    text = (await _ok(ipc, "pou.read_diagram", {"target": "Fb", "native": True}))["native"]
    flag = 'Name="OutCommented" Type="bool">False'
    assert text.count(flag) == 4, text.count(flag)
    second = text.index(flag, text.index(flag) + 1)
    text = text[:second] + flag.replace("False", "True") + text[second + len(flag):]
    text = text.replace(">Fb</Single>", ">FbOut</Single>", 1).replace("PROGRAM Fb", "PROGRAM FbOut")
    guid = re.search(r'Name="Guid" Type="System.Guid">([^<]+)<', text).group(1)
    text = text.replace(guid, "0f9b3f5e-7c0b-4f2b-9a53-5d0d2f0e8a11")
    path = scratch_project + ".native.xml"
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    done = await _ok(ipc, "_eval", {"script": (
        "app = [x for x in projects.primary.find('Application', True)][0]\n"
        "app.import_native(r'%s')\n_result = len(projects.primary.find('FbOut', True))" % path)})
    assert done["ok"] and done["result"] == 1, done
    refused = await tool("pou.edit_diagram", target="FbOut", operations=[
        {"op": "set_title", "network": 1, "title": "x"}])
    assert refused["error_kind"] == "DiagramNotCarried", refused
    assert "Network 2 is commented out" in refused["error"]
    view = diagram_edit.native_view((await _ok(ipc, "pou.read_diagram", {
        "target": "FbOut", "native": True}))["native"])
    assert any(row.endswith("OutCommented=True") for row in view["networks"][1])
    await _ok(ipc, "pou.delete", {"target": "FbOut"})

    left = await _ok(ipc, "_eval", {"script": (
        "_result = [x.get_name() for x in projects.primary.get_children(True) "
        "if '_mcp_old' in x.get_name()]")})
    assert left["ok"] and list(left["result"]) == [], left

    # --- it builds and runs: simulation only
    built = await _ok(ipc, "build.build", {}, timeout=240.0)
    assert built["errors"] == 0, [m for m in built["messages"] if m["severity"] != "status"]
    await _ok(ipc, "device.set_communication", {"simulation": True})
    await _ok(ipc, "online.login", {}, timeout=180.0)
    try:
        result = await _ok(ipc, "online.test", {"cases": [
            {"name": "ladder: the new time, the new block and the new rung", "steps": [
                {"cycles": 3, "expect": {"Lad_.xR": False, "Lad_.m": 0, "Lad_.xC": True}},
                {"set": {"Lad_.xA": True}, "cycles": 40, "until": True,
                 "expect": {"Lad_.xR": True, "Lad_.m": 7, "Lad_.xS": True, "Lad_.xC": False,
                            "Lad_.xQ": True, "Lad_.tEt": "TIME#50ms"}}]},
            {"name": "fbd: the same", "steps": [
                {"cycles": 3, "expect": {"Fb.xR": False, "Fb.m": 0, "Fb.xC": True}},
                {"set": {"Fb.xA": True}, "cycles": 40, "until": True,
                 "expect": {"Fb.xR": True, "Fb.m": 7, "Fb.xS": True, "Fb.xC": False,
                            "Fb.xQ": True, "Fb.tEt": "TIME#50ms"}}]},
            {"name": "cfc: the timer runs from the new gate", "steps": [
                {"set": {"Ch.xB": True}, "cycles": 40, "until": True,
                 "expect": {"Ch.tEt": "TIME#50ms", "Ch.m": 7, "Ch.xQ": False}}]},
        ]}, timeout=240.0)
        assert result["all_passed"], result["cases"]
    finally:
        await _ok(ipc, "online.logout", {})
        await _ok(ipc, "device.set_communication", {"simulation": False})

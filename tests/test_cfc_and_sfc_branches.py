"""Continuous function chart, and sequential charts with branches and step code."""
import xml.etree.ElementTree as ET

import pytest

from mcptoolkit_for_codesys import plcopen
from mcptoolkit_for_codesys.tools import REGISTRY

CHART = {
    "blocks": [{"id": "and1", "type": "and"}, {"id": "t1", "type": "TON", "instance": "tonDelay"}],
    "wires": [{"from": "xA", "to": "and1.In1"}, {"from": "xB", "to": "and1.in2"},
              {"from": "and1", "to": "t1.IN"}, {"from": "T#2S", "to": "t1.PT"},
              {"from": "t1.Q", "to": "xOut"}, {"from": "t1.ET", "to": "tEt"}],
}


def _local(el):
    return el.tag.rsplit("}", 1)[-1]


def _cfc(xml):
    root = ET.fromstring(xml.encode("utf-8"))
    return [el for el in root.iter() if _local(el) == "CFC"][0]


class TestCfcWriter:
    def test_the_body_is_empty_text_with_the_chart_beside_it(self):
        root = ET.fromstring(plcopen.cfc("Chart", CHART).encode("utf-8"))
        body = [el for el in root.iter() if _local(el) == "body"][0]
        assert [_local(c) for c in body] == ["ST", "addData"]

    def test_every_wire_runs_through_its_own_connector(self):
        chart = _cfc(plcopen.cfc("Chart", CHART))
        connectors = [el for el in chart if _local(el) == "connector"]
        assert len(connectors) == len(CHART["wires"])
        ids = set(c.get("localId") for c in connectors)
        targets = [c.get("refLocalId") for el in chart if _local(el) != "connector"
                   for c in el.iter() if _local(c) == "connection"]
        assert sorted(targets) == sorted(ids)

    def test_a_connector_names_the_output_it_comes_from(self):
        chart = _cfc(plcopen.cfc("Chart", CHART))
        named = sorted(c.get("formalParameter") for el in chart if _local(el) == "connector"
                       for c in el.iter() if _local(c) == "connection")
        assert named == sorted(["xA", "xB", "", "T#2S", "Q", "ET"])

    def test_call_types(self):
        chart = _cfc(plcopen.cfc("Chart", {
            "blocks": [{"id": "a", "type": "AND"}, {"id": "f", "type": "MyFunc"},
                       {"id": "t", "type": "TON", "instance": "t1"}],
            "wires": [{"from": "x", "to": "a.In1"}, {"from": "z", "to": "a.In2"},
                      {"from": "a", "to": "f.xIn"},
                      {"from": "f", "to": "t.IN"}, {"from": "t.Q", "to": "y"}]}))
        calls = dict((b.get("typeName"), [e.text for e in b.iter() if _local(e) == "CallType"][0])
                     for b in chart if _local(b) == "block")
        assert calls == {"AND": "operator", "MyFunc": "function", "TON": "functionblock"}

    def test_blocks_and_outputs_have_a_run_order_without_gaps(self):
        chart = _cfc(plcopen.cfc("Chart", CHART))
        order = sorted(int(el.get("executionOrderId")) for el in chart if el.get("executionOrderId"))
        # Counted from 1, as CODESYS exports it.
        assert order == list(range(1, len(order) + 1))
        by_type = dict((el.get("typeName"), int(el.get("executionOrderId")))
                       for el in chart if _local(el) == "block")
        assert by_type["AND"] < by_type["TON"]

    def test_no_two_elements_share_a_place(self):
        chart = _cfc(plcopen.cfc("Chart", CHART))
        places = [(el.find("{%s}position" % plcopen.NS).get("x"),
                   el.find("{%s}position" % plcopen.NS).get("y"))
                  for el in chart if _local(el) != "connector"]
        assert len(set(places)) == len(places)

    def test_text_is_escaped(self):
        xml = plcopen.cfc("Chart", {"blocks": [{"id": "g", "type": "GT"}],
                                    "wires": [{"from": "a < b", "to": "g.In1"},
                                              {"from": "1", "to": "g.In2"}, {"from": "g", "to": "y"}]})
        assert "a &lt; b" in xml
        ET.fromstring(xml.encode("utf-8"))

    def test_a_wire_without_a_box(self):
        read = plcopen.parse(plcopen.cfc("Chart", {"wires": [{"from": "a", "to": "b"}]}))
        assert read["editable"] is True
        assert read["chart"] == {
            "blocks": [], "inputs": [{"id": "in_a", "expression": "a", "x": 2, "y": 2}],
            "outputs": [{"id": "out_b", "expression": "b", "order": 1, "x": 8, "y": 2}],
            "wires": [{"from": "in_a", "to": "out_b"}]}

    def test_what_is_read_back_can_be_written_again(self):
        first = plcopen.parse(plcopen.cfc("Chart", CHART))["chart"]
        second = plcopen.parse(plcopen.cfc("Chart", first))["chart"]
        assert first == second
        assert {"from": "tonDelay.Q", "to": "out_xOut"} in first["wires"]
        assert {"from": "and1", "to": "tonDelay.IN"} in first["wires"]
        assert plcopen.cfc("Chart", first) == plcopen.cfc("Chart", second)


class TestCfcChecks:
    @pytest.mark.parametrize("chart, word", [
        (None, "object"),
        ({"blocks": []}, "wires"),
        ({"blocks": [{"type": "AND"}], "wires": [{"from": "a", "to": "b"}]}, "'id'"),
        ({"blocks": [{"id": "a"}], "wires": [{"from": "a", "to": "b"}]}, "'type'"),
        ({"blocks": [{"id": "a", "type": "AND"}, {"id": "A", "type": "OR"}],
          "wires": [{"from": "x", "to": "a.In1"}]}, "twice"),
        ({"blocks": [{"id": "a", "type": "AND"}], "wires": [{"from": "x", "to": "a"}]}, "name the input"),
        ({"blocks": [{"id": "a", "type": "AND"}], "wires": [{"from": "x", "to": "a.IN"}]}, "In1, In2"),
        ({"blocks": [{"id": "a", "type": "AND"}],
          "wires": [{"from": "x", "to": "a.In2"}, {"from": "a", "to": "y"}]}, "In1 has no wire"),
        ({"blocks": [{"id": "a", "type": "AND"}],
          "wires": [{"from": "x", "to": "a.In1"}, {"from": "z", "to": "a.In1"}]}, "already has a wire"),
        ({"blocks": [{"id": "a", "type": "AND"}],
          "wires": [{"from": "x", "to": "a.In1"}, {"from": "a.Q", "to": "y"}]}, "one result"),
        ({"blocks": [{"id": "t", "type": "CTUD", "instance": "t1"}],
          "wires": [{"from": "x", "to": "t.CU"}, {"from": "t", "to": "y"}]}, "name the output"),
        ({"blocks": [{"id": "t", "type": "TON"}], "wires": [{"from": "t", "to": "y"}]}, "instance"),
        ({"blocks": [], "wires": [{"from": "a", "to": "1 + 2"}]}, "take a value"),
        ({"blocks": [], "wires": [{"from": "", "to": "b"}]}, "needs 'from'"),
        ({"blocks": [{"id": "t", "type": "TON", "instance": "1x"}],
          "wires": [{"from": "a", "to": "b"}]}, "instance name"),
    ])
    def test_refused(self, chart, word):
        with pytest.raises(plcopen.DiagramError) as exc:
            plcopen.cfc("Chart", chart)
        assert word in str(exc.value)

    def test_every_problem_is_named_at_once(self):
        with pytest.raises(plcopen.DiagramError) as exc:
            plcopen.cfc("Chart", {"blocks": [{"id": "a", "type": "AND"}],
                                  "wires": [{"from": "x", "to": "a"}, {"from": "a.Q", "to": "y"}]})
        assert "wires[0]" in str(exc.value) and "wires[1]" in str(exc.value)


BRANCHED = [
    {"step": "Init", "entry": "n := 0;"},
    {"transition": "xGo"},
    {"parallel": [[{"step": "Fill", "actions": [{"qualifier": "N", "code": "xValve := TRUE;"},
                                               {"qualifier": "p", "code": "n := n + 1;"}]}],
                  [{"step": "Heat"}, {"transition": "xWarm"}, {"step": "Hold"}]]},
    {"transition": "xFull"},
    {"step": "Check", "exit": "n := n + 1;"},
    {"alternative": [[{"transition": "xOk"}, {"step": "Done"}, {"transition": "TRUE"}],
                     [{"transition": "NOT xOk"}, {"jump": "Init"}]]},
]


def _sfc(xml):
    root = ET.fromstring(xml.encode("utf-8"))
    return root, [el for el in root.iter() if _local(el) == "SFC"][0]


def _ins(el):
    return [[(c.get("refLocalId"), c.get("formalParameter")) for c in p]
            for p in el if _local(p) == "connectionPointIn"]


class TestSfcBranches:
    def test_a_plain_sequence_is_written_as_before(self):
        xml = plcopen.sfc("S", [{"step": "A"}, {"transition": "x"}, {"step": "B"}, {"transition": "TRUE"}])
        assert "<actions>" not in xml and "Divergence" not in xml
        assert plcopen.parse(xml)["sequence"] == [
            {"step": "A"}, {"transition": "x"}, {"step": "B"}, {"transition": "TRUE"}, {"jump": "A"}]

    def test_a_parallel_branch_opens_once_per_path_and_closes_on_each_last_step(self):
        _, chart = _sfc(plcopen.sfc("S", BRANCHED))
        by_id = dict((el.get("localId"), el) for el in chart)
        div = [el for el in chart if _local(el) == "simultaneousDivergence"][0]
        conv = [el for el in chart if _local(el) == "simultaneousConvergence"][0]
        assert len([p for p in div if _local(p) == "connectionPointOut"]) == 2
        ends = [by_id[p[0][0]].get("name") for p in _ins(conv)]
        assert ends == ["Fill", "Hold"]
        assert all(p[0][1] == "sfc" for p in _ins(conv))
        starts = [el.get("name") for el in chart if _local(el) == "step"
                  and _ins(el)[0] and _ins(el)[0][0][0] == div.get("localId")]
        assert starts == ["Fill", "Heat"]

    def test_an_alternative_branch_closes_through_the_jump_of_a_path(self):
        _, chart = _sfc(plcopen.sfc("S", BRANCHED))
        by_id = dict((el.get("localId"), el) for el in chart)
        div = [el for el in chart if _local(el) == "selectionDivergence"][0]
        conv = [el for el in chart if _local(el) == "selectionConvergence"][0]
        assert by_id[_ins(div)[0][0][0]].get("name") == "Check"
        assert [_local(by_id[p[0][0]]) for p in _ins(conv)] == ["transition", "jumpStep"]
        last = [el for el in chart if _local(el) == "jumpStep"][-1]
        assert _ins(last)[0][0][0] == conv.get("localId") and last.get("targetName") == "Init"

    def test_step_code_becomes_actions_of_the_program(self):
        root, chart = _sfc(plcopen.sfc("S", BRANCHED))
        pou = [el for el in root.iter() if _local(el) == "pou"][0]
        assert [_local(c) for c in pou][:3] == ["interface", "actions", "body"]
        actions = dict((a.get("name"), "".join(a.itertext())) for a in pou[1])
        assert actions == {"Init_entry": "n := 0;", "Fill_N": "xValve := TRUE;",
                           "Fill_P": "n := n + 1;", "Check_exit": "n := n + 1;"}
        block = [el for el in chart if _local(el) == "actionBlock"][0]
        called = [(a.get("qualifier"), [r.get("name") for r in a if _local(r) == "reference"][0])
                  for a in block if _local(a) == "action"]
        assert called == [("N", "Fill_N"), ("P", "Fill_P")]
        for a in block:
            if _local(a) == "action":
                assert [_local(c) for c in a][:2] == ["relPosition", "reference"]

    def test_entry_and_exit_are_named_on_the_step(self):
        _, chart = _sfc(plcopen.sfc("S", BRANCHED))
        attrs = dict(((el.get("name"), a.get("guid")), a.text) for el in chart
                     if _local(el) == "step" for a in el.iter() if _local(a) == "attribute")
        assert attrs[("Init", plcopen.SFC_ENTRY)] == "Init_entry"
        assert attrs[("Check", plcopen.SFC_EXIT)] == "Check_exit"
        assert ("Fill", plcopen.SFC_ENTRY) not in attrs

    def test_action_names_stay_different(self):
        root, _ = _sfc(plcopen.sfc("S", [
            {"step": "A", "actions": [{"code": "x := 1;"}, {"code": "y := 1;"},
                                      {"name": "Mine", "qualifier": "S", "code": "z := 1;"}]},
            {"transition": "TRUE"}]))
        names = [a.get("name") for a in root.iter() if _local(a) == "action" and a.get("name")]
        assert names == ["A_N", "A_N2", "Mine"]

    def test_only_one_step_is_the_initial_one(self):
        _, chart = _sfc(plcopen.sfc("S", BRANCHED))
        assert [el.get("name") for el in chart if el.get("initialStep") == "true"] == ["Init"]

    def test_ids_are_different(self):
        _, chart = _sfc(plcopen.sfc("S", BRANCHED))
        ids = [el.get("localId") for el in chart.iter() if el.get("localId")]
        assert len(ids) == len(set(ids))

    def test_a_branched_chart_reads_back_in_the_form_it_was_written_in(self):
        read = plcopen.parse(plcopen.sfc("S", BRANCHED))
        assert read["language"] == "SFC" and read["editable"] is True
        assert [list(i)[0] for i in read["sequence"]] == [
            "step", "transition", "parallel", "transition", "step", "alternative", "jump"]
        assert plcopen.sfc("S", read["sequence"]) == plcopen.sfc("S", BRANCHED)


class TestSfcChecks:
    @pytest.mark.parametrize("sequence, word", [
        ([{"step": "A"}, {"alternative": [[{"transition": "x"}]]}], "at least two paths"),
        ([{"step": "A"}, {"transition": "x"},
          {"alternative": [[{"transition": "a"}], [{"transition": "b"}]]}], "follows a step"),
        ([{"step": "A"}, {"parallel": [[{"step": "B"}], [{"step": "C"}]]}], "follows a transition"),
        ([{"step": "A"}, {"alternative": [[{"step": "B"}, {"transition": "x"}],
                                          [{"transition": "y"}]]}], "follow a transition"),
        ([{"step": "A"}, {"alternative": [[{"transition": "x"}, {"step": "B"}],
                                          [{"transition": "y"}]]}], "end with a transition or a jump"),
        ([{"step": "A"}, {"transition": "x"},
          {"parallel": [[{"step": "B"}, {"transition": "y"}], [{"step": "C"}]]}], "end with a step"),
        ([{"step": "A"}, {"transition": "x"},
          {"parallel": [[{"step": "B"}], [{"step": "b"}]]}, {"transition": "y"}], "different"),
        ([{"step": "A"}, {"alternative": [[{"transition": "x"}, {"jump": "Nowhere"}],
                                          [{"transition": "y"}]]}], "not a step"),
        ([{"step": "A"}, {"alternative": [[{"transition": "x"}, {"jump": "A"}],
                                          [{"transition": "y"}, {"jump": "A"}]]},
          {"step": "B"}], "nothing can follow a jump"),
        ([{"step": "A"}, {"transition": "x"},
          {"parallel": [[{"step": "B"}], [{"step": "C"}]]}], "ends with a transition"),
        ([{"step": "A"}, {"alternative": [[{"transition": ""}], [{"transition": "y"}]]}], "condition"),
        ([{"step": "A", "entry": 5}, {"transition": "x"}], "Structured Text"),
        ([{"step": "A", "actions": [{"qualifier": "D", "code": "x := 1;"}]}, {"transition": "x"}],
         "qualifier"),
        ([{"step": "A", "actions": [{"qualifier": "N"}]}, {"transition": "x"}], "'code'"),
        ([{"step": "A", "actions": [{"name": "1bad", "code": ";"}]}, {"transition": "x"}], "not a name"),
        ([{"step": "A", "transition": "x"}], "one of"),
    ])
    def test_refused(self, sequence, word):
        with pytest.raises(plcopen.DiagramError) as exc:
            plcopen.sfc("S", sequence)
        assert word in str(exc.value)

    def test_the_place_of_the_problem_is_named(self):
        with pytest.raises(plcopen.DiagramError) as exc:
            plcopen.sfc("S", [{"step": "A"}, {"transition": "x"},
                              {"parallel": [[{"step": "B"}], [{"transition": "y"}]]},
                              {"transition": "z"}])
        assert "sequence[2].parallel[1][0]" in str(exc.value)

    def test_a_branch_that_ends_the_chart_gets_the_jump_to_the_first_step(self):
        _, chart = _sfc(plcopen.sfc("S", [
            {"step": "A"}, {"alternative": [[{"transition": "x"}], [{"transition": "y"}]]}]))
        assert [el.get("targetName") for el in chart if _local(el) == "jumpStep"] == ["A"]


class TestTools:
    def test_they_are_registered(self):
        specs = dict((t.name, t) for t in REGISTRY.specs())
        assert "codesys.pou.write_cfc" in specs
        item = specs["codesys.pou.write_sfc"].input_schema["properties"]["sequence"]["items"]
        for key in ("alternative", "parallel", "entry", "exit", "actions"):
            assert key in item["properties"]

    def test_descriptions_no_longer_say_it_cannot_be_done(self):
        specs = dict((t.name, t) for t in REGISTRY.specs())
        assert "not written" not in specs["codesys.pou.write_sfc"].description
        assert "pou.write_cfc" in specs["codesys.pou.read_diagram"].description


class TestRegistryFile:
    """server.json is what MCP directories read."""

    def _load(self):
        import json
        from pathlib import Path
        root = Path(__file__).resolve().parent.parent
        return root, json.loads((root / "server.json").read_text(encoding="utf-8"))

    def test_it_names_the_version_being_released(self):
        import re
        root, data = self._load()
        version = re.search(r'^version = "([^"]+)"', (root / "pyproject.toml").read_text(encoding="utf-8"),
                            re.MULTILINE).group(1)
        assert data["version"] == version
        assert [p["version"] for p in data["packages"]] == [version]

    def test_the_readme_carries_the_name_the_registry_checks(self):
        root, data = self._load()
        assert "mcp-name: %s" % data["name"] in (root / "README.md").read_text(encoding="utf-8")
        assert len(data["description"]) <= 100

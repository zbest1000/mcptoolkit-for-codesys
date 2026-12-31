"""Continuous function chart: pins, pages, marks, places, run order, and
reading a chart back in the form it is written in."""
import copy
import json
import random
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from mcptoolkit_for_codesys import plcopen
from mcptoolkit_for_codesys.schemas import Result
from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext

FIXTURES = Path(__file__).parent / "fixtures" / "diagrams"
INSTALLS = ("sp22", "sp20", "sp19")

# The charts the live test writes (tests/integration): the exports in
# tests/fixtures/diagrams are what CODESYS made of them.
LINE = {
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
TYPES = {
    "FbCount": {"kind": "function_block", "inputs": ["xUp"], "outputs": ["xDone"],
                "in_outs": ["nTotal"]},
    "Scale": {"kind": "function", "inputs": ["rIn", "rFactor"], "outputs": [], "in_outs": []},
}
STEPS = {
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
TON = {"blocks": [{"id": "t", "type": "TON", "instance": "t1"}],
       "wires": [{"from": "xA", "to": "t.IN"}, {"from": "t", "to": "xOut"}]}


def _local(el):
    return el.tag.rsplit("}", 1)[-1]


def _chart(xml):
    root = ET.fromstring(xml.encode("utf-8"))
    return [el for el in root.iter() if _local(el) == "CFC"][0]


def _blocks(xml):
    return dict((b.get("instanceName") or b.get("typeName"), b)
                for b in _chart(xml) if _local(b) == "block")


def _pins(block, side):
    return [v.get("formalParameter") for part in block if _local(part) == side for v in part]


def _refused(chart, types=None):
    with pytest.raises(plcopen.DiagramError) as exc:
        plcopen.cfc("Chart", chart, interfaces=types)
    return str(exc.value)


def _nodes(chart, types=None):
    return plcopen._cfc_plan(copy.deepcopy(chart), types)["nodes"]


def _overlaps(nodes):
    out = []
    for i, a in enumerate(nodes):
        for b in nodes[i + 1:]:
            if a["page"] == b["page"] and plcopen._cfc_overlap(a, b):
                out.append((a["where"], b["where"]))
    return out


class TestPinsOfStandardBlocks:
    def test_every_pin_is_written_in_the_order_it_is_declared(self):
        block = _blocks(plcopen.cfc("Chart", TON))["t1"]
        assert _pins(block, "inputVariables") == ["IN", "PT"]
        assert _pins(block, "outputVariables") == ["Q", "ET"]

    def test_the_order_does_not_depend_on_the_order_of_the_wires(self):
        chart = {"blocks": [{"id": "c", "type": "ctud", "instance": "c1"}],
                 "wires": [{"from": "5", "to": "c.pv"}, {"from": "c.CV", "to": "n"},
                           {"from": "xUp", "to": "c.CU"}, {"from": "c.qu", "to": "x"}]}
        block = _blocks(plcopen.cfc("Chart", chart))["c1"]
        assert _pins(block, "inputVariables") == ["CU", "CD", "RESET", "LOAD", "PV"]
        assert _pins(block, "outputVariables") == ["QU", "QD", "CV"]

    @pytest.mark.parametrize("kind, ins, outs", [
        ("TON", ["IN", "PT"], ["Q", "ET"]), ("TOF", ["IN", "PT"], ["Q", "ET"]),
        ("TP", ["IN", "PT"], ["Q", "ET"]), ("R_TRIG", ["CLK"], ["Q"]), ("F_TRIG", ["CLK"], ["Q"]),
        ("RS", ["SET", "RESET1"], ["Q1"]), ("SR", ["SET1", "RESET"], ["Q1"]),
        ("CTU", ["CU", "RESET", "PV"], ["Q", "CV"]), ("CTD", ["CD", "LOAD", "PV"], ["Q", "CV"]),
        ("CTUD", ["CU", "CD", "RESET", "LOAD", "PV"], ["QU", "QD", "CV"]),
    ])
    def test_the_table(self, kind, ins, outs):
        chart = {"blocks": [{"id": "b", "type": kind, "instance": "fb"}],
                 "wires": [{"from": "x", "to": "b." + ins[0]}, {"from": "b." + outs[0], "to": "y"}]}
        block = _blocks(plcopen.cfc("Chart", chart))["fb"]
        assert _pins(block, "inputVariables") == ins and _pins(block, "outputVariables") == outs

    @pytest.mark.parametrize("kind, pin, first", [("TON", "Q", "IN"), ("RS", "Q1", "SET"),
                                                  ("SR", "Q1", "SET1"), ("CTU", "Q", "CU")])
    def test_a_wire_that_names_no_output_takes_q_or_q1(self, kind, pin, first):
        chart = {"blocks": [{"id": "b", "type": kind, "instance": "fb"}],
                 "wires": [{"from": "x", "to": "b." + first}, {"from": "b", "to": "y"}]}
        names = [c.get("formalParameter") for el in _chart(plcopen.cfc("Chart", chart))
                 if _local(el) == "connector" for c in el.iter() if _local(c) == "connection"]
        assert sorted(names) == sorted(["x", pin])

    def test_ctud_has_no_output_to_take_without_a_name(self):
        text = _refused({"blocks": [{"id": "c", "type": "CTUD", "instance": "c1"}],
                         "wires": [{"from": "x", "to": "c.CU"}, {"from": "c", "to": "y"}]})
        assert "wires[1]: name the output of c, for example 'c.QU'" in text

    def test_a_pin_the_block_does_not_have_is_refused_with_the_names_it_has(self):
        text = _refused({"blocks": [{"id": "t", "type": "TON", "instance": "t1"}],
                         "wires": [{"from": "x", "to": "t.EN"}, {"from": "t.Q1", "to": "y"}]})
        assert "wires[0]: t (TON) has no input 'EN'. Its inputs are: IN, PT." in text
        assert "wires[1]: t (TON) has no output 'Q1'. Its outputs are: Q, ET." in text

    def test_the_pins_to_show_can_be_listed(self):
        chart = {"blocks": [{"id": "t", "type": "TON", "instance": "t1", "outputs": ["Q"],
                             "inputs": ["pt", "IN"]}],
                 "wires": [{"from": "xA", "to": "t.IN"}, {"from": "t", "to": "xOut"}]}
        block = _blocks(plcopen.cfc("Chart", chart))["t1"]
        assert _pins(block, "inputVariables") == ["PT", "IN"]
        assert _pins(block, "outputVariables") == ["Q"]
        text = _refused(dict(chart, wires=chart["wires"] + [{"from": "t.ET", "to": "tEt"}]))
        assert "ET is left out of the pins listed for t" in text
        text = _refused({"blocks": [dict(chart["blocks"][0], inputs=["IN", "XX"])],
                         "wires": chart["wires"]})
        assert "TON has no input 'XX'. Its inputs are: IN, PT." in text

    def test_a_pin_without_a_wire_is_written_empty(self):
        block = _blocks(plcopen.cfc("Chart", TON))["t1"]
        pt = [v for part in block if _local(part) == "inputVariables" for v in part][1]
        assert [_local(c) for c in pt[0]] == ["relPosition"]
        assert pt[0][0].get("y") == "1"

    def test_a_function_block_needs_an_instance(self):
        text = _refused({"blocks": [{"id": "t", "type": "TON"}],
                         "wires": [{"from": "x", "to": "t.IN"}]})
        assert "blocks[0] (t): TON is a function block and needs an 'instance'" in text

    def test_an_operator_has_no_instance(self):
        assert "AND is an operator and has no instance" in _refused(
            {"blocks": [{"id": "a", "type": "and", "instance": "x1"}],
             "wires": [{"from": "x", "to": "a.In1"}]})


class TestOperators:
    @pytest.mark.parametrize("kind, count, word", [
        ("NOT", 2, "NOT takes 1 input, not 2"), ("GT", 3, "GT takes 2 inputs, not 3"),
        ("SEL", 2, "SEL takes 3 inputs, not 2"), ("AND", 1, "AND takes 2 or more inputs, not 1"),
        ("MUX", 2, "MUX takes 3 or more inputs, not 2"), ("LIMIT", 4, "LIMIT takes 3 inputs, not 4"),
    ])
    def test_the_number_of_inputs_is_checked(self, kind, count, word):
        wires = [{"from": "v%d" % k, "to": "b.In%d" % k} for k in range(1, count + 1)]
        assert word in _refused({"blocks": [{"id": "b", "type": kind}],
                                 "wires": wires + [{"from": "b", "to": "y"}]})

    def test_every_operator_has_a_number_of_inputs(self):
        assert set(plcopen.CFC_ARITY) == set(plcopen.CFC_OPERATORS)

    def test_the_result_is_named_as_codesys_exports_it(self):
        chart = {"blocks": [{"id": "a", "type": "ADD"}],
                 "wires": [{"from": "1", "to": "a.In1"}, {"from": "2", "to": "a.In2"},
                           {"from": "3", "to": "a.In3"}, {"from": "a", "to": "n"}]}
        xml = plcopen.cfc("Chart", chart)
        assert _pins(_blocks(xml)["ADD"], "outputVariables") == ["Out1"]
        assert 'refLocalId="0" formalParameter=""' in xml      # the connector names it ""

    def test_a_pin_may_stay_open_when_the_pins_are_listed(self):
        chart = {"blocks": [{"id": "a", "type": "AND", "inputs": ["In1", "In2", "In3"]}],
                 "wires": [{"from": "x", "to": "a.In1"}, {"from": "a", "to": "y"}]}
        assert _pins(_blocks(plcopen.cfc("Chart", chart))["AND"], "inputVariables") == [
            "In1", "In2", "In3"]
        assert "a wire goes to In4, and 'inputs' lists 3" in _refused(
            dict(chart, wires=chart["wires"] + [{"from": "z", "to": "a.In4"}]))
        assert "the inputs of AND are In1, In2, ... in that order" in _refused(
            {"blocks": [{"id": "a", "type": "AND", "inputs": ["In2", "In1"]}], "wires": chart["wires"]})

    def test_en_and_eno(self):
        chart = {"blocks": [{"id": "a", "type": "ADD", "en": True},
                            {"id": "t", "type": "TON", "instance": "t1", "en": True}],
                 "wires": [{"from": "xGo", "to": "a.EN"}, {"from": "1", "to": "a.In1"},
                           {"from": "2", "to": "a.In2"}, {"from": "a", "to": "n"},
                           {"from": "a.ENO", "to": "t.EN"}, {"from": "a.eno", "to": "t.IN"},
                           {"from": "t.ENO", "to": "xRan"}]}
        xml = plcopen.cfc("Chart", chart)
        blocks = _blocks(xml)
        # With EN in front CODESYS counts it as the first input and output.
        assert _pins(blocks["ADD"], "inputVariables") == ["EN", "In2", "In3"]
        assert _pins(blocks["ADD"], "outputVariables") == ["ENO", "Out2"]
        assert _pins(blocks["t1"], "inputVariables") == ["EN", "IN", "PT"]
        assert _pins(blocks["t1"], "outputVariables") == ["ENO", "Q", "ET"]
        read = plcopen.parse(xml)
        assert read["editable"] is True
        assert {"from": "in_1", "to": "add1.In1"} in read["chart"]["wires"]
        assert {"from": "add1.ENO", "to": "t1.EN"} in read["chart"]["wires"]
        assert [b.get("en") for b in read["chart"]["blocks"]] == [True, True]

    def test_en_on_a_function_is_not_written(self):
        assert "EN and ENO on a function are not written" in _refused(
            {"blocks": [{"id": "f", "type": "Scale", "en": True}],
             "wires": [{"from": "x", "to": "f.rIn"}]}, TYPES)

    def test_a_pin_of_an_operator_that_is_not_one(self):
        text = _refused({"blocks": [{"id": "a", "type": "AND"}],
                         "wires": [{"from": "x", "to": "a.EN"}, {"from": "a.ENO", "to": "y"}]})
        assert "wires[0]: the inputs of a are In1, In2, ..." in text
        assert "wires[1]: a is an operator and has one result; write 'a'." in text


class TestPinsFromTheProject:
    def test_a_function_block_of_the_project(self):
        chart = {"blocks": [{"id": "c", "type": "FbCount", "instance": "fb1"}],
                 "wires": [{"from": "n", "to": "c.nTotal"}, {"from": "c.xDone", "to": "y"}]}
        xml, notes = plcopen.cfc_written("Chart", chart, interfaces=TYPES)
        block = _blocks(xml)["fb1"]
        assert notes == []
        assert _pins(block, "inputVariables") == ["xUp"]
        assert _pins(block, "inOutVariables") == ["nTotal"]
        assert _pins(block, "outputVariables") == ["xDone"]
        inout = [v for part in block if _local(part) == "inOutVariables" for v in part][0]
        assert [_local(c) for c in inout] == ["connectionPointIn", "connectionPointOut"]
        assert [_local(c) for c in inout[0]] == ["relPosition", "connection"]

    def test_a_function_has_the_names_of_its_parameters_and_its_own_name_as_result(self):
        chart = {"blocks": [{"id": "s", "type": "Scale"}],
                 "wires": [{"from": "2.0", "to": "s.rfactor"}, {"from": "r", "to": "s.rIn"},
                           {"from": "s", "to": "rOut"}]}
        xml, notes = plcopen.cfc_written("Chart", chart, interfaces=TYPES)
        block = _blocks(xml)["Scale"]
        assert notes == []
        assert _pins(block, "inputVariables") == ["rIn", "rFactor"]
        assert _pins(block, "outputVariables") == ["Scale"]
        assert [e.text for e in block.iter() if _local(e) == "CallType"] == ["function"]
        assert 'formalParameter="Scale"/></connectionPointIn></connector>' in xml

    def test_unknown_pins_of_a_known_type_are_refused_with_its_names(self):
        text = _refused({"blocks": [{"id": "c", "type": "FbCount", "instance": "fb1"},
                                    {"id": "s", "type": "Scale"}],
                         "wires": [{"from": "x", "to": "c.xDown"}, {"from": "c.xReady", "to": "y"},
                                   {"from": "r", "to": "s.In1"}, {"from": "s.Out", "to": "z"}]}, TYPES)
        assert "wires[0]: c (FbCount) has no input 'xDown'. Its inputs are: xUp, nTotal." in text
        assert "wires[1]: c (FbCount) has no output 'xReady'. Its outputs are: xDone." in text
        assert "wires[2]: s (Scale) has no input 'In1'. Its inputs are: rIn, rFactor." in text
        assert "wires[3]: s is a function and has one result; write 's'." in text

    def test_the_kind_of_the_type_is_checked(self):
        assert "Scale is a function and has no instance" in _refused(
            {"blocks": [{"id": "s", "type": "Scale", "instance": "fb"}],
             "wires": [{"from": "x", "to": "s.rIn"}]}, TYPES)
        assert "FbCount is a function block and needs an 'instance'" in _refused(
            {"blocks": [{"id": "s", "type": "FbCount"}], "wires": [{"from": "x", "to": "s.xUp"}]},
            TYPES)

    def test_a_wire_out_of_an_in_out_pin_is_refused(self):
        assert "nTotal is an in-out pin of c. A wire out of an in-out pin is not written." in _refused(
            {"blocks": [{"id": "c", "type": "FbCount", "instance": "fb1"}],
             "wires": [{"from": "c.nTotal", "to": "y"}]}, TYPES)

    def test_a_type_that_is_not_found_is_written_as_given_and_said(self):
        chart = {"blocks": [{"id": "g", "type": "Mystery", "instance": "fb"}],
                 "wires": [{"from": "b", "to": "g.xSecond"}, {"from": "a", "to": "g.xFirst"},
                           {"from": "g.xOut", "to": "y"}]}
        xml, notes = plcopen.cfc_written("Chart", chart)
        block = _blocks(xml)["fb"]
        assert _pins(block, "inputVariables") == ["xSecond", "xFirst"]
        assert _pins(block, "outputVariables") == ["xOut"]
        assert notes == [
            "The pins of Mystery are not known here: Mystery was not found in the project. g was "
            "written with the pins the chart gives it: xSecond, xFirst, xOut. CODESYS checks them "
            "when it builds."]

    def test_no_note_when_the_chart_lists_the_pins(self):
        chart = {"blocks": [{"id": "g", "type": "Mystery", "instance": "fb",
                             "inputs": ["xFirst", "xSecond"], "outputs": ["xOut"]}],
                 "wires": [{"from": "b", "to": "g.xSecond"}, {"from": "g.xOut", "to": "y"}]}
        xml, notes = plcopen.cfc_written("Chart", chart)
        assert notes == []
        assert _pins(_blocks(xml)["fb"], "inputVariables") == ["xFirst", "xSecond"]
        assert "g (Mystery) has no input 'xThird'. Its inputs are: xFirst, xSecond." in _refused(
            dict(chart, wires=[{"from": "b", "to": "g.xThird"}]))

    def test_the_types_to_ask_the_project_about(self):
        assert plcopen.cfc_types(LINE) == ["FbCount", "Scale"]
        assert plcopen.cfc_types(TON) == [] and plcopen.cfc_types(None) == []
        assert plcopen.cfc_types({"blocks": [{"type": "Util.BLINK"}, {"type": "util.blink"}, 3]}) == [
            "Util.BLINK"]


class TestInterfaceOf:
    def test_a_function_block(self):
        assert plcopen.interface_of(
            "{attribute 'qualified_only'}\n(* VAR_INPUT x : BOOL; END_VAR *)\n"
            "FUNCTION_BLOCK PUBLIC FbCount EXTENDS Base\nVAR_INPUT\n\txUp, xDown : BOOL; // up\n"
            "\tnStep AT %IW0 : INT := 1;\n\t{attribute 'hide'}\n\txSecret : BOOL;\n"
            "\tsText : STRING := 'a; b : c';\nEND_VAR\nVAR_IN_OUT\n\tnTotal : INT;\nEND_VAR\n"
            "VAR_OUTPUT\n\txDone : BOOL;\nEND_VAR\nVAR_INPUT CONSTANT\n\tnMax : INT := 3;\nEND_VAR\n"
            "VAR\n\ti : INT;\nEND_VAR") == {
                "kind": "function_block", "name": "FbCount",
                "inputs": ["xUp", "xDown", "nStep", "sText", "nMax"], "outputs": ["xDone"],
                "in_outs": ["nTotal"], "extends": "Base"}

    def test_a_function(self):
        assert plcopen.interface_of("FUNCTION Scale : REAL\nVAR_INPUT\n\trIn : REAL;\n"
                                    "\trFactor : REAL;\nEND_VAR") == {
            "kind": "function", "name": "Scale", "inputs": ["rIn", "rFactor"], "outputs": [],
            "in_outs": []}

    @pytest.mark.parametrize("text", ["PROGRAM Main\nVAR_INPUT\n x : BOOL;\nEND_VAR", "", None,
                                      "TYPE T : STRUCT\n x : BOOL;\nEND_STRUCT\nEND_TYPE"])
    def test_anything_else_has_no_pins(self, text):
        assert plcopen.interface_of(text) is None


class TestElements:
    def test_one_input_feeds_several_pins(self):
        chart = {"blocks": [{"id": "a", "type": "AND"}],
                 "inputs": [{"id": "go", "expression": "xGo"}],
                 "wires": [{"from": "go", "to": "a.In1"}, {"from": "go", "to": "a.In2"},
                           {"from": "a", "to": "y"}]}
        cfc = _chart(plcopen.cfc("Chart", chart))
        assert [_local(e) for e in cfc].count("inVariable") == 1
        assert [_local(e) for e in cfc].count("connector") == 3
        read = plcopen.parse(plcopen.cfc("Chart", chart))["chart"]
        assert read["wires"][:2] == [{"from": "in_xGo", "to": "and1.In1"},
                                     {"from": "in_xGo", "to": "and1.In2"}]

    def test_an_input_named_like_a_pin_of_a_box(self):
        # 'tonDelay.ET' as a variable, beside a box whose id is tonDelay.
        chart = {"blocks": [{"id": "tonDelay", "type": "TON", "instance": "tonDelay"}],
                 "inputs": [{"id": "elapsed", "expression": "GVL.tonDelay.ET"}],
                 "wires": [{"from": "x", "to": "tonDelay.IN"}, {"from": "elapsed", "to": "tShown"}]}
        read = plcopen.parse(plcopen.cfc("Chart", chart))["chart"]
        assert {"from": "in_GVL_tonDelay_ET", "to": "out_tShown"} in read["wires"]

    def test_negated_pins_and_stored_outputs(self):
        chart = {"blocks": [{"id": "a", "type": "AND"}],
                 "inputs": [{"id": "i", "expression": "xA", "negate": True}],
                 "outputs": [{"id": "s", "expression": "xOut", "store": "set"},
                             {"id": "r", "expression": "xOut", "store": "reset"}],
                 "wires": [{"from": "i", "to": "a.In1"}, {"from": "xB", "to": "a.In2", "negate": True},
                           {"from": "a", "to": "s"}, {"from": "xC", "to": "r", "negate": True}]}
        xml = plcopen.cfc("Chart", chart)
        assert '<variable formalParameter="In2" negated="true">' in xml
        assert '<variable formalParameter="In1">' in xml
        assert xml.count('<inVariable localId="1" negated="true">') == 1
        assert 'executionOrderId="3" storage="set">' in xml
        assert 'executionOrderId="1" negated="true" storage="reset">' in xml
        read = plcopen.parse(xml)
        assert read["editable"] is True
        assert plcopen.cfc_same(xml, plcopen.cfc("Chart", read["chart"])) == []
        assert {"from": "in_xC", "to": "out_xOut", "negate": True} in read["chart"]["wires"]

    def test_negate_is_for_boxes_and_outputs(self):
        text = _refused({"blocks": [{"id": "c", "type": "FbCount", "instance": "fb"}],
                         "marks": [{"id": "m", "name": "M"}, {"id": "n", "name": "M"}],
                         "returns": [{"id": "r", "order": 3}],
                         "outputs": [{"id": "o", "expression": "y", "order": 2}],
                         "wires": [{"from": "x", "to": "m", "negate": True},
                                   {"from": "n", "to": "r", "negate": True},
                                   {"from": "v", "to": "c.nTotal", "negate": True},
                                   {"from": "c.xDone", "to": "o"}]},
                        dict(TYPES, FbCount=dict(TYPES["FbCount"])))
        assert "wires[0]: 'negate' is for a wire into a box or an output." in text
        assert "wires[1]: 'negate' is for a wire into a box or an output." in text
        assert "wires[2]: an in-out pin cannot be negated." in text

    def test_ids_are_unique_across_all_kinds(self):
        text = _refused({"blocks": [{"id": "a", "type": "NOT"}],
                         "inputs": [{"id": "A", "expression": "x"}],
                         "wires": [{"from": "x", "to": "a.In1"}]})
        assert "The id A is used twice (blocks[0] (a) and inputs[1])." not in text
        assert "The id A is used twice (blocks[0] (a) and inputs[0])." in text

    @pytest.mark.parametrize("chart, word", [
        ({"inputs": [{"id": "i"}], "wires": []}, "inputs[0] (i) needs an 'expression'"),
        ({"outputs": [{"id": "o", "expression": "1 + 2"}], "wires": []},
         "outputs[0] (o) needs an 'expression': the variable that is written"),
        ({"outputs": [{"id": "o", "expression": "y"}], "wires": []},
         "outputs[0] (o) has no wire going into it"),
        ({"outputs": [{"id": "o", "expression": "y", "store": "keep"}],
          "wires": [{"from": "x", "to": "o"}]}, "'store' is set or reset"),
        ({"comments": [{"text": " "}], "wires": []}, "comments[0] needs a 'text'"),
        ({"comments": [{"id": "c", "text": "hello"}], "wires": [{"from": "x", "to": "c"}]},
         "wires[0]: c is a comment. A comment has no wires."),
        ({"inputs": [{"id": "i", "expression": "x"}], "wires": [{"from": "y", "to": "i"}]},
         "wires[0]: i is an input. Nothing goes into it."),
        ({"outputs": [{"id": "o", "expression": "x"}],
          "wires": [{"from": "y", "to": "o"}, {"from": "o", "to": "z"}]},
         "wires[1]: o is an output. Nothing comes out of it."),
        ({"inputs": [{"id": "i", "expression": "x"}], "wires": [{"from": "i.Q", "to": "y"}]},
         "wires[0]: i has no pins. Write 'i'."),
        ({"blocks": [{"id": "a", "type": "NOT", "colour": "red"}], "wires": [{"from": "x", "to": "a.In1"}]},
         "blocks[0] (a) has no 'colour'. It can have: id, type, instance, en, inputs, outputs, "
         "in_outs, order, page, x, y."),
        ({"wires": [{"from": "a", "to": "b", "via": "c"}]},
         "wires[0] has no 'via'. A wire has: from, to, negate."),
        ({"boxes": [], "wires": [{"from": "a", "to": "b"}]}, "chart has no 'boxes'"),
        ({"blocks": {"id": "a"}, "wires": [{"from": "a", "to": "b"}]}, "chart.blocks is a list"),
        ({"blocks": [{"id": "a", "type": "NOT", "order": 0}], "wires": [{"from": "x", "to": "a.In1"}]},
         "'order' is a whole number from 1"),
        ({"blocks": [{"id": "a", "type": "TON", "instance": "t", "inputs": ["IN", "in"]}],
          "wires": [{"from": "x", "to": "a.IN"}]}, "'inputs' is a list of pin names, each once"),
    ])
    def test_refused(self, chart, word):
        assert word in _refused(chart)

    def test_every_problem_is_named_at_once(self):
        text = _refused({
            "pages": [{"width": 10}],
            "blocks": [{"id": "t", "type": "TON", "instance": "t1", "page": 3},
                       {"id": "a", "type": "GT", "x": 1}],
            "marks": [{"id": "m", "name": "Go"}],
            "wires": [{"from": "x", "to": "t.CLK"}, {"from": "m", "to": "a.In1"},
                      {"from": "1", "to": "a.In2"}, {"from": "2", "to": "a.In3"}]})
        for word in ("pages[0]: 'width' is a whole number of grid units, 24 or more.",
                     "blocks[0] (t): page 3 does not exist. The chart has 1 page, counted from 1.",
                     "blocks[1] (a): 'x' and 'y' go together",
                     "wires[0]: t (TON) has no input 'CLK'. Its inputs are: IN, PT.",
                     "blocks[1] (a): GT takes 2 inputs, not 3.",
                     "marks[0] (m): the mark Go has no source."):
            assert word in text, (word, text)


class TestMarks:
    CHART = {"blocks": [{"id": "a", "type": "NOT"}, {"id": "b", "type": "NOT"}],
             "marks": [{"id": "src", "name": "Go"}, {"id": "snk", "name": "go"}],
             "wires": [{"from": "x", "to": "a.In1"}, {"from": "a", "to": "src"},
                       {"from": "snk", "to": "b.In1"}, {"from": "snk", "to": "z"},
                       {"from": "b", "to": "y"}]}

    def test_the_kind_follows_from_the_wires(self):
        cfc = _chart(plcopen.cfc("Chart", self.CHART))
        marks = [el for el in cfc if _local(el) == "vendorElement"]
        kinds = [[e.text for e in m.iter() if _local(e) == "ElementType"][0] for m in marks]
        assert kinds == ["sourceConnectionMark", "sinkConnectionMark"]
        # As CODESYS exports them: a source has only inputs, a sink only outputs.
        assert [[_local(c) for c in m] for m in marks] == [
            ["position", "alternativeText", "inputVariables", "addData"],
            ["position", "alternativeText", "outputVariables", "addData"]]
        assert [m.get("executionOrderId") for m in marks] == [None, None]
        named = [c.get("formalParameter") for el in cfc if _local(el) == "connector"
                 for c in el.iter() if _local(c) == "connection"]
        assert named.count("go") == 2          # one connector per wire out of the sink

    def test_a_mark_works_without_pages(self):
        read = plcopen.parse(plcopen.cfc("Chart", self.CHART))
        assert read["editable"] is True
        assert [(m["id"], m["name"], m["kind"]) for m in read["chart"]["marks"]] == [
            ("src_Go", "Go", "source"), ("sink_go", "go", "sink")]

    def test_what_runs_after_a_sink_runs_after_what_feeds_its_source(self):
        chart = copy.deepcopy(self.CHART)
        chart["blocks"].reverse()
        order = dict((n["id"], n["order"]) for n in _nodes(chart) if n.get("order") and n["id"])
        assert order["a"] < order["b"]

    @pytest.mark.parametrize("marks, wires, word", [
        ([{"id": "m", "name": "Go"}], [{"from": "x", "to": "m"}, {"from": "m", "to": "y"}],
         "marks[0] (m) has wires going in and coming out"),
        ([{"id": "m", "name": "Go"}], [{"from": "x", "to": "y"}],
         "marks[0] (m) has no wire. Give it one, or say its 'kind': source or sink."),
        ([{"id": "m", "name": "Go", "kind": "sink"}], [{"from": "x", "to": "m"}],
         "marks[0] (m) is a sink by its 'kind' and a source by its wires."),
        ([{"id": "m", "name": "Go"}, {"id": "n", "name": "GO"}],
         [{"from": "x", "to": "m"}, {"from": "y", "to": "n"}],
         "marks[1] (n): the mark GO already has a source (marks[0] (m)). A name has one."),
        ([{"id": "m", "name": "Go"}], [{"from": "m", "to": "y"}],
         "marks[0] (m): the mark Go has no source."),
        ([{"id": "m", "name": "Go"}], [{"from": "x", "to": "m"}, {"from": "z", "to": "m"}],
         "wires[1]: m already has a wire going into it (wires[0]). An input takes one."),
        ([{"id": "m", "name": "not a name"}], [{"from": "x", "to": "m"}], "marks[0] (m) needs a 'name'"),
        ([{"id": "m", "name": "Go", "kind": "source"}], [{"from": "x", "to": "y"}],
         "marks[0] (m) is a source and has no wire going into it."),
    ])
    def test_refused(self, marks, wires, word):
        assert word in _refused({"marks": marks, "wires": wires})

    def test_a_sink_nothing_uses_can_be_kept(self):
        chart = {"marks": [{"id": "m", "name": "Go"}, {"id": "n", "name": "Go", "kind": "sink"}],
                 "wires": [{"from": "x", "to": "m"}]}
        read = plcopen.parse(plcopen.cfc("Chart", chart))
        assert read["editable"] is True and len(read["chart"]["marks"]) == 2


class TestJumpsLabelsAndReturns:
    def test_they_are_written_as_plcopen_names_them(self):
        xml = plcopen.cfc("Chart", STEPS)
        assert '<jump localId="10" executionOrderId="1" label="Past">' in xml
        assert '<label localId="11" executionOrderId="4" label="Past">' in xml
        assert '<return localId="12" executionOrderId="10">' in xml

    def test_they_need_a_run_order(self):
        chart = copy.deepcopy(STEPS)
        for key in ("blocks", "outputs", "jumps", "labels", "returns"):
            for item in chart[key]:
                item.pop("order")
        assert "A chart with a jump, a label or a return needs an 'order' on every box" in _refused(chart)

    @pytest.mark.parametrize("change, word", [
        (lambda c: c["labels"].pop(), "jumps[0] (j) jumps to Past, and the chart has no label of that name"),
        (lambda c: c["labels"].append({"id": "l2", "label": "PAST", "order": 20}),
         "labels[1] (l2): the label PAST is there already (labels[0] (l))."),
        (lambda c: c["wires"].pop(0), "jumps[0] (j) has no wire going into it."),
        (lambda c: c["wires"].pop(), "returns[0] (r) has no wire going into it."),
        (lambda c: c["wires"].append({"from": "x", "to": "l"}), "l is a label. A label has no wires."),
        (lambda c: c["wires"].append({"from": "j", "to": "y"}), "j is a jump. Nothing comes out of it."),
        (lambda c: c["jumps"][0].pop("label"), "jumps[0] (j) needs a 'label': the name of the place to jump to."),
        (lambda c: c["returns"][0].update(order=9), "outputs[5] (off) and returns[0] (r) both have order 9."),
        (lambda c: c["blocks"][0].pop("order"),
         "'order' is given for some elements and not for others: blocks[0] (a1)."),
    ])
    def test_refused(self, change, word):
        chart = copy.deepcopy(STEPS)
        change(chart)
        assert word in _refused(chart)


class TestPages:
    def test_a_page_is_a_vendor_element_with_its_size(self):
        cfc = _chart(plcopen.cfc("Chart", LINE, interfaces=TYPES))
        assert cfc.get("page-oriented") == "true"
        pages = [el for el in cfc if [e for e in el.iter() if _local(e) == "page"]]
        assert [p.get("localId") for p in pages] == ["0", "1", "2"]
        assert [dict([e for e in p.iter() if _local(e) == "page"][0].attrib) for p in pages] == [
            {"name": "Start", "description": "", "marginwidth": "12", "width": "72", "height": "96",
             "index": "0"},
            {"name": "Motor", "description": "", "marginwidth": "12", "width": "72", "height": "96",
             "index": "1"},
            {"name": "Totals", "description": "", "marginwidth": "14", "width": "90", "height": "60",
             "index": "2"}]

    def test_every_element_but_a_connector_names_its_page_and_area(self):
        cfc = _chart(plcopen.cfc("Chart", LINE, interfaces=TYPES))
        for el in cfc:
            info = [e for e in el.iter() if _local(e) == "pageInfo"]
            if _local(el) == "connector" or [e for e in el.iter() if _local(e) == "page"]:
                assert not info
            else:
                assert len(info) == 1 and info[0].get("pageId") in ("0", "1", "2")
        areas = {}
        for el in cfc:
            for e in el.iter():
                if _local(e) == "pageInfo":
                    areas.setdefault(_local(el), set()).add(e.get("pageArea"))
        # Spelled as CODESYS exports them.
        assert areas == {"inVariable": {"leftMargin"}, "outVariable": {"rightMargin"},
                         "block": {"content"}, "comment": {"content"},
                         "vendorElement": {"leftMargin", "rightMargin"}}

    def test_a_variable_without_an_id_takes_the_page_of_what_it_is_wired_to(self):
        chart = plcopen.parse(plcopen.cfc("Chart", LINE, interfaces=TYPES))["chart"]
        pages = dict((e["expression"], e["page"]) for e in chart["inputs"] + chart["outputs"])
        assert pages["rSpeed"] == 3 and pages["xMotor"] == 2 and pages["wStarts"] == 2

    def test_a_wire_across_pages_is_refused(self):
        text = _refused({"pages": [{}, {}], "blocks": [{"id": "a", "type": "NOT", "page": 1},
                                                       {"id": "b", "type": "NOT", "page": 2}],
                         "wires": [{"from": "x", "to": "a.In1"}, {"from": "a", "to": "b.In1"},
                                   {"from": "b", "to": "y"}]})
        assert ("wires[1] runs from page 1 to page 2. A wire stays on its page. Join the pages with "
                "two marks of one name: a wire into the mark on page 1, and a wire out of the mark "
                "on page 2.") in text

    @pytest.mark.parametrize("chart, word", [
        ({"blocks": [{"id": "a", "type": "NOT", "page": 1}], "wires": [{"from": "x", "to": "a.In1"}]},
         "blocks[0] (a) has a 'page', and the chart has no 'pages'."),
        ({"inputs": [{"id": "i", "expression": "x", "area": "left"}], "wires": [{"from": "i", "to": "y"}]},
         "inputs[0] (i) has an 'area', and the chart has no 'pages'."),
        ({"pages": [{}], "inputs": [{"id": "i", "expression": "x", "area": "top"}],
          "wires": [{"from": "i", "to": "y"}]}, "'area' is one of: left, content, right."),
        ({"pages": [{"margin": 33}], "wires": [{"from": "a", "to": "b"}]},
         "pages[0]: a width of 72 leaves no room between two margins of 33."),
        ({"pages": [{"size": 3}], "wires": [{"from": "a", "to": "b"}]},
         "pages[0] has no 'size'. A page has: name, description, width, height, margin."),
        ({"pages": ["one"], "wires": [{"from": "a", "to": "b"}]}, "pages[0] is an object"),
    ])
    def test_refused(self, chart, word):
        assert word in _refused(chart)


class TestRunOrder:
    def test_by_the_flow_of_the_signals_counted_from_one(self):
        chart = {"blocks": [{"id": "last", "type": "NOT"}, {"id": "first", "type": "NOT"}],
                 "wires": [{"from": "first", "to": "last.In1"}, {"from": "x", "to": "first.In1"},
                           {"from": "last", "to": "y"}, {"from": "first", "to": "z"}]}
        order = sorted((n["order"], n.get("id") or n["text"]) for n in _nodes(chart) if "order" in n)
        # An output runs right after its source.
        assert order == [(1, "first"), (2, "z"), (3, "last"), (4, "y")]

    def test_marks_inputs_and_comments_have_no_place_in_it(self):
        cfc = _chart(plcopen.cfc("Chart", LINE, interfaces=TYPES))
        with_order = set(_local(el) for el in cfc if el.get("executionOrderId"))
        assert with_order == {"block", "outVariable"}
        numbers = sorted(int(el.get("executionOrderId")) for el in cfc if el.get("executionOrderId"))
        assert numbers == list(range(1, len(numbers) + 1))

    def test_the_order_the_caller_gives(self):
        chart = {"blocks": [{"id": "a", "type": "NOT", "order": 30}, {"id": "b", "type": "NOT", "order": 10}],
                 "outputs": [{"id": "y", "expression": "y", "order": 40},
                             {"id": "z", "expression": "z", "order": 20}],
                 "wires": [{"from": "x", "to": "a.In1"}, {"from": "a", "to": "b.In1"},
                           {"from": "b", "to": "y"}, {"from": "a", "to": "z"}]}
        order = sorted((n["order"], n["id"]) for n in _nodes(chart) if "order" in n)
        # Kept as given, also against the flow, and numbered without gaps.
        assert order == [(1, "b"), (2, "z"), (3, "a"), (4, "y")]

    def test_given_for_all_or_for_none(self):
        text = _refused({"blocks": [{"id": "a", "type": "NOT", "order": 1}, {"id": "b", "type": "NOT"}],
                         "wires": [{"from": "x", "to": "a.In1"}, {"from": "a", "to": "b.In1"},
                                   {"from": "b", "to": "y"}]})
        assert "'order' is given for some elements and not for others: blocks[1] (b), wires[2] 'y'." in text

    def test_a_loop_is_cut_and_said(self):
        chart = {"blocks": [{"id": "a", "type": "OR"}, {"id": "b", "type": "NOT"}],
                 "wires": [{"from": "x", "to": "a.In1"}, {"from": "b", "to": "a.In2"},
                           {"from": "a", "to": "b.In1"}, {"from": "a", "to": "y"}]}
        xml, notes = plcopen.cfc_written("Chart", chart)
        assert notes == ["The chart has a loop through a. a runs first there and uses the value of "
                         "the cycle before. Give 'order' to choose another place."]
        assert plcopen.parse(xml)["editable"] is True

    def test_a_box_that_feeds_itself(self):
        xml, notes = plcopen.cfc_written("Chart", {
            "blocks": [{"id": "a", "type": "OR"}],
            "wires": [{"from": "x", "to": "a.In1"}, {"from": "a", "to": "a.In2"}, {"from": "a", "to": "y"}]})
        assert notes == [] and plcopen.parse(xml)["editable"] is True


class TestTextWidth:
    def test_measured_widths(self):
        # Segoe UI 8.25 pt, in pixels.
        assert plcopen._px("xStart") == 5 + 6 + 4 + 6 + 4 + 4
        assert plcopen._px("T#2S") == 5 + 7 + 6 + 6
        assert plcopen._px("") == 0 and len(plcopen._SEGOE) == 95

    @pytest.mark.parametrize("text, units", [("a", 3), ("xA", 4), ("T#2S", 4), ("xStart", 5),
                                             ("xEmergencyStop", 8), ("rTemperatureSetpoint", 10)])
    def test_the_width_of_a_variable_in_grid_units(self, text, units):
        node = {"kind": "input", "text": text}
        plcopen._cfc_size(node)
        assert (node["w"], node["h"]) == (units, 1)

    def test_a_box_is_as_wide_as_its_longest_text_and_as_high_as_its_pins(self):
        sizes = dict((n["id"], (n["w"], n["h"])) for n in _nodes(LINE, TYPES) if n["kind"] == "block")
        assert sizes["latch"] == (6, 4)             # two rows of names, two pins
        assert sizes["count"] == (6, 5)             # CU, RESET, PV
        # The editor shows no names on the pins of an operator.
        assert sizes["or1"] == (4, 3) and sizes["add1"] == (4, 4)
        assert sizes["scale"] == (7, 3) and sizes["total"] == (7, 4)
        long_name = _nodes({"blocks": [{"id": "t", "type": "TON", "instance": "tonAVeryLongInstanceName"}],
                            "wires": [{"from": "x", "to": "t.IN"}]})[0]
        assert long_name["w"] == 11

    def test_a_comment_is_as_high_as_its_lines(self):
        node = [n for n in _nodes(LINE, TYPES) if n["kind"] == "comment"][0]
        assert node["h"] == 3 and node["w"] == 13


class TestLayout:
    def test_nothing_overlaps(self):
        for chart, types in ((LINE, TYPES), (STEPS, None), (TON, None)):
            assert _overlaps(_nodes(chart, types)) == []

    def test_an_input_stands_in_front_of_the_pin_it_feeds(self):
        chart = {"blocks": [{"id": "t", "type": "TON", "instance": "t1", "x": 40, "y": 6}],
                 "wires": [{"from": "xA", "to": "t.IN"}, {"from": "T#2S", "to": "t.PT"},
                           {"from": "t.Q", "to": "xOut"}, {"from": "t.ET", "to": "tEt"}]}
        at = dict((n.get("text"), (n["x"], n["y"], n["w"])) for n in _nodes(chart))
        # The first pin row of a function block is two below its top.
        assert at["xA"][1] == 8 and at["T#2S"][1] == 9
        assert at["xA"][0] + at["xA"][2] == 37 and at["T#2S"][0] + at["T#2S"][2] == 37
        assert at["xOut"][:2] == (47, 8) and at["tEt"][:2] == (47, 9)

    def test_boxes_stand_in_columns_level_with_what_feeds_them(self):
        chart = {"blocks": [{"id": "t", "type": "TON", "instance": "t1"}, {"id": "b", "type": "NOT"},
                            {"id": "a", "type": "AND"}],
                 "wires": [{"from": "x", "to": "t.IN"}, {"from": "t.ET", "to": "tEt"},
                           {"from": "t", "to": "b.In1"}, {"from": "b", "to": "a.In2"},
                           {"from": "y", "to": "a.In1"}, {"from": "a", "to": "z"}]}
        at = dict((n["id"], n) for n in _nodes(chart) if n["kind"] == "block")
        assert at["t"]["x"] < at["b"]["x"] < at["a"]["x"]
        assert at["t"]["x"] + at["t"]["w"] < at["b"]["x"]
        # The pin that is fed is on the row of the output that feeds it.
        assert at["b"]["y"] + 1 == at["t"]["y"] + 2
        assert at["a"]["y"] + 2 == at["b"]["y"] + 1

    def test_given_places_are_kept_and_nothing_is_put_on_them(self):
        chart = {"blocks": [{"id": "a", "type": "NOT"}, {"id": "b", "type": "NOT", "x": 5, "y": 2}],
                 "comments": [{"id": "c", "text": "exactly where the first box would go", "x": 2, "y": 1}],
                 "wires": [{"from": "x", "to": "a.In1"}, {"from": "a", "to": "y"},
                           {"from": "x2", "to": "b.In1"}, {"from": "b", "to": "y2"}]}
        text = _refused(chart)
        assert "blocks[1] (b) at x 5, y 2 (4 wide, 2 high) and comments[0] (c) at x 2, y 1" in text
        chart["comments"][0]["y"] = 4
        nodes = _nodes(chart)
        at = dict((n["id"], (n["x"], n["y"])) for n in nodes if n["id"])
        assert at["b"] == (5, 2) and at["c"] == (2, 4)
        assert _overlaps(nodes) == []

    def test_places_outside_the_page_are_refused(self):
        text = _refused({"pages": [{}], "blocks": [{"id": "a", "type": "NOT", "x": 5, "y": 95}],
                         "outputs": [{"id": "o", "expression": "y", "x": 30, "y": 3}],
                         "wires": [{"from": "x", "to": "a.In1"}, {"from": "a", "to": "o"}]})
        assert ("blocks[0] (a) is at x 5, y 95 and is 4 wide and 2 high. The content area of page 1 "
                "runs from x 12 to x 60. Page 1 is 96 high.") in text
        assert ("outputs[0] (o) is at x 30, y 3 and is 3 wide and 1 high. The right margin of page 1 "
                "runs from x 60 to x 72.") in text

    def test_a_chart_that_does_not_fit_its_page_is_reported(self):
        chain = {"pages": [{"width": 40, "height": 12}],
                 "blocks": [{"id": "n%d" % k, "type": "NOT"} for k in range(6)],
                 "wires": [{"from": "x", "to": "n0.In1"}] + [
                     {"from": "n%d" % k, "to": "n%d.In1" % (k + 1)} for k in range(5)]
                 + [{"from": "n5", "to": "y"}]}
        text = _refused(chain)
        assert text.startswith("The chart does not fit its page: ")
        assert ("blocks[2] (n2) was placed at x 31, y 2 (4 wide, 2 high). The content area of page 1 "
                "runs from x 12 to x 28. blocks[3] (n3) was placed at x 39") in text
        assert "Make the page larger with 'width', 'height' or 'margin'" in text
        assert "blocks[0] (n0)" not in text and "blocks[1] (n1)" not in text
        chain["pages"] = [{"width": 90, "height": 12}]
        assert _overlaps(_nodes(chain)) == []

    def test_a_text_too_long_for_the_margin_is_reported(self):
        text = _refused({"pages": [{}], "blocks": [{"id": "a", "type": "NOT"}],
                         "wires": [{"from": "GVL_Station.xAVeryLongVariableNameIndeed", "to": "a.In1"},
                                   {"from": "a", "to": "y"}]})
        assert ("wires[0] 'GVL_Station.xAVeryLongVariableNameIndeed' was placed at x 2, y 4 (17 wide, "
                "1 high). The left margin of page 1 runs from x 0 to x 12.") in text

    def test_margins_are_used_on_a_page(self):
        nodes = _nodes(LINE, TYPES)
        for n in nodes:
            if n["kind"] == "input":
                assert n["x"] == 2 and n["area"] == "left"
            if n["kind"] == "output":
                page = plcopen.CFC_PAGE if n["page"] < 3 else {"width": 90, "margin": 14}
                assert n["x"] == page["width"] - page["margin"] + 2 and n["area"] == "right"

    def test_random_charts_never_overlap_and_read_back_the_same(self):
        rng = random.Random(7)
        for _ in range(40):
            paged = rng.random() < 0.5
            pages = [{"width": 120, "height": 200, "margin": 16}] * rng.randint(1, 3) if paged else []
            blocks, wires, marks = [], [], []
            for k in range(rng.randint(1, 9)):
                page = rng.randint(1, len(pages)) if paged else None
                kind = rng.choice(["AND", "OR", "NOT", "TON", "CTU", "ADD"])
                block = {"id": "b%d" % k, "type": kind}
                if kind in ("TON", "CTU"):
                    block["instance"] = "fb%d" % k
                if paged:
                    block["page"] = page
                count = 1 if kind == "NOT" else 2
                names = {"TON": ["IN", "PT"], "CTU": ["CU", "PV"]}.get(
                    kind, ["In%d" % (i + 1) for i in range(count)])
                for pin in names:
                    feeders = [b for b in blocks if b.get("page") == page]
                    if feeders and rng.random() < 0.6:
                        src = rng.choice(feeders)
                        wires.append({"from": src["id"] + (".Q" if "instance" in src else ""),
                                      "to": "%s.%s" % (block["id"], pin)})
                    else:
                        wires.append({"from": "v%d" % rng.randint(0, 5), "to": "%s.%s" % (block["id"], pin)})
                if rng.random() < 0.5:
                    wires.append({"from": block["id"] + (".Q" if "instance" in block else ""),
                                  "to": "out%d" % k})
                blocks.append(block)
            chart = {"blocks": blocks, "wires": wires}
            if paged:
                chart["pages"] = pages
            plan = plcopen._cfc_plan(copy.deepcopy(chart))
            assert _overlaps(plan["nodes"]) == []
            for n in plan["nodes"]:
                assert plcopen._cfc_outside(n, plan["pages"]) == ""
            xml = plcopen.cfc("Chart", chart)
            read = plcopen.parse(xml)
            assert read["editable"] is True, read
            assert plcopen.cfc_same(xml, plcopen.cfc("Chart", read["chart"])) == []
            assert plcopen.parse(plcopen.cfc("Chart", read["chart"]))["chart"] == read["chart"]


def _fixture(install, name):
    return (FIXTURES / ("%s_%s.xml" % (install, name))).read_text(encoding="utf-8")


class TestReadingWhatCodesysExported:
    """The files are exports of CODESYS V3.5 SP22, SP20 and SP19."""

    @pytest.mark.parametrize("install", INSTALLS)
    def test_three_pages_with_marks_read_as_they_were_written(self, install):
        kept = _fixture(install, "cfc_pages")
        sent = plcopen.cfc("Line", LINE, interfaces=TYPES)
        read = plcopen.parse(kept, "Line")
        assert read["language"] == "CFC" and read["editable"] is True
        assert "not_represented" not in read
        assert plcopen.cfc_same(sent, kept) == []
        assert read["chart"] == plcopen.parse(sent)["chart"]
        chart = read["chart"]
        assert [p["name"] for p in chart["pages"]] == ["Start", "Motor", "Totals"]
        assert chart["pages"][2] == {"name": "Totals", "width": 90, "height": 60, "margin": 14}
        assert sorted((m["id"], m["kind"], m["page"], m["area"]) for m in chart["marks"]) == [
            ("sink_Fault", "sink", 1, "left"), ("sink_Run", "sink", 2, "left"),
            ("sink_Run_2", "sink", 3, "left"), ("src_Fault", "source", 3, "right"),
            ("src_Run", "source", 1, "right")]
        assert {"from": "in_xBlocked", "to": "and1.In2", "negate": True} in chart["wires"]
        assert {"from": "sink_Run_2", "to": "add1.EN"} in chart["wires"]
        assert {"from": "add1.ENO", "to": "out_xAdded"} in chart["wires"]
        assert {"from": "in_nTotal", "to": "fbTotal.nTotal"} in chart["wires"]
        assert {"from": "scale1", "to": "out_rScaled"} in chart["wires"]
        assert [c["text"] for c in chart["comments"]] == [
            "The line runs from start to stop.\nA fault on page 3 stops it."]
        for key in ("blocks", "inputs", "outputs", "marks", "comments"):
            for item in chart[key]:
                assert set(("id", "page", "x", "y")) <= set(item), item

    @pytest.mark.parametrize("install", INSTALLS)
    def test_writing_what_was_read_gives_the_export_again(self, install):
        for name, types in (("cfc_pages", TYPES), ("cfc_jump", None), ("cfc", None)):
            kept = _fixture(install, name)
            read = plcopen.parse(kept)
            assert read["editable"] is True, (name, read.get("not_represented"))
            again = plcopen.cfc("Any", read["chart"], interfaces=types)
            assert plcopen.cfc_same(again, kept) == []
            assert plcopen.parse(again)["chart"] == read["chart"]

    @pytest.mark.parametrize("install", INSTALLS)
    def test_the_pins_a_block_of_the_project_shows_are_read_from_the_export(self, install):
        # Without the project to ask: the chart says which pins its boxes have.
        chart = plcopen.parse(_fixture(install, "cfc_pages"))["chart"]
        boxes = dict((b["id"], b) for b in chart["blocks"])
        assert (boxes["fbTotal"]["inputs"], boxes["fbTotal"]["in_outs"], boxes["fbTotal"]["outputs"]) == (
            ["xUp"], ["nTotal"], ["xDone"])
        assert boxes["scale1"]["inputs"] == ["rIn", "rFactor"]
        assert "inputs" not in boxes["rsRun"] and "inputs" not in boxes["ctuStarts"]
        xml, notes = plcopen.cfc_written("Line", chart)
        assert notes == [] and plcopen.cfc_same(xml, _fixture(install, "cfc_pages")) == []

    @pytest.mark.parametrize("install", INSTALLS)
    def test_a_jump_a_label_a_return_and_stored_outputs(self, install):
        kept = _fixture(install, "cfc_jump")
        read = plcopen.parse(kept)
        assert read["editable"] is True
        assert plcopen.cfc_same(plcopen.cfc("Steps", STEPS), kept) == []
        chart = read["chart"]
        assert chart["jumps"] == [{"id": "jump_Past", "label": "Past", "order": 1,
                                   "x": chart["jumps"][0]["x"], "y": chart["jumps"][0]["y"]}]
        assert [(e["label"], e["order"]) for e in chart["labels"]] == [("Past", 4)]
        assert chart["returns"] == [{"id": "return1", "order": 10, "x": 30, "y": 46}]
        assert [(o["expression"], o["order"], o.get("store")) for o in chart["outputs"]] == [
            ("nA", 3, None), ("nB", 6, None), ("xNotSkip", 7, None), ("xLatch", 8, "set"),
            ("xLatch", 9, "reset"), ("nC", 12, None)]
        assert [(i["expression"], i.get("negate")) for i in chart["inputs"]
                if i.get("negate")] == [("xSkip", True)]
        assert chart["comments"] == [{"id": "note1", "text": "a1 is left out while xSkip is on.",
                                      "x": 2, "y": 50}]

    def test_the_three_installs_export_the_same_charts(self):
        for name in ("cfc_pages", "cfc_jump", "cfc_cross_page", "cfc"):
            first = plcopen.parse(_fixture("sp22", name))
            for install in ("sp20", "sp19"):
                other = plcopen.parse(_fixture(install, name))
                assert other.get("chart") == first.get("chart"), (name, install)
                assert other["networks"] == first["networks"], (name, install)
                assert plcopen.cfc_same(_fixture("sp22", name), _fixture(install, name)) == []

    @pytest.mark.parametrize("install", INSTALLS)
    def test_a_wire_across_pages_is_not_editable_and_nothing_is_dropped(self, install):
        # CODESYS imports and builds such a wire. The write form refuses it.
        read = plcopen.parse(_fixture(install, "cfc_cross_page"))
        assert read["editable"] is False and "chart" not in read
        assert len(read["not_represented"]) == 1
        assert "runs from page 1 to page 2" in read["not_represented"][0]
        kinds = [e["kind"] for n in read["networks"] for e in n["elements"]]
        assert sorted(kinds) == ["block", "connector", "connector", "inVariable", "outVariable",
                                 "page", "page"]
        out = [e for n in read["networks"] for e in n["elements"] if e["kind"] == "outVariable"][0]
        assert out["expression"] == "y" and out["page_id"] != [
            e for n in read["networks"] for e in n["elements"] if e["kind"] == "block"][0]["page_id"]

    def test_the_listing_holds_pages_marks_order_and_places(self):
        read = plcopen.parse(_fixture("sp22", "cfc_pages"))
        elements = [e for n in read["networks"] for e in n["elements"]]
        kinds = [e["kind"] for e in elements]
        assert kinds.count("page") == 3 and kinds.count("sourceConnectionMark") == 2
        assert kinds.count("sinkConnectionMark") == 3 and kinds.count("comment") == 1
        ctu = [e for e in elements if e.get("type") == "CTU"][0]
        assert list(ctu["inputs"]) == ["CU", "RESET", "PV"] and ctu["outputs"] == ["Q", "CV"]
        assert ctu["order"] >= 1 and ctu["area"] == "content" and "x" in ctu and "y" in ctu


class TestWhatTheFormCannotHold:
    XML = None

    def _line(self):
        return plcopen.cfc("Line", LINE, interfaces=TYPES)

    @pytest.mark.parametrize("change, word", [
        (lambda x: x.replace("sinkConnectionMark", "composer", 1),
         "An element of the kind 'composer', which this form does not have."),
        (lambda x: x.replace('<connection refLocalId="', '<connection refLocalId="999', 1),
         "that comes from nothing this form has"),
        (lambda x: x.replace('<relPosition x="0" y="1"/>', '<relPosition x="0" y="7"/>', 1),
         "would not give the same chart again. Only in what was exported: <block> OR"),
        (lambda x: x.replace('height="0" width="0"', 'height="3" width="9"'),
         "Only in what was exported: <comment> 'The line runs from start to stop."),
        (lambda x: x.replace('<block localId="', '<block edge="rising" localId="', 1),
         "Only in what was written again: <block> OR"),
        (lambda x: x.replace('executionOrderId="3"', 'executionOrderId="30"'),
         "would not give the same chart again"),
    ])
    def test_the_chart_is_not_editable_and_says_why(self, change, word):
        read = plcopen.parse(change(self._line()))
        assert read["editable"] is False and "chart" not in read
        assert word in " ".join(read["not_represented"]), read["not_represented"]
        # The listing still shows everything.
        assert len([e for n in read["networks"] for e in n["elements"]]) >= 30

    def test_the_comparison_names_what_differs(self):
        sent = self._line()
        assert plcopen.cfc_same(sent, sent) == []
        assert plcopen.cfc_same(sent, sent.replace(">xStop<", ">xStopp<")) == [
            "Only in what was sent: <block> OR, <inVariable> 'xStop'.",
            "Only in what was kept: <block> OR, <inVariable> 'xStopp'."]
        assert plcopen.cfc_same(sent, sent.replace(' negated="true"', "")) == [
            "Only in what was sent: <block> AND, <outVariable> 'xMotor'.",
            "Only in what was kept: <block> AND, <outVariable> 'xMotor'."]
        assert plcopen.cfc_same(sent, "<nothing/>") == [
            "One of the two is not a continuous function chart."]
        assert plcopen.cfc_same(sent, "")[0].startswith("Not XML: ")

    def test_ids_do_not_count_in_the_comparison(self):
        # CODESYS may number the elements differently: what an id points to counts.
        sent = plcopen.cfc("Chart", TON)
        shifted = sent
        for old in (4, 3, 2, 1, 0):
            shifted = shifted.replace('ocalId="%d"' % old, 'ocalId="%d"' % (old + 40))
        assert shifted != sent and plcopen.cfc_same(sent, shifted) == []


class _Ipc:
    """Stands in for the watcher: answers each operation from a table."""

    def __init__(self, kept=None, types=None, write=None, interface_status="ok"):
        self.calls = []
        self.kept, self.types, self.write = kept, types or {}, write
        self.interface_status = interface_status

    async def call(self, op, args=None, timeout_s=None):
        args = dict(args or {})
        self.calls.append((op, args))
        if op == "pou.interface":
            if self.interface_status != "ok":
                return Result(id="1", status="error", error="no project")
            found = dict((n, self.types[n]) for n in args["types"] if n in self.types)
            return Result(id="1", status="ok", data={
                "types": found, "unknown": [n for n in args["types"] if n not in self.types]})
        if op == "pou.write_diagram":
            if self.write is not None:
                return self.write
            # Held: imported, and the export goes back to be compared.
            kept = self.kept if self.kept is not None else args["xml"]
            return Result(id="1", status="ok", data={
                "held": args["hold"], "xml": "" if kept is False else kept, "replaced": False})
        if op == "pou.finish_diagram":
            assert args["token"] == [a["hold"] for o, a in self.calls
                                     if o == "pou.write_diagram"][-1]
            if args["commit"]:
                return Result(id="1", status="ok", data={"written": self._name(),
                                                         "replaced": False})
            return Result(id="1", status="ok", data={
                "taken_back": True, "clean": True, "state": "Nothing was added to the project.",
                "name": self._name()})
        raise AssertionError(op)

    def _name(self):
        return [a["name"] for op, a in self.calls if op == "pou.write_diagram"][-1]

    def _sent(self):
        return [a["xml"] for op, a in self.calls if op == "pou.write_diagram"][-1]


async def _write(ipc, args):
    spec = REGISTRY.get("codesys.pou.write_cfc")
    return json.loads(await spec.handler(ToolContext(ipc=ipc, install=None, manager=None), args))


PROJECT_TYPES = {
    "FbCount": {"declaration": "FUNCTION_BLOCK FbCount\nVAR_INPUT\n\txUp : BOOL;\nEND_VAR\n"
                               "VAR_IN_OUT\n\tnTotal : INT;\nEND_VAR\nVAR_OUTPUT\n\txDone : BOOL;\n"
                               "END_VAR", "path": "Application/FbCount"},
    "Scale": {"kind": "function", "inputs": ["rIn", "rFactor"], "outputs": [], "in_outs": [],
              "library": "Standard"},
}


class TestTheTool:
    @pytest.mark.asyncio
    async def test_a_chart_of_standard_blocks_asks_the_project_nothing(self):
        ipc = _Ipc()
        out = await _write(ipc, {"name": "Chart", "chart": TON})
        assert out["status"] == "ok" and out["data"]["same_as_sent"] is True
        assert "notes" not in out["data"] and "warnings" not in out["data"]
        assert [op for op, _ in ipc.calls] == ["pou.write_diagram", "pou.finish_diagram"]
        assert ipc.calls[1][1] == {"token": ipc.calls[0][1]["hold"], "commit": True}

    @pytest.mark.asyncio
    async def test_the_pins_of_other_types_are_asked_from_the_project(self):
        ipc = _Ipc(types=PROJECT_TYPES)
        out = await _write(ipc, {"name": "Line", "chart": LINE, "project_path": "p.project",
                                 "declaration": "PROGRAM Line", "overwrite": True})
        assert out["status"] == "ok" and "notes" not in out["data"], out
        assert ipc.calls[0] == ("pou.interface", {"types": ["FbCount", "Scale"],
                                                  "project_path": "p.project"})
        sent = ipc.calls[1][1]
        assert sent["xml"] == plcopen.cfc("Line", LINE, interfaces=TYPES)
        assert (sent["declaration"], sent["overwrite"], sent["project_path"]) == (
            "PROGRAM Line", True, "p.project")
        assert ipc.calls[2] == ("pou.finish_diagram", {
            "token": sent["hold"], "commit": True, "project_path": "p.project"})

    @pytest.mark.asyncio
    async def test_a_pin_the_project_type_does_not_have_is_refused_before_anything_is_sent(self):
        ipc = _Ipc(types=PROJECT_TYPES)
        out = await _write(ipc, {"name": "C", "chart": {
            "blocks": [{"id": "c", "type": "FbCount", "instance": "fb"}],
            "wires": [{"from": "x", "to": "c.xDown"}]}})
        assert out["status"] == "error" and out["error_kind"] == "ValidationError"
        assert "c (FbCount) has no input 'xDown'. Its inputs are: xUp, nTotal." in out["error"]
        assert [op for op, _ in ipc.calls] == ["pou.interface"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", ["ok", "error"])
    async def test_a_type_that_is_not_found_is_written_as_given_and_said(self, status):
        ipc = _Ipc(interface_status=status)
        out = await _write(ipc, {"name": "C", "chart": {
            "blocks": [{"id": "g", "type": "Mystery", "instance": "fb"}],
            "wires": [{"from": "x", "to": "g.xIn"}, {"from": "g.xOut", "to": "y"}]}})
        assert out["status"] == "ok" and out["data"]["same_as_sent"] is True
        assert len(out["data"]["notes"]) == 1
        assert "The pins of Mystery are not known here" in out["data"]["notes"][0]
        assert "xIn, xOut" in out["data"]["notes"][0]

    @pytest.mark.asyncio
    async def test_what_codesys_kept_differently_is_not_written(self):
        sent = plcopen.cfc("Chart", TON)
        ipc = _Ipc(kept=sent.replace(">xOut<", ">xOther<"))
        out = await _write(ipc, {"name": "Chart", "chart": TON})
        assert out["status"] == "error" and out["error_kind"] == "DiagramNotKept", out
        assert out["error"] == (
            "CODESYS did not keep the chart as it was sent, so it was not written. Only in what "
            "was sent: <outVariable> 'xOut'. Only in what was kept: <outVariable> 'xOther'. "
            "Nothing was added to the project. Change what differs and write again, or pass "
            "keep_if_different: true to keep what CODESYS makes of it.")
        assert out["taken_back"] is True and out["difference_count"] == 2
        assert ipc.calls[-1] == ("pou.finish_diagram", {
            "token": ipc.calls[0][1]["hold"], "commit": False})

    @pytest.mark.asyncio
    async def test_what_codesys_kept_differently_is_kept_when_asked(self):
        sent = plcopen.cfc("Chart", TON)
        ipc = _Ipc(kept=sent.replace(">xOut<", ">xOther<"))
        out = await _write(ipc, {"name": "Chart", "chart": TON, "keep_if_different": True})
        assert out["status"] == "ok" and out["data"]["same_as_sent"] is False
        assert out["data"]["warnings"] == [
            "CODESYS did not keep the chart exactly as it was sent. It was kept because "
            "keep_if_different was passed. Only in what was sent: <outVariable> 'xOut'. Only in "
            "what was kept: <outVariable> 'xOther'."]
        assert ipc.calls[-1][1]["commit"] is True and "keep_if_different" not in ipc.calls[0][1]

    @pytest.mark.asyncio
    async def test_a_chart_that_cannot_be_compared_is_not_written(self):
        ipc = _Ipc(kept=False)
        out = await _write(ipc, {"name": "Chart", "chart": TON})
        assert out["status"] == "error" and out["error_kind"] == "DiagramNotKept", out
        assert ipc.calls[-1][1]["commit"] is False

    @pytest.mark.asyncio
    async def test_a_refused_import_is_passed_on(self):
        refused = Result(id="1", status="error", error="kept the old", error_kind="ImportFailed")
        ipc = _Ipc(write=refused)
        out = await _write(ipc, {"name": "Chart", "chart": TON})
        assert out["status"] == "error" and out["error"] == "kept the old"
        assert [op for op, _ in ipc.calls] == ["pou.write_diagram"]

    def test_the_schema_names_every_key_the_writer_takes(self):
        spec = REGISTRY.get("codesys.pou.write_cfc")
        chart = spec.input_schema["properties"]["chart"]
        assert set(chart["properties"]) == set(plcopen._CFC_LISTS) | {"pages", "wires"}
        for key in plcopen._CFC_LISTS:
            assert set(chart["properties"][key]["items"]["properties"]) == set(
                plcopen._CFC_KEYS[key]), key
        for text in (spec.description, json.dumps(spec.input_schema)):
            assert "\u2014" not in text and "\u2013" not in text

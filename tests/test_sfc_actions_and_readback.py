"""Sequential charts: the initial flag, one action per name, and a read-back
that is either complete or says what it leaves out.

The files under tests/fixtures/diagrams are exports made by CODESYS V3.5
SP22, SP20 and SP19 of programs this project wrote.
"""
from __future__ import annotations

import random
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from mcptoolkit_for_codesys import plcopen
from mcptoolkit_for_codesys.tools import REGISTRY

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "diagrams"
INITIAL = "6844a48e-46c2-4cc8-a185-a478f3b99cc0"
SPS = ["sp22", "sp20", "sp19"]


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _local(el):
    return el.tag.rsplit("}", 1)[-1]


def initial_flags(xml: str) -> list[tuple[str, bool, str]]:
    """(step, has initialStep, value of the initial attribute) per step."""
    out = []
    for el in ET.fromstring(xml.encode("utf-8")).iter():
        if _local(el) == "step":
            value = [a.text for a in el.iter() if _local(a) == "attribute" and a.get("guid") == INITIAL]
            out.append((el.get("name"), el.get("initialStep") == "true", value[0]))
    return out


def elements(read):
    return [e for n in read["networks"] for e in n["elements"]]


LATCH = [
    {"step": "Idle", "entry": "nStarts := nStarts + 1;"}, {"transition": "xOn"},
    {"step": "Start", "actions": [{"qualifier": "S", "name": "Motor", "code": "nMotor := nMotor + 1;"}],
     "exit": "xLeft := TRUE;"},
    {"transition": "xOff"},
    {"step": "Stop", "actions": [{"qualifier": "R", "name": "Motor"},
                                 {"qualifier": "N", "code": "IF nMotor > 100 THEN\n\tnMotor := 0;\nEND_IF"}]},
    {"transition": "NOT xOn AND\n NOT xOff"}]
# What reading LATCH back gives: every action with its name and code, and
# the jump the writer added.
LATCH_READ = [
    {"step": "Idle", "entry": "nStarts := nStarts + 1;"}, {"transition": "xOn"},
    {"step": "Start", "exit": "xLeft := TRUE;",
     "actions": [{"qualifier": "S", "name": "Motor", "code": "nMotor := nMotor + 1;"}]},
    {"transition": "xOff"},
    {"step": "Stop", "actions": [
        {"qualifier": "R", "name": "Motor", "code": "nMotor := nMotor + 1;"},
        {"qualifier": "N", "name": "Stop_N", "code": "IF nMotor > 100 THEN\n\tnMotor := 0;\nEND_IF"}]},
    {"transition": "NOT xOn AND\n NOT xOff"}, {"jump": "Idle"}]


class TestInitialFlag:
    def test_only_the_first_step_is_written_as_initial(self):
        xml = plcopen.sfc("P", [{"step": "A"}, {"transition": "x"}, {"step": "B"},
                                {"transition": "y"}, {"step": "C"}, {"transition": "z"}])
        assert initial_flags(xml) == [("A", True, "TRUE"), ("B", False, "FALSE"),
                                      ("C", False, "FALSE")]

    def test_also_in_a_chart_with_branches(self):
        xml = plcopen.sfc("P", [
            {"step": "A"}, {"transition": "x"},
            {"parallel": [[{"step": "B"}], [{"step": "C"}]]}, {"transition": "y"}])
        assert [f[2] for f in initial_flags(xml)] == ["TRUE", "FALSE", "FALSE"]

    @pytest.mark.parametrize("sp", SPS)
    @pytest.mark.parametrize("name", ["sfc_latch", "sfc_branches", "sfc_native"])
    def test_codesys_exports_it_the_same_way(self, sp, name):
        flags = initial_flags(fixture("%s_%s.xml" % (sp, name)))
        assert flags[0][1:] == (True, "TRUE")
        assert all(f[1:] == (False, "FALSE") for f in flags[1:])


class TestOneNameIsOneAction:
    def definitions(self, xml):
        return re.findall(r'<action name="([^"]+)">', xml)

    def references(self, xml):
        return re.findall(r'qualifier="(\w+)"><relPosition x="0" y="0"/><reference name="([^"]+)"/>', xml)

    def test_set_on_one_step_and_reset_on_another_use_the_same_action(self):
        xml = plcopen.sfc("Latch", LATCH)
        assert self.definitions(xml).count("Motor") == 1
        assert self.references(xml) == [("S", "Motor"), ("R", "Motor"), ("N", "Stop_N")]
        assert "Motor2" not in xml

    def test_the_code_can_be_given_on_the_later_step(self):
        xml = plcopen.sfc("P", [
            {"step": "A", "actions": [{"qualifier": "R", "name": "Motor"}]}, {"transition": "x"},
            {"step": "B", "actions": [{"qualifier": "S", "name": "Motor", "code": "n := n + 1;"}]},
            {"transition": "y"}])
        assert self.definitions(xml) == ["Motor"] and "n := n + 1;" in xml

    def test_the_same_code_twice_is_one_action(self):
        xml = plcopen.sfc("P", [
            {"step": "A", "actions": [{"qualifier": "S", "name": "Motor", "code": "n := n + 1;"}]},
            {"transition": "x"},
            {"step": "B", "actions": [{"qualifier": "R", "name": "MOTOR", "code": " n := n + 1;\n"}]},
            {"transition": "y"}])
        assert self.definitions(xml) == ["Motor"]
        assert self.references(xml) == [("S", "Motor"), ("R", "Motor")]

    def test_in_a_branch_too(self):
        xml = plcopen.sfc("P", [
            {"step": "A", "actions": [{"qualifier": "S", "name": "Motor", "code": "n := 1;"}]},
            {"transition": "x"},
            {"parallel": [[{"step": "B", "actions": [{"qualifier": "R", "name": "Motor"}]}],
                          [{"step": "C"}]]},
            {"transition": "y"}])
        assert self.definitions(xml) == ["Motor"]

    def test_names_made_up_here_stay_clear_of_given_names_and_steps(self):
        xml = plcopen.sfc("P", [
            {"step": "A", "entry": "a := 1;", "actions": [
                {"name": "A_entry", "code": "b := 1;"}, {"code": "c := 1;"}, {"code": "d := 1;"}]},
            {"transition": "x"}, {"step": "A_N"}, {"transition": "y"}])
        made = self.definitions(xml)
        assert sorted(made) == ["A_N2", "A_N3", "A_entry", "A_entry2"]
        assert len(set(n.lower() for n in made)) == len(made)

    def test_other_code_under_the_same_name_is_refused_with_both_places(self):
        with pytest.raises(plcopen.DiagramError) as err:
            plcopen.sfc("P", [
                {"step": "A", "actions": [{"name": "Motor", "code": "n := 1;"}]},
                {"alternative": [[{"transition": "a"}, {"step": "B", "actions": [
                    {"qualifier": "R", "name": "Motor", "code": "n := 2;"}]}, {"transition": "b"}],
                    [{"transition": "c"}]]}])
        text = str(err.value)
        assert "sequence[1].alternative[0][1].actions[0]: action Motor has other code" in text
        assert "than at sequence[0].actions[0]" in text

    def test_a_name_without_code_anywhere_is_refused(self):
        with pytest.raises(plcopen.DiagramError) as err:
            plcopen.sfc("P", [{"step": "A", "actions": [{"qualifier": "R", "name": "Motor"}]},
                              {"transition": "x"}])
        assert "sequence[0].actions[0]: action Motor has no code" in str(err.value)

    def test_an_action_cannot_have_the_name_of_a_step(self):
        with pytest.raises(plcopen.DiagramError) as err:
            plcopen.sfc("P", [{"step": "A", "actions": [{"name": "b", "code": "n := 1;"}]},
                              {"transition": "x"}, {"step": "B"}, {"transition": "y"}])
        assert "'b' is also the name of the step at sequence[2]" in str(err.value)

    def test_every_action_problem_is_named_at_once(self):
        with pytest.raises(plcopen.DiagramError) as err:
            plcopen.sfc("P", [
                {"step": "A", "actions": [{"name": "B", "code": "n := 1;"},
                                          {"name": "M", "code": "n := 1;"},
                                          {"qualifier": "R", "name": "Gone"}]},
                {"transition": "x"},
                {"step": "B", "actions": [{"name": "M", "code": "n := 2;"}]}, {"transition": "y"}])
        text = str(err.value)
        for part in ("also the name of the step", "action M has other code",
                     "action Gone has no code"):
            assert part in text

    def test_an_action_without_a_name_needs_code(self):
        with pytest.raises(plcopen.DiagramError) as err:
            plcopen.sfc("P", [{"step": "A", "actions": [{"qualifier": "N"}]}, {"transition": "x"}])
        assert "sequence[0].actions[0] needs 'code'" in str(err.value)

    def test_the_tool_takes_a_named_action_without_code(self):
        spec = REGISTRY.get("codesys.pou.write_sfc")
        action = spec.input_schema["properties"]["sequence"]["items"]["properties"]["actions"]["items"]
        assert "required" not in action
        assert "One name is one action" in spec.description


class TestReadBack:
    def test_step_code_comes_back_with_the_sequence(self):
        assert plcopen.parse(plcopen.sfc("Latch", LATCH))["sequence"] == LATCH_READ

    @pytest.mark.parametrize("sp", SPS)
    def test_from_a_codesys_export(self, sp):
        read = plcopen.parse(fixture("%s_sfc_latch.xml" % sp), "Latch")
        assert read["sequence"] == LATCH_READ
        assert "not_represented" not in read
        assert read["actions"] == [
            {"name": "Idle_entry", "language": "ST", "code": "nStarts := nStarts + 1;"},
            {"name": "Start_exit", "language": "ST", "code": "xLeft := TRUE;"},
            {"name": "Motor", "language": "ST", "code": "nMotor := nMotor + 1;"},
            {"name": "Stop_N", "language": "ST",
             "code": "IF nMotor > 100 THEN\n\tnMotor := 0;\nEND_IF"}]

    @pytest.mark.parametrize("sp", SPS)
    def test_what_is_read_writes_the_same_chart_again(self, sp):
        first = plcopen.parse(fixture("%s_sfc_latch.xml" % sp), "Latch")["sequence"]
        again = plcopen.sfc("Latch", first)
        assert plcopen.parse(again)["sequence"] == first
        # Element for element what the first write was.
        assert again == plcopen.sfc("Latch", LATCH_READ)
        assert re.findall(r'<action name="([^"]+)">', again) == re.findall(
            r'<action name="([^"]+)">', plcopen.sfc("Latch", LATCH))

    @pytest.mark.parametrize("sp", SPS)
    def test_the_chart_codesys_makes_itself(self, sp):
        read = plcopen.parse(fixture("%s_sfc_native.xml" % sp))
        assert read["sequence"] == [{"step": "Init"}, {"transition": "TRUE"}, {"jump": "Init"}]

    def test_a_program_with_things_under_it(self):
        read = plcopen.parse(fixture("sp22_sfc_station_with_children.xml"), "Station")
        assert [i.get("step") for i in read["sequence"] if "step" in i] == ["Init", "Run"]
        # The action no step uses is listed, though it is not in the sequence.
        assert "Hand" in [a["name"] for a in read["actions"]]

    def test_random_charts_survive_write_and_read(self):
        rng = random.Random(7)
        for _ in range(60):
            chart, shared = [], rng.random() < 0.5
            for n in range(rng.randint(1, 6)):
                step = {"step": "S%d" % n}
                if rng.random() < 0.4:
                    step["entry"] = "e := %d;" % n
                if rng.random() < 0.4:
                    step["exit"] = "x := %d;\n" % n
                actions = []
                for k in range(rng.randint(0, 3)):
                    actions.append({"qualifier": rng.choice(plcopen.SFC_QUALIFIERS),
                                    "name": "Act_%d_%d" % (n, k), "code": "a := %d;" % k})
                if shared:
                    actions.append({"qualifier": rng.choice("SR"), "name": "Shared",
                                    "code": "s := s + 1;"})
                if actions:
                    step["actions"] = actions
                chart.extend([step, {"transition": "t%d" % n}])
            chart.append({"jump": "S%d" % rng.randint(0, len(chart) // 2 - 1)})
            assert plcopen.parse(plcopen.sfc("P", chart))["sequence"] == chart


def changed(old: str, new: str, name: str = "sp22_sfc_latch.xml") -> dict:
    xml = fixture(name)
    assert old in xml
    return plcopen.parse(xml.replace(old, new))


class TestNoSequenceWhenItWouldLoseSomething:
    def refused(self, read, word):
        assert "sequence" not in read and read["editable"] is False
        assert any(word in note for note in read["not_represented"]), read["not_represented"]

    @pytest.mark.parametrize("sp", SPS)
    def test_branches_are_no_longer_in_the_way(self, sp):
        read = plcopen.parse(fixture("%s_sfc_branches.xml" % sp))
        assert read["editable"] is True and "not_represented" not in read
        # The code of the steps is there to read beside the sequence too.
        assert sorted((a["name"], a["code"]) for a in read["actions"]) == [
            ("Check_exit", "nChecks := nChecks + 1;"), ("Fill_N", "xValve := TRUE;"),
            ("Init_entry", "nRuns := nRuns + 1;")]
        blocks = [e for e in elements(read) if e["kind"] == "actionBlock"]
        assert blocks[0]["actions"] == [{"qualifier": "N", "name": "Fill_N"}]
        steps = dict((e["name"], e) for e in elements(read) if e["kind"] == "step")
        assert steps["Init"]["entry_action"] == "Init_entry"
        assert steps["Check"]["exit_action"] == "Check_exit"

    def test_an_action_in_another_language(self):
        read = changed('<action name="Motor">\n            <body>\n              <ST>',
                       '<action name="Motor">\n            <body>\n              <LD>'
                       '</LD><ST>')
        self.refused(read, "the action Motor, which is written in LD")
        assert {"name": "Motor", "language": "LD"} in read["actions"]

    def test_an_entry_action_under_another_name_keeps_its_name(self):
        xml = fixture("sp22_sfc_latch.xml").replace("Idle_entry", "Prepare")
        read = plcopen.parse(xml)
        assert read["sequence"][0] == {
            "step": "Idle", "entry": {"name": "Prepare", "code": "nStarts := nStarts + 1;"}}
        assert '<action name="Prepare">' in plcopen.sfc("Latch", read["sequence"])

    def test_a_qualifier_with_a_time_comes_back_with_it(self):
        read = changed('qualifier="S" duration=""', 'qualifier="L" duration="T#5S"')
        assert read["sequence"][2]["actions"] == [
            {"qualifier": "L", "time": "T#5S", "name": "Motor", "code": "nMotor := nMotor + 1;"}]
        block = [e for e in elements(read) if e["kind"] == "actionBlock"][0]
        assert block["actions"][0] == {"qualifier": "L", "name": "Motor", "time": "T#5S"}

    def test_a_time_on_a_qualifier_that_has_none(self):
        read = changed('qualifier="S" duration=""', 'qualifier="S" duration="T#5S"')
        self.refused(read, "qualifier S takes no 'time'")

    def test_a_qualifier_codesys_does_not_build(self):
        read = changed('qualifier="S" duration=""', 'qualifier="P1" duration=""')
        self.refused(read, "uses the qualifier P1")

    def test_an_indicator_variable(self):
        read = changed('qualifier="S" duration="" indicator=""',
                       'qualifier="S" duration="" indicator="xLamp"')
        self.refused(read, "the action Motor has an indicator")

    def test_a_variable_in_an_action_block(self):
        read = changed('<reference name="Stop_N" />', '<reference name="xLamp" />')
        self.refused(read, "names xLamp, which is not an action of the program")

    def test_a_step_setting_this_tool_does_not_know(self):
        read = changed('<attribute guid="bc882c11-1e91-4dd8-a6b8-2075724ed18b">0</attribute>',
                       '<attribute guid="bc882c11-1e91-4dd8-a6b8-2075724ed18b">3</attribute>'
                       '<attribute guid="11111111-2222-3333-4444-555555555555">T#5S</attribute>')
        self.refused(read, "has a setting this tool cannot write")
        self.refused(read, "11111111-2222-3333-4444-555555555555 = T#5S")

    def test_a_flag_this_tool_can_set_comes_back_beside_the_sequence(self):
        read = changed('<Init Declare="true" Use="false" />', '<Init Declare="true" Use="true" />')
        assert read["flags"] == ["SFCInit"] and read["editable"] is True

    def test_sfc_flags_this_tool_cannot_set(self):
        read = changed('<Pause Declare="true" Use="false" />', '<Pause Declare="true" Use="true" />')
        self.refused(read, "the flag Pause with Declare true and Use true")
        read = changed('<Init Declare="true" Use="false" />', '<Init Declare="false" Use="true" />')
        self.refused(read, "the flag Init with Declare false and Use true")
        assert "flags" not in read
        read = changed("<CalcActiveTransOnly>false", "<CalcActiveTransOnly>true")
        self.refused(read, "calculate active transitions only")

    def test_a_transition_object(self):
        xml = fixture("sp22_sfc_latch.xml")
        condition = re.search(r"<condition>.*?</condition>", xml, re.S).group(0)
        read = plcopen.parse(xml.replace(
            condition, '<condition><reference name="T_Ready" /></condition>'))
        self.refused(read, "uses the transition object T_Ready")

    def test_an_element_of_another_kind(self):
        read = changed("jumpStep", "macroStep")
        self.refused(read, "kind macroStep")

    def test_a_chart_that_is_not_one_line(self):
        xml = fixture("sp22_sfc_latch.xml")
        wired = re.findall(r'<connection refLocalId="\d+" formalParameter="sfc" />', xml)
        read = plcopen.parse(xml.replace(wired[1], wired[0]))
        self.refused(read, "Step Idle leads to 2 elements (ids 2, 7) without a branch.")


class TestRawElements:
    @pytest.mark.parametrize("sp", SPS)
    def test_the_closing_of_a_branch_lists_every_path(self, sp):
        read = plcopen.parse(fixture("%s_sfc_branches.xml" % sp))
        closings = [e for e in elements(read) if e["kind"].endswith("Convergence")]
        assert [e["kind"] for e in closings] == ["simultaneousConvergence", "selectionConvergence"]
        by_id = dict((e["id"], e) for e in elements(read))
        ends = [[by_id[r["id"]].get("name") or by_id[r["id"]]["kind"] for r in e["from"]]
                for e in closings]
        # Both steps of the parallel branch; the last transition of one
        # path and the jump of the other.
        assert ends == [["Fill", "Heat"], ["transition", "jumpStep"]]

    def test_written_and_read_without_codesys(self):
        read = plcopen.parse(plcopen.sfc("P", [
            {"step": "A"},
            {"alternative": [[{"transition": "a"}], [{"transition": "b"}], [{"transition": "c"}]]},
            {"step": "B"}, {"transition": "x"}]))
        closing = [e for e in elements(read) if e["kind"] == "selectionConvergence"][0]
        assert len(closing["from"]) == 3


class TestFbdCallType:
    def call_types(self, xml):
        out = {}
        for el in ET.fromstring(xml.encode("utf-8")).iter():
            if _local(el) == "block":
                out[el.get("typeName")] = [c.text for c in el.iter() if _local(c) == "CallType"]
        return out

    def test_stated_where_it_is_certain(self):
        xml = plcopen.fbd("P", [
            {"assign": "y", "expr": {"block": "and", "inputs": ["a", {"block": "MyFunc", "inputs": ["b"]}]}},
            {"assign": "z", "expr": {"block": "TON", "instance": "t1", "inputs": {"IN": "y"}}}])
        assert self.call_types(xml) == {"and": ["operator"], "MyFunc": [], "TON": ["functionblock"]}

    def test_as_codesys_exports_it(self):
        exported = self.call_types(fixture("sp22_fbd.xml"))
        assert exported["AND"] == ["operator"] and exported["TON"] == ["functionblock"]

    def test_a_box_in_a_rung_is_left_as_it_was(self):
        xml = plcopen.ladder("P", [{"logic": {"block": "TON", "instance": "t", "inputs": {"PT": "T#1S"}},
                                    "coils": ["y"]}])
        assert "fbdcalltype" not in xml


class TestFbdOutputOrder:
    def test_the_main_output_stands_before_the_others(self):
        # {CV, Q} in this order, with Q the main output and no `assign`,
        # left CODESYS waiting behind an assertion dialog on SP22 when both
        # were wired to output elements. They are written on the pins now,
        # as CODESYS exports them, the main one first.
        xml = plcopen.fbd("P", [{"expr": {"block": "CTU", "instance": "c1",
                                          "inputs": {"CU": "a", "PV": 5},
                                          "outputs": {"CV": "cv", "Q": "q"}}}])
        assert "<outVariable" not in xml
        assert re.findall(r'<variable formalParameter="(\w+)"><connectionPointOut><expression>(\w+)<',
                          xml) == [("Q", "q"), ("CV", "cv")]

    def test_with_an_assign_the_main_output_is_wired_and_the_others_are_on_their_pins(self):
        xml = plcopen.fbd("P", [{"assign": "z", "expr": {
            "block": "TON", "instance": "t1", "inputs": {"IN": "c"}, "outputs": {"ET": "et"}}}])
        assert re.findall(r'formalParameter="(\w+)"/></connectionPointIn><expression>(\w+)<',
                          xml) == [("Q", "z")]
        assert re.findall(r'<variable formalParameter="(\w+)"><connectionPointOut><expression>(\w+)<',
                          xml) == [("ET", "et")]

    def test_the_main_output_named_among_the_outputs_is_one_more_variable_that_takes_it(self):
        xml = plcopen.fbd("P", [{"assign": "z", "expr": {
            "block": "TON", "instance": "t1", "inputs": {"IN": "c"},
            "outputs": {"ET": "et", "Q": "q"}}}])
        assert re.findall(r'formalParameter="(\w+)"/></connectionPointIn><expression>(\w+)<',
                          xml) == [("Q", "z"), ("Q", "q")]

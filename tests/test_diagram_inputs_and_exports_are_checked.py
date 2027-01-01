"""Nothing in a diagram is lost or changed without a word.

The writers refuse what they would write as something else: a negation
that is not one variable, a value that only looks like true or false, a
pin a standard block does not have, the same pin twice in another case.
The readers say what an export holds that the write form does not, and a
file that is not a diagram is an error with a text, not a Python error.
The tools compare what CODESYS kept with what was sent, for a sequential
chart too.

The live tests in tests/integration/test_full_project.py run the forms
that are new here on CODESYS V3.5 SP22, SP20 and SP19.
"""
from __future__ import annotations

import asyncio
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from mcptoolkit_for_codesys import plcopen
from mcptoolkit_for_codesys.schemas import Result
from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext
from mcptoolkit_for_codesys.tools import graph

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "diagrams"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def problems(write, *args) -> str:
    with pytest.raises(plcopen.DiagramError) as exc:
        write("P", *args)
    return str(exc.value)


def rung(logic, **more) -> list:
    return [dict({"logic": logic, "coils": ["y"]}, **more)]


def net(expr, **more) -> list:
    return [dict({"expr": expr, "assign": "y"}, **more)]


def body(xml: str) -> str:
    return xml[xml.index("<body>"):xml.index("</body>")]


# ---------------------------------------------------------------------------
# NOT in front of a variable
# ---------------------------------------------------------------------------
class TestNotIsANegationOrAProblem:
    @pytest.mark.parametrize("text, variable", [
        ("NOT x", "x"), ("not x", "x"), ("!x", "x"), ("NOT(x)", "x"), ("NOT\tx", "x"),
        ("NOT  ( x )", "x"), ("NOT p^.xStop", "p^.xStop"), ("NOT %IX0.0", "%IX0.0"),
        ("NOT arr[i + 1]", "arr[i + 1]"), ("NOT GVL.a[1, 2].b", "GVL.a[1, 2].b")])
    def test_a_negated_variable_is_a_normally_closed_contact(self, text, variable):
        xml = body(plcopen.ladder("P", rung(text)))
        assert '<contact localId="3" negated="true">' in xml
        assert "<variable>%s</variable>" % variable in xml and "NOT" not in xml.upper().replace(
            variable.upper(), "")
        # Read back, it is the same rung.
        assert plcopen.parse(plcopen.ladder("P", rung(text)))["rungs"] == rung("NOT " + variable)

    @pytest.mark.parametrize("text", ["NOTHING", "NOT_x", "xNOT", "p^.x", "%IX0.0", "arr[i + 1]"])
    def test_a_name_is_not_taken_for_a_negation(self, text):
        xml = body(plcopen.ladder("P", rung(text)))
        assert 'negated="false"' in xml and "<variable>%s</variable>" % text in xml

    @pytest.mark.parametrize("text", ["NOT x AND y", "NOT 5", "NOT NOT x", "NOT (a) OR (b)", "NOT",
                                      "!a + b"])
    def test_a_negation_of_anything_else_is_refused_not_written_as_a_name(self, text):
        said = "'%s' negates something that is not one variable. Use {not: ...} or a NOT box." % text
        assert problems(plcopen.ladder, rung(text)) == "rungs[0].logic: " + said
        assert problems(plcopen.ladder, rung({"and": ["a", text]})) == "rungs[0].logic.and[1]: " + said
        assert problems(plcopen.fbd, net({"block": "AND", "inputs": ["a", text]})) == \
            "networks[0].expr.In2: " + said
        assert problems(plcopen.fbd, net(text)) == "networks[0].expr: " + said
        assert ("rungs[0].logic.inputs.PT: " + said) in problems(plcopen.ladder, rung(
            {"block": "TON", "instance": "t", "inputs": {"PT": text}}))
        assert ("networks[0].expr.In1.of: " + said) in problems(plcopen.fbd, net(
            {"block": "AND", "inputs": [{"edge": "rising", "of": text}, "b"]}))

    def test_a_negated_input_of_a_box_is_negated_at_the_pin(self):
        xml = body(plcopen.fbd("P", net({"block": "AND", "inputs": ["NOT p^.x", "b"]})))
        assert "<expression>p^.x</expression>" in xml and "NOT" not in xml
        assert '<variable formalParameter="In1" negated="true">' in xml
        xml = body(plcopen.ladder("P", rung({"block": "TON", "instance": "t",
                                             "inputs": {"PT": "NOT %MX0.1"}})))
        assert "<expression>%MX0.1</expression>" in xml
        assert '<variable formalParameter="PT" negated="true">' in xml

    def test_what_takes_a_value_is_a_variable(self):
        assert problems(plcopen.ladder, [{"logic": "a", "coils": ["x", "NOT b"]}]) == (
            "rungs[0].coils[1]: 'NOT b' is not a variable. For a negated coil use {coil: "
            "variable, kind: negated}.")
        assert problems(plcopen.ladder, [{"logic": "a", "coils": [{"coil": "!b", "kind": "set"}]}]) \
            .startswith("rungs[0].coils[0]: '!b' is not a variable.")
        assert problems(plcopen.fbd, net("a", assign="NOT x")) == (
            "networks[0].assign: 'NOT x' is not a variable. A variable takes the result; negate "
            "the expression with {not: ...}.")
        assert "networks[0].assign: 'NOT x' is not a variable." in problems(
            plcopen.fbd, net("a", assign=["w", "NOT x"]))
        assert problems(plcopen.ladder, rung({"contact": "NOT x"})) == (
            "rungs[0].logic: 'NOT x' is not a variable. For a normally closed contact give the "
            "variable and negated: true.")
        assert "networks[0].expr.outputs.ET: 'NOT e' is not a variable." in problems(plcopen.fbd, net(
            {"block": "TON", "instance": "t", "inputs": {"IN": "a"}, "outputs": {"ET": "NOT e"}}))

    def test_a_negated_coil_and_a_negated_result_are_still_written(self):
        assert '<coil localId="4" negated="true">' in plcopen.ladder(
            "P", [{"logic": "a", "coils": [{"coil": "b", "kind": "negated"}]}])
        assert '<outVariable localId="10000000001" negated="true">' in plcopen.fbd(
            "P", net({"not": "a"}))


# ---------------------------------------------------------------------------
# Ladder and function block diagram: what is given is checked
# ---------------------------------------------------------------------------
class TestLadderAndFbdInputsAreChecked:
    @pytest.mark.parametrize("value", ["false", "true", 0, 1, "no", [], {}])
    def test_negated_is_true_or_false_and_nothing_that_looks_like_it(self, value):
        assert problems(plcopen.ladder, rung({"contact": "x", "negated": value})) == \
            "rungs[0].logic: 'negated' is true or false."

    def test_negated_true_false_and_left_out(self):
        for value, written in ((True, "true"), (False, "false"), (None, "false")):
            node = {"contact": "x"} if value is None else {"contact": "x", "negated": value}
            assert '<contact localId="3" negated="%s">' % written in plcopen.ladder("P", rung(node))

    def test_coils_and_coil_together_are_refused(self):
        assert problems(plcopen.ladder, [{"logic": "a", "coils": ["x"], "coil": "yAlarm"}]) == \
            "rungs[0] has both 'coils' and 'coil'. Put every coil in 'coils'."
        # Each alone is written.
        assert "<variable>yAlarm</variable>" in plcopen.ladder("P", [{"logic": "a", "coil": "yAlarm"}])

    @pytest.mark.parametrize("key", ["input", "output"])
    @pytest.mark.parametrize("value", [5, True, ["Q"], {"pin": "Q"}, " "])
    def test_a_pin_name_that_is_not_a_text_is_a_problem_with_its_place(self, key, value):
        node = {"block": "MyFB", "instance": "f", "input": "IN", "output": "Q"}
        assert problems(plcopen.ladder, rung(dict(node, **{key: value}))) == \
            "rungs[0].logic.%s is the name of a pin." % key
        if key == "output":
            assert problems(plcopen.fbd, net({"block": "TON", "instance": "t", "inputs": {"IN": "a"},
                                              "output": value})) == \
                "networks[0].expr.output is the name of a pin."

    def test_pin_names_do_not_differ_by_case(self):
        ton = {"block": "TON", "instance": "t"}
        assert problems(plcopen.ladder, rung(dict(ton, inputs={"in": "x", "PT": "T#1S"}))) == (
            "rungs[0].logic.inputs.in: the pin is used twice. IN is the pin the rung comes in "
            "at. Pin names do not differ by case.")
        assert problems(plcopen.fbd, net(dict(ton, inputs={"IN": "a", "in": "b"}))) == (
            "networks[0].expr.inputs.in: the pin is used twice. Pin names do not differ by case.")
        assert problems(plcopen.fbd, net({"block": "AND", "inputs": [
            dict(ton, inputs={"IN": "a"}, outputs={"q": "v"}), "b"]})) == (
            "networks[0].expr.In1: output Q carries the signal on and cannot be written to a "
            "variable on the pin as well.")
        assert problems(plcopen.fbd, net({"block": "CTU", "instance": "c", "inputs": {"CU": "a"},
                                          "outputs": {"CV": "n", "cv": "m"}})) == (
            "networks[0].expr.outputs.cv: the pin is there twice. Pin names do not differ by case.")
        assert problems(plcopen.fbd, net({"block": "MyFb", "instance": "c", "inputs": {"a": "a"},
                                          "pins": ["Q", "q"]})) == (
            "networks[0].expr.pins is the list of output pins the box shows, each once.")
        assert "the pin is used twice" in problems(plcopen.ladder, rung(
            {"block": "MyFb", "instance": "f", "input": "xIn", "output": "xOut",
             "inputs": {"XIN": "a"}}))

    def test_a_pin_of_a_standard_block_is_written_as_it_is_declared(self):
        xml = body(plcopen.fbd("P", net({"block": "ctu", "instance": "c",
                                         "inputs": {"cu": "a", "pv": "3"},
                                         "outputs": {"cv": "n"}, "output": "q"})))
        assert re.findall(r'formalParameter="(\w+)"', xml) == ["CU", "PV", "Q", "CV", "Q"]
        xml = body(plcopen.ladder("P", rung({"block": "TON", "instance": "t", "input": "in",
                                             "inputs": {"pt": "T#1S"}, "outputs": {"et": "e"}})))
        assert re.findall(r'<variable formalParameter="(\w+)"', xml) == ["IN", "PT", "Q", "ET"]

    def test_a_standard_function_block_has_the_pins_of_its_declaration(self):
        ton = {"block": "TON", "instance": "t"}
        assert problems(plcopen.fbd, net(dict(ton, inputs={"INN": "a"}, outputs={"ETT": "e"}))) == (
            "networks[0].expr.inputs.INN: TON has no input 'INN'. Its inputs are: IN, PT. "
            "networks[0].expr.outputs.ETT: TON has no output 'ETT'. Its outputs are: Q, ET.")
        assert problems(plcopen.fbd, net(dict(ton, inputs=["a", "T#1S"]))) == (
            "networks[0].expr.inputs: the inputs of TON have names. Give an object of pin "
            "names: IN, PT.")
        assert problems(plcopen.fbd, net(dict(ton, inputs={"IN": "a"}, output="QQ"))) == (
            "networks[0].expr.output: TON has no output 'QQ'. Its outputs are: Q, ET.")
        assert problems(plcopen.fbd, net(dict(ton, inputs={"IN": "a"}, pins=["Q", "ET", "X"]))) == (
            "networks[0].expr.pins: TON has no output 'X'. Its outputs are: Q, ET.")
        assert problems(plcopen.ladder, rung(dict(ton, inputs={"PTT": "T#1S"}))) == (
            "rungs[0].logic.inputs.PTT: TON has no input 'PTT'. Its inputs are: IN, PT.")
        assert problems(plcopen.ladder, rung(dict(ton, input="EN", output="ENO"))) == (
            "rungs[0].logic.input: TON has no input 'EN'. Its inputs are: IN, PT. "
            "rungs[0].logic.output: TON has no output 'ENO'. Its outputs are: Q, ET.")

    def test_a_standard_function_block_needs_an_instance_and_an_operator_has_none(self):
        need = ("TON is a function block and needs an 'instance', a variable of that type in "
                "the declaration.")
        assert problems(plcopen.fbd, net({"block": "TON", "inputs": {"IN": "a"}})) == \
            "networks[0].expr: " + need
        assert problems(plcopen.ladder, rung({"block": "TON", "inputs": {"PT": "T#1S"}})) == \
            "rungs[0].logic: " + need
        none = "AND is an operator and has no instance."
        assert problems(plcopen.fbd, net({"block": "AND", "instance": "x", "inputs": ["a", "b"]})) == \
            "networks[0].expr: " + none
        assert problems(plcopen.ladder, rung({"block": "and", "instance": "x",
                                              "inputs": ["a", "b"]})) == "rungs[0].logic: " + none

    def test_an_operator_takes_in1_in2_and_as_many_as_it_can(self):
        assert problems(plcopen.fbd, net({"block": "AND", "inputs": []})) == \
            "networks[0].expr: AND takes 2 or more inputs, not 0."
        assert problems(plcopen.fbd, net({"block": "NOT", "inputs": ["a", "b", "c"]})) == \
            "networks[0].expr: NOT takes 1 input, not 3."
        assert problems(plcopen.fbd, net({"block": "SEL", "inputs": ["a", "b"]})) == \
            "networks[0].expr: SEL takes 3 inputs, not 2."
        assert problems(plcopen.fbd, net({"block": "ADD", "inputs": {"In1": "a", "In3": "b"}})) == \
            "networks[0].expr: the inputs of ADD are In1, In2, ... in that order."
        assert problems(plcopen.ladder, rung({"block": "ADD", "inputs": {"In2": "a", "In1": "b"}})) == \
            "rungs[0].logic: the inputs of ADD are In1, In2, ... in that order."
        assert problems(plcopen.ladder, rung({"block": "SUB", "inputs": {"In1": "a"}})) == \
            "rungs[0].logic: SUB takes 2 inputs, not 1."
        assert problems(plcopen.fbd, net({"block": "ADD", "inputs": ["a", "b"], "output": "Q"})) == \
            "networks[0].expr.output: ADD has one result, Out1. It has no output 'Q'."
        assert problems(plcopen.ladder, rung({"block": "ADD", "inputs": ["a", "b"],
                                              "outputs": {"Out2": "n"}})) == \
            "rungs[0].logic.outputs.Out2: ADD has one result, Out1. It has no output 'Out2'."

    def test_what_is_right_is_written_as_before(self):
        xml = body(plcopen.ladder("P", rung({"block": "ADD", "inputs": {"In1": "n", "In2": 1},
                                             "outputs": {"Out1": "n"}})))
        assert re.findall(r'<variable formalParameter="(\w+)"', xml) == [
            "EN", "In1", "In2", "ENO", "Out1"]
        xml = body(plcopen.fbd("P", net({"block": "MUX", "inputs": ["k", "a", "b", "c"]})))
        assert xml.count("<inVariable") == 4 and "<CallType xmlns=\"\">operator</CallType>" in xml
        # A type that is in no table is written as it is given.
        xml = body(plcopen.fbd("P", net({"block": "MyFb", "instance": "f", "inputs": {"a": "x"},
                                         "outputs": {"n": "v"}})))
        assert re.findall(r'formalParameter="(\w+)"', xml) == ["a", "Q", "n", "Q"]

    def test_the_output_a_function_block_passes_on(self):
        # Q1 for RS and SR, as they are declared.
        for kind, pins in (("RS", {"SET": "a", "RESET1": "b"}), ("SR", {"SET1": "a", "RESET": "b"})):
            xml = body(plcopen.fbd("P", net({"block": kind, "instance": "r", "inputs": pins})))
            assert re.findall(r'formalParameter="(\w+)"', xml)[2:] == ["Q1", "Q1"], xml
            assert plcopen.parse(plcopen.fbd("P", net({"block": kind, "instance": "r",
                                                       "inputs": pins})))["fbd_networks"] == net(
                {"block": kind, "instance": "r", "inputs": pins})
        # CTUD has none that could be meant: it is named.
        ctud = {"block": "CTUD", "instance": "c", "inputs": {"CU": "a", "CD": "b"}}
        assert problems(plcopen.fbd, net(ctud)) == (
            "networks[0].expr: say which output of CTUD is passed on, with 'output': QU, QD, CV.")
        named = net(dict(ctud, output="QD"))
        assert plcopen.parse(plcopen.fbd("P", named))["fbd_networks"] == named
        # As a call that passes nothing on it needs none.
        call = [{"expr": dict(ctud, outputs={"CV": "n"})}]
        read = plcopen.parse(plcopen.fbd("P", call))
        assert read["editable"] is True and plcopen.fbd("P", read["fbd_networks"]) == plcopen.fbd("P", call)

    def test_the_main_pin_among_the_outputs_of_a_call_is_one_more_variable(self):
        ctu = {"block": "CTU", "instance": "c", "inputs": {"CU": "a"}}
        xml = body(plcopen.fbd("P", net(dict(ctu, outputs={"q": "q2", "CV": "n"}), assign="z")))
        assert re.findall(r"<outVariable.*?<expression>(\w+)</expression>", xml) == ["z", "q2"]
        assert plcopen.parse(plcopen.fbd("P", net(dict(ctu, outputs={"Q": "q2"}), assign="z")))[
            "fbd_networks"] == net(ctu, assign=["z", "q2"])

    def test_with_store_the_extra_variable_is_not_set_or_reset_unasked(self):
        ctu = {"block": "CTU", "instance": "c", "inputs": {"CU": "a"}, "outputs": {"Q": "q"}}
        assert problems(plcopen.fbd, net(ctu, assign="z", store="set")) == (
            "networks[0].expr.outputs.Q names the pin 'assign' already takes. With 'store', list "
            "every variable in 'assign'.")
        xml = body(plcopen.fbd("P", net(dict(ctu, outputs={}), assign=["z", "q"], store="set")))
        assert xml.count('storage="set"') == 2

    @pytest.mark.parametrize("value", [["x", "y"], {"a": 1}, "", "  ", None])
    def test_a_main_pin_without_a_variable_is_said_with_or_without_assign(self, value):
        ctu = {"block": "CTU", "instance": "c", "inputs": {"CU": "a"}, "outputs": {"Q": value}}
        said = "networks[0].expr.outputs.Q needs the variable the pin is written to."
        assert problems(plcopen.fbd, net(ctu, assign="z")) == said
        assert problems(plcopen.fbd, [{"expr": ctu}]) == said

    def test_ladder_every_check_names_its_place(self):
        text = problems(plcopen.ladder, [
            {"title": 5, "logic": "a", "coils": ["x"]},
            {"logic": {"block": "TON", "instance": "t", "outputs": ["ET"]}, "coils": ["x"]},
            {"logic": {"block": "TON", "instance": "t", "outputs": {"ET": None}}, "coils": ["x"]},
            {"logic": {"block": "", "instance": "t"}, "coils": ["x"]},
            {"logic": {"block": "MyFb", "instance": "", "input": "a", "output": "b"}, "coils": ["x"]},
            {"logic": {"block": "MyFb", "instance": "f", "input": "a", "output": "b",
                       "inputs": {"": "x"}}, "coils": ["x"]},
            {"logic": {"block": "TON", "instance": "t", "inputs": {"PT": []}}, "coils": ["x"]},
            {"logic": {"and": ["a", 5]}, "coils": ["x"]},
            {"logic": {"and": "x"}, "coils": ["x"]},
            {"logic": {"block": "TON", "instance": "t", "inputs": {"IN": "x", "PT": "T#1S"}},
             "coils": ["x"]},
            "x",
            {"logic": "a", "coils": "x"},
            {"logic": "a", "coils": [5]},
            {"logic": "a", "jump": "9 lives"},
            {"logic": "a", "return": "yes"},
            {"logic": {"or": []}, "coils": ["x"]},
            {"logic": {"or": ["a", {"and": []}]}, "coils": ["x"]},
            {"logic": {"block": "MyFb", "instance": "f"}, "coils": ["x"]},
            {"logic": {"block": ["TON"], "instance": "t", "input": "a", "output": "b"}, "coils": ["x"]},
        ])
        for needle in (
                "rungs[0].title is not a text.",
                "rungs[1].logic.outputs is an object of pin names and the variables they are "
                "written to.",
                "rungs[2].logic.outputs.ET needs the variable the pin is written to.",
                "rungs[3].logic.block needs the name of the operator, function or function block.",
                "rungs[4].logic.instance is the name of the declared instance.",
                "rungs[5].logic.inputs has a pin without a name.",
                "rungs[6].logic.inputs.PT is a variable, a value, 'NOT x' or {not: value}.",
                "rungs[7].logic.and[1]: 5 is not a contact, a block, 'and' or 'or'.",
                "rungs[8].logic.and is a list.",
                "rungs[9].logic.inputs.IN: the pin is used twice. IN is the pin the rung comes in at.",
                "rungs[10] is not an object.",
                "rungs[11].coils is a list.",
                "rungs[12].coils[0] is a variable name or {coil, kind}.",
                "rungs[13].jump is the label of the rung to go on at.",
                "rungs[14].return is true.",
                "rungs[15].logic: 'or' needs at least one branch.",
                "rungs[16].logic.or[1]: an empty branch would bridge the others.",
                "rungs[17].logic: say which pins of MyFb carry the rung, with 'input' and 'output'.",
                "rungs[18].logic.block needs the name of the operator, function or function block."):
            assert needle in text, needle
        # A jump to a label that is not a name is said once, not as a missing label too.
        assert "there is no rung with the label 9 lives" not in text

    def test_fbd_every_check_names_its_place(self):
        text = problems(plcopen.fbd, [
            {"title": 5, "expr": "a", "assign": "x"},
            {"expr": {"block": "TON", "instance": "t", "inputs": {"IN": "a"}, "outputs": ["ET"]},
             "assign": "x"},
            {"expr": {"block": "TON", "instance": "t", "inputs": {"IN": "a"}, "pins": "Q"},
             "assign": "x"},
            {"expr": {"block": "", "inputs": ["a"]}, "assign": "x"},
            {"expr": {"block": "MyFb", "instance": 5, "inputs": {"a": "a"}}, "assign": "x"},
            {"expr": {"block": "MyFn", "inputs": {"": "a"}}, "assign": "x"},
            {"expr": {"block": "MyFn"}, "assign": "x"},
            {"expr": "a", "jump": "9 lives"},
            {"expr": "a", "return": "yes"},
            {"expr": {"block": "ADD", "inputs": ["a", "b"], "outputs": {"ENO": "x"}}, "assign": "y"},
            {"expr": {"block": "AND", "inputs": [{"edge": "up", "of": "a"}, "b"]}, "assign": "y"},
            {"expr": {"block": "AND", "inputs": [{"edge": "rising", "of": "NOT a"}, "b"]},
             "assign": "y"},
            {"expr": {"block": "AND", "inputs": [{"edge": "rising", "of": None}, "b"]},
             "assign": "y"},
            {"expr": {"block": "MyFb", "instance": "f", "inputs": {"a": "x"},
                      "outputs": {"ENO": "e"}}, "assign": "y"},
            {"expr": ["a"], "assign": "y"},
            {"expr": {"not": "a"}, "jump": "L"}, {"label": "L", "expr": "a", "assign": "y"},
        ])
        for needle in (
                "networks[0].title is not a text.",
                "networks[1].expr.outputs is an object of pin names and the variables they are "
                "written to.",
                "networks[2].expr.pins is the list of output pins the box shows, each once.",
                "networks[3].expr.block needs the name of the operator, function or function block.",
                "networks[4].expr.instance is the name of the declared instance.",
                "networks[5].expr.inputs has a pin without a name.",
                "networks[6].expr: block MyFn needs 'inputs', a list or an object of pin names.",
                "networks[7].jump is the label of the network to go on at.",
                "networks[8].return is true.",
                "networks[9].expr.outputs.ENO: ADD has one result, Out1. It has no output 'ENO'.",
                "networks[9].expr: EN and ENO are not written in a function block diagram.",
                "networks[10].expr.In1.edge is 'rising' or 'falling'.",
                "networks[11].expr.In1: 'not' and 'edge' cannot be combined.",
                "networks[12].expr.In1.of is the variable whose edge is looked for.",
                "networks[13].expr: EN and ENO are not written in a function block diagram.",
                "networks[14].expr: ['a'] is not a variable, a value, 'not', 'edge' or a block.",
                "networks[15].expr: the signal into a jump cannot be negated. Use a NOT box."):
            assert needle in text, needle
        assert "there is no network with the label 9 lives" not in text


# ---------------------------------------------------------------------------
# Sequential function chart: the writer
# ---------------------------------------------------------------------------
class TestSfcWriterChecks:
    @pytest.mark.parametrize("value", [1, 0, "true", "yes"])
    def test_initial_is_true_or_false_and_nothing_that_looks_like_it(self, value):
        assert problems(plcopen.sfc, [{"step": "A"}, {"transition": "x"},
                                      {"step": "B", "initial": value}, {"transition": "y"}]) == \
            "sequence[2]: 'initial' is true or false."

    def test_initial_true_moves_the_initial_step(self):
        xml = plcopen.sfc("P", [{"step": "A", "initial": False}, {"transition": "x"},
                                {"step": "B", "initial": True}, {"transition": "y"}])
        assert '<step localId="3" name="B" initialStep="true">' in xml
        assert 'name="A" initialStep' not in xml

    @pytest.mark.parametrize("name", [None, True, 5, ["A"], {"a": 1}])
    def test_the_name_of_a_step_is_a_text(self, name):
        assert problems(plcopen.sfc, [{"step": name}, {"transition": "x"}]) == \
            "sequence[0]: the name of a step is a text."

    def test_a_jump_names_a_step_by_its_text(self):
        # None is not the step called None.
        assert problems(plcopen.sfc, [{"step": "None"}, {"transition": "x"}, {"jump": None}]) == \
            "sequence[2]: the jump goes to 'None', which is not a step."
        assert 'targetName="None"' in plcopen.sfc("P", [{"step": "None"}, {"transition": "x"},
                                                        {"jump": "none"}])

    def test_a_jump_follows_a_transition(self):
        assert problems(plcopen.sfc, [{"step": "A"}, {"jump": "A"}]) == \
            "sequence[1]: a jump follows a transition."

    def test_actions_is_a_list_of_objects(self):
        assert problems(plcopen.sfc, [{"step": "A", "actions": "x"}, {"transition": "x"}]) == \
            "sequence[0]: 'actions' is a list of {qualifier, code}."
        assert problems(plcopen.sfc, [{"step": "A", "actions": ["x"]}, {"transition": "x"}]) == \
            "sequence[0].actions[0] needs 'code': Structured Text."


# ---------------------------------------------------------------------------
# Sequential function chart: the reader
# ---------------------------------------------------------------------------
L = plcopen._local
PLAIN = [{"step": "A", "actions": [{"qualifier": "N", "code": "n := n + 1;"}]},
         {"transition": "x"}, {"step": "B"}, {"transition": "y"}]
BRANCHED = [{"step": "A"},
            {"alternative": [[{"transition": "a"}, {"step": "B"}, {"transition": "b"}],
                             [{"transition": "c"}, {"step": "C"}, {"transition": "d"}]]},
            {"step": "D"}, {"transition": "e"}]


def chart(sequence) -> tuple[ET.Element, ET.Element]:
    """(file, SFC element) of a chart the writer makes."""
    root = ET.fromstring(plcopen.sfc("P", sequence).encode("utf-8"))
    return root, [el for el in root.iter() if L(el.tag) == "SFC"][0]


def read(root: ET.Element) -> dict:
    return plcopen.parse(ET.tostring(root, encoding="unicode"))


def one(sfc: ET.Element, tag: str, **attrs) -> ET.Element:
    found = [el for el in sfc if L(el.tag) == tag
             and all(el.get(k) == v for k, v in attrs.items())]
    assert len(found) == 1, (tag, attrs, len(found))
    return found[0]


def wires_into(el: ET.Element) -> list[ET.Element]:
    return [c for point in el if L(point.tag) == "connectionPointIn" for c in point]


def not_editable(result: dict, *needles: str) -> None:
    assert result["editable"] is False and "sequence" not in result, result
    for needle in needles:
        assert any(needle in note for note in result["not_represented"]), (
            needle, result["not_represented"])


class TestSfcReaderSaysWhatItDoesNotCarry:
    def test_an_entry_or_exit_action_without_text_keeps_its_name(self):
        for sequence in ([{"step": "A", "actions": [{"qualifier": "P1", "code": ""}]},
                          {"transition": "TRUE"}],
                         [{"step": "A", "entry": {"name": "A_entry", "code": ""},
                           "exit": {"name": "A_exit", "code": ""}}, {"transition": "TRUE"},
                          {"jump": "A"}]):
            xml = plcopen.sfc("P", sequence)
            result = plcopen.parse(xml)
            assert result["editable"] is True and "not_represented" not in result, result
            assert result["sequence"][0]["entry"] == {"name": "A_entry", "code": ""}
            assert plcopen.sfc("P", result["sequence"]) == xml

    def test_an_entry_action_with_text_under_the_name_of_the_step_is_text_alone(self):
        result = plcopen.parse(plcopen.sfc("P", [{"step": "A", "entry": "n := 1;"},
                                                 {"transition": "TRUE"}]))
        assert result["sequence"][0] == {"step": "A", "entry": "n := 1;"}

    @pytest.mark.parametrize("old, new, said", [
        ("<condition>", '<condition negated="true">',
         'The transition with id 2 has negated="true" in its <condition>, which pou.write_sfc '
         'cannot write.'),
        ('<inVariable localId="1">', '<inVariable localId="1" negated="true">',
         'The inVariable with id 1 has negated="true", which pou.write_sfc cannot write.'),
        ("<actionBlock ", '<actionBlock negated="true" ',
         'The actionBlock with id 7 has negated="true", which pou.write_sfc cannot write.'),
        ("<reference ", "<inline><ST /></inline><reference ",
         "The actionBlock with id 7 has a <inline> in its <action>, which pou.write_sfc cannot "
         "write."),
        ('<step localId="0"', '<step bogus="1" localId="0"',
         'Step Idle has bogus="1", which pou.write_sfc cannot write.'),
        ('<step localId="0"', '<step negated="true" localId="0"',
         'Step Idle has negated="true", which pou.write_sfc cannot write.'),
        ('<transition localId="2">', '<transition localId="2" priority="3">',
         'The transition with id 2 has priority="3", which pou.write_sfc cannot write.'),
        ("<jumpStep ", '<jumpStep foo="1" ',
         'The jumpStep with id 36 has foo="1", which pou.write_sfc cannot write.'),
        ('<action localId="4"', '<action bar="2" localId="4"',
         'The actionBlock with id 7 has bar="2" in its <action>, which pou.write_sfc cannot write.'),
        ('<connectionPointOut formalParameter="sfc" />',
         '<connectionPointOut formalParameter="sfc" /><documentation><xhtml '
         'xmlns="http://www.w3.org/1999/xhtml">why</xhtml></documentation>',
         "Step Idle has a <documentation>, which pou.write_sfc cannot write."),
        ("<attributes xmlns=\"\">", "<other xmlns=\"\" /><attributes xmlns=\"\">",
         "Step Idle has a <other> in its <data>, which pou.write_sfc cannot write."),
    ])
    def test_what_the_reader_does_not_look_at_is_said(self, old, new, said):
        export = fixture("sp22_sfc_timed.xml")
        assert plcopen.parse(export)["editable"] is True
        assert old in export, old
        not_editable(plcopen.parse(export.replace(old, new, 1)), said)

    def test_negated_false_is_what_the_writer_writes_anyway(self):
        export = fixture("sp22_sfc_timed.xml")
        same = plcopen.parse(export.replace("<condition>", '<condition negated="false">'))
        assert same["editable"] is True and same["sequence"] == plcopen.parse(export)["sequence"]

    def test_vendor_data_of_another_kind_is_said(self):
        root, sfc = chart(PLAIN)
        step = one(sfc, "step", name="B")
        data = [el for el in step.iter() if L(el.tag) == "data"][0]
        more = ET.SubElement([el for el in step if L(el.tag) == "addData"][0], data.tag,
                             {"name": "http://example.com/other", "handleUnknown": "discard"})
        ET.SubElement(more, "thing")
        not_editable(read(root), "Step B has vendor data called http://example.com/other, "
                                 "which pou.write_sfc cannot write.")

    @pytest.mark.parametrize("sp", ["sp22", "sp20", "sp19"])
    def test_the_label_of_a_branch_is_said(self, sp):
        export = fixture("%s_sfc_nested.xml" % sp)
        old = '<simultaneousDivergence name="" localId="3">'
        assert old in export and plcopen.parse(export)["editable"] is True
        result = plcopen.parse(export.replace(old, old.replace('name=""', 'name="Par1"')))
        not_editable(result, "The simultaneousDivergence with id 3 has the label Par1, which "
                             "pou.write_sfc cannot write.")

    def test_writing_and_reading_again_is_the_last_word(self, monkeypatch):
        export = fixture("sp22_sfc_timed.xml")
        real = plcopen.sfc
        monkeypatch.setattr(plcopen, "sfc", lambda name, sequence, *a, **kw: real(
            name, [dict(sequence[0], step="Other")] + sequence[1:-1] + [{"jump": "Other"}], *a, **kw))
        assert plcopen.parse(export)["not_represented"] == [
            "Writing this chart with pou.write_sfc would not give the same chart again."]
        monkeypatch.setattr(plcopen, "sfc", real)
        defined = plcopen._sfc_defined
        # The chart written again holds an action more than the export uses.
        monkeypatch.setattr(plcopen, "_sfc_defined", lambda pou, kind: defined(pou, kind) + (
            [{"name": "Extra", "code": "n := 0;"}] if pou.get("name") == "P" else []))
        assert plcopen.parse(export)["not_represented"] == [
            "Writing this chart with pou.write_sfc would not give the same actions again."]
        monkeypatch.setattr(plcopen, "_sfc_defined", defined)

        def refuses(*a, **kw):
            raise plcopen.DiagramError("no")
        monkeypatch.setattr(plcopen, "sfc", refuses)
        assert plcopen.parse(export)["not_represented"] == [
            "pou.write_sfc would not take this chart: no"]
        monkeypatch.setattr(plcopen, "sfc", real)
        assert plcopen.parse(export)["editable"] is True


class TestSfcReaderPlacesNothingByGuessing:
    def test_an_action_inside_its_action_block(self):
        xml = plcopen.sfc("P", PLAIN)
        assert '<reference name="A_N"/>' in xml
        result = plcopen.parse(xml.replace('<reference name="A_N"/>', "<inline><ST/></inline>"))
        not_editable(result, "Step A has an action written inside its action block.")

    def test_two_elements_with_one_id(self):
        root, sfc = chart(PLAIN)
        one(sfc, "step", name="B").set("localId", one(sfc, "step", name="A").get("localId"))
        not_editable(read(root), "Two elements of the chart have the id 0.")

    def test_a_wire_to_an_element_that_is_not_there(self):
        root, sfc = chart(PLAIN)
        wires_into(one(sfc, "step", name="B"))[0].set("refLocalId", "999")
        not_editable(read(root), "Step B is wired to the id 999, which is not in the chart.")

    def test_an_action_block_that_hangs_on_no_step(self):
        root, sfc = chart(PLAIN)
        block = one(sfc, "actionBlock")
        wires_into(block)[0].set("refLocalId", [el for el in sfc if L(el.tag) == "transition"][0]
                                 .get("localId"))
        not_editable(read(root), "An action block does not hang on one step (id %s)."
                     % block.get("localId"))

    def test_a_jump_that_leads_on(self):
        root, sfc = chart(PLAIN)
        jump = one(sfc, "jumpStep")
        after = ET.fromstring(plcopen.sfc("P", [{"step": "Z"}, {"transition": "x"}]).encode("utf-8"))
        extra = [el for el in after.iter() if L(el.tag) == "step"][0]
        extra.set("localId", "900")
        point = [c for c in extra if L(c.tag) == "connectionPointIn"][0]
        ET.SubElement(point, "connection", {"refLocalId": jump.get("localId")})
        sfc.append(extra)
        not_editable(read(root), "The jump with id %s leads on to step Z." % jump.get("localId"))

    def test_an_empty_path(self):
        root, sfc = chart(BRANCHED)
        opening, closing = one(sfc, "selectionDivergence"), one(sfc, "selectionConvergence")
        # Take the second path out and wire the opening straight to the closing.
        step = one(sfc, "step", name="C")
        gone = [step]
        gone += [el for el in sfc if L(el.tag) == "transition" and (
            wires_into(el)[0].get("refLocalId") == step.get("localId")
            or el.get("localId") == wires_into(step)[0].get("refLocalId"))]
        gone += [el for el in sfc if L(el.tag) == "inVariable" and el.get("localId") in [
            c.get("refLocalId") for t in gone[1:] for c in t.iter() if L(c.tag) == "connection"]]
        assert len(gone) == 5
        last = [t for t in gone[1:3] if wires_into(t)[0].get("refLocalId") == step.get("localId")][0]
        for wire in wires_into(closing):
            if wire.get("refLocalId") == last.get("localId"):
                wire.set("refLocalId", opening.get("localId"))
        for el in gone:
            sfc.remove(el)
        not_editable(read(root), "A path of the branch that opens at id %s is empty."
                     % opening.get("localId"))

    def test_a_closing_without_an_opening(self):
        root, sfc = chart(PLAIN)
        step = one(sfc, "step", name="B")
        before = wires_into(step)[0].get("refLocalId")
        closing = ET.SubElement(sfc, step.tag.replace("step", "selectionConvergence"),
                                {"localId": "900"})
        ET.SubElement(ET.SubElement(closing, step.tag.replace("step", "connectionPointIn")),
                      "connection", {"refLocalId": before})
        wires_into(step)[0].set("refLocalId", "900")
        not_editable(read(root), "The closing with id 900 has no branch that opens before it.")

    def test_a_branch_whose_paths_all_jump_needs_no_closing(self):
        sequence = [{"step": "A"}, {"alternative": [[{"transition": "a"}, {"jump": "A"}],
                                                    [{"transition": "b"}, {"jump": "A"}]]}]
        root, sfc = chart(sequence)
        sfc.remove(one(sfc, "selectionConvergence"))
        result = read(root)
        assert result["editable"] is True and result["sequence"] == sequence, result


# ---------------------------------------------------------------------------
# parse
# ---------------------------------------------------------------------------
class TestParse:
    def test_the_type_is_spelled_as_the_writers_take_it(self):
        result = plcopen.parse(fixture("sp22_sfc_station_with_children.xml"))
        assert result["type"] == "function_block" and result["editable"] is True
        again = plcopen.sfc(result["name"], result["sequence"], result["type"])
        assert 'pouType="functionBlock"' in again
        assert plcopen.parse(fixture("sp22_ladder_full.xml"))["type"] == "program"
        assert plcopen.parse(plcopen.ladder("F", rung("a"), "function_block"))["type"] == "function_block"
        # The schema of the write tools takes what is read.
        allowed = REGISTRY.get("codesys.pou.write_sfc").input_schema["properties"]["type"]["enum"]
        assert result["type"] in allowed
        # A kind the writers do not write is given as the file has it.
        assert plcopen.parse(fixture("sp22_ladder_full.xml").replace(
            'pouType="program"', 'pouType="function"'))["type"] == "function"

    @pytest.mark.parametrize("name", ["sp22_ladder_full.xml", "sp22_fbd_full.xml",
                                      "sp22_sfc_timed.xml", "sp22_cfc_pages.xml", "sp19_cfc.xml",
                                      "sp20_sfc_nested.xml"])
    @pytest.mark.parametrize("old, new", [
        (r'refLocalId="\d+"', 'refLocalId=""'), (r'refLocalId="\d+"', 'refLocalId="abc"'),
        (r'localId="\d+"', 'localId="x"'), (r'localId="\d+"', 'localId="1.5"'),
        (r'<position x="\d+" y="\d+"', '<position x="1"'),
        (r'<position x="\d+" y="\d+"', '<position y="1"'),
        (r'<position x="\d+" y="\d+"', '<position x="a" y="b"'),
        (r'executionOrderId="\d+"', 'executionOrderId="first"')])
    def test_a_value_that_cannot_be_read_is_a_diagram_error(self, name, old, new):
        export = fixture(name)
        places = [m.span() for m in re.finditer(old, export)]
        for start, end in places[:60] + places[-10:]:
            try:
                result = plcopen.parse(export[:start] + new + export[end:])
            except plcopen.DiagramError as exc:
                assert str(exc).startswith("The export is not a diagram this can read ("), exc
                continue
            # Read all the same: then the damage is said, or sits where nothing is read.
            assert result["language"] in ("LD", "FBD", "SFC", "CFC")

    def test_the_error_says_what_was_wrong(self):
        export = fixture("sp19_cfc.xml")
        with pytest.raises(plcopen.DiagramError) as exc:
            plcopen.parse(re.sub(r'refLocalId="\d+"', 'refLocalId="abc"', export, 1))
        assert str(exc.value) == ("The export is not a diagram this can read (ValueError: invalid "
                                  "literal for int() with base 10: 'abc').")

    def test_read_diagram_answers_with_an_error_not_a_crash(self):
        export = re.sub(r'refLocalId="\d+"', 'refLocalId="abc"', fixture("sp22_ladder_full.xml"), 1)
        out = run("read_diagram", Ipc(kept=export), {"target": "P"})
        assert out["status"] == "error" and out["error_kind"] == "ValidationError", out
        assert "The export is not a diagram this can read" in out["error"]


# ---------------------------------------------------------------------------
# Continuous function chart
# ---------------------------------------------------------------------------
def cfc_problems(chart_: dict, faces=None) -> str:
    with pytest.raises(plcopen.DiagramError) as exc:
        plcopen.cfc("P", chart_, interfaces=faces)
    return str(exc.value)


AND_BOX = {"blocks": [{"id": "a", "type": "AND"}],
           "wires": [{"from": "x", "to": "a.In1"}, {"from": "y", "to": "a.In2"}]}


class TestCfc:
    @pytest.mark.parametrize("target", ["p^.x", "p^", "arr[i+1]", "arr[1, 2]", "st.a[n].b^.c",
                                        "%QX0.0", "%MW4", "%QB2", "GVL.x", "arr[1,2]"])
    def test_what_a_wire_can_write_to(self, target):
        wired = dict(AND_BOX, wires=AND_BOX["wires"] + [{"from": "a", "to": target}])
        assert "<expression>%s</expression>" % target in plcopen.cfc("P", wired)
        listed = dict(AND_BOX, outputs=[{"id": "o", "expression": target}],
                      wires=AND_BOX["wires"] + [{"from": "a", "to": "o"}])
        assert "<expression>%s</expression>" % target in plcopen.cfc("P", listed)
        # Read back, it is the chart that was written.
        result = plcopen.parse(plcopen.cfc("P", wired))
        assert result["editable"] is True
        assert plcopen.cfc("P", result["chart"]) == plcopen.cfc("P", wired)

    @pytest.mark.parametrize("target", ["%IX0.0", "a + b", "5", "f(x)", "NOT x", "a b"])
    def test_what_cannot_take_a_value_is_refused(self, target):
        wired = dict(AND_BOX, wires=AND_BOX["wires"] + [{"from": "a", "to": target}])
        assert cfc_problems(wired) == ("The chart cannot be written: wires[2]: '%s' is not a "
                                       "variable that can take a value." % target)
        listed = dict(AND_BOX, outputs=[{"id": "o", "expression": target}],
                      wires=AND_BOX["wires"] + [{"from": "a", "to": "o"}])
        assert "outputs[0] (o) needs an 'expression': the variable that is written." in \
            cfc_problems(listed)

    def test_a_pin_is_written_once_also_for_a_type_nobody_knows(self):
        assert cfc_problems({"blocks": [{"id": "x", "type": "MyFB", "instance": "x1", "en": True,
                                         "inputs": ["EN", "a"]}],
                             "wires": [{"from": "q", "to": "x.a"}]}) == (
            "The chart cannot be written: blocks[0] (x): the pin EN is among the input and in-out "
            "pins twice. EN and ENO come with 'en': true.")
        assert cfc_problems({"blocks": [{"id": "f", "type": "MyFB", "instance": "x1",
                                         "inputs": ["a"], "in_outs": ["A"]}],
                             "wires": [{"from": "q", "to": "f.a"}]}) == (
            "The chart cannot be written: blocks[0] (f): the pin A is among the input and in-out "
            "pins twice.")
        assert "the pin eno is among the output pins twice. EN and ENO come with 'en': true." in \
            cfc_problems({"blocks": [{"id": "f", "type": "MyFB", "instance": "x1", "en": True,
                                      "outputs": ["q", "eno"]}],
                          "wires": [{"from": "f.q", "to": "y"}]})
        # A face that declares the same name on both sides is said too.
        face = {"MyFB": {"kind": "function_block", "inputs": ["a"], "outputs": ["q"], "in_outs": ["a"]}}
        assert "the pin a is among the input and in-out pins twice" in cfc_problems(
            {"blocks": [{"id": "f", "type": "MyFB", "instance": "x1"}],
             "wires": [{"from": "f.q", "to": "y"}]}, face)

    def test_a_loop_is_cut_at_a_box_of_the_loop_not_at_one_that_waits_for_it(self):
        looped = {"blocks": [{"id": "a", "type": "AND", "x": 20, "y": 10},
                             {"id": "b", "type": "OR", "x": 30, "y": 10},
                             {"id": "c", "type": "NOT", "x": 2, "y": 2}],
                  "wires": [{"from": "b", "to": "a.In1"}, {"from": "x", "to": "a.In2"},
                            {"from": "a", "to": "b.In1"}, {"from": "y", "to": "b.In2"},
                            {"from": "b", "to": "c.In1"}, {"from": "c", "to": "out"}]}
        xml, notes = plcopen.cfc_written("P", looped)
        assert re.findall(r'executionOrderId="(\d+)" typeName="(\w+)"', xml) == [
            ("1", "AND"), ("2", "OR"), ("3", "NOT")]
        assert '<outVariable localId="5" executionOrderId="4">' in xml
        # One note, about the box of the loop: c, top left, only waits for it.
        assert notes == ["The chart has a loop through a. a runs first there and uses the value "
                         "of the cycle before. Give 'order' to choose another place."]

    def test_a_loop_of_two_and_a_second_loop(self):
        two = {"blocks": [{"id": "p", "type": "NOT", "x": 40, "y": 2},
                          {"id": "q", "type": "NOT", "x": 50, "y": 2},
                          {"id": "r", "type": "NOT", "x": 2, "y": 20},
                          {"id": "s", "type": "NOT", "x": 12, "y": 20}],
               "wires": [{"from": "p", "to": "q.In1"}, {"from": "q", "to": "p.In1"},
                         {"from": "r", "to": "s.In1"}, {"from": "s", "to": "r.In1"},
                         {"from": "s", "to": "out"}]}
        _, notes = plcopen.cfc_written("P", two)
        assert [n.split(".")[0] for n in notes] == ["The chart has a loop through r",
                                                    "The chart has a loop through p"]

    def test_nine_checks_each_with_its_place(self):
        text = cfc_problems({
            "blocks": [{"id": "a", "type": "AND", "en": "yes"},
                       {"id": "b", "type": "AND"},
                       {"id": "c", "type": "AND", "outputs": ["Out1"], "in_outs": ["x"]},
                       {"id": "d", "type": "MyFunction", "outputs": ["r"]}],
            "inputs": [{"id": "i", "expression": "x", "negate": "true"}],
            "outputs": [{"id": "o", "expression": "y", "order": 0}],
            "marks": [{"id": "m", "name": "M", "kind": "Source"}],
            "jumps": [{"id": "j", "label": "L", "order": 0}],
            "labels": [{"id": "l", "label": "L", "order": 1}],
            "wires": [{"from": "i", "to": "a.In1", "negate": "true"}, {"from": "i", "to": "a.In2"},
                      {"from": "a", "to": "o"}, {"from": "a", "to": "m"}, {"from": "a", "to": "j"},
                      {"from": "i", "to": "c.In1"}, {"from": "i", "to": "c.In2"},
                      {"from": "i", "to": "d.p"}, {"from": "b", "to": "z"}]})
        for needle in (
                "blocks[0] (a): 'en' is true or false.",
                "inputs[0] (i): 'negate' is true or false.",
                "outputs[0] (o): 'order' is a whole number from 1.",
                "marks[0] (m): 'kind' is source (a wire goes in) or sink (wires come out).",
                "jumps[0] (j): 'order' is a whole number from 1.",
                "wires[0]: 'negate' is true or false.",
                "blocks[1] (b) has no wire going into it.",
                "blocks[2] (c): an operator has one result. 'outputs' and 'in_outs' are for "
                "function blocks.",
                "blocks[3] (d): a function has one result. 'outputs' is for function blocks."):
            assert needle in text, needle


class TestInterfaceOf:
    def test_a_comment_inside_a_comment(self):
        assert plcopen.interface_of(
            "FUNCTION_BLOCK F\nVAR_INPUT\n a : INT; (* note (* nested *) b : INT; *) c : INT;\n"
            "END_VAR")["inputs"] == ["a", "c"]
        assert plcopen.interface_of(
            "(* (* FUNCTION_BLOCK Wrong *) VAR_INPUT x : INT; END_VAR *)\nFUNCTION_BLOCK F\n"
            "VAR_INPUT (* a : INT; (* nested *) b : INT; *) c : INT; END_VAR") == {
                "kind": "function_block", "name": "F", "inputs": ["c"], "outputs": [], "in_outs": []}

    def test_a_comment_mark_in_a_text_or_behind_two_slashes_is_not_a_comment(self):
        face = plcopen.interface_of(
            "FUNCTION_BLOCK F\nVAR_INPUT\n s : STRING := '(* no $' *)'; w : WSTRING := \"(*\";\n"
            " a : INT; // (* not open\n b : INT; (* // not a line comment *) c : INT;\nEND_VAR")
        assert face["inputs"] == ["s", "w", "a", "b", "c"]

    def test_what_a_function_block_extends_is_named(self):
        face = plcopen.interface_of(
            "FUNCTION_BLOCK PUBLIC Child EXTENDS Lib.Base IMPLEMENTS ITF\nVAR_INPUT\n xOwn : BOOL;\n"
            "END_VAR\nVAR_OUTPUT\n q : BOOL;\nEND_VAR")
        assert face == {"kind": "function_block", "name": "Child", "inputs": ["xOwn"],
                        "outputs": ["q"], "in_outs": [], "extends": "Lib.Base"}
        # Not in a comment, not in a text, not behind the first VAR.
        for text in ("FUNCTION_BLOCK F (* EXTENDS A *)\nVAR_INPUT\n x : INT;\nEND_VAR",
                     "FUNCTION_BLOCK F // EXTENDS A\nVAR_INPUT\n x : INT;\nEND_VAR",
                     "FUNCTION_BLOCK F\nVAR\n s : STRING := ' EXTENDS A ';\nEND_VAR",
                     "FUNCTION F : INT\nVAR_INPUT\n x : INT;\nEND_VAR"):
            assert "extends" not in plcopen.interface_of(text), text


KID = {"blocks": [{"id": "kid", "type": "FbChild", "instance": "fbKid"}],
       "wires": [{"from": "xA", "to": "kid.xBaseIn"}, {"from": "xB", "to": "kid.xOwn"},
                 {"from": "kid.qBase", "to": "xQ1"}, {"from": "kid.q", "to": "xQ2"}]}
BASE = "FUNCTION_BLOCK FbBase\nVAR_INPUT\n\txBaseIn : BOOL;\nEND_VAR\nVAR_OUTPUT\n\tqBase : BOOL;\nEND_VAR"
CHILD = ("FUNCTION_BLOCK FbChild EXTENDS FbBase\nVAR_INPUT\n\txOwn : BOOL;\nEND_VAR\n"
         "VAR_OUTPUT\n\tq : BOOL;\nEND_VAR")


class TestInheritedPins:
    def test_the_pins_of_the_bases_come_in_front_of_the_own_ones(self):
        top = "FUNCTION_BLOCK FbTop\nVAR_INPUT\n\txTop : BOOL;\nEND_VAR\nVAR_IN_OUT\n\tn : INT;\nEND_VAR"
        mid = BASE.replace("FbBase", "FbBase EXTENDS FbTop")
        faces = graph._interfaces({"FbChild": {"declaration": CHILD, "bases": [
            {"name": "FbTop", "declaration": top}, {"name": "FbBase", "declaration": mid}]}})
        assert faces == {"FbChild": {"kind": "function_block", "name": "FbChild",
                                     "inputs": ["xTop", "xBaseIn", "xOwn"],
                                     "outputs": ["qBase", "q"], "in_outs": ["n"]}}

    def test_a_chart_with_inherited_pins_is_written_and_reads_back(self):
        faces = graph._interfaces({"FbChild": {"declaration": CHILD, "bases": [
            {"name": "FbBase", "declaration": BASE}]}})
        xml, notes = plcopen.cfc_written("P", KID, "program", faces)
        assert notes == []
        assert re.findall(r'<variable formalParameter="(\w+)"', xml) == [
            "xBaseIn", "xOwn", "qBase", "q"]
        result = plcopen.parse(xml)
        assert result["editable"] is True
        # The chart that was read is taken with the same pins.
        assert plcopen.cfc("P", result["chart"], interfaces=faces) == xml
        assert "kid (FbChild) has no input 'xNone'. Its inputs are: xBaseIn, xOwn." in cfc_problems(
            dict(KID, wires=[{"from": "x", "to": "kid.xNone"}]), faces)

    @pytest.mark.parametrize("row", [
        {"declaration": CHILD},                                             # an older watcher
        {"declaration": CHILD, "bases": []},
        {"declaration": CHILD, "base_not_found": "FbBase"},
        {"declaration": CHILD, "bases": [{"name": "FbBase", "declaration": "PROGRAM FbBase"}]},
        {"declaration": CHILD, "bases": [{"name": "Other", "declaration": BASE.replace("FbBase", "Other")}]},
        {"declaration": CHILD, "bases": [{"name": "FbBase", "declaration": BASE.replace(
            "FbBase", "FbBase EXTENDS Deeper")}]},
        {"declaration": CHILD, "bases": ["FbBase"]},
    ])
    def test_when_a_base_is_not_known_the_pins_are_not_checked_and_that_is_said(self, row):
        faces = graph._interfaces({"FbChild": row})
        assert faces["FbChild"]["extends"] == "FbBase" and faces["FbChild"]["inputs"] == ["xOwn"]
        xml, notes = plcopen.cfc_written("P", KID, "program", faces)
        assert re.findall(r'<variable formalParameter="(\w+)"', xml) == [
            "xBaseIn", "xOwn", "qBase", "q"]
        assert notes == ["The pins of FbChild are not known here: it extends FbBase, whose pins "
                         "could not be read. kid was written with the pins the chart gives it: "
                         "xBaseIn, xOwn, qBase, q. CODESYS checks them when it builds."]
        # The pins a chart lists are taken as they are: a chart that was read is written again.
        listed = dict(KID, blocks=[dict(KID["blocks"][0], inputs=["xBaseIn", "xOwn"],
                                        outputs=["qBase", "q"])])
        assert plcopen.cfc_written("P", listed, "program", faces) == (xml, [])

    def test_the_interface_of_the_type_alone_no_longer_refuses_an_inherited_pin(self):
        xml, notes = plcopen.cfc_written("P", KID, "program",
                                         {"FbChild": plcopen.interface_of(CHILD)})
        assert "xBaseIn" in xml and len(notes) == 1


# ---------------------------------------------------------------------------
# The tools
# ---------------------------------------------------------------------------
class Ipc:
    """Stands in for the watcher. `kept` is what CODESYS made of a write
    and what pou.read_diagram returns: a text, or None for what was sent."""

    def __init__(self, kept=None, types=None, written=None, read_status="ok"):
        self.kept, self.types, self.written, self.read_status = kept, types or {}, written, read_status
        self.calls: list[tuple[str, dict]] = []

    async def call(self, op, args=None, timeout_s=None):
        args = dict(args or {})
        self.calls.append((op, args))
        if op == "pou.interface":
            return Result(id="1", status="ok", data={"types": self.types, "unknown": []})
        if op == "pou.write_diagram":
            # Held: imported, and the export goes back to be compared.
            return Result(id="1", status="ok", data={
                "held": args["hold"], "replaced": False,
                "xml": "" if self.read_status != "ok" else
                       self.kept if self.kept is not None else args["xml"]})
        if op == "pou.finish_diagram":
            name = [a["name"] for o, a in self.calls if o == "pou.write_diagram"][-1]
            if args["commit"]:
                return Result(id="1", status="ok", data={
                    "written": self.written or "Application/" + name, "replaced": False})
            return Result(id="1", status="ok", data={
                "taken_back": True, "clean": True, "name": name,
                "state": "Nothing was added to the project."})
        if self.read_status != "ok":
            return Result(id="1", status="error", error="gone")
        kept = self.kept if self.kept is not None else [
            a["xml"] for o, a in self.calls if o == "pou.write_diagram"][-1]
        name = re.search(r'<pou name="(\w+)"', kept)
        return Result(id="1", status="ok", data={
            "path": "Application/P", "name": name.group(1) if name else "P",
            "declaration": "PROGRAM P", "xml": kept})


def run(tool: str, ipc: Ipc, args: dict) -> dict:
    ctx = ToolContext(ipc=ipc, install=None, manager=None)
    return json.loads(asyncio.run(REGISTRY.get("codesys.pou." + tool).handler(ctx, args)))


CHART = [{"step": "Idle"}, {"transition": "xStart AND NOT xFault"},
         {"step": "Run", "min": "T#2S", "actions": [
             {"qualifier": "L", "time": "T#5S", "name": "ActL", "code": "n := n + 1;"},
             {"qualifier": "S", "name": "ActS", "code": "m := m + 1;"}]},
         {"transition": "xStop"},
         {"step": "Stop", "actions": [{"qualifier": "R", "name": "ActS"}]},
         {"transition": "TRUE"}]


class TestWriteSfcComparesWhatCodesysKept:
    def test_same_as_sent_when_codesys_kept_the_chart(self):
        ipc = Ipc()
        out = run("write_sfc", ipc, {"name": "P", "sequence": CHART, "flags": ["SFCInit"],
                                     "project_path": "p.project"})
        assert out["status"] == "ok" and out["data"]["same_as_sent"] is True, out
        assert "warnings" not in out["data"]
        assert [op for op, _ in ipc.calls] == ["pou.write_diagram", "pou.finish_diagram"]
        assert ipc.calls[1][1] == {"token": ipc.calls[0][1]["hold"], "commit": True,
                                   "project_path": "p.project"}

    def test_an_export_of_codesys_is_the_same_as_what_was_sent(self):
        export = fixture("sp22_sfc_timed.xml")
        sequence = plcopen.parse(export)["sequence"]
        out = run("write_sfc", Ipc(kept=export), {"name": "Timed", "sequence": sequence})
        assert out["data"]["same_as_sent"] is True and "warnings" not in out["data"], out

    @pytest.mark.parametrize("old, new, said", [
        ("xStart AND NOT xFault", "TRUE",
         "sequence[1].transition was sent as 'xStart AND NOT xFault' and kept as 'TRUE'."),
        ("T#2S", "T#3S", "sequence[2].min was sent as 'T#2S' and kept as 'T#3S'."),
        ('qualifier="L" duration="T#5S"', 'qualifier="N"',
         "sequence[2].actions[0].qualifier was sent as 'L' and kept as 'N'."),
        ('duration="T#5S"', 'duration="T#6S"',
         "sequence[2].actions[0].time was sent as 'T#5S' and kept as 'T#6S'."),
        ('qualifier="S"', 'qualifier="N"',
         "sequence[2].actions[1].qualifier was sent as 'S' and kept as 'N'."),
        ("n := n + 1;", "n := n + 2;",
         "sequence[2].actions[0].code was sent as 'n := n + 1;' and kept as 'n := n + 2;'."),
        ('<Init Declare="true" Use="true"/>', '<Init Declare="true" Use="false"/>',
         "flags has 1 items as sent and 0 as kept."),
    ])
    def test_a_change_the_counts_do_not_see_stops_the_write_with_its_place(self, old, new, said):
        sent = plcopen.sfc("P", CHART, flags=["SFCInit"])
        assert old in sent, old
        ipc = Ipc(kept=sent.replace(old, new))
        out = run("write_sfc", ipc, {"name": "P", "sequence": CHART, "flags": ["SFCInit"]})
        assert out["status"] == "error" and out["error_kind"] == "DiagramNotKept", out
        assert out["error"] == (
            "CODESYS did not keep the diagram as it was sent, so it was not written. " + said
            + " Nothing was added to the project. Change what differs and write again, or pass "
            "keep_if_different: true to keep what CODESYS makes of it.")
        assert out["differences"] == [said] and out["taken_back"] is True
        assert ipc.calls[-1] == ("pou.finish_diagram", {"token": ipc.calls[0][1]["hold"],
                                                        "commit": False})
        # The caller may keep what CODESYS made: then it is a warning.
        ipc = Ipc(kept=sent.replace(old, new))
        out = run("write_sfc", ipc, {"name": "P", "sequence": CHART, "flags": ["SFCInit"],
                                     "keep_if_different": True})
        assert out["status"] == "ok" and out["data"]["same_as_sent"] is False
        assert out["data"]["warnings"] == [
            "CODESYS did not keep the diagram exactly as it was sent. It was kept because "
            "keep_if_different was passed. " + said]
        assert ipc.calls[-1][1]["commit"] is True

    def test_the_counts_alone_do_not_see_such_a_change(self):
        import sys
        scripts = str(Path(__file__).resolve().parent.parent / "scripts")
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
        from handlers import graph_h
        sent = plcopen.sfc("P", CHART)
        kept = sent.replace("xStart AND NOT xFault", "TRUE").replace('qualifier="S"', 'qualifier="N"')
        assert graph_h.diagram_losses(graph_h.diagram_summary(sent), graph_h.diagram_summary(kept)) == []
        assert len(graph.sfc_same(sent, kept)) == 1

    def test_line_ends_and_space_around_code_are_not_a_difference(self):
        sent = plcopen.sfc("P", [{"step": "A", "entry": "a := 1;\nb := 2;"}, {"transition": "x"}])
        kept = sent.replace("a := 1;\nb := 2;", "a := 1;\r\nb := 2;\r\n")
        assert graph.sfc_same(sent, kept) == []

    def test_a_step_more_or_less_and_a_chart_that_does_not_read_back(self):
        sent = plcopen.sfc("P", CHART)
        # A step less: the kept chart jumps back where the sent one goes on.
        assert graph.sfc_same(sent, plcopen.sfc("P", CHART[:4])) == [
            "sequence[4].actions was sent and is not in what was kept."]
        assert graph.sfc_same(sent, plcopen.sfc("P", CHART + [{"step": "More"}, {"transition": "x"}])) \
            == ["sequence[6].jump was sent and is not in what was kept."]
        kept = sent.replace("<condition>", '<condition negated="true">', 1)
        assert graph.sfc_same(sent, kept)[0].startswith(
            "What CODESYS kept does not read back in the write form: The transition with id 2 has "
            "negated=\"true\"")
        assert graph.sfc_same(sent, plcopen.ladder("P", rung("a"))) == [
            "What was kept is not a sequential function chart."]

    def test_a_chart_that_cannot_be_compared_is_not_written(self):
        ipc = Ipc(read_status="error")
        out = run("write_sfc", ipc, {"name": "P", "sequence": CHART})
        assert out["status"] == "error" and out["error_kind"] == "DiagramNotKept", out
        assert "so it was not written" in out["error"]
        assert ipc.calls[-1][1]["commit"] is False

    def test_notes_and_the_comparison_come_together(self):
        out = run("write_sfc", Ipc(), {"name": "P", "sequence": [
            {"step": "A", "actions": [{"qualifier": "P1", "code": "n := 1;"}]}, {"transition": "x"}]})
        assert len(out["data"]["notes"]) == 1 and out["data"]["same_as_sent"] is True


class TestParentAndXml:
    @pytest.mark.parametrize("tool, args", [
        ("write_ladder", {"rungs": rung("a")}), ("write_fbd", {"networks": net("a")}),
        ("write_sfc", {"sequence": CHART}), ("write_cfc", {"chart": AND_BOX}),
    ])
    def test_parent_reaches_the_watcher_and_what_is_compared_is_what_was_written(self, tool, args):
        ipc = Ipc(written="POUs/Lines/P")
        out = run(tool, ipc, dict(args, name="P", parent="POUs/Lines"))
        assert out["status"] == "ok" and out["data"]["same_as_sent"] is True, out
        write = [a for op, a in ipc.calls if op == "pou.write_diagram"][0]
        assert write["parent"] == "POUs/Lines" and write["name"] == "P"
        # Nothing is looked up by name to compare: the held write returns the
        # export of the very object it imported. Another P may be elsewhere.
        assert [op for op, _ in ipc.calls if op == "pou.read_diagram"] == []
        assert out["data"]["written"] == "POUs/Lines/P"

    def test_without_parent_none_is_sent(self):
        ipc = Ipc()
        run("write_ladder", ipc, {"name": "P", "rungs": rung("a")})
        assert "parent" not in ipc.calls[0][1]

    def test_read_diagram_gives_the_xml_only_when_asked(self):
        export = fixture("sp22_ladder_full.xml")
        ipc = Ipc(kept=export)
        out = run("read_diagram", ipc, {"target": "Lad", "include_xml": True})
        assert out["status"] == "ok" and out["data"]["xml"] == export
        # The watcher is not asked about include_xml: it always sends the file.
        # `_shown` says that the answer shows the program to the caller.
        assert ipc.calls == [("pou.read_diagram", {"target": "Lad", "_shown": True})]
        for args in ({"target": "Lad"}, {"target": "Lad", "include_xml": False}):
            out = run("read_diagram", Ipc(kept=export), args)
            assert out["status"] == "ok" and "xml" not in out["data"] and out["data"]["rungs"]

    def test_write_cfc_takes_inherited_pins_from_what_the_watcher_found(self):
        types = {"FbChild": {"declaration": CHILD, "path": "Application/FbChild",
                             "bases": [{"name": "FbBase", "declaration": BASE}]}}
        ipc = Ipc(types=types)
        out = run("write_cfc", ipc, {"name": "P", "chart": KID})
        assert out["status"] == "ok" and "notes" not in out["data"], out
        assert ipc.calls[0] == ("pou.interface", {"types": ["FbChild"]})
        refused = run("write_cfc", Ipc(types=types), {"name": "P", "chart": dict(
            KID, wires=[{"from": "x", "to": "kid.xNone"}])})
        assert refused["status"] == "error"
        assert "Its inputs are: xBaseIn, xOwn." in json.dumps(refused)
        # A base that is not in the project: written, and said.
        types = {"FbChild": {"declaration": CHILD, "base_not_found": "FbBase"}}
        out = run("write_cfc", Ipc(types=types), {"name": "P", "chart": KID})
        assert out["status"] == "ok" and "it extends FbBase" in out["data"]["notes"][0], out


# ---------------------------------------------------------------------------
# What CODESYS made of the forms that are new here
# ---------------------------------------------------------------------------
SPS = ["sp22", "sp20", "sp19"]


class TestExportsOfCodesys:
    @pytest.mark.parametrize("sp", SPS)
    def test_a_pulse_action_comes_back_as_it_was_sent(self, sp):
        export = fixture("%s_sfc_pulse.xml" % sp)
        result = plcopen.parse(export)
        assert result["editable"] is True and "not_represented" not in result
        assert result["sequence"] == [
            {"step": "Idle"}, {"transition": "xGo"},
            {"step": "Run", "actions": [
                {"qualifier": "P", "name": "Run_P", "code": "nP := nP + 1;"},
                {"qualifier": "N", "name": "Run_N", "code": "nN := nN + 1;"}]},
            {"transition": "NOT xGo"}, {"jump": "Idle"}]
        assert graph.sfc_same(plcopen.sfc("Pulse", result["sequence"]), export) == []

    @pytest.mark.parametrize("sp", SPS)
    def test_inherited_pins_and_en_on_a_function_block(self, sp):
        export = fixture("%s_cfc_kin.xml" % sp)
        result = plcopen.parse(export)
        assert result["editable"] is True and "not_represented" not in result
        blocks = dict((b["type"], b) for b in result["chart"]["blocks"])
        # The pins of the base are in front of the block's own.
        assert blocks["FbChild"]["inputs"] == ["xBaseIn", "xOwn"]
        assert blocks["FbChild"]["outputs"] == ["qBase", "q"]
        assert blocks["CTU"]["en"] is True and blocks["CTU"]["instance"] == "ctuGate"
        pins = re.findall(r'<variable formalParameter="(\w+)"', export)
        assert pins[pins.index("EN"):pins.index("EN") + 7] == [
            "EN", "CU", "RESET", "PV", "ENO", "Q", "CV"]
        # Written again with the pins the project would report, it is the same chart.
        faces = graph._interfaces({"FbChild": {"declaration": CHILD, "bases": [
            {"name": "FbBase", "declaration": BASE}]}})
        assert plcopen.cfc_same(plcopen.cfc("Kin", result["chart"], interfaces=faces), export) == []

    @pytest.mark.parametrize("sp", SPS)
    def test_an_indexed_variable_a_dereference_and_an_address_take_a_value(self, sp):
        export = fixture("%s_cfc_targets.xml" % sp)
        result = plcopen.parse(export)
        assert result["editable"] is True and "not_represented" not in result
        assert [o["expression"] for o in result["chart"]["outputs"]] == [
            "aOut[nIdx + 1]", "pOut^", "%QX0.0", "aOut[nIdx + 2]", "xBack"]
        assert plcopen.cfc_same(plcopen.cfc("Targets", result["chart"]), export) == []

    @pytest.mark.parametrize("sp", SPS)
    def test_negated_contacts_on_such_variables(self, sp):
        export = fixture("%s_ladder_wide.xml" % sp)
        result = plcopen.parse(export)
        assert result["editable"] is True
        assert result["rungs"] == [{"logic": "NOT aIn[nIdx + 1]", "coils": ["xW1"]},
                                   {"logic": "NOT pIn^", "coils": ["xW2"]},
                                   {"logic": "NOT %IX0.0", "coils": ["xW3"]}]
        assert export.count('negated="true"') == 3

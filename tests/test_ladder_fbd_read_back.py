"""Ladder and function block diagrams, read back in the form they are
written in.

pou.read_diagram gives `rungs` (or `fbd_networks`) only when it has placed
every element of the diagram exactly once and writing the form back gives
the same diagram. What the form cannot hold is named with its place and the
form is left out. The writers name every problem at once.

The files under tests/fixtures/diagrams are exports made by CODESYS V3.5
SP22, SP20 and SP19 of the diagrams below. The live test
test_ladder_and_fbd_read_back_in_the_form_they_are_written_in writes the
same diagrams, reads them, writes them again and runs them in simulation.
"""
from __future__ import annotations

import asyncio
import json
import random
import re
from pathlib import Path

import pytest

from mcptoolkit_for_codesys import plcopen
from mcptoolkit_for_codesys.schemas import Result
from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "diagrams"
SPS = ["sp22", "sp20", "sp19"]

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
# What the diagrams of the older fixtures (`ladder`, `fbd`) read as.
OLD_LADDER = [
    {"title": "Latch", "comment": "Start latches, stop releases",
     "logic": {"and": [{"or": ["xStart", "xRun"]}, "NOT xStop"]}, "coils": ["xRun"]},
    {"logic": {"and": ["xRun", {"block": "TON", "instance": "tDelay", "inputs": {"PT": "T#50MS"}}]},
     "coils": [{"coil": "xDone", "kind": "set"}, "xLamp"]},
    {"logic": {"contact": "xStop", "edge": "rising"}, "coils": [{"coil": "xDone", "kind": "reset"}]},
    {"coils": [{"coil": "xAlways", "kind": "negated"}]},
]
OLD_FBD = [
    {"title": "Gate", "expr": {"block": "OR", "inputs": [{"block": "AND", "inputs": ["a", "NOT b"]}, "c"]},
     "assign": "y"},
    {"expr": {"block": "TON", "instance": "t1", "inputs": {"IN": "c", "PT": "T#50MS"},
              "outputs": {"ET": "et"}}, "assign": "z"},
    {"expr": {"block": "ADD", "inputs": ["n", "1"]}, "assign": "n"},
    {"comment": "only a comment", "expr": "NOT a", "assign": "w"},
    # Written as outputs {CV, Q} without `assign`, by the writer of that
    # time: CODESYS kept Q as an output element and CV on its pin.
    {"expr": {"block": "CTU", "instance": "c1", "inputs": {"CU": "a", "PV": "5"},
              "outputs": {"CV": "cv"}}, "assign": "q"},
    {"expr": {"block": "SEL", "inputs": ["a", {"block": "INT_TO_DINT", "inputs": ["n"]}, "m"]},
     "assign": "m"},
]


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8-sig")


def numbered_in_order(xml: str) -> str:
    seen: dict[str, str] = {}
    return re.sub(r'((?:localId|refLocalId)=")(\d+)"',
                  lambda m: m.group(1) + seen.setdefault(m.group(2), str(len(seen))) + '"', xml)


class TestExportsOfCodesys:
    @pytest.mark.parametrize("sp", SPS)
    def test_a_ladder_program_comes_back_as_the_rungs_it_was_written_from(self, sp):
        got = plcopen.parse(fixture(sp + "_ladder_full.xml"))
        assert got["language"] == "LD" and got["editable"] is True and "not_represented" not in got
        assert got["rungs"] == LAD_RUNGS
        # The raw elements are still there, each rung with its own.
        assert len(got["networks"]) == len(LAD_RUNGS)
        assert [e["kind"] for e in got["networks"][10]["elements"]] == ["label", "coil"]

    @pytest.mark.parametrize("sp", SPS)
    def test_a_function_block_diagram_comes_back_as_its_networks(self, sp):
        got = plcopen.parse(fixture(sp + "_fbd_full.xml"))
        assert got["language"] == "FBD" and got["editable"] is True and "not_represented" not in got
        assert got["fbd_networks"] == FBD_NETWORKS
        assert len(got["networks"]) == len(FBD_NETWORKS)

    @pytest.mark.parametrize("sp", SPS)
    def test_what_is_read_writes_the_diagram_codesys_exported(self, sp):
        for name, write, form in (("ladder_full", plcopen.ladder, LAD_RUNGS),
                                  ("fbd_full", plcopen.fbd, FBD_NETWORKS),
                                  ("ladder", plcopen.ladder, OLD_LADDER),
                                  ("fbd", plcopen.fbd, OLD_FBD)):
            export = fixture("%s_%s.xml" % (sp, name))
            assert plcopen.diagram_same(write("P", form), export) == [], name

    @pytest.mark.parametrize("sp", SPS)
    def test_the_file_this_project_writes_reads_as_the_export_does(self, sp):
        assert plcopen.parse(plcopen.ladder("P", LAD_RUNGS))["rungs"] == LAD_RUNGS
        assert plcopen.parse(plcopen.fbd("P", FBD_NETWORKS))["fbd_networks"] == FBD_NETWORKS

    @pytest.mark.parametrize("sp", SPS)
    def test_the_older_exports_read_too(self, sp):
        assert plcopen.parse(fixture(sp + "_ladder.xml"))["rungs"] == OLD_LADDER
        assert plcopen.parse(fixture(sp + "_fbd.xml"))["fbd_networks"] == OLD_FBD

    @pytest.mark.parametrize("sp", SPS)
    def test_a_coil_in_the_middle_of_a_rung_is_said_and_the_form_is_left_out(self, sp):
        got = plcopen.parse(fixture(sp + "_ladder_coil_mid_rung.xml"))
        assert got["editable"] is False and "rungs" not in got
        assert got["not_represented"] == [
            "rungs[0] has coils at different places of the rung. The write form puts all coils "
            "at its end."]
        assert sorted(e["kind"] for e in got["networks"][0]["elements"]) == [
            "coil", "coil", "contact", "contact"]

    def test_en_on_an_operator_in_fbd_is_not_kept_by_codesys_and_is_not_read_as_editable(self):
        # Sent as ADD with the inputs EN, In1, In2 and the outputs ENO,
        # Out1. CODESYS made EN, In2, In3 of it, and the build failed.
        got = plcopen.parse(fixture("sp22_fbd_en_operator.xml"))
        assert got["editable"] is False and "fbd_networks" not in got
        assert "has EN and ENO, which are not written in a function block diagram" in \
            got["not_represented"][0]
        assert got["not_represented"][0].startswith("networks[0]: the box ADD (id ")

    def test_the_ids_of_the_export_do_not_matter(self):
        export = fixture("sp22_ladder_full.xml")
        moved = re.sub(r'((?:localId|refLocalId)=")(\d+)"',
                       lambda m: m.group(1) + (m.group(2) if m.group(2) in ("0", "2147483647")
                                               else str(int(m.group(2)) + 5000)) + '"', export)
        assert plcopen.parse(moved)["rungs"] == LAD_RUNGS
        assert plcopen.diagram_same(moved, export) == []


def body(xml: str) -> str:
    return xml[xml.index("<body>") + 6:xml.index("</body>")]


def ld(inner: str) -> str:
    rail = ('<leftPowerRail localId="0"><position x="0" y="0"/><connectionPointOut '
            'formalParameter="none"/></leftPowerRail>')
    return plcopen.document("P", "program", "<LD>%s%s</LD>" % (rail, inner))


def el(tag: str, local_id: int, refs=(), text: str = "", attrs: str = "") -> str:
    wires = "".join('<connection refLocalId="%d"/>' % r for r in refs)
    inner = {"contact": "<variable>%s</variable>", "coil": "<variable>%s</variable>",
             "inVariable": "<expression>%s</expression>",
             "outVariable": "<expression>%s</expression>"}[tag] % text
    point = "" if tag == "inVariable" else "<connectionPointIn>%s</connectionPointIn>" % wires
    return '<%s localId="%d"%s><position x="0" y="0"/>%s%s</%s>' % (
        tag, local_id, attrs, point, inner, tag)


G = plcopen.FBD_RANGE


class TestWhatTheFormCannotHold:
    def not_there(self, xml: str) -> list[str]:
        got = plcopen.parse(xml)
        assert got["editable"] is False and "rungs" not in got and "fbd_networks" not in got
        return got["not_represented"]

    def test_a_branch_that_is_only_a_wire(self):
        notes = self.not_there(ld(el("contact", 1, [0], "a") + el("coil", 2, [1, 0], "x")))
        assert notes == ["rungs[0] has a branch that is only a wire, which bridges the others."]

    def test_a_bridge_between_two_branches(self):
        # a and b in parallel, c after a, d after a and b: not series and parallel.
        notes = self.not_there(ld(
            el("contact", 1, [0], "a") + el("contact", 2, [0], "b") + el("contact", 3, [1], "c")
            + el("contact", 4, [1, 2], "d") + el("coil", 5, [3, 4], "x")))
        assert len(notes) == 1 and notes[0].startswith("rungs[0]")

    def test_a_coil_that_is_negated_and_set(self):
        notes = self.not_there(ld(el("contact", 1, [0], "a")
                                  + el("coil", 2, [1], "x", ' negated="true" storage="set"')))
        assert notes == ["rungs[0]: the coil x (id 2) is of a kind the write form does not hold."]

    def test_an_element_the_reader_does_not_know(self):
        notes = self.not_there(ld(el("contact", 1, [0], "a") + el("coil", 2, [1], "x")
                                  + '<vendorElement localId="3"><position x="0" y="0"/>'
                                    '<alternativeText>Mystery</alternativeText></vendorElement>'))
        assert notes == ["rungs[0] holds a vendorElement (id 3), which a rung cannot hold in "
                         "the write form."]

    def test_an_attribute_the_reader_does_not_know(self):
        notes = self.not_there(ld(el("contact", 1, [0], "a", ' executionOrderId="4"')
                                  + el("coil", 2, [1], "x")))
        assert notes == ["rungs[0]: the contact a (id 1) has executionOrderId=4, which the write "
                         "form does not hold."]

    def test_every_rung_with_a_problem_is_named(self):
        bad = el("contact", 1, [0], "a") + el("coil", 2, [1, 0], "x")
        title = ('<vendorElement localId="%d"><position x="0" y="0"/><alternativeText/><addData>'
                 '<data name="http://www.3s-software.com/plcopenxml/fbdelementtype" '
                 'handleUnknown="implementation"><ElementType xmlns="">networktitle</ElementType>'
                 '</data></addData></vendorElement>')
        notes = self.not_there(ld(title % 10 + bad + title % 11 + el("contact", 21, [0], "b")
                                  + el("coil", 22, [21], "y") + title % 12
                                  + bad.replace('"1"', '"31"').replace('"2"', '"32"')))
        assert [n[:8] for n in notes] == ["rungs[0]", "rungs[2]"]

    def test_a_box_in_a_rung_with_a_pin_that_has_no_wire(self):
        xml = plcopen.ladder("P", [{"logic": {"block": "CTU", "instance": "c", "inputs": {"PV": "3"}},
                                    "coils": ["x"]}])
        xml = xml.replace('<variable formalParameter="PV"><connectionPointIn><connection refLocalId="3"/>',
                          '<variable formalParameter="PV"><connectionPointIn>')
        assert 'formalParameter="PV"><connectionPointIn></connectionPointIn>' in xml
        notes = self.not_there(xml)
        assert notes == ["rungs[0]: pin PV of the box CTU (id 4) has no wire. Written again, "
                         "CODESYS would wire it to the rung."]

    def test_a_box_in_a_rung_with_an_output_pin_that_is_not_used(self):
        xml = plcopen.ladder("P", [{"logic": {"block": "TP", "instance": "t", "inputs": {"PT": "T#1S"}},
                                    "coils": ["x"]}])
        xml = xml.replace("</outputVariables>", '<variable formalParameter="ET"><connectionPointOut/>'
                                                "</variable></outputVariables>")
        assert self.not_there(xml) == ["rungs[0]: the box TP (id 4) shows an output pin that is "
                                       "not used. Written again it would not build."]

    def test_a_value_that_feeds_two_boxes(self):
        xml = plcopen.document("P", "program", "<FBD>%s</FBD>" % (
            el("inVariable", G, text="a")
            + '<block localId="%d" typeName="AND"><position x="0" y="0"/><inputVariables>'
              '<variable formalParameter="In1"><connectionPointIn><connection refLocalId="%d"/>'
              '</connectionPointIn></variable><variable formalParameter="In2"><connectionPointIn>'
              '<connection refLocalId="%d"/></connectionPointIn></variable></inputVariables>'
              '<inOutVariables/><outputVariables><variable formalParameter="Out1">'
              '<connectionPointOut/></variable></outputVariables></block>' % (G + 1, G, G)
            + '<outVariable localId="%d"><position x="0" y="0"/><connectionPointIn><connection '
              'refLocalId="%d" formalParameter="Out1"/></connectionPointIn><expression>y'
              '</expression></outVariable>' % (G + 2, G + 1)))
        assert self.not_there(xml) == [
            "networks[0]: the value a (id %d) feeds more than one place. The write form gives "
            "every value and box one place." % G]

    def test_two_results_in_one_network(self):
        xml = plcopen.document("P", "program", "<FBD>%s</FBD>" % (
            el("inVariable", G, text="a") + el("outVariable", G + 1, [G], "x")
            + el("inVariable", G + 2, text="b") + el("outVariable", G + 3, [G + 2], "y")))
        notes = self.not_there(xml)
        assert notes == ["networks[0] has outputs that take different results or take them in "
                         "different ways."]

    def test_an_empty_network_between_two_others(self):
        xml = plcopen.document("P", "program", "<FBD>%s</FBD>" % (
            el("inVariable", G, text="a") + el("outVariable", G + 1, [G], "x")
            + el("inVariable", 3 * G, text="b") + el("outVariable", 3 * G + 1, [3 * G], "y")))
        assert self.not_there(xml) == [
            "Network 2 of the diagram is empty, which the write form cannot hold."]

    def test_a_negation_codesys_does_not_export_is_caught_by_writing_the_form_again(self):
        # 'NOT x' as the text of a value: written again it would be a
        # negated pin, which is another diagram.
        xml = plcopen.fbd("P", [{"assign": "y", "expr": {"block": "AND", "inputs": ["a", "b"]}}])
        xml = xml.replace("<expression>b</expression>", "<expression>NOT b</expression>")
        notes = self.not_there(xml)
        assert notes == ["Writing the diagram back would not give the same diagram. networks[0] "
                         "differs in its logic."]


def random_logic(rng: random.Random, depth: int, names: list[str], top: bool = True):
    """Ladder logic in the form the reader gives: no group inside a group
    of its own kind, no group of one."""
    def contact():
        name = rng.choice(names)
        pick = rng.random()
        if pick < 0.6:
            return name
        if pick < 0.8:
            return "NOT " + name
        return {"contact": name, "edge": rng.choice(["rising", "falling"])}

    def series(d):
        return {"and": [contact() if d <= 0 or rng.random() < 0.5 else parallel(d - 1)
                        for _ in range(rng.randint(2, 4))]}

    def parallel(d):
        return {"or": [contact() if d <= 0 or rng.random() < 0.5 else series(d - 1)
                       for _ in range(rng.randint(2, 3))]}

    pick = rng.random()
    if depth <= 0 or pick < 0.15:
        return contact()
    return series(depth) if pick < 0.6 else parallel(depth)


def random_expr(rng: random.Random, depth: int, names: list[str], counter: list[int]):
    if depth <= 0 or rng.random() < 0.3:
        name = rng.choice(names)
        pick = rng.random()
        return name if pick < 0.6 else "NOT " + name if pick < 0.8 else {"not": name + " + 1"}
    pick = rng.random()
    if pick < 0.6:
        node = {"block": rng.choice(["AND", "OR", "XOR"]),
                "inputs": [random_expr(rng, depth - 1, names, counter)
                           for _ in range(rng.randint(2, 3))]}
    else:
        counter[0] += 1
        node = {"block": "TON", "instance": "t%d" % counter[0],
                "inputs": {"IN": random_expr(rng, depth - 1, names, counter), "PT": "T#1S"}}
        if rng.random() < 0.5:
            node["outputs"] = {"ET": "et%d" % counter[0]}
    return {"not": node} if rng.random() < 0.2 else node


class TestAnyDiagramTheWritersMake:
    def test_random_ladder_logic_reads_back_as_it_was_written(self):
        rng = random.Random(4)
        names = ["a", "b", "c", "d", "e", "f"]
        for _ in range(300):
            rungs = []
            for _ in range(rng.randint(1, 4)):
                rung = {"logic": random_logic(rng, rng.randint(0, 4), names)}
                rung["coils"] = [rng.choice(["x", {"coil": "y", "kind": "set"},
                                             {"coil": "z", "kind": "negated"}])
                                 for _ in range(rng.randint(1, 3))]
                if rng.random() < 0.3:
                    rung["title"] = "T%d" % rng.randint(1, 9)
                rungs.append(rung)
            got = plcopen.parse(plcopen.ladder("P", rungs))
            assert got["editable"] is True, (rungs, got.get("not_represented"))
            assert got["rungs"] == rungs

    def test_random_networks_read_back_as_they_were_written(self):
        rng = random.Random(5)
        names = ["a", "b", "c", "d"]
        counter = [0]
        for _ in range(300):
            networks = []
            for _ in range(rng.randint(1, 4)):
                net = {"expr": random_expr(rng, rng.randint(0, 3), names, counter)}
                net["assign"] = rng.choice(["y", ["y", "z"]])
                if rng.random() < 0.3:
                    net["comment"] = "C%d" % rng.randint(1, 9)
                if rng.random() < 0.2 and isinstance(net["assign"], str):
                    net["store"] = rng.choice(["set", "reset"])
                networks.append(net)
            got = plcopen.parse(plcopen.fbd("P", networks))
            assert got["editable"] is True, (networks, got.get("not_represented"))
            assert got["fbd_networks"] == networks

    def test_a_long_rung_of_branches_is_read_and_compared_quickly(self):
        # Forty branches in a row: a comparison that followed every path
        # would not come back.
        rungs = [{"logic": {"and": [{"or": ["a%d" % i, "b%d" % i]} for i in range(40)]},
                  "coils": ["x"]}]
        xml = plcopen.ladder("P", rungs)
        assert plcopen.parse(xml)["rungs"] == rungs
        assert plcopen.diagram_same(xml, numbered_in_order(xml)) == []


class TestSameAsSent:
    """diagram_same: what CODESYS kept against what was sent."""

    def test_every_kind_of_change_is_seen(self):
        sent = plcopen.ladder("P", LAD_RUNGS)
        export = fixture("sp22_ladder_full.xml")
        assert plcopen.diagram_same(sent, export) == []
        for old, new, what in (
                ("<variable>xStop</variable>", "<variable>xStopp</variable>", "rungs[0] differs in its logic."),
                (' negated="true">', ">", None),
                (' edge="rising"', "", "rungs[2] differs in its logic."),
                (' storage="set"', "", "rungs[1] differs in its logic."),
                (">Latch</xhtml>", ">Latsch</xhtml>", "rungs[0] differs in its title."),
                (">Start with A or B latches, stop releases</xhtml>", "></xhtml>",
                 "rungs[0] differs in its comment."),
                (' label="Past">\n              <position x="0" y="0" />\n            </label>',
                 ' label="Pest">\n              <position x="0" y="0" />\n            </label>',
                 "rungs[10] differs in its label."),
                ("<expression>tEt</expression>", "<expression>tOther</expression>",
                 "rungs[1] differs in its logic."),
                ("<expression>T#50MS</expression>", "<expression>T#60MS</expression>",
                 "rungs[1] differs in its logic.")):
            assert old in export, old
            differences = plcopen.diagram_same(sent, export.replace(old, new, 1))
            assert differences and (what is None or differences == [what]), (old, differences)

    def test_a_wire_less_and_an_element_less_are_seen(self):
        sent = plcopen.fbd("P", FBD_NETWORKS)
        export = fixture("sp22_fbd_full.xml")
        assert plcopen.diagram_same(sent, export) == []
        first = re.search(r'<connection refLocalId="\d+" />', export).group(0)
        assert plcopen.diagram_same(sent, export.replace(first, "", 1)) == [
            "networks[0] differs in its logic."]
        last = export[export.rindex("<outVariable"):export.rindex("</outVariable>") + 14]
        assert plcopen.diagram_same(sent, export.replace(last, "")) == [
            "networks[15] differs in the number of its elements and its logic."]
        whole = export[export.rindex("<inVariable"):export.rindex("</outVariable>") + 14]
        assert plcopen.diagram_same(sent, export.replace(whole, "")) == [
            "What was sent has 16 networks and what CODESYS kept has 15."]

    def test_a_negation_codesys_drops_is_seen(self):
        # Proven on SP22: negated on the value element is dropped on
        # import. The writer puts it on the pin, where CODESYS keeps it.
        good = plcopen.fbd("P", [{"assign": "y", "expr": {"block": "AND", "inputs": ["a", "NOT b"]}}])
        assert ' negated="true"><connectionPointIn>' in good
        dropped = good.replace(' negated="true"', "")
        assert plcopen.diagram_same(good, dropped) == ["networks[0] differs in its logic."]
        # CODESYS exports it on the value: that is the same diagram.
        moved = dropped.replace('<inVariable localId="%d">' % (G + 1),
                                '<inVariable localId="%d" negated="true">' % (G + 1))
        assert moved != dropped and plcopen.diagram_same(good, moved) == []

    def test_another_language_is_said(self):
        assert plcopen.diagram_same(plcopen.ladder("P", LAD_RUNGS), plcopen.fbd("P", FBD_NETWORKS)) == [
            "What was sent is LD and what CODESYS has is FBD."]


class TestTheWritersNameEveryProblem:
    def test_ladder_all_at_once_each_with_its_place(self):
        with pytest.raises(plcopen.DiagramError) as exc:
            plcopen.ladder("P", [
                {"logic": {"xor": []}, "coils": ["a"], "tittle": "x"},
                {"logic": {"contact": "", "edge": "up"}, "jump": "Nowhere"},
                {"label": "1x", "coils": [{"coil": "a", "kind": "toggle"}]},
                {"logic": {"block": "CTU", "instance": "c", "inputs": {"PV": None}}, "coils": ["a"]},
                {"logic": {"block": "TP", "instance": "t", "pins": ["Q", "ET"]}, "coils": ["a"]},
                {"logic": "a", "coils": ["b"], "return": True},
                {"label": "Twice", "coils": ["a"]}, {"label": "twice", "coils": ["a"]},
                {"logic": {"block": "TON", "instance": "t", "outputs": {"Q": "x"}}, "coils": ["a"]},
            ])
        text = str(exc.value)
        for needle in (
                "rungs[0]: unknown key tittle.",
                "rungs[0].logic: needs 'contact', 'block', 'and' or 'or'.",
                "rungs[1].logic: the contact has no variable.",
                "rungs[1].logic: edge is 'rising' or 'falling'.",
                "rungs[1].jump: there is no rung with the label Nowhere.",
                "rungs[2].label: '1x' is not a name",
                "rungs[2].coils[0] needs 'coil', and kind is one of",
                "rungs[3].logic.inputs.PV: a pin without a wire is not written in a rung.",
                "rungs[4].logic: unknown key pins.",
                "rungs[5] needs 'coils'",
                "rungs[7].label: twice is already the label of rungs[6].",
                "rungs[8].logic: output Q carries the signal on and cannot be written to a variable"):
            assert needle in text, needle

    def test_fbd_all_at_once_each_with_its_place(self):
        with pytest.raises(plcopen.DiagramError) as exc:
            plcopen.fbd("P", [
                {"expr": {"block": "ADD", "inputs": {"EN": "a", "In1": "b"}, "oops": 1},
                 "assign": "x", "store": "up"},
                {"expr": "a"},
                {"expr": {"edge": "rising", "of": "a"}, "assign": "b", "jump": "L"},
                {"expr": {"block": "CTU", "instance": "c", "inputs": {"CU": "a", "RESET": None}}},
                {"expr": {"not": "a"}, "return": True},
                {"expr": {"block": "AND", "inputs": [{"not": {"edge": "falling", "of": "a"}}, "b"]},
                 "assign": ["x", ""]},
                {"expr": {"block": "TON", "instance": "t", "inputs": {"IN": "a"},
                          "outputs": {"ET": "e"}, "pins": ["Q"]}, "assign": "x"},
                {"expr": {"block": "AND", "inputs": [
                    {"block": "TON", "instance": "t", "inputs": {"IN": "a"}, "outputs": {"Q": "q"}},
                    "b"]}, "assign": "x"},
            ])
        text = str(exc.value)
        for needle in (
                "networks[0].store is 'set' or 'reset'",
                "networks[0].expr: unknown key oops.",
                "networks[0].expr.inputs.EN: EN and ENO are not written in a function block diagram.",
                "networks[1] needs 'assign'",
                "networks[2] has more than one of 'assign', 'jump' and 'return'.",
                "networks[2].expr: an edge is looked for at the input of a box.",
                "networks[2].jump: there is no network with the label L.",
                "networks[3].expr.inputs.RESET: a pin without a wire is not written.",
                "networks[4].expr: the signal into a return cannot be negated. Use a NOT box.",
                "networks[5].assign is a variable, or a list of variables",
                "networks[5].expr.In1: 'not' and 'edge' cannot be combined.",
                "networks[6].expr.pins leaves out ET, which the box uses.",
                "networks[7].expr.In1: output Q carries the signal on and cannot be written"):
            assert needle in text, needle

    def test_what_was_accepted_before_is_still_written(self):
        # A number as a value, a single `coil`, an operator with a list of inputs.
        assert "<expression>3</expression>" in plcopen.fbd(
            "P", [{"assign": "n", "expr": {"block": "ADD", "inputs": ["n", 3]}}])
        assert "<coil " in plcopen.ladder("P", [{"logic": True, "coil": "x"}])
        assert plcopen.parse(plcopen.ladder("P", [{"coils": ["x"]}]))["rungs"] == [{"coils": ["x"]}]

    def test_the_file_follows_what_codesys_exports(self):
        ladder = plcopen.ladder("P", [{"label": "L", "comment": "why", "logic": "a", "coils": ["x"]},
                                      {"logic": "b", "jump": "L"}])
        # Every rung has its comment and title, the label between the two.
        assert [m for m in re.findall(r"<(comment|label|vendorElement|contact|coil|jump) ", ladder)] == [
            "comment", "label", "vendorElement", "contact", "coil",
            "comment", "vendorElement", "contact", "jump"]
        fbd = plcopen.fbd("P", [{"assign": "y", "expr": "a"}, {"assign": "z", "expr": "b"}])
        # The ids of a network start at its number times 10 000 000 000.
        assert re.findall(r'localId="(\d+)"', fbd) == [str(n) for n in (G, G + 1, 2 * G, 2 * G + 1)]


class _Ipc:
    """Stands in for the watcher: a write that succeeds, and an export."""

    def __init__(self, kept: str):
        self.kept = kept
        self.calls: list[tuple[str, dict]] = []

    async def call(self, op, args=None, timeout_s=None):
        self.calls.append((op, dict(args or {})))
        if op == "pou.write_diagram":
            # Held: imported, and the export goes back to be compared.
            return Result(id="1", status="ok", data={"held": args["hold"], "xml": self.kept,
                                                     "replaced": False})
        if op == "pou.finish_diagram":
            if args["commit"]:
                return Result(id="1", status="ok", data={"written": "Application/P",
                                                         "replaced": False})
            return Result(id="1", status="ok", data={
                "taken_back": True, "clean": True, "name": "P",
                "state": "The old P is in place, unchanged."})
        name = re.search(r'<pou name="(\w+)"', self.kept)
        return Result(id="1", status="ok", data={"path": "Application/P",
                                                 "name": name.group(1) if name else "P",
                                                 "declaration": "PROGRAM P", "xml": self.kept})


def run(tool: str, ipc: _Ipc, args: dict) -> dict:
    ctx = ToolContext(ipc=ipc, install=None, manager=None)
    return json.loads(asyncio.run(REGISTRY.get("codesys.pou." + tool).handler(ctx, args)))


class TestTools:
    def test_write_ladder_compares_what_codesys_kept_with_what_was_sent(self):
        ipc = _Ipc(fixture("sp22_ladder_full.xml"))
        out = run("write_ladder", ipc, {"name": "P", "rungs": LAD_RUNGS, "project_path": "p.project"})
        assert out["status"] == "ok" and out["data"]["same_as_sent"] is True
        assert "warnings" not in out["data"]
        assert [op for op, _ in ipc.calls] == ["pou.write_diagram", "pou.finish_diagram"]
        assert ipc.calls[1][1] == {"token": ipc.calls[0][1]["hold"], "commit": True,
                                   "project_path": "p.project"}

    def test_a_difference_stops_the_write_and_names_the_rung(self):
        export = fixture("sp22_ladder_full.xml").replace(' edge="rising"', "")
        ipc = _Ipc(export)
        out = run("write_ladder", ipc, {"name": "P", "rungs": LAD_RUNGS, "overwrite": True})
        assert out["status"] == "error" and out["error_kind"] == "DiagramNotKept", out
        assert out["error"] == (
            "CODESYS did not keep the diagram as it was sent, so it was not written. rungs[2] "
            "differs in its logic. The old P is in place, unchanged. Change what differs and "
            "write again, or pass keep_if_different: true to keep what CODESYS makes of it.")
        assert out["differences"] == ["rungs[2] differs in its logic."]
        assert ipc.calls[1] == ("pou.finish_diagram", {"token": ipc.calls[0][1]["hold"],
                                                       "commit": False})

    def test_a_difference_is_a_warning_when_the_caller_keeps_it(self):
        export = fixture("sp22_ladder_full.xml").replace(' edge="rising"', "")
        ipc = _Ipc(export)
        out = run("write_ladder", ipc, {"name": "P", "rungs": LAD_RUNGS, "keep_if_different": True})
        assert out["status"] == "ok" and out["data"]["same_as_sent"] is False
        assert out["data"]["warnings"] == [
            "CODESYS did not keep the diagram exactly as it was sent. It was kept because "
            "keep_if_different was passed. rungs[2] differs in its logic."]
        assert ipc.calls[1][1]["commit"] is True

    def test_write_fbd_compares_too(self):
        out = run("write_fbd", _Ipc(fixture("sp20_fbd_full.xml")), {"name": "P", "networks": FBD_NETWORKS})
        assert out["data"]["same_as_sent"] is True
        out = run("write_fbd", _Ipc(fixture("sp19_ladder_full.xml")), {"name": "P", "networks": FBD_NETWORKS})
        assert out["error_kind"] == "DiagramNotKept" and "is FBD and what CODESYS has is LD" in \
            out["error"]

    def test_a_bad_diagram_is_refused_before_codesys_is_asked(self):
        ipc = _Ipc("")
        out = run("write_fbd", ipc, {"name": "P", "networks": [{"expr": "a"}, {"expr": {"block": 1}}]})
        assert out["status"] == "error" and "networks[0] needs 'assign'" in json.dumps(out)
        assert "networks[1] needs 'assign'" in json.dumps(out) and ipc.calls == []

    def test_read_diagram_gives_the_write_form_and_says_when_it_cannot(self):
        out = run("read_diagram", _Ipc(fixture("sp19_ladder_full.xml")), {"target": "P"})["data"]
        assert out["editable"] is True and out["rungs"] == LAD_RUNGS and "xml" not in out
        out = run("read_diagram", _Ipc(fixture("sp19_fbd_full.xml")), {"target": "P"})["data"]
        assert out["editable"] is True and out["fbd_networks"] == FBD_NETWORKS
        out = run("read_diagram", _Ipc(fixture("sp20_ladder_coil_mid_rung.xml")), {"target": "P"})["data"]
        assert out["editable"] is False and "rungs" not in out and out["not_represented"]

    def test_what_is_read_is_accepted_by_the_schema_of_the_write_tool(self):
        jsonschema = pytest.importorskip("jsonschema")
        jsonschema.validate({"name": "P", "rungs": LAD_RUNGS},
                            REGISTRY.get("codesys.pou.write_ladder").input_schema)
        jsonschema.validate({"name": "P", "networks": FBD_NETWORKS},
                            REGISTRY.get("codesys.pou.write_fbd").input_schema)

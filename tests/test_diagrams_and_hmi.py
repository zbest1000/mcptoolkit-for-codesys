"""Diagrams as PLCopenXML, and the tools around operator screens."""
from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from mcptoolkit_for_codesys import plcopen
from mcptoolkit_for_codesys.file_access import FileAccess
from mcptoolkit_for_codesys.tools import REGISTRY, annotations_for

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import _codesys_helpers as h  # noqa: E402

NS = "{%s}" % plcopen.NS
LATCH = {"logic": {"and": [{"or": ["xStart", "xRun"]}, "NOT xStop"]}, "coils": ["xRun"]}


def _body(xml: str, tag: str) -> ET.Element:
    root = ET.fromstring(xml)
    return next(e for e in root.iter() if e.tag == NS + tag)


def _refs(el: ET.Element) -> list[str]:
    return [c.get("refLocalId") for c in el.iter(NS + "connection")]


class TestLadder:
    def test_a_latch_is_two_parallel_contacts_then_one_in_series(self):
        ld = _body(plcopen.ladder("Motor", [LATCH]), "LD")
        contacts = ld.findall(NS + "contact")
        assert [c.find(NS + "variable").text for c in contacts] == ["xStart", "xRun", "xStop"]
        assert [c.get("negated") for c in contacts] == ["false", "false", "true"]
        start, run, stop = contacts
        assert _refs(start) == ["0"] and _refs(run) == ["0"]           # both from the rail
        assert sorted(_refs(stop)) == sorted([start.get("localId"), run.get("localId")])
        coil = ld.find(NS + "coil")
        assert _refs(coil) == [stop.get("localId")]
        assert _refs(ld.find(NS + "rightPowerRail")) == [coil.get("localId")]

    def test_coil_kinds_and_edges(self):
        ld = _body(plcopen.ladder("P", [
            {"logic": {"contact": "a", "edge": "rising"},
             "coils": [{"coil": "s", "kind": "set"}, {"coil": "r", "kind": "reset"},
                       {"coil": "n", "kind": "negated"}, "plain"]}]), "LD")
        assert ld.find(NS + "contact").get("edge") == "rising"
        coils = ld.findall(NS + "coil")
        assert [(c.get("storage"), c.get("negated")) for c in coils] == [
            ("set", "false"), ("reset", "false"), (None, "true"), (None, "false")]

    def test_a_timer_in_a_rung_has_one_output_and_carries_the_rung(self):
        ld = _body(plcopen.ladder("P", [
            {"logic": {"and": ["go", {"block": "TON", "instance": "t1", "inputs": {"PT": "T#2S"}}]},
             "coils": ["done"]}]), "LD")
        block = ld.find(NS + "block")
        assert block.get("typeName") == "TON" and block.get("instanceName") == "t1"
        pins = [v.get("formalParameter") for v in block.find(NS + "inputVariables")]
        assert pins == ["IN", "PT"]
        assert [v.get("formalParameter") for v in block.find(NS + "outputVariables")] == ["Q"]
        coil_in = ld.find(NS + "coil").find(NS + "connectionPointIn").find(NS + "connection")
        assert coil_in.get("refLocalId") == block.get("localId")
        assert coil_in.get("formalParameter") == "Q"

    def test_a_rung_without_logic_is_always_on(self):
        ld = _body(plcopen.ladder("P", [{"coils": ["on"]}]), "LD")
        assert _refs(ld.find(NS + "coil")) == ["0"]

    def test_title_and_comment_come_before_the_rung(self):
        ld = _body(plcopen.ladder("P", [dict(LATCH, title="Latch", comment="why")]), "LD")
        tags = [e.tag.replace(NS, "") for e in ld]
        assert tags[:4] == ["leftPowerRail", "comment", "vendorElement", "contact"]
        assert "networktitle" in "".join(ld.find(NS + "vendorElement").itertext())

    def test_names_are_escaped(self):
        xml = plcopen.ladder("P", [{"logic": "a", "coils": ["b"], "title": "<&>"}])
        ET.fromstring(xml)
        assert "&lt;&amp;&gt;" in xml

    @pytest.mark.parametrize("rungs, needle", [
        ([], "at least one rung"),
        ([{"logic": "a"}], "needs 'coils'"),
        ([{"logic": {"xor": []}, "coils": ["b"]}], "needs 'contact', 'block', 'and' or 'or'"),
        ([{"logic": {"or": []}, "coils": ["b"]}], "at least one branch"),
        ([{"logic": {"or": ["a", None]}, "coils": ["b"]}], "empty branch"),
        ([{"logic": {"block": "MyFb", "instance": "x"}, "coils": ["b"]}], "which pins of MyFb"),
        ([{"logic": {"contact": "a", "edge": "up"}, "coils": ["b"]}], "rising"),
        ([{"logic": "a", "coils": [{"coil": "b", "kind": "toggle"}]}], "kind is one of"),
    ])
    def test_what_cannot_be_drawn_is_refused(self, rungs, needle):
        with pytest.raises(plcopen.DiagramError) as exc:
            plcopen.ladder("P", rungs)
        assert needle in str(exc.value)

    def test_the_name_and_type_are_checked(self):
        with pytest.raises(plcopen.DiagramError):
            plcopen.ladder("my prog", [LATCH])
        with pytest.raises(plcopen.DiagramError):
            plcopen.ladder("P", [LATCH], "function")
        assert 'pouType="functionBlock"' in plcopen.ladder("P", [LATCH], "function_block")


class TestFbd:
    def test_nested_blocks_and_a_negated_input(self):
        fbd = _body(plcopen.fbd("P", [
            {"assign": "y", "expr": {"block": "OR", "inputs": [
                {"block": "AND", "inputs": ["a", "NOT b"]}, "c"]}}]), "FBD")
        blocks = fbd.findall(NS + "block")
        assert [b.get("typeName") for b in blocks] == ["AND", "OR"]
        and_inputs = blocks[0].find(NS + "inputVariables")
        assert [(v.get("formalParameter"), v.get("negated")) for v in and_inputs] == [
            ("In1", None), ("In2", "true")]
        or_first = blocks[1].find(NS + "inputVariables")[0].find(NS + "connectionPointIn")[0]
        assert or_first.get("refLocalId") == blocks[0].get("localId")
        assert or_first.get("formalParameter") == "Out1"
        out = fbd.find(NS + "outVariable")
        assert out.find(NS + "expression").text == "y"
        assert _refs(out) == [blocks[1].get("localId")]

    def test_other_outputs_are_written_on_their_pins(self):
        # As CODESYS exports them. A second wired output of a box made
        # CODESYS stop behind an assertion dialog.
        fbd = _body(plcopen.fbd("P", [
            {"assign": "z", "expr": {"block": "TON", "instance": "t1",
                                     "inputs": {"IN": "c", "PT": "T#2S"},
                                     "outputs": {"ET": "et"}}}]), "FBD")
        outs = fbd.findall(NS + "outVariable")
        assert [o.find(NS + "expression").text for o in outs] == ["z"]
        assert [o.find(NS + "connectionPointIn")[0].get("formalParameter") for o in outs] == ["Q"]
        pins = fbd.find(NS + "block").find(NS + "outputVariables")
        assert [(v.get("formalParameter"), v.find(NS + "connectionPointOut").findtext(NS + "expression"))
                for v in pins] == [("Q", None), ("ET", "et")]

    def test_values_and_not(self):
        fbd = _body(plcopen.fbd("P", [{"assign": "n", "expr": {"block": "ADD", "inputs": ["n", 1]}},
                                      {"assign": "w", "expr": {"not": "a"}},
                                      {"assign": "t", "expr": True}]), "FBD")
        texts = [v.find(NS + "expression").text for v in fbd.findall(NS + "inVariable")]
        assert texts == ["n", "1", "a", "TRUE"]
        assert [o.get("negated") for o in fbd.findall(NS + "outVariable")] == [None, "true", None]

    @pytest.mark.parametrize("networks, needle", [
        ([], "at least one network"),
        ([{"assign": "y"}], "needs 'expr'"),
        ([{"expr": "a"}], "needs 'assign'"),
        ([{"assign": "y", "expr": {"block": "AND"}}], "needs 'inputs'"),
        ([{"assign": "y", "expr": {"block": "AND", "inputs": [["a"]]}}], "is not a variable"),
    ])
    def test_what_cannot_be_drawn_is_refused(self, networks, needle):
        with pytest.raises(plcopen.DiagramError) as exc:
            plcopen.fbd("P", networks)
        assert needle in str(exc.value)

    def test_a_function_block_call_needs_no_target(self):
        plcopen.fbd("P", [{"expr": {"block": "TON", "instance": "t", "inputs": {"IN": "a"}}}])


class TestSfc:
    SEQ = [{"step": "Init"}, {"transition": "xGo"}, {"step": "Fill"},
           {"transition": "rLevel > 90.0"}]

    def test_steps_transitions_and_the_jump_back(self):
        sfc = _body(plcopen.sfc("P", self.SEQ), "SFC")
        steps = sfc.findall(NS + "step")
        assert [(s.get("name"), s.get("initialStep")) for s in steps] == [
            ("Init", "true"), ("Fill", None)]
        assert sfc.find(NS + "jumpStep").get("targetName") == "Init"
        conditions = [v.find(NS + "expression").text for v in sfc.findall(NS + "inVariable")]
        assert conditions == ["xGo", "rLevel > 90.0"]
        first = sfc.findall(NS + "transition")[0]
        assert first.find(NS + "connectionPointIn")[0].get("refLocalId") == steps[0].get("localId")
        assert _refs(steps[1]) == [first.get("localId")]

    def test_it_reads_back_as_the_same_sequence(self):
        parsed = plcopen.parse(plcopen.sfc("P", self.SEQ))
        assert parsed["language"] == "SFC"
        assert parsed["sequence"] == self.SEQ + [{"jump": "Init"}]

    @pytest.mark.parametrize("sequence, needle", [
        ([], "needs steps"),
        ([{"transition": "a"}, {"step": "S"}], "starts with a step"),
        ([{"step": "A"}, {"step": "B"}], "comes a transition"),
        ([{"step": "A"}, {"transition": "x"}, {"transition": "y"}], "Two transitions"),
        ([{"step": "A"}, {"transition": "x"}, {"jump": "Nowhere"}], "not a step"),
        ([{"step": "A"}, {"transition": "x"}, {"step": "a"}, {"transition": "y"}], "different"),
        ([{"step": "A b"}, {"transition": "x"}], "not a step name"),
        ([{"step": "A"}, {"transition": ""}], "needs a condition"),
        ([{"step": "A", "jump": "A"}], "is one of"),
        ([{"step": "A"}, {"transition": "x"}, {"jump": "A"}, {"step": "B"}], "last item"),
    ])
    def test_what_is_not_one_sequence_is_refused(self, sequence, needle):
        with pytest.raises(plcopen.DiagramError) as exc:
            plcopen.sfc("P", sequence)
        assert needle in str(exc.value)


# What CODESYS V3.5 SP22 exports for a two-rung ladder program (shortened).
EXPORTED_LD = """<?xml version="1.0" encoding="utf-8"?>
<project xmlns="http://www.plcopen.org/xml/tc6_0200"><types><pous>
<pou name="Motor" pouType="program"><interface/><body><LD>
<leftPowerRail localId="0"><position x="0" y="0"/><connectionPointOut formalParameter="none"/></leftPowerRail>
<comment localId="3" height="0" width="0"><position x="0" y="0"/><content><xhtml xmlns="http://www.w3.org/1999/xhtml">why</xhtml></content></comment>
<vendorElement localId="2"><position x="0" y="0"/><alternativeText><xhtml xmlns="http://www.w3.org/1999/xhtml">Latch</xhtml></alternativeText>
<addData><data name="http://www.3s-software.com/plcopenxml/fbdelementtype" handleUnknown="implementation"><ElementType xmlns="">networktitle</ElementType></data></addData></vendorElement>
<contact localId="4"><position x="0" y="0"/><connectionPointIn><connection refLocalId="0"/></connectionPointIn><connectionPointOut/><variable>xStart</variable></contact>
<contact localId="5" negated="true"><position x="0" y="0"/><connectionPointIn><connection refLocalId="4"/></connectionPointIn><connectionPointOut/><variable>xStop</variable></contact>
<coil localId="6" storage="set"><position x="0" y="0"/><connectionPointIn><connection refLocalId="5"/></connectionPointIn><connectionPointOut/><variable>xRun</variable></coil>
<comment localId="9" height="0" width="0"><position x="0" y="0"/><content><xhtml xmlns="http://www.w3.org/1999/xhtml"/></content></comment>
<vendorElement localId="8"><position x="0" y="0"/><alternativeText><xhtml xmlns="http://www.w3.org/1999/xhtml"/></alternativeText>
<addData><data name="http://www.3s-software.com/plcopenxml/fbdelementtype" handleUnknown="implementation"><ElementType xmlns="">networktitle</ElementType></data></addData></vendorElement>
<contact localId="10"><position x="0" y="0"/><connectionPointIn><connection refLocalId="0"/></connectionPointIn><connectionPointOut/><variable>xRun</variable></contact>
<block localId="11" typeName="TON" instanceName="t1"><position x="0" y="0"/><inputVariables>
<variable formalParameter="IN"><connectionPointIn><connection refLocalId="10"/></connectionPointIn></variable>
</inputVariables><inOutVariables/><outputVariables><variable formalParameter="Q"><connectionPointOut/></variable></outputVariables></block>
<coil localId="13"><position x="0" y="0"/><connectionPointIn><connection refLocalId="11" formalParameter="Q"/></connectionPointIn><connectionPointOut/><variable>xDone</variable></coil>
<rightPowerRail localId="2147483647"><position x="0" y="0"/><connectionPointIn/></rightPowerRail>
</LD></body></pou></pous></types></project>"""


class TestReading:
    def test_an_exported_ladder_program_is_split_into_its_rungs(self):
        out = plcopen.parse(EXPORTED_LD, "Motor")
        assert (out["name"], out["language"]) == ("Motor", "LD")
        first, second = out["networks"]
        assert (first["title"], first["comment"]) == ("Latch", "why")
        assert [(e["kind"], e.get("variable")) for e in first["elements"]] == [
            ("contact", "xStart"), ("contact", "xStop"), ("coil", "xRun")]
        assert first["elements"][1]["negated"] is True
        assert first["elements"][2]["storage"] == "set"
        assert first["elements"][1]["from"] == [{"id": 4}]
        block = second["elements"][1]
        assert (block["type"], block["instance"], block["outputs"]) == ("TON", "t1", ["Q"])
        assert block["inputs"] == {"IN": [{"id": 10}]}
        assert second["elements"][2]["from"] == [{"id": 11, "pin": "Q"}]

    def test_what_this_module_writes_reads_back(self):
        out = plcopen.parse(plcopen.fbd("P", [{"assign": "y", "expr": {"block": "AND",
                                                                      "inputs": ["a", "NOT b"]}}]))
        kinds = [e["kind"] for e in out["networks"][0]["elements"]]
        assert kinds == ["inVariable", "inVariable", "block", "outVariable"]
        block = out["networks"][0]["elements"][2]
        assert block["inputs"]["In2"][0]["negated"] is True

    def test_a_cfc_program_is_recognised(self):
        xml = ('<project xmlns="%s"><types><pous><pou name="C" pouType="program"><body><ST>'
               '<xhtml xmlns="http://www.w3.org/1999/xhtml"/></ST><addData><data name="x"><CFC>'
               '<inVariable localId="1"><position x="2" y="3"/><expression>a</expression></inVariable>'
               '</CFC></data></addData></body></pou></pous></types></project>' % plcopen.NS)
        out = plcopen.parse(xml)
        assert out["language"] == "CFC"
        assert out["networks"][0]["elements"] == [
            {"id": 1, "kind": "inVariable", "expression": "a", "x": 2, "y": 3}]

    def test_a_textual_program_says_so(self):
        xml = ('<project xmlns="%s"><types><pous><pou name="T" pouType="program"><body><ST>'
               '<xhtml xmlns="http://www.w3.org/1999/xhtml">a := 1;</xhtml></ST></body></pou>'
               '</pous></types></project>' % plcopen.NS)
        assert plcopen.parse(xml) == {"name": "T", "type": "program", "language": "ST",
                                      "text": "a := 1;", "networks": []}

    def test_bad_input_is_an_error_of_this_module(self):
        with pytest.raises(plcopen.DiagramError):
            plcopen.parse("not xml")
        with pytest.raises(plcopen.DiagramError):
            plcopen.parse(EXPORTED_LD, "Other")


class TestTools:
    NEW = ["codesys.pou.write_ladder", "codesys.pou.write_fbd", "codesys.pou.write_sfc",
           "codesys.pou.read_diagram", "codesys.textlist.list", "codesys.textlist.read",
           "codesys.textlist.write", "codesys.imagepool.read", "codesys.imagepool.set_image",
           "codesys.imagepool.remove_image", "codesys.visu.settings", "codesys.visu.set_settings",
           "codesys.alarm.read", "codesys.alarm.write", "codesys.trend.read", "codesys.trend.write"]

    def test_they_are_registered(self):
        names = {t.name for t in REGISTRY.specs()}
        assert set(self.NEW) <= names

    def test_reading_tools_are_marked_read_only(self):
        for name in self.NEW:
            read_only = name.rsplit(".", 1)[1] in ("list", "read", "read_diagram", "settings")
            assert annotations_for(name).readOnlyHint is read_only, name
        assert annotations_for("codesys.imagepool.remove_image").destructiveHint is True

    def test_the_whitelist_covers_the_image_file(self, tmp_path):
        access = FileAccess([str(tmp_path)])
        outside = str(tmp_path.parent / "elsewhere" / "a.png")
        assert "outside" in access.check("codesys.imagepool.set_image",
                                         {"pool": "P", "id": "a", "file": outside})
        assert access.check("codesys.imagepool.set_image",
                            {"pool": "P", "id": "a", "file": str(tmp_path / "a.png")}) is None

    @pytest.mark.asyncio
    async def test_a_bad_diagram_is_refused_before_codesys_is_asked(self):
        class Ipc:
            called = False

            async def call(self, *a, **k):
                Ipc.called = True

        class Ctx:
            ipc = Ipc()

        tool = REGISTRY.get("codesys.pou.write_ladder")
        out = await tool.handler(Ctx(), {"name": "P", "rungs": [{"logic": "a"}]})
        assert "ValidationError" in out and "needs 'coils'" in out
        assert Ipc.called is False


class TestAlarmSpecs:
    def test_a_good_alarm_has_no_problems(self):
        assert h.alarm_problems({"id": "1", "expression": "PLC_PRG.x"}, 0) == []
        assert h.alarm_problems({"id": 2, "type": "upper_limit", "expression": "PLC_PRG.r",
                                 "limit": 80, "hysteresis": 5, "class": "Warning",
                                 "message": "High", "min_pending_time": "T#2S"}, 0) == []

    @pytest.mark.parametrize("spec, needle", [
        ("x", "is not an object"),
        ({"expression": "a"}, "needs 'id'"),
        ({"id": "1"}, "needs 'expression'"),
        ({"id": "1", "expression": "a", "type": "range"}, "type is one of"),
        ({"id": "1", "expression": "a", "type": "lower_limit"}, "needs 'limit'"),
        ({"id": "1", "expression": "a", "colour": "red"}, "'colour' is not known"),
        ({"id": "1", "expression": "a", "latch_variables": ["a", "b", "c"]}, "at most two"),
    ])
    def test_problems_are_named(self, spec, needle):
        assert needle in " ".join(h.alarm_problems(spec, 3))
        assert "alarms[3]" in " ".join(h.alarm_problems(spec, 3))

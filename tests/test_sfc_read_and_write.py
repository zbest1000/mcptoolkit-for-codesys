"""Sequential charts, read and written in full: branches inside branches,
actions with a time, step times, flags, a moved initial step.

The reader gives the write form only when it has placed every element of
the chart exactly once and writing the form back gives the same chart.
The writer names every problem of a chart at once, each with its place.

The files under tests/fixtures/diagrams are exports made by CODESYS V3.5
SP22, SP20 and SP19 of the charts below. The live test
test_sfc_reads_back_and_runs_nested_branches_timed_actions_and_step_times
writes the same charts and runs them in simulation.
"""
from __future__ import annotations

import asyncio
import json
import random
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from mcptoolkit_for_codesys import plcopen
from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "diagrams"
SPS = ["sp22", "sp20", "sp19"]

NEST = [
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
TIMED = [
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
LIMITS = [{"step": "Idle"}, {"transition": "xGo"}, {"step": "Held", "min": "T#6S"},
          {"transition": "TRUE"}, {"step": "Run", "max": "T#3S"}, {"transition": "xBack"}]
FLAGS = ["SFCEnableLimit", "SFCInit", "SFCQuitError", "SFCError", "SFCErrorStep"]
MOVED = [{"step": "First"}, {"transition": "xA"}, {"step": "Second", "initial": True},
         {"transition": "xB"}]
# name of the program, fixture, what was written, its flags
WRITTEN = [("Nest", "nested", NEST, None), ("Timed", "timed", TIMED, None),
           ("Limits", "limits", LIMITS, FLAGS), ("Moved", "initial_second", MOVED, None)]


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def _local(el):
    return el.tag.rsplit("}", 1)[-1]


def chart(xml: str) -> ET.Element:
    return [el for el in ET.fromstring(xml.encode("utf-8")).iter() if _local(el) == "SFC"][0]


def refused(read: dict, word: str) -> None:
    assert read["editable"] is False and "sequence" not in read
    assert any(word in note for note in read["not_represented"]), read["not_represented"]


def problems(sequence, **more) -> str:
    with pytest.raises(plcopen.DiagramError) as err:
        plcopen.sfc("P", sequence, **more)
    return str(err.value)


class TestCodesysExportsReadBack:
    @pytest.mark.parametrize("sp", SPS)
    @pytest.mark.parametrize("name, file, written, flags", WRITTEN)
    def test_the_export_reads_as_what_was_written(self, sp, name, file, written, flags):
        sent = plcopen.sfc(name, written, flags=flags)
        read = plcopen.parse(fixture("%s_sfc_%s.xml" % (sp, file)), name)
        assert read["editable"] is True and "not_represented" not in read
        assert read["sequence"] == plcopen.parse(sent)["sequence"]
        assert read.get("flags") == flags
        # Written again it is the same file, to the letter.
        assert plcopen.sfc(name, read["sequence"], flags=read.get("flags")) == sent

    @pytest.mark.parametrize("sp", SPS)
    def test_branches_inside_branches(self, sp):
        read = plcopen.parse(fixture("%s_sfc_nested.xml" % sp))["sequence"]
        assert [list(i)[0] for i in read] == ["step", "transition", "parallel", "transition",
                                              "step", "alternative"]
        first, second = read[2]["parallel"]
        assert [list(i)[0] for i in first] == ["step", "alternative", "step"]
        assert second == [{"step": "B1"}, {"transition": "TRUE"}, {"step": "B2"}]
        left, middle, right = first[1]["alternative"]
        assert left[3] == {"parallel": [[{"step": "L2a"}], [{"step": "L2b"}]]}
        assert middle == [{"transition": "NOT xLeft AND xMid"}, {"step": "M1"}, {"transition": "xDone"}]
        assert right[1] == {"step": "R1"}
        # Every path of the last branch jumps, so nothing follows it.
        assert read[5] == {"alternative": [[{"transition": "xAgain"}, {"jump": "Init"}],
                                           [{"transition": "xOther"}, {"jump": "Init"}]]}

    @pytest.mark.parametrize("sp", SPS)
    def test_an_action_two_steps_share_keeps_its_name(self, sp):
        read = plcopen.parse(fixture("%s_sfc_nested.xml" % sp))
        shared = {"name": "Count", "code": "nCount := nCount + 1;"}
        assert read["sequence"][4] == {"step": "Finish", "entry": shared}
        assert read["sequence"][2]["parallel"][0][1]["alternative"][0][5] == {
            "step": "L3", "entry": shared}
        assert [a["name"] for a in read["actions"]] == ["L1_N", "Count"]

    @pytest.mark.parametrize("sp", SPS)
    def test_times_and_what_p1_and_p0_became(self, sp):
        read = plcopen.parse(fixture("%s_sfc_timed.xml" % sp))["sequence"]
        assert read[2]["actions"] == [
            {"qualifier": "L", "time": "T#5S", "name": "ActL", "code": "nL := nL + 1;"},
            {"qualifier": "D", "time": "T#5S", "name": "ActD", "code": "nD := nD + 1;"},
            {"qualifier": "N", "name": "Run_N", "code": "nN := nN + 1;"}]
        assert [(a["qualifier"], a["time"]) for a in read[4]["actions"]] == [
            ("SD", "T#10S"), ("DS", "T#10S"), ("SL", "T#10S")]
        assert read[8] == {
            "step": "Hold2", "entry": "nP1 := nP1 + 1;", "exit": "nP0 := nP0 + 1;",
            "actions": [{"qualifier": "DS", "time": "T#6S", "name": "ActDS2",
                         "code": "nDS2 := nDS2 + 1;"}]}

    @pytest.mark.parametrize("sp", SPS)
    def test_step_times_flags_and_the_initial_step(self, sp):
        read = plcopen.parse(fixture("%s_sfc_limits.xml" % sp))
        assert read["flags"] == FLAGS
        assert read["sequence"][2] == {"step": "Held", "min": "T#6S"}
        assert read["sequence"][4] == {"step": "Run", "max": "T#3S"}
        steps = dict((e["name"], e) for n in read["networks"] for e in n["elements"]
                     if e["kind"] == "step")
        assert steps["Held"]["min"] == "T#6S" and steps["Run"]["max"] == "T#3S"
        moved = plcopen.parse(fixture("%s_sfc_initial_second.xml" % sp))["sequence"]
        assert moved == [{"step": "First"}, {"transition": "xA"},
                         {"step": "Second", "initial": True}, {"transition": "xB"},
                         {"jump": "First"}]

    @pytest.mark.parametrize("sp", SPS)
    def test_a_transition_object_is_listed_and_its_transition_is_its_name(self, sp):
        read = plcopen.parse(fixture("%s_sfc_transition_object.xml" % sp))
        assert read["editable"] is True
        assert read["sequence"][1] == {"transition": "T_Go"}
        assert read["transition_objects"] == [
            {"name": "T_Go", "language": "ST", "code": "T_Go := xGo;"}]

    @pytest.mark.parametrize("sp", SPS)
    def test_an_action_in_ladder_is_refused_not_dropped(self, sp):
        read = plcopen.parse(fixture("%s_sfc_ladder_action.xml" % sp))
        refused(read, "Step Idle runs the action ActLd, which is written in LD")
        assert read["actions"] == [{"name": "ActLd", "language": "LD"}]

    @pytest.mark.parametrize("sp", SPS)
    def test_the_older_exports_still_read(self, sp):
        for name in ("sfc_latch", "sfc_branches", "sfc_native"):
            read = plcopen.parse(fixture("%s_%s.xml" % (sp, name)))
            assert read["editable"] is True, (name, read.get("not_represented"))
            again = plcopen.parse(plcopen.sfc("P", read["sequence"]))
            assert again["sequence"] == read["sequence"]

    def test_a_chart_codesys_took_only_in_part(self):
        # The second path never reaches the closing, and CODESYS dropped it.
        read = plcopen.parse(fixture("sp22_sfc_partly_imported.xml"))
        refused(read, "The branch that opens at id 1 has 1 way out and 1 path.")


def nested() -> str:
    return fixture("sp22_sfc_nested.xml")


def closing_of(xml: str, tag: str, index: int = -1) -> str:
    return re.findall(r"<%s .*?</%s>" % (tag, tag), xml, re.S)[index]


class TestNothingIsPlacedByGuessing:
    def test_paths_that_arrive_in_another_order_than_they_leave(self):
        xml = nested()
        closing = closing_of(xml, "selectionConvergence", 0)
        points = re.findall(r"<connectionPointIn>.*?</connectionPointIn>", closing, re.S)
        assert len(points) == 3
        swapped = closing.replace(points[0], "@").replace(points[1], points[0]).replace("@", points[1])
        refused(plcopen.parse(xml.replace(closing, swapped)), "in another order than they leave")

    def test_a_closing_of_the_other_kind(self):
        xml = nested()
        closing = closing_of(xml, "selectionConvergence", 0)
        other = closing.replace("selectionConvergence", "simultaneousConvergence")
        refused(plcopen.parse(xml.replace(closing, other)), "as selectionDivergence closes at id")

    def test_a_closing_that_misses_a_path(self):
        xml = nested()
        closing = closing_of(xml, "simultaneousConvergence", 0)
        points = re.findall(r"<connectionPointIn>.*?</connectionPointIn>", closing, re.S)
        refused(plcopen.parse(xml.replace(closing, closing.replace(points[1], ""))),
                "do not all arrive at the same closing")

    def test_two_wires_on_one_input_of_a_closing(self):
        xml = nested()
        closing = closing_of(xml, "simultaneousConvergence", 0)
        points = re.findall(r"<connectionPointIn>(.*?)</connectionPointIn>", closing, re.S)
        both = closing.replace(points[0], points[0] + points[1], 1)
        refused(plcopen.parse(xml.replace(closing, both)),
                "does not take exactly one wire from each path")

    def test_a_path_that_ends_in_another_closing(self):
        # The inner branch is wired to the closing of the outer one.
        xml = nested()
        inner = closing_of(xml, "simultaneousConvergence", 0)
        outer = closing_of(xml, "simultaneousConvergence", 1)
        inner_id = re.search(r'localId="(\d+)"', inner).group(1)
        outer_id = re.search(r'localId="(\d+)"', outer).group(1)
        crossed = (xml.replace(inner, "@1").replace(outer, "@2")
                   .replace("@1", inner.replace('localId="%s"' % inner_id, 'localId="%s"' % outer_id))
                   .replace("@2", outer.replace('localId="%s"' % outer_id, 'localId="%s"' % inner_id)))
        read = plcopen.parse(crossed)
        assert read["editable"] is False and "sequence" not in read

    def test_a_step_nothing_leads_to(self):
        xml = nested()
        step = re.search(r'<step localId="\d+" name="M1">.*?</step>', xml, re.S).group(0)
        wire = re.search(r"<connectionPointIn>.*?</connectionPointIn>", step, re.S).group(0)
        refused(plcopen.parse(xml.replace(step, step.replace(wire, "<connectionPointIn />"))),
                "The chart has 2 steps that nothing leads to")

    def test_elements_the_walk_never_reaches(self):
        xml = nested()
        extra = ('<step localId="900" name="Lost"><connectionPointIn><connection refLocalId="901" />'
                 '</connectionPointIn></step><transition localId="901"><connectionPointIn>'
                 '<connection refLocalId="900" formalParameter="sfc" /></connectionPointIn>'
                 '<condition><connectionPointIn><connection refLocalId="902" /></connectionPointIn>'
                 '</condition></transition><inVariable localId="902"><connectionPointOut />'
                 '<expression>TRUE</expression></inVariable>')
        read = plcopen.parse(xml.replace("</SFC>", extra + "</SFC>"))
        refused(read, "2 elements of the chart cannot be reached from its first step: step Lost, "
                      "the transition with id 901.")
        refused(read, "1 expression of the chart is not the condition of exactly one transition")

    def test_a_wire_that_goes_back_without_a_jump(self):
        xml = fixture("sp22_sfc_latch.xml")
        steps = re.findall(r'<step localId="(\d+)"[^>]*name="(\w+)"', xml)
        ids = dict((name, ident) for ident, name in steps)
        last = re.findall(r'<transition localId="(\d+)">', xml)[-1]
        jump = re.search(r"<jumpStep .*?</jumpStep>", xml, re.S).group(0)
        # The last transition leads back to the second step instead of to a jump.
        looped = xml.replace(jump, "").replace(
            '<step localId="%s" name="Start">' % ids["Start"],
            '<step localId="%s" name="Start"><connectionPointIn><connection refLocalId="%s" />'
            "</connectionPointIn>" % (ids["Start"], last))
        refused(plcopen.parse(looped), "is reached a second time")

    def test_a_chart_that_ends_without_a_jump(self):
        xml = fixture("sp22_sfc_latch.xml")
        jump = re.search(r"<jumpStep .*?</jumpStep>", xml, re.S).group(0)
        refused(plcopen.parse(xml.replace(jump, "")), "The chart does not end in a jump.")

    @pytest.mark.parametrize("element, kind", [
        ('<macroStep localId="950" name="M" />', "macroStep"),
        ('<vendorElement localId="951" />', "vendorElement"),
        ('<comment localId="952" height="1" width="1"><content /></comment>', "comment"),
    ])
    def test_an_element_this_tool_cannot_write(self, element, kind):
        refused(plcopen.parse(nested().replace("</SFC>", element + "</SFC>")),
                "The chart has an element of kind %s" % kind)

    def test_two_initial_steps(self):
        xml = nested().replace(' name="B1">', ' initialStep="true" name="B1">')
        refused(plcopen.parse(xml), "The chart has 2 initial steps.")

    def test_an_initial_step_inside_a_branch(self):
        xml = nested().replace(' initialStep="true"', "").replace(
            ' name="B1">', ' initialStep="true" name="B1">')
        refused(plcopen.parse(xml), "the initial step cannot be inside a branch")

    def test_two_action_blocks_on_one_step(self):
        xml = nested()
        block = re.search(r"<actionBlock .*?</actionBlock>", xml, re.S).group(0)
        second = re.sub(r'localId="\d+"', lambda m, n=iter(range(960, 970)): 'localId="%d"' % next(n),
                        block)
        refused(plcopen.parse(xml.replace(block, block + second)),
                "Step L1 has more than one action block.")

    def test_a_time_that_is_not_written_as_this_tool_writes_it(self):
        xml = fixture("sp22_sfc_timed.xml").replace('duration="T#5S"', 'duration="tDelay"')
        refused(plcopen.parse(xml), "qualifier L needs 'time'")

    def test_a_step_setting_this_tool_does_not_know(self):
        xml = fixture("sp22_sfc_limits.xml").replace(
            '<attribute guid="%s">T#3S</attribute>' % plcopen.SFC_MAX,
            '<attribute guid="700a583f-b4d4-43e4-8c14-629c7cd3bec8">Main</attribute>')
        refused(plcopen.parse(xml), "step Run has a setting this tool cannot write "
                                    "(700a583f-b4d4-43e4-8c14-629c7cd3bec8 = Main)")

    def test_a_name_spelled_two_ways_is_one_action(self):
        xml = fixture("sp22_sfc_latch.xml")
        uses = re.findall(r'<reference name="Motor" />', xml)
        assert len(uses) == 2
        read = plcopen.parse(xml.replace(uses[0], '<reference name="MOTOR" />', 1))
        names = [a["name"] for i in read["sequence"] if "step" in i for a in i.get("actions", [])]
        assert names == ["Motor", "Motor", "Stop_N"] and read["editable"] is True

    def test_an_entry_name_made_from_the_step_but_used_twice_keeps_its_name(self):
        xml = fixture("sp22_sfc_latch.xml").replace(
            '<reference name="Stop_N" />', '<reference name="Idle_entry" />')
        read = plcopen.parse(xml)
        assert read["sequence"][0]["entry"] == {"name": "Idle_entry", "code": "nStarts := nStarts + 1;"}
        again = plcopen.sfc("Latch", read["sequence"])
        assert re.findall(r'<action name="([^"]+)">', again).count("Idle_entry") == 1
        assert plcopen.parse(again)["sequence"] == read["sequence"]


def random_line(rng: random.Random, names: list[str], depth: int, start: str, end: str) -> list:
    """A line that starts with a step or a transition and ends with one."""
    def step() -> dict:
        name = "S%d" % len(names)
        names.append(name)
        item: dict = {"step": name}
        if rng.random() < 0.3:
            item["entry"] = "e := %d;" % len(names)
        if rng.random() < 0.2:
            item["exit"] = {"name": "Leave", "code": "x := x + 1;"}
        if rng.random() < 0.2:
            item["min"] = "T#%dS" % rng.randint(1, 9)
        if rng.random() < 0.2:
            item["max"] = "T#1M%dS" % rng.randint(1, 9)
        actions = []
        for k in range(rng.randint(0, 2)):
            qualifier = rng.choice(plcopen.SFC_QUALIFIERS + plcopen.SFC_TIMED)
            action = {"qualifier": qualifier, "name": "A_%s_%d" % (name, k), "code": "a := %d;" % k}
            if qualifier in plcopen.SFC_TIMED:
                action["time"] = "T#%dMS" % rng.randint(1, 900)
            actions.append(action)
        if actions:
            item["actions"] = actions
        return item

    def transition() -> dict:
        return {"transition": "t%d" % rng.randint(0, 99)}

    out: list = [step() if start == "step" else transition()]
    last = start
    for _ in range(rng.randint(0, 3)):
        if last == "step":
            if depth > 0 and rng.random() < 0.4:
                out.append({"alternative": [
                    random_line(rng, names, depth - 1, "transition", "transition")
                    for _ in range(rng.randint(2, 4))]})
            else:
                out.append(transition())
            last = "transition"
        else:
            if depth > 0 and rng.random() < 0.4:
                out.append({"parallel": [random_line(rng, names, depth - 1, "step", "step")
                                         for _ in range(rng.randint(2, 4))]})
            else:
                out.append(step())
            last = "step"
    if last != end:
        out.append(step() if end == "step" else transition())
    return out


class TestRandomChartsSurviveWriteAndRead:
    @pytest.mark.parametrize("seed", range(12))
    def test_branches_up_to_four_deep(self, seed):
        rng = random.Random(seed)
        for _ in range(15):
            names: list[str] = []
            sequence = random_line(rng, names, 4, "step", "transition")
            if rng.random() < 0.5:
                # End in a branch whose paths all jump.
                sequence.append({"step": "Last"})
                sequence.append({"alternative": [
                    [{"transition": "a"}, {"jump": rng.choice(names)}],
                    [{"transition": "b"}, {"step": "Deep"}, {"transition": "c"},
                     {"jump": rng.choice(names)}]]})
            else:
                sequence.append({"jump": rng.choice(names)})
            xml = plcopen.sfc("P", sequence)
            read = plcopen.parse(xml)
            assert read["editable"] is True, read.get("not_represented")
            assert read["sequence"] == sequence
            assert plcopen.sfc("P", read["sequence"]) == xml


class TestEveryProblemIsReportedAtOnce:
    def test_with_the_place_of_each(self):
        text = problems([
            {"step": "A", "actions": [{"qualifier": "L", "code": "x := 1;"},
                                      {"qualifier": "N", "time": "T#1S", "code": "x := 2;"}]},
            {"alternative": [[{"jump": "A"}],
                             [{"transition": "b"}, {"step": "B", "initial": True, "colour": "red"}]]},
            {"step": "C", "initial": True, "min": "soon"},
            {"transition": {"name": "T_Go"}},
            {"jump": "Nowhere"}])
        assert text.startswith("The chart has 10 problems. (1) ")
        for part in (
                "A chart has one initial step, and 'initial' is set at "
                "sequence[1].alternative[1][1] and at sequence[2].",
                "sequence[1].alternative[1][1]: the initial step cannot be inside a branch.",
                "sequence[0].actions[0]: qualifier L needs 'time', for example T#5S.",
                "sequence[0].actions[1]: qualifier N takes no 'time'.",
                "sequence[1].alternative[0][0]: a jump cannot be the first item of an alternative path.",
                "sequence[1].alternative[1][1]: a step has no 'colour'.",
                "sequence[1].alternative[1] has to end with a transition or a jump.",
                "sequence[2]: 'min' is a time such as T#5S.",
                "sequence[3]: a transition is a BOOL expression as text",
                "sequence[4]: the jump goes to 'Nowhere', which is not a step."):
            assert part in text, part

    def test_one_problem_is_said_plainly(self):
        text = problems([{"step": "A"}, {"transition": "x"}, {"jump": "B"}])
        assert text == "sequence[2]: the jump goes to 'B', which is not a step."

    def test_a_jump_as_the_head_of_an_alternative_path(self):
        text = problems([{"step": "A"}, {"alternative": [[{"jump": "A"}], [{"transition": "x"}]]}])
        assert text.startswith("sequence[1].alternative[0][0]: a jump cannot be the first item")

    def test_more_than_one_initial_step(self):
        text = problems([{"step": "A", "initial": True}, {"transition": "x"},
                         {"step": "B", "initial": True}, {"transition": "y"}])
        assert "'initial' is set at sequence[0] and at sequence[2]" in text
        assert "CODESYS does not build a chart with more than one" in text

    @pytest.mark.parametrize("item, word", [
        ({"step": "A", "entry": {"name": "E"}}, "sequence[0].entry: action E has no code"),
        ({"step": "A", "entry": {"code": "x := 1;"}}, "'entry' is Structured Text, or {name, code}"),
        ({"step": "A", "exit": {"name": "1x", "code": ";"}}, "sequence[0].exit: '1x' is not a name"),
        ({"step": "A", "max": "5"}, "sequence[0]: 'max' is a time such as T#5S."),
        ({"step": "A", "initial": "yes"}, "'initial' is true or false"),
        ({"step": "A", "actions": [{"qualifier": "SL", "time": "5s", "code": ";"}]},
         "qualifier SL needs 'time'"),
        ({"step": "A", "actions": [{"qualifier": "DL", "time": "T#5S", "code": ";"}]},
         "qualifier is one of N, S, R, P, L, D, SD, DS, SL, P0, P1."),
        ({"step": "A", "actions": [{"code": ";", "duration": "T#1S"}]},
         "sequence[0].actions[0]: an action has no 'duration'"),
        ({"step": "A", "entry": "a := 1;", "actions": [{"qualifier": "P1", "code": "b := 1;"}]},
         "step A already has one at sequence[0].entry. A step has one entry action"),
        ({"step": "A", "actions": [{"qualifier": "P0", "code": "a := 1;"},
                                   {"qualifier": "P0", "code": "b := 1;"}]},
         "step A already has one at sequence[0].actions[0]. A step has one exit action"),
    ])
    def test_step_code_and_times(self, item, word):
        assert word in problems([item, {"transition": "x"}])

    def test_nothing_in_a_nested_item_is_dropped_without_a_word(self):
        text = problems([{"step": "A"}, {"transition": "x"},
                         {"parallel": [[{"step": "B", "comment": "c"}],
                                       [{"step": "C"}, {"transition": "y", "priority": 1},
                                        {"step": "D"}]], "name": "p"},
                         {"transition": "z"}, {"jump": "A", "label": "back"}])
        for part in ("sequence[2].parallel[0][0]: a step has no 'comment'",
                     "sequence[2].parallel[1][1]: a transition has no 'priority'",
                     "sequence[2]: a branch has no 'name'", "sequence[4]: a jump has no 'label'"):
            assert part in text

    def test_flags(self):
        assert "flags[1]: 'SFCPause' is not a flag this tool can switch on" in problems(
            LIMITS, flags=["sfcinit", "SFCPause"])
        assert "'flags' is a list" in problems(LIMITS, flags="SFCInit")

    def test_the_step_name_problem_names_both_places(self):
        text = problems([{"step": "A"}, {"transition": "x"},
                         {"parallel": [[{"step": "B"}], [{"step": "b"}]]}, {"transition": "y"}])
        assert text == ("sequence[2].parallel[1][0]: Step names have to be different. b is also "
                        "the step at sequence[2].parallel[0][0].")


class TestWhatIsWritten:
    def test_a_time_is_the_duration_of_the_action_in_its_block(self):
        calls = [(a.get("qualifier"), a.get("duration")) for a in chart(plcopen.sfc("T", TIMED)).iter()
                 if _local(a) == "action"]
        assert calls[:3] == [("L", "T#5S"), ("D", "T#5S"), ("N", None)]
        assert ("P1", None) not in calls and ("P0", None) not in calls

    def test_p1_and_p0_become_the_entry_and_the_exit_action_and_the_caller_is_told(self):
        xml = plcopen.sfc("T", TIMED)
        step = [s for s in chart(xml) if s.get("name") == "Hold2"][0]
        attrs = dict((a.get("guid"), a.text) for a in step.iter() if _local(a) == "attribute")
        assert attrs[plcopen.SFC_ENTRY] == "Hold2_entry" and attrs[plcopen.SFC_EXIT] == "Hold2_exit"
        assert plcopen.sfc_notes(TIMED) == [
            "sequence[8].actions[1]: qualifier P1 was written as the entry action of step Hold2. "
            "CODESYS does not build P1 in an action block.",
            "sequence[8].actions[2]: qualifier P0 was written as the exit action of step Hold2. "
            "CODESYS does not build P0 in an action block."]
        assert plcopen.sfc_notes(NEST) == []

    def test_a_named_p1_keeps_its_name(self):
        xml = plcopen.sfc("P", [{"step": "A", "actions": [{"qualifier": "p1", "name": "Tare",
                                                           "code": "x := 0;"}]},
                                {"transition": "t"}])
        assert '<attribute guid="%s">Tare</attribute>' % plcopen.SFC_ENTRY in xml
        assert plcopen.parse(xml)["sequence"][0] == {
            "step": "A", "entry": {"name": "Tare", "code": "x := 0;"}}

    def test_step_times(self):
        steps = dict((s.get("name"), dict((a.get("guid"), a.text) for a in s.iter()
                                          if _local(a) == "attribute"))
                     for s in chart(plcopen.sfc("L", LIMITS)) if _local(s) == "step")
        assert steps["Held"][plcopen.SFC_MIN] == "T#6S" and plcopen.SFC_MAX not in steps["Held"]
        assert steps["Run"][plcopen.SFC_MAX] == "T#3S" and plcopen.SFC_MIN not in steps["Idle"]

    def test_flags_are_declared_and_in_use_and_the_others_are_left_off(self):
        xml = plcopen.sfc("L", LIMITS, flags=["SFCError", "sfcenablelimit"])
        flags = dict((_local(f), (f.get("Declare"), f.get("Use")))
                     for el in ET.fromstring(xml.encode("utf-8")).iter() if _local(el) == "Flags"
                     for f in el)
        assert flags["EnableLimit"] == flags["Error"] == ("true", "true")
        assert flags["Init"] == flags["Pause"] == flags["MetaSteps"] == ("true", "false")
        assert len(flags) == 17
        assert "<UseDefaults>false</UseDefaults>" in xml
        assert plcopen.parse(xml)["flags"] == ["SFCEnableLimit", "SFCError"]

    def test_without_flags_the_settings_are_what_they_always_were(self):
        assert plcopen.SFC_SETTINGS in plcopen.sfc("L", LIMITS)
        assert plcopen.SFC_SETTINGS in plcopen.sfc("L", LIMITS, flags=[])
        assert "flags" not in plcopen.parse(plcopen.sfc("L", LIMITS))

    def test_only_the_marked_step_is_initial(self):
        steps = [(s.get("name"), s.get("initialStep")) for s in chart(plcopen.sfc("M", MOVED))
                 if _local(s) == "step"]
        assert steps == [("First", None), ("Second", "true")]
        assert plcopen.sfc("M", MOVED).count(
            '<attribute guid="6844a48e-46c2-4cc8-a185-a478f3b99cc0">TRUE</attribute>') == 1
        # The jump that is added still goes to the first step.
        assert [j.get("targetName") for j in chart(plcopen.sfc("M", MOVED))
                if _local(j) == "jumpStep"] == ["First"]

    def test_an_entry_action_with_a_name_is_shared_like_any_other(self):
        xml = plcopen.sfc("N", NEST)
        assert re.findall(r'<action name="([^"]+)">', xml) == ["L1_N", "Count"]
        assert xml.count('<attribute guid="%s">Count</attribute>' % plcopen.SFC_ENTRY) == 2


class _Result:
    def __init__(self, status, data=None):
        self.status, self.data, self.error = status, data, None if status == "ok" else "no"

    def model_dump(self):
        return {"status": self.status, "data": self.data, "error": self.error}


class _Ipc:
    def __init__(self, status="ok"):
        self.calls, self.status = [], status

    async def call(self, op, args, timeout_s=None):
        self.calls.append((op, args))
        return _Result(self.status, {"written": "App/P"})


def run_tool(name: str, args: dict, ipc: _Ipc) -> dict:
    handler = REGISTRY.get(name).handler
    return json.loads(asyncio.run(handler(ToolContext(ipc=ipc, install=None, manager=None), args)))


class TestTools:
    def test_writing_tells_what_was_written_another_way(self):
        ipc = _Ipc()
        out = run_tool("codesys.pou.write_sfc", {"name": "T", "sequence": TIMED}, ipc)
        assert out["data"]["written"] == "App/P" and len(out["data"]["notes"]) == 2
        assert "qualifier P1 was written as the entry action" in out["data"]["notes"][0]
        assert ipc.calls[0][1]["xml"] == plcopen.sfc("T", TIMED)

    def test_no_notes_when_there_is_nothing_to_say_or_the_write_failed(self):
        out = run_tool("codesys.pou.write_sfc", {"name": "N", "sequence": NEST}, _Ipc())
        assert "notes" not in out["data"]
        out = run_tool("codesys.pou.write_sfc", {"name": "T", "sequence": TIMED}, _Ipc("error"))
        assert out["status"] == "error" and "notes" not in (out.get("data") or {})

    def test_flags_reach_the_file(self):
        ipc = _Ipc()
        run_tool("codesys.pou.write_sfc", {"name": "L", "sequence": LIMITS, "flags": FLAGS}, ipc)
        assert ipc.calls[0][1]["xml"] == plcopen.sfc("L", LIMITS, flags=FLAGS)

    def test_every_problem_comes_back_in_one_refusal_and_nothing_is_sent(self):
        ipc = _Ipc()
        out = run_tool("codesys.pou.write_sfc", {"name": "P", "sequence": [
            {"step": "A", "initial": True}, {"transition": ""},
            {"step": "B", "initial": True}, {"transition": "x"}]}, ipc)
        assert out["status"] == "error" and out["error"].startswith("The chart has 2 problems.")
        assert ipc.calls == []

    def test_the_schema_matches_what_is_written(self):
        spec = REGISTRY.get("codesys.pou.write_sfc")
        item = spec.input_schema["properties"]["sequence"]["items"]["properties"]
        assert sorted(item) == sorted(["step", "initial", "entry", "exit", "min", "max", "actions",
                                       "transition", "jump", "alternative", "parallel"])
        action = item["actions"]["items"]["properties"]
        assert action["qualifier"]["enum"] == ["N", "S", "R", "P", "L", "D", "SD", "DS", "SL",
                                               "P0", "P1"]
        assert sorted(action) == ["code", "name", "qualifier", "time"]
        assert spec.input_schema["properties"]["flags"]["items"]["enum"] == list(plcopen.SFC_FLAGS)
        # A step's code is text or {name, code}: no type is forced on it.
        assert "type" not in item["entry"] and "type" not in item["exit"]

    def test_the_descriptions_say_what_is_done_and_what_is_not(self):
        write = REGISTRY.get("codesys.pou.write_sfc").description
        for part in ("SD and DS", "P1 and P0 are written as the entry and the exit action",
                     "`initial: true`", "`min` and `max`", "SFCInit",
                     "Every problem in the chart is reported at once",
                     "Not written: actions and transitions in another language"):
            assert part in write, part
        read = REGISTRY.get("codesys.pou.read_diagram").description
        for part in ("`editable`", "`not_represented`", "`flags`", "exactly once",
                     "transition object"):
            assert part in read, part
        for text in (write, read):
            assert "\u2014" not in text and "\u2013" not in text

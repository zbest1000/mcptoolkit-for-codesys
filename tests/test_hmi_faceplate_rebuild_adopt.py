"""Faceplates by type, building again without losing what was drawn by
hand, and reading a hand-made page into a description. The build tool runs
against a stand-in for CODESYS that keeps its pages."""
from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

import pytest

from mcptoolkit_for_codesys.hmi import adopt, check, examples, plan, rebuild, screen
from mcptoolkit_for_codesys.hmi.helper_st import Helper, Inline
from mcptoolkit_for_codesys.tools import _READ_ONLY

from .test_hmi_build import Answer, DECLARED, FakeCodesys, SMALL, codesys_rows, run_tool

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from handlers import visu_h  # noqa: E402


# ---------------------------------------------------------------------------
# Faceplates
# ---------------------------------------------------------------------------

def station(typed=True, panel="1280x800"):
    return examples.station(panel, typed=typed)["description"]


def pages_of(made):
    return {p["name"]: p for p in made["dialogs"] + made["pages"]}


def named(page):
    return {el["name"]: el for el in page["elements"]}


class TestInlineHelper:
    def test_what_a_component_asks_for_comes_back_as_an_expression(self):
        h = Inline()
        assert h.real("inst.iSpeed") == "TO_REAL(inst.iSpeed)"
        assert h.offset("inst.iSpeed", 0, 100, 60, negative=True) == \
            "-REAL_TO_INT(LIMIT(0.0, (TO_REAL(inst.iSpeed) - 0.0) / 100.0, 1.0) * 60.0)"
        assert h.flag("inst.a OR inst.b") == "(inst.a OR inst.b)"
        assert h.select(["inst.a", "inst.b"]) == "SEL(inst.a, SEL(inst.b, 0, 2), 1)"
        assert h.count(["inst.a", "inst.b"]) == "(BOOL_TO_INT(inst.a) + BOOL_TO_INT(inst.b))"
        assert h.used is False
        with pytest.raises(ValueError, match="has no variables of its own"):
            h.fixed("iPage", "INT")

    def test_the_first_condition_that_holds_wins_as_in_the_helper_program(self):
        # SEL(g, a, b) is b when g holds: the first condition gives 1.
        text = Inline().select(["a", "b"])

        def sel(g, x, y):
            return y if g else x
        for a, b, want in ((1, 1, 1), (1, 0, 1), (0, 1, 2), (0, 0, 0)):
            assert eval(text, {"SEL": sel, "a": a, "b": b}) == want      # noqa: S307

    def test_confirmed_commands_are_numbered_as_in_the_helper(self):
        h, inline = Helper(), Inline()
        assert h.command("G.x", "tap", None, "Stop?") == inline.command("inst.x", "tap", None,
                                                                        "Stop?") == 1


def own_notes(made):
    """The notes of a plan without the two every plan with alarms carries
    (what the alarm marks follow, and that the list has no priority column)."""
    return [n for n in made["notes"]
            if not n.startswith(("The alarm mark and the count", "The alarm list shows"))]


class TestFaceplateByType:
    @pytest.fixture(scope="class")
    def made(self):
        return plan.make(station())

    def test_one_dialog_with_the_equipment_as_its_interface(self, made):
        pages = pages_of(made)
        assert list(pages) == ["Pump_Confirm", "Pump", "Process"]
        assert pages["Pump"]["interface"] == "VAR_IN_OUT\n\tinst : FB_Pump;\nEND_VAR"
        assert pages["Pump"]["face"] == {"param": "inst", "type": "FB_Pump"}
        assert own_notes(made) == []

    def test_what_opens_it_gives_the_instance(self, made):
        els = named(pages_of(made)["Process"])
        assert els["pfd__P101_open"]["actions"] == [{
            "kind": "open_dialog", "dialog": "Pump",
            "parameters": {"inst": "PRG_Station.fbP101"}}]
        assert els["pfd__P102_open"]["actions"][0]["parameters"]["inst"] == "PRG_Station.fbP102"

    def test_its_elements_read_the_equipment_and_not_the_helper_program(self, made):
        els = named(pages_of(made)["Pump"])
        text = json.dumps(pages_of(made)["Pump"]["elements"])
        assert "PRG_HMI" not in text and "PRG_Station" not in text
        assert els["state__s0_mark"]["alarm_variable"] == "inst.xRun"
        assert els["current__value"]["text_variable"] == "inst.rCurrent"
        assert els["mode__o0_set"]["invisible_variable"] == "inst.iMode <> 0"
        assert els["cmd__b0"]["tap_variable"] == "inst.xStart"
        # The helper program has nothing of the faceplate.
        assert "inst" not in made["helper"]["implementation"]

    def test_the_interlock_list_answers_why_it_cannot_start(self, made):
        els = named(pages_of(made)["Pump"])
        blocked, free = els["why__sum_blocked"], els["why__sum_free"]
        assert (blocked["text"], free["text"]) == ("Start is blocked", "Start is free")
        assert free["invisible_variable"] == \
            "(inst.xLevelLow OR inst.xOutletClosed OR inst.xFault)"
        assert blocked["invisible_variable"] == "NOT (%s)" % free["invisible_variable"]
        # Every interlock has its own line with a mark and a word.
        for n, variable in enumerate(("inst.xLevelLow", "inst.xOutletClosed", "inst.xFault")):
            assert els["why__s%d_mark" % n]["alarm_variable"] == variable
            assert els["why__s%d_on" % n]["text"] == "Blocks"
            assert els["why__s%d_off" % n]["text"] == "Free"
        # The summary stands above the lines, inside the card.
        card = els["why__card"]
        assert card["y"] < blocked["y"] < els["why__s0_label"]["y"]
        assert els["why__s2_label"]["y"] + els["why__s2_label"]["height"] <= \
            card["y"] + card["height"]

    def test_commands_ask_first_in_a_dialog_that_takes_the_same_equipment(self, made):
        pages = pages_of(made)
        els = named(pages["Pump"])
        assert els["cmd__b1"]["actions"] == [{
            "kind": "open_dialog", "dialog": "Pump_Confirm",
            "parameters": {"inst": "inst", "sText": "'Stop?'", "iCommand": "3"}}]
        assert els["mode__o0"]["actions"][0]["parameters"]["iCommand"] == "1"
        confirm = pages["Pump_Confirm"]
        assert confirm["interface"] == ("VAR_IN_OUT\n\tinst : FB_Pump;\nEND_VAR\nVAR_INPUT\n"
                                        "\tsText : STRING(80);\n\tiCommand : INT;\nEND_VAR")
        ok = named(confirm)["dlg__ok"]["actions"]
        assert ok[0] == {"kind": "execute_st", "event": "down", "code":
                         "CASE iCommand OF\n\t1: inst.iMode := 0;\n\t2: inst.iMode := 1;\n"
                         "\t3: inst.xStop := TRUE;\nEND_CASE"}
        assert ok[-1] == {"kind": "close_dialog", "dialog": "Pump_Confirm", "event": "click"}
        assert named(confirm)["dlg__cancel"]["actions"] == [
            {"kind": "close_dialog", "dialog": "Pump_Confirm"}]
        # Start does not ask: it writes at once.
        assert "actions" not in els["cmd__b0"]

    def test_the_dialog_passes_the_design_check_against_the_type(self, made):
        table = {"FB_Pump": [
            {"name": n, "type": t, "section": s} for n, t, s in (
                ("xLevelLow", "BOOL", "VAR_INPUT"), ("xOutletClosed", "BOOL", "VAR_INPUT"),
                ("xStart", "BOOL", "VAR_INPUT"), ("xStop", "BOOL", "VAR_INPUT"),
                ("xReset", "BOOL", "VAR_INPUT"), ("iMode", "INT", "VAR_INPUT"),
                ("xRun", "BOOL", "VAR_OUTPUT"), ("xFault", "BOOL", "VAR_OUTPUT"),
                ("xManual", "BOOL", "VAR_OUTPUT"), ("rCurrent", "REAL", "VAR_OUTPUT"))],
            "PRG_Station": [{"name": "fbP101", "type": "FB_Pump", "section": "VAR"},
                            {"name": "fbP102", "type": "FB_Pump", "section": "VAR"},
                            {"name": "rLevel", "type": "REAL", "section": "VAR"}]}
        d = station()
        d["pages"][0]["widgets"][0]["items"] = [
            i for i in d["pages"][0]["widgets"][0]["items"] if i["id"] in ("P101", "P102")]
        d["pages"][0]["widgets"][0]["pipes"] = []
        d["alarms"], d["machine"] = [], {}
        got = check.check_screen(dict(d, variables=table))
        assert [f["message"] for f in got["findings"] if f["rule"] == "B3"] == []
        # A member the type does not have is found, with the page it is on.
        bad = copy.deepcopy(d)
        bad["pages"][1]["widgets"][0]["items"][0]["var"] = "inst.xRuns"
        got = check.check_screen(dict(bad, variables=table))
        found = [f for f in got["findings"] if f["rule"] == "B3"]
        assert len(found) == 1 and found[0]["page"] == "Pump"
        assert "inst declares no variable xRuns" in found[0]["message"] \
            or "declares no variable xRuns" in found[0]["message"]
        # An instance of another type is refused.
        bad = copy.deepcopy(d)
        bad["pages"][0]["widgets"][0]["items"][0]["instance"] = "PRG_Station.rLevel"
        got = check.check_screen(dict(bad, variables=table))
        assert [f["message"] for f in got["findings"] if f["rule"] == "B3"] == [
            "PRG_Station.rLevel is a REAL, and the faceplate Pump takes a FB_Pump."]
        # An instance that is not there is refused.
        bad["pages"][0]["widgets"][0]["items"][0]["instance"] = "PRG_Station.fbP109"
        got = check.check_screen(dict(bad, variables=table))
        assert "PRG_Station declares no variable fbP109" in [
            f["message"] for f in got["findings"] if f["rule"] == "B3"][0]

    def test_an_alarm_list_or_a_trend_does_not_stand_in_it(self):
        d = station()
        d["pages"][1]["widgets"].append({"id": "al", "type": "alarms", "at": [1, 1, 1, 1]})
        with pytest.raises(plan.PlanError) as err:
            plan.make(d)
        assert "Pump, widget al: an alarm list cannot stand in a faceplate by type. It " \
               "belongs to the plant, not to one instance: put it on a page." in err.value.problems

    def test_the_description_says_which_equipment(self):
        d = station()
        del d["pages"][0]["widgets"][0]["items"][4]["instance"]
        assert screen.problems(d) == [
            "pages[0] (Process).widgets[0]: the item P101 opens the faceplate Pump and does "
            "not say which equipment. Give `instance`, such as PLC_PRG.fbPump1."]
        d = station()
        d["pages"][0]["widgets"][0]["items"][1]["page"] = "Process"
        d["pages"][0]["widgets"][0]["items"][1]["instance"] = "PRG_Station.fbP101"
        assert screen.problems(d) == [
            "pages[0] (Process).widgets[0]: the item V101 gives `instance`, and Process is "
            "not a faceplate. A faceplate is a dialog page with `faceplate`."]
        d = station()
        d["pages"][0]["faceplate"] = {"type": "FB_Pump"}
        assert "pages[0] (Process): `faceplate` belongs to a dialog. Give the page " \
               "\"usage\": \"dialog\"." in screen.problems(d)

    def test_a_button_and_a_station_open_it_too(self):
        d = station()
        d["pages"][0]["widgets"] = [
            {"id": "b", "type": "buttons", "at": [1, 1, 3, 1], "items": [
                {"label": "Pump 1", "open": "Pump", "instance": "PRG_Station.fbP101"}]},
            {"id": "l", "type": "line", "at": [1, 2, 6, 2], "stations": [
                {"name": "Pump 2", "tag": "P-102", "symbol": "pump_centrifugal",
                 "on": "PRG_Station.fbP102.xRun", "page": "Pump",
                 "instance": "PRG_Station.fbP102"},
                {"name": "Outlet", "tag": "V-102", "symbol": "valve",
                 "on": "PRG_Station.xValveOutOpen"}]}]
        assert screen.problems(d) == []
        els = named(pages_of(plan.make(d))["Process"])
        assert els["b__b0"]["actions"] == [{"kind": "open_dialog", "dialog": "Pump",
                                            "parameters": {"inst": "PRG_Station.fbP101"}}]
        assert els["l__st0_open"]["actions"][0]["parameters"] == {"inst": "PRG_Station.fbP102"}

    def test_the_parameter_can_have_another_name(self):
        d = station()
        d["pages"][1]["faceplate"] = {"type": "FB_Pump", "param": "pump"}
        d["pages"][1] = screen.map_variables(d["pages"][1], lambda p: p.replace("inst.", "pump."))
        pages = pages_of(plan.make(d))
        assert pages["Pump"]["interface"] == "VAR_IN_OUT\n\tpump : FB_Pump;\nEND_VAR"
        assert named(pages["Process"])["pfd__P101_open"]["actions"][0]["parameters"] == {
            "pump": "PRG_Station.fbP101"}


class TestFaceplateForEachInstance:
    @pytest.fixture(scope="class")
    def made(self):
        return plan.make(station(typed=False))

    def test_one_dialog_for_each_instance_and_a_note_that_says_so(self, made):
        pages = pages_of(made)
        assert list(pages) == ["Dlg_Confirm", "Pump_fbP101", "Pump_fbP102", "Process"]
        assert own_notes(made) == [
            "The faceplate Pump has no `faceplate.type`, so one dialog was made for each "
            "instance (2): Pump_fbP101, Pump_fbP102. Put the equipment into a function block "
            "and name it with `faceplate.type`: then one dialog serves every instance."]
        assert "interface" not in pages["Pump_fbP101"]
        assert (pages["Pump_fbP102"]["of"], pages["Pump_fbP102"]["instance"]) == (
            "Pump", "PRG_Station.fbP102")

    def test_each_reads_its_own_instance(self, made):
        pages = pages_of(made)
        one, two = named(pages["Pump_fbP101"]), named(pages["Pump_fbP102"])
        assert one["state__s0_mark"]["alarm_variable"] == "PRG_Station.fbP101.xRun"
        assert two["state__s0_mark"]["alarm_variable"] == "PRG_Station.fbP102.xRun"
        assert "inst." not in json.dumps(pages["Pump_fbP101"]["elements"])
        assert one["frame__close"]["actions"] == [{"kind": "close_dialog",
                                                   "dialog": "Pump_fbP101"}]
        els = named(pages["Process"])
        assert els["pfd__P101_open"]["actions"] == [{"kind": "open_dialog",
                                                     "dialog": "Pump_fbP101"}]
        assert els["pfd__P102_open"]["actions"] == [{"kind": "open_dialog",
                                                     "dialog": "Pump_fbP102"}]

    def test_their_commands_go_through_the_helper_program_and_the_one_dialog(self, made):
        one = named(pages_of(made)["Pump_fbP101"])
        assert one["cmd__b1"]["actions"][0]["dialog"] == "Dlg_Confirm"
        assert "PRG_Station.fbP101.xStop := TRUE" in json.dumps(
            pages_of(made)["Dlg_Confirm"]["elements"])
        assert "PRG_Station.fbP102.xStop := TRUE" in json.dumps(
            pages_of(made)["Dlg_Confirm"]["elements"])

    def test_a_type_the_project_does_not_have_falls_back_with_the_reason(self):
        made = plan.make(station(), missing_types=["fb_pump"])
        assert "Pump_fbP101" in pages_of(made)
        assert made["notes"][0].startswith(
            "The faceplate Pump names the type FB_Pump, which the project does not have, so "
            "one dialog was made for each instance (2)")


# ---------------------------------------------------------------------------
# What is rebuilt and what is kept
# ---------------------------------------------------------------------------

def rows_of(specs, first=1):
    """What CODESYS gives back for elements, as visu.elements does."""
    return codesys_rows(specs, first)


def spec(name, x=0, y=0, w=10, h=10, **more):
    return dict({"type": "Rectangle", "name": name, "x": x, "y": y, "width": w, "height": h},
                **more)


def page_of(widgets, extra=()):
    """A planned page: {widget: [element specs]}, in drawing order."""
    elements = [el for specs in widgets.values() for el in specs] + list(extra)
    return {"name": "Main", "usage": "page", "width": 800, "height": 480,
            "elements": elements,
            "widgets": {k: [el["name"] for el in v] for k, v in widgets.items()}}


BASE = {"frame": [spec("frame__top", 0, 0, 800, 40, fill_color="#E6E6E6")],
        "a": [spec("a__card", 0, 50, 100, 100, fill_color="#E6E6E6"),
              spec("a__value", 10, 60, 80, 20, text="A")],
        "b": [spec("b__card", 200, 50, 100, 100, fill_color="#E6E6E6"),
              spec("b__value", 210, 60, 80, 20, text="B")]}


def built(widgets=BASE):
    page = page_of(widgets)
    rows = rows_of(page["elements"])
    return page, rebuild.page_record(page, rows), rows


class TestDecide:
    def test_nothing_changed_nothing_is_done(self):
        page, record, rows = built()
        got = rebuild.decide(page, record, rows)
        assert got["remove"] == [] and got["add"] == [] and got["conflicts"] == []
        assert got["untouched"] == ["frame", "a", "b"] and got["hand_added"] == []
        assert rebuild.summary(got) == {"rebuilt": [], "untouched": ["frame", "a", "b"]}

    def test_only_the_widget_whose_plan_changed_is_made_again(self):
        _page, record, rows = built()
        new = copy.deepcopy(BASE)
        new["a"][1]["text"] = "A2"
        got = rebuild.decide(page_of(new), record, rows)
        assert got["remove"] == ["a__card", "a__value"]
        assert [el["name"] for el in got["add"]] == ["a__card", "a__value"]
        assert got["rebuilt"] == ["a"] and got["untouched"] == ["frame", "b"]

    def test_a_new_widget_and_a_widget_that_is_gone(self):
        _page, record, rows = built()
        new = copy.deepcopy(BASE)
        del new["b"]
        new["c"] = [spec("c__card", 400, 50, 100, 100)]
        got = rebuild.decide(page_of(new), record, rows)
        assert got["remove"] == ["b__card", "b__value"] and got["gone"] == ["b"]
        assert [el["name"] for el in got["add"]] == ["c__card"] and got["rebuilt"] == ["c"]

    def edited(self):
        page, record, rows = built()
        rows = copy.deepcopy(rows)
        rows[2]["text"] = "By hand"                           # a__value
        rows.append(dict(plan.element_view(spec("MyNote", 400, 300, 50, 20)), id=99))
        return page, record, rows

    def test_fail_names_what_was_changed_by_hand_and_changes_nothing(self):
        page, record, rows = self.edited()
        got = rebuild.decide(page, record, rows)
        assert got["hand_edited"] == [{"element": "a__value", "widget": "a",
                                       "what": "changed"}]
        assert got["hand_added"] == ["MyNote"]
        assert got["conflicts"] == [
            "The widget a was changed by hand since the last build: a__value (changed)."]

    def test_keep_leaves_the_whole_widget_also_when_its_plan_changed(self):
        _page, record, rows = self.edited()
        new = copy.deepcopy(BASE)
        new["a"][1]["text"] = "A2"
        new["b"][1]["text"] = "B2"
        page = page_of(new)
        got = rebuild.decide(page, record, rows, "keep")
        assert got["conflicts"] == []
        assert got["remove"] == ["b__card", "b__value"]
        assert [el["name"] for el in got["add"]] == ["b__card", "b__value"]
        assert got["not_rebuilt"] == [{"widget": "a", "plan_changed": True,
                                       "because": ["a__value"]}]
        assert got["carried"] == {"a": record["widgets"]["a"]}
        # What is compared with the plan afterwards leaves the kept widget out.
        assert [el["name"] for el in rebuild.expected(page, got)] == [
            "frame__top", "b__card", "b__value"]
        # The record keeps the hashes of the build that made the widget, so
        # the edit is seen again at the next build.
        after = [r for r in rows if not r["name"].startswith("b__")] + rows_of(new["b"], 50)
        again = rebuild.page_record(page, after, got["carried"])
        assert again["widgets"]["a"] == record["widgets"]["a"]
        later = rebuild.decide(page, again, after)
        assert later["hand_edited"] == [{"element": "a__value", "widget": "a",
                                         "what": "changed"}]
        assert later["hand_added"] == ["MyNote"]

    def test_overwrite_makes_the_edited_widget_again_and_keeps_what_was_added(self):
        page, record, rows = self.edited()
        got = rebuild.decide(page, record, rows, "overwrite")
        assert got["conflicts"] == [] and got["rebuilt"] == ["a"]
        assert got["remove"] == ["a__card", "a__value"]
        assert "MyNote" not in got["remove"] and got["hand_added"] == ["MyNote"]
        assert got["hand_edited"][0]["element"] == "a__value"

    def test_an_element_that_was_deleted_by_hand_is_an_edit(self):
        page, record, rows = built()
        rows = [r for r in rows if r["name"] != "b__value"]
        got = rebuild.decide(page, record, rows, "overwrite")
        assert got["hand_edited"] == [{"element": "b__value", "widget": "b",
                                       "what": "removed"}]
        assert got["remove"] == ["b__card"]               # what is not there is not removed
        assert [el["name"] for el in got["add"]] == ["b__card", "b__value"]

    def test_nothing_is_taken_for_the_builds_own_by_its_name(self):
        # An element with a name of the build's pattern that is not in the
        # record is somebody's: it is never removed.
        page, record, rows = built()
        rows = rows + [dict(plan.element_view(spec("a__extra", 0, 300)), id=77)]
        new = copy.deepcopy(BASE)
        new["a"][1]["text"] = "A2"
        got = rebuild.decide(page_of(new), record, rows, "overwrite")
        assert "a__extra" not in got["remove"] and got["hand_added"] == ["a__extra"]

    def test_a_hand_made_element_with_a_name_the_build_needs_stops_it(self):
        _page, record, rows = built()
        rows = rows + [dict(plan.element_view(spec("c__card", 0, 300)), id=77)]
        new = copy.deepcopy(BASE)
        new["c"] = [spec("c__card", 400, 50, 100, 100)]
        for mode in rebuild.MODES:
            got = rebuild.decide(page_of(new), record, rows, mode)
            assert got["conflicts"] == [
                "The page has an element c__card that the build did not make, and the build "
                "needs that name. Rename it in CODESYS."]

    def test_what_is_drawn_over_a_rebuilt_widget_is_made_again_too(self):
        # The frame is a box under everything. When it changes it is put on
        # top, so the widgets that stand on it follow in their order.
        widgets = {"frame": [spec("frame__box", 0, 0, 800, 480, fill_color="#E6E6E6")],
                   "a": BASE["a"], "b": BASE["b"]}
        page, record, rows = built(widgets)
        new = copy.deepcopy(widgets)
        new["frame"][0]["fill_color"] = "#D9D9D9"
        got = rebuild.decide(page_of(new), record, rows)
        assert got["rebuilt"] == ["frame"] and got["drawn_again"] == ["a", "b"]
        assert [el["name"] for el in got["add"]] == [
            "frame__box", "a__card", "a__value", "b__card", "b__value"]
        assert got["untouched"] == []

    def test_what_now_lies_under_a_rebuilt_widget_is_named(self):
        page, record, rows = built()
        rows = rows + [dict(plan.element_view(spec("OnA", 20, 70, 30, 30)), id=77),
                       dict(plan.element_view(spec("Away", 500, 300, 30, 30)), id=78)]
        new = copy.deepcopy(BASE)
        new["a"][1]["text"] = "A2"
        got = rebuild.decide(page_of(new), record, rows)
        assert got["hand_added"] == ["OnA", "Away"] and got["now_under"] == ["OnA"]
        assert got["conflicts"] == []                       # reported, not a reason to stop
        assert rebuild.summary(got)["now_under"] == ["OnA"]

    def test_the_plain_elements_of_a_page_are_a_group_of_their_own(self):
        page = page_of(BASE, extra=[spec("Free1", 0, 400), spec("Free2", 50, 400)])
        rows = rows_of(page["elements"])
        record = rebuild.page_record(page, rows)
        assert sorted(record["widgets"]) == ["", "a", "b", "frame"]
        rows[-1]["text"] = "By hand"
        got = rebuild.decide(page, record, rows)
        assert got["conflicts"] == [
            "The page's own elements were changed by hand since the last build: Free2 "
            "(changed)."]

    def test_an_unknown_mode_is_refused(self):
        page, record, rows = built()
        with pytest.raises(ValueError, match="on_conflict is one of fail, keep, overwrite"):
            rebuild.decide(page, record, rows, "merge")

    def test_the_id_is_not_part_of_the_hash(self):
        row = dict(plan.element_view(spec("x")), id=4)
        assert rebuild.element_hash(row) == rebuild.element_hash(dict(row, id=90))
        assert rebuild.element_hash(row) != rebuild.element_hash(dict(row, text="t"))


class TestRecord:
    def test_it_lies_beside_the_project(self):
        assert rebuild.sidecar_path(os.path.join("some", "folder", "Plant.project")) == \
            os.path.join("some", "folder", "Plant.hmi.json")

    def test_written_and_read(self, tmp_path):
        path = str(tmp_path / "Plant.hmi.json")
        assert rebuild.load(path) == (None, None)
        _page, record, _rows = built()
        rebuild.save(path, {"format": rebuild.FORMAT, "pages": {"Main": record}})
        got, why = rebuild.load(path)
        assert why is None and got["pages"]["Main"] == record
        assert os.listdir(str(tmp_path)) == ["Plant.hmi.json"]        # no half file left

    @pytest.mark.parametrize("text, why", [
        ("{not json", "it cannot be read"),
        ("[1, 2]", "it is not a record of codesys.hmi.build"),
        ('{"format": 99, "pages": {}}', "it has format 99 and this version reads format 1"),
    ])
    def test_a_file_that_cannot_be_used_says_why(self, tmp_path, text, why):
        path = tmp_path / "Plant.hmi.json"
        path.write_text(text, encoding="utf-8")
        got, reason = rebuild.load(str(path))
        assert got is None and reason.startswith(why)


# ---------------------------------------------------------------------------
# The build tool against a project that keeps its pages
# ---------------------------------------------------------------------------

class Project(FakeCodesys):
    """A stand-in that keeps pages, refuses what the watcher refuses, and
    holds a build until it is kept or taken back."""

    def __init__(self, declared, path=None, **change):
        FakeCodesys.__init__(self, declared, **change)
        self.path = path
        self.rows = {}                 # page name -> element rows
        self.settings = {}
        self.held = None
        self.next_id = 1
        self.guid = "app-1"
        self.elsewhere = []

    def number(self, specs):
        rows = rows_of(specs, self.next_id)
        self.next_id += len(rows)
        return rows

    async def call(self, op, args, timeout_s=60.0):
        if op == "project.info":
            self.calls.append((op, copy.deepcopy(args)))
            return Answer({"path": self.path, "dirty": True})
        if op == "hmi.pages_there":
            self.calls.append((op, copy.deepcopy(args)))
            return Answer({"home": "Device/Application", "home_guid": self.guid,
                           "pages": [{"name": n, "path": n} for n in sorted(self.rows)],
                           "elsewhere": copy.deepcopy(self.elsewhere)})
        if op == "visu.elements":
            self.calls.append((op, copy.deepcopy(args)))
            if args["visu"] not in self.rows:
                return Answer(error="RuntimeError: no visualization %s" % args["visu"])
            return Answer({"visu": args["visu"], "elements": copy.deepcopy(
                self.rows[args["visu"]])})
        if op == "hmi.put_pages" and op not in self.change.get("fail", {}):
            self.calls.append((op, copy.deepcopy(args)))
            staged = copy.deepcopy(self.rows)
            read = []
            for page in args["pages"]:
                name = page["name"]
                if "update" in page:
                    if name not in staged:
                        return Answer(error="RuntimeError: the page %s is to be updated and "
                                            "is not in the project." % name)
                    gone = set(page["update"]["remove"])
                    missing = gone - {r["name"] for r in staged[name]}
                    if missing:
                        return Answer(error="RuntimeError: No element %r" % sorted(missing)[0])
                    staged[name] = [r for r in staged[name] if r["name"] not in gone] \
                        + self.number(page["update"]["add"])
                else:
                    if name in staged and name not in (args.get("replace") or []):
                        return Answer(error="RuntimeError: the project has a page %s that "
                                            "this build did not make" % name)
                    staged[name] = self.number(page["elements"])
                for row in staged[name]:
                    if row["name"] == self.change.get("lose"):
                        row["text_variable"] = "Something.else"
                read.append({"name": name, "elements": copy.deepcopy(staged[name]), "page": {
                    "width": page["width"], "height": page["height"], "usage": page["usage"],
                    "background": page["background"]}})
                self.pages[name] = page
            self.held = staged
            return Answer({"token": "hmi-1", "pages": read,
                           "created": [p["name"] for p in args["pages"]
                                       if p["name"] not in self.rows]})
        if op == "hmi.finish_pages":
            if args["action"] == "keep":
                self.rows = self.held
            self.held = None
        return await FakeCodesys.call(self, op, args, timeout_s)

    def sent(self):
        return [a for op, a in self.calls if op == "hmi.put_pages"]

    def changing(self):
        return [op for op, _a in self.calls if op in (
            "hmi.put_pages", "pou.create", "pou.set_text", "alarm.write", "task.add_call",
            "visu.set_settings", "imagepool.set_image")]


TWO = {"panel": "800x480", "pages": [{"name": "Main", "title": "Main", "widgets": [
    {"id": "level", "type": "value", "at": [1, 1, 3, 2],
     "value": {"var": "PLC_PRG.rLevel", "unit": "%"}},
    {"id": "count", "type": "value", "at": [4, 1, 3, 2],
     "value": {"var": "PLC_PRG.iCount", "unit": "pcs"}}]}]}


def build(project, screen_=TWO, **more):
    return run_tool("codesys.hmi.build", dict({"screen": screen_}, **more), project)


@pytest.fixture
def project(tmp_path):
    fake = Project(DECLARED, str(tmp_path / "Plant.project"))
    out = build(fake)
    assert out["status"] == "ok", out
    fake.first = out["data"]
    fake.calls = []
    return fake


def edit_by_hand(project):
    for row in project.rows["Main"]:
        if row["name"] == "level__title":
            row["text"] = "By hand"
    project.rows["Main"].append(dict(plan.element_view(spec("MyNote", 600, 300, 60, 20)),
                                     id=900))


def changed(label="Pieces"):
    d = copy.deepcopy(TWO)
    d["pages"][0]["widgets"][1]["label"] = label
    return d


class TestBuildingAgain:
    def test_the_first_build_writes_the_record_beside_the_project(self, project, tmp_path):
        path = str(tmp_path / "Plant.hmi.json")
        assert project.first["record"] == path
        record = json.loads(Path(path).read_text(encoding="utf-8"))
        assert record["format"] == 1 and list(record["pages"]) == ["Main"]
        main = record["pages"]["Main"]
        assert sorted(main["widgets"]) == ["count", "frame", "level"]
        assert sorted(main["widgets"]["level"]["elements"]) == [
            "level__card", "level__title", "level__value"]
        assert main["description"] == TWO["pages"][0]
        assert record["screen"] == {"panel": "800x480"}
        assert [(p["name"], p["change"]) for p in project.first["pages"]] == [("Main", "made")]
        assert "rebuild" not in project.first

    def test_a_build_without_a_change_sends_no_page(self, project):
        out = build(project)
        assert out["status"] == "ok", out
        assert project.sent() == []
        assert [(p["name"], p["change"]) for p in out["data"]["pages"]] == [("Main", "none")]
        assert out["data"]["rebuild"] == {"on_conflict": "fail", "pages": [
            {"page": "Main", "rebuilt": [], "untouched": ["frame", "level", "count"]}]}
        assert [s for s in out["data"]["steps"] if s["step"] == "pages"][0]["unchanged"] == [
            "Main"]

    def test_a_changed_widget_alone_is_made_again(self, project):
        before = {r["name"]: r["id"] for r in project.rows["Main"]}
        out = build(project, changed())
        assert out["status"] == "ok", out
        sent = project.sent()[0]
        assert "replace" not in sent
        update = sent["pages"][0]["update"]
        assert "elements" not in sent["pages"][0]
        assert update["remove"] == ["count__card", "count__title", "count__value"]
        assert [el["name"] for el in update["add"]] == update["remove"]
        after = {r["name"]: r for r in project.rows["Main"]}
        assert after["count__title"]["text"] == "Pieces"
        # The other elements are the same objects as before.
        assert after["level__value"]["id"] == before["level__value"]
        assert after["count__value"]["id"] != before["count__value"]
        assert out["data"]["pages"][0]["change"] == "updated"
        assert out["data"]["rebuild"]["pages"][0]["rebuilt"] == ["count"]

    def test_fail_is_the_default_and_changes_nothing(self, project, tmp_path):
        edit_by_hand(project)
        rows = copy.deepcopy(project.rows)
        record = (tmp_path / "Plant.hmi.json").read_text(encoding="utf-8")
        out = build(project, changed())
        assert out["status"] == "error" and out["error_kind"] == "HandMade"
        assert out["error"] == ("The build would change what was made by hand, so nothing was "
                                "changed.")
        assert out["conflicts"] == [{
            "page": "Main",
            "problems": ["The widget level was changed by hand since the last build: "
                         "level__title (changed)."],
            "hand_edited": [{"element": "level__title", "widget": "level",
                             "what": "changed"}]}]
        assert "`on_conflict: \"keep\"` leaves the widgets they belong to as they are" \
            in out["fix"]
        assert "`on_conflict: \"overwrite\"` makes them again" in out["fix"]
        assert project.changing() == [] and project.rows == rows
        assert (tmp_path / "Plant.hmi.json").read_text(encoding="utf-8") == record

    def test_keep_builds_the_rest_and_reports_what_it_left(self, project):
        edit_by_hand(project)
        out = build(project, changed(), on_conflict="keep")
        assert out["status"] == "ok", out
        update = project.sent()[0]["pages"][0]["update"]
        assert update["remove"] == ["count__card", "count__title", "count__value"]
        after = {r["name"]: r for r in project.rows["Main"]}
        assert after["level__title"]["text"] == "By hand" and "MyNote" in after
        assert after["count__title"]["text"] == "Pieces"
        report = out["data"]["rebuild"]["pages"][0]
        assert report["not_rebuilt"] == [{"widget": "level", "plan_changed": False,
                                          "because": ["level__title"]}]
        assert report["hand_added"] == ["MyNote"]
        assert report["hand_edited"][0]["element"] == "level__title"
        assert any("`not_rebuilt`" in n for n in out["data"]["notes"])
        assert any("`hand_added`" in n for n in out["data"]["notes"])
        # The edit is not forgotten: the next build stops at it again.
        again = build(project, changed())
        assert again["error_kind"] == "HandMade"
        assert again["conflicts"][0]["hand_edited"][0]["element"] == "level__title"

    def test_overwrite_makes_the_edited_widget_again_and_keeps_what_was_added(self, project):
        edit_by_hand(project)
        out = build(project, changed(), on_conflict="overwrite")
        assert out["status"] == "ok", out
        after = {r["name"]: r for r in project.rows["Main"]}
        assert after["level__title"]["text"] != "By hand"
        assert "MyNote" in after and after["MyNote"]["id"] == 900
        report = out["data"]["rebuild"]["pages"][0]
        assert report["rebuilt"] == ["level", "count"] and report["hand_added"] == ["MyNote"]
        # Nothing is edited any more, so the default passes and still names it.
        again = build(project, changed())
        assert again["status"] == "ok", again
        assert again["data"]["rebuild"]["pages"][0]["hand_added"] == ["MyNote"]
        assert "hand_edited" not in again["data"]["rebuild"]["pages"][0]

    def test_a_page_with_nothing_by_hand_whose_widgets_all_changed_is_made_new(self, project):
        d = copy.deepcopy(TWO)
        d["panel"] = "1024x600"
        out = build(project, d)
        assert out["status"] == "ok", out
        sent = project.sent()[0]
        assert sent["replace"] == ["Main"] and "elements" in sent["pages"][0]
        assert out["data"]["pages"][0]["change"] == "made again"

    def test_a_page_no_build_recorded_is_the_users(self, project):
        project.rows["Other"] = project.number([spec("Mine", 0, 0, 50, 50, text="Mine")])
        d = copy.deepcopy(TWO)
        d["pages"].append({"name": "Other", "title": "Other", "widgets": [
            {"id": "t", "type": "text", "at": [1, 1, 2, 1], "text": "Text"}]})
        rows = copy.deepcopy(project.rows)
        for mode in ("fail", "keep"):
            out = build(project, d, on_conflict=mode)
            assert out["status"] == "error" and out["error_kind"] == "HandMade", out
            assert out["conflicts"] == [{"page": "Other", "problems": [
                "The project has a page Other, and the record of the builds before does not "
                "have it."]}]
            assert "Other may be yours" in out["fix"] and "what is on it is lost" in out["fix"]
            assert project.changing() == [] and project.rows == rows
        out = build(project, d, on_conflict="overwrite")
        assert out["status"] == "ok", out
        # Main gets a navigation with the second page, so all of it is made
        # again. It is a page of the build, with nothing on it by hand.
        assert project.sent()[0]["replace"] == ["Main", "Other"]
        assert {p["name"]: p["change"] for p in out["data"]["pages"]} == {
            "Main": "made again", "Other": "replaced whole"}
        assert out["data"]["replaced"] == ["Other"]
        assert "Mine" not in [r["name"] for r in project.rows["Other"]]

    def test_without_a_record_every_page_that_is_there_is_the_users(self, tmp_path):
        fake = Project(DECLARED, str(tmp_path / "Plant.project"))
        fake.rows["Main"] = fake.number([spec("Mine", 0, 0, 50, 50)])
        out = build(fake)
        assert out["error_kind"] == "HandMade"
        assert out["conflicts"][0]["problems"] == [
            "The project has a page Main, and there is no record of a build that made it."]
        assert fake.changing() == []

    def test_a_page_that_is_no_longer_described_stays_and_is_named(self, project, tmp_path):
        d = copy.deepcopy(TWO)
        d["pages"][0]["name"] = "Start"
        out = build(project, d)
        assert out["status"] == "ok", out
        assert out["data"]["not_described"] == ["Main"]
        assert "Nothing was deleted" in out["data"]["notes"][-1]
        assert sorted(project.rows) == ["Start"] + ["Main"] or sorted(project.rows) == [
            "Main", "Start"]
        record = json.loads((tmp_path / "Plant.hmi.json").read_text(encoding="utf-8"))
        assert sorted(record["pages"]) == ["Main", "Start"]

    def test_a_record_that_cannot_be_read_stops_the_build(self, project, tmp_path):
        (tmp_path / "Plant.hmi.json").write_text("{half", encoding="utf-8")
        out = build(project, changed())
        assert out["status"] == "error" and out["error_kind"] == "RecordUnreadable"
        assert "cannot be used: it cannot be read" in out["error"]
        assert "Nothing was changed" in out["error"] and project.changing() == []

    def test_a_project_without_a_file_builds_and_says_what_follows(self):
        fake = Project(DECLARED, None)
        out = build(fake)
        assert out["status"] == "ok", out
        assert "record" not in out["data"]
        assert any("The project has no file yet" in n for n in out["data"]["notes"])

    def test_a_failed_build_leaves_the_record_and_the_pages(self, project, tmp_path):
        record = (tmp_path / "Plant.hmi.json").read_text(encoding="utf-8")
        rows = copy.deepcopy(project.rows)
        project.change["build"] = {"errors": 1, "warnings": 0, "messages": [
            {"severity": "error", "text": "C0032: bad", "object": "Main"}]}
        out = build(project, changed())
        assert out["status"] == "error" and out["error_kind"] == "CompileFailed"
        assert project.finished == "take_back" and project.rows == rows
        assert (tmp_path / "Plant.hmi.json").read_text(encoding="utf-8") == record

    def test_a_kept_widget_that_differs_from_the_plan_is_not_a_read_back_failure(self, project):
        edit_by_hand(project)
        out = build(project, changed(), on_conflict="keep")
        assert out["status"] == "ok" and out["data"]["read_back"] == "equal"

    def test_an_unknown_mode_is_refused_before_anything(self, project):
        out = build(project, changed(), on_conflict="merge")
        assert out["status"] == "error"
        assert out["error"].startswith("`on_conflict` is one of fail, keep, overwrite.")
        assert project.calls == []

    def test_dry_run_reads_and_writes_nothing(self, project, tmp_path):
        record = (tmp_path / "Plant.hmi.json").read_text(encoding="utf-8")
        out = build(project, changed(), dry_run=True)
        assert out["status"] == "ok" and project.calls == []
        assert (tmp_path / "Plant.hmi.json").read_text(encoding="utf-8") == record


def test_a_page_that_did_not_change_stays_in_the_record_through_every_template(tmp_path):
    """All templates, with trends and alarms, on three panels one after the
    other. The confirmation dialog is the same on two of them: it stays in
    the record, so the third build still knows it for its own."""
    import re
    from mcptoolkit_for_codesys.hmi import templates
    rows = []
    for found in re.finditer(r"^\s*([\w, ]+?)\s*:\s*([^:;=]+?)\s*(?::=[^;]*)?;",
                             templates.demo_program()["declaration"], re.M):
        rows += [{"name": n.strip(), "type": found.group(2).strip(), "section": "VAR"}
                 for n in found.group(1).split(",")]
    fake = Project({"PLC_PRG": rows}, str(tmp_path / "Plant.project"))
    fake.task_calls = ["PLC_PRG"]
    changes = []
    for panel in ("800x480", "480x800", "1280x800"):
        out = build(fake, templates.describe("all", panel)["description"])
        assert out["status"] == "ok", json.dumps(out)[:1500]
        changes.append({p["name"]: p["change"] for p in out["data"]["pages"]})
        record = json.loads((tmp_path / "Plant.hmi.json").read_text(encoding="utf-8"))
        assert sorted(record["pages"]) == sorted(fake.rows)
    assert set(changes[0].values()) == {"made"}
    assert changes[1]["Dlg_Confirm"] == "none" and changes[1]["Overview"] == "made again"
    assert changes[2]["Dlg_Confirm"] == "made again"


class TestFaceplateBuild:
    DECLARED = {
        "PRG_Station": [{"name": n, "type": t, "section": "VAR"} for n, t in (
            ("fbP101", "FB_Pump"), ("fbP102", "FB_Pump"), ("rLevel", "REAL"), ("rFlow", "REAL"),
            ("xValveInOpen", "BOOL"), ("xValveOutOpen", "BOOL"), ("xFlowing", "BOOL"),
            ("xRunning", "BOOL"), ("xFaulted", "BOOL"), ("xStart", "BOOL"), ("xStop", "BOOL"),
            ("xReset", "BOOL"))],
        "FB_Pump": [{"name": n, "type": t, "section": s} for n, t, s in (
            ("xLevelLow", "BOOL", "VAR_INPUT"), ("xOutletClosed", "BOOL", "VAR_INPUT"),
            ("xStart", "BOOL", "VAR_INPUT"), ("xStop", "BOOL", "VAR_INPUT"),
            ("xReset", "BOOL", "VAR_INPUT"), ("iMode", "INT", "VAR_INPUT"),
            ("xRun", "BOOL", "VAR_OUTPUT"), ("xFault", "BOOL", "VAR_OUTPUT"),
            ("xManual", "BOOL", "VAR_OUTPUT"), ("rCurrent", "REAL", "VAR_OUTPUT"))]}

    def test_the_example_builds_with_one_dialog_for_both_pumps(self, tmp_path):
        fake = Project(self.DECLARED, str(tmp_path / "Plant.project"))
        fake.task_calls = ["PRG_Station"]
        out = build(fake, station())
        assert out["status"] == "ok", out
        sent = fake.sent()[0]["pages"]
        assert [p["name"] for p in sent] == ["Pump_Confirm", "Pump", "Process"]
        assert sent[1]["interface"] == "VAR_IN_OUT\n\tinst : FB_Pump;\nEND_VAR"
        assert sent[1]["usage"] == "dialog"
        # The type was looked up, the parameter was not.
        asked = [a["target"] for op, a in fake.calls if op == "pou.list_variables"]
        assert "FB_Pump" in asked and "inst" not in asked
        # REAL picks the format of the value on the faceplate.
        assert {e["name"]: e for e in sent[1]["elements"]}["current__value"]["text"] == "%.1f A"

    def test_a_type_the_project_does_not_have_stops_before_any_change(self, tmp_path):
        declared = {k: v for k, v in self.DECLARED.items() if k != "FB_Pump"}
        fake = Project(declared, str(tmp_path / "Plant.project"))
        out = build(fake, station())
        assert out["status"] == "error" and out["error_kind"] == "VariablesNotResolved"
        assert out["problems"] == [
            "pages (Pump): the faceplate names the type FB_Pump, and the project has no "
            "object of that name. Name the function block or the structure the instances "
            "are of, or leave `type` out: then one dialog is made for each instance."]
        assert fake.changing() == []

    def test_a_member_the_type_does_not_have_stops_before_any_change(self, tmp_path):
        fake = Project(self.DECLARED, str(tmp_path / "Plant.project"))
        d = station()
        d["pages"][1]["widgets"][0]["items"][0]["var"] = "inst.xRuns"
        out = build(fake, d)
        assert out["status"] == "error" and out["error_kind"] == "VariablesNotResolved"
        assert "declares no variable xRuns" in json.dumps(out["findings"])
        assert fake.changing() == []

    def test_an_output_of_the_block_is_not_written(self, tmp_path):
        fake = Project(self.DECLARED, str(tmp_path / "Plant.project"))
        d = station()
        d["pages"][1]["widgets"][-1]["items"][0]["var"] = "inst.xRun"
        out = build(fake, d)
        assert out["status"] == "error", out
        assert "xRun" in json.dumps(out) and fake.changing() == []


# ---------------------------------------------------------------------------
# Adopt
# ---------------------------------------------------------------------------

FONT = {"name": "Arial", "size": 16.0, "bold": True, "italic": False, "color": "#1A1A1A"}
PLAIN = {"alarm_fill_color": "#FFCFCF", "alarm_frame_color": "#FF0000", "line_width": 1,
         "h_align": 1, "font": dict(adopt.DEFAULT_FONT)}
HAND = [
    dict(PLAIN, id=1, type="Rectangle", name="Head", x=0, y=0, width=800, height=48,
         text="Manual station", fill_color="#E6E6E6", frame_color="#BFBFBF", h_align=0,
         font=FONT),
    dict(PLAIN, id=2, type="Rectangle", name="LevelText", x=40, y=80, width=220, height=40,
         text="Level %.1f %%", text_variable="PRG.rLevel", fill_color="#F2F2F2",
         frame_color="#5A5A5A", h_align=2),
    dict(PLAIN, id=3, type="Ellipse", name="Lamp", x=300, y=80, width=40, height=40,
         fill_color="#BFBFBF", frame_color="#5A5A5A", alarm_variable="PRG.xRun",
         alarm_fill_color="#FFFFFF", alarm_frame_color="#FF0000"),
    {"id": 4, "type": "Polygon", "name": "Arrow", "points": [[400, 80], [440, 100], [400, 120]],
     "fill_color": "#808080", "frame_color": "#000000", "line_width": 1},
    {"id": 5, "type": "Line", "name": "Pipe", "points": [[40, 200], [400, 200]],
     "color": "#5A5A5A", "line_width": 3},
    {"id": 6, "type": "Button", "name": "StartBtn", "x": 40, "y": 300, "width": 160,
     "height": 64, "text": "Start", "color": "#505050", "h_align": 1, "font": FONT,
     "actions": [["click", "execute_st"], ["down", "write_variable"]]},
    dict(PLAIN, id=7, type="Rectangle", name="AutoSwitch", x=240, y=300, width=160, height=64,
         text="Auto", toggle_variable="PRG.xAuto", fill_color="#FFFFFF", frame_color="#000000"),
    {"id": 8, "type": "AlarmTable", "name": "Table", "x": 440, "y": 300, "width": 300,
     "height": 120},
    {"id": 9, "type": "Image", "name": "Logo", "x": 700, "y": 0, "width": 48, "height": 48,
     "image": "Pool.logo"},
]


class TestAdopt:
    @pytest.fixture(scope="class")
    def got(self):
        return adopt.adopt("Manual", copy.deepcopy(HAND),
                           {"width": 800, "height": 480, "usage": "visualization",
                            "background": None})

    def test_every_element_at_its_place_as_a_plain_element(self, got):
        page = got["screen"]["pages"][0]
        assert (page["name"], page["title"], page["level"]) == ("Manual", "Manual", 3)
        assert "widgets" not in page
        assert [el["name"] for el in page["elements"]] == [row["name"] for row in HAND]
        els = {el["name"]: el for el in page["elements"]}
        assert els["Head"] == {
            "type": "Rectangle", "name": "Head", "x": 0, "y": 0, "width": 800, "height": 48,
            "text": "Manual station", "fill_color": "#E6E6E6", "frame_color": "#BFBFBF",
            "h_align": "left", "font": FONT}
        assert els["Arrow"]["points"] == [[400, 80], [440, 100], [400, 120]]
        assert els["Pipe"] == {"type": "Line", "name": "Pipe", "color": "#5A5A5A",
                               "points": [[40, 200], [400, 200]], "line_width": 3}
        assert els["Logo"]["image"] == "Pool.logo"
        assert "id" not in els["Head"]
        assert got["screen"]["panel"] == {"width": 800, "height": 480}
        assert screen.problems(got["screen"]) == []

    def test_what_codesys_sets_by_itself_is_left_out(self, got):
        els = {el["name"]: el for el in got["screen"]["pages"][0]["elements"]}
        # An untouched font, the centred text, the white fill, the alarm
        # colours of an element without an alarm variable.
        assert set(els["AutoSwitch"]) == {"type", "name", "x", "y", "width", "height", "text",
                                          "toggle_variable"}
        assert "font" not in els["LevelText"] and els["LevelText"]["h_align"] == "right"
        assert "color" not in els["StartBtn"]
        # With an alarm variable the alarm colours matter, also the default one.
        assert els["Lamp"]["alarm_fill_color"] == "#FFFFFF"
        assert els["Lamp"]["alarm_frame_color"] == "#FF0000"

    def test_what_could_not_be_read_is_named_element_by_element(self, got):
        assert got["not_represented"] == [
            {"element": "StartBtn", "what": "its execute_st action on click: CODESYS does not "
             "let a script read the code. Add it to the element as `actions`"},
            {"element": "StartBtn", "what": "its write_variable action on down: CODESYS does "
             "not let a script read the variable and its limits. Add it to the element as "
             "`actions`"},
            {"element": "Table", "what": "its columns and control variables: set with "
             "`properties` (codesys.visu.element_properties reads them)"}]
        assert "actions" not in {el["name"]: el for el in
                                 got["screen"]["pages"][0]["elements"]}["StartBtn"]

    def test_elements_with_the_form_of_a_widget_are_proposed_not_changed(self, got):
        assert got["suggestions"] == [
            {"element": "LevelText", "widget": {"type": "value", "label": "Level", "value": {
                "var": "PRG.rLevel", "unit": "%", "decimals": 1}}},
            {"element": "AutoSwitch", "widget": {"type": "buttons", "items": [
                {"label": "Auto", "var": "PRG.xAuto", "action": "toggle"}]}}]

    def test_the_frame_is_off_and_the_missing_banner_is_said(self, got):
        assert got["screen"]["pages"][0]["frame"] == {
            "title": False, "banner": False, "navigation": False, "commands": False}
        assert any("N4" in note for note in got["notes"])
        result = check.check_screen(got["screen"])
        assert "N4" in [f["rule"] for f in result["findings"] if f["severity"] == "error"]
        # With the frame off the page has its whole area: nothing lies under a bar.
        assert not [f for f in result["findings"] if "lies under" in f["message"]]

    def test_it_plans_back_to_the_same_elements(self, got):
        d = copy.deepcopy(got["screen"])
        d["pages"][0]["elements"] = [el for el in d["pages"][0]["elements"]
                                     if el["type"] not in ("AlarmTable", "Image")]
        made = plan.make(d)
        assert made["pages"][0]["elements"] == d["pages"][0]["elements"]
        assert (made["pages"][0]["width"], made["pages"][0]["height"]) == (800, 480)

    def test_a_page_without_a_fixed_size_takes_the_extent_of_its_elements(self):
        got = adopt.adopt("Manual", copy.deepcopy(HAND[:5]), {"size": "auto"})
        assert got["screen"]["panel"] == {"width": 800, "height": 240}
        assert got["notes"][0] == ("The page has no fixed size. The description takes 800 by "
                                   "240, the extent of its elements: a built page has a fixed "
                                   "size.")

    def test_a_dialog_two_names_alike_and_an_interface_are_said(self):
        rows = copy.deepcopy(HAND[:2]) + [dict(HAND[1], id=20)] + [dict(HAND[3], name="")]
        got = adopt.adopt("Dlg", rows, {"width": 400, "height": 300, "usage": "dialog",
                                        "interface": "VAR_INPUT\n\tx : INT;\nEND_VAR"})
        assert got["screen"]["pages"][0]["usage"] == "dialog"
        assert any("is not built back as it is" in n for n in got["notes"])
        lost = {(row["element"], row["what"][:28]) for row in got["not_represented"]}
        assert ("LevelText", "2 elements have this name. C") in lost
        assert ("element 4", "it has no name") in lost
        assert ("(page)", "its interface: VAR_INPUT x :") in lost


class TestAdoptTool:
    def test_it_only_reads(self):
        assert "codesys.hmi.adopt" in _READ_ONLY
        from mcptoolkit_for_codesys import file_access
        assert "codesys.hmi.adopt" not in file_access.FILE_ARGS

    def test_it_reads_the_page_and_changes_nothing(self):
        fake = Project(DECLARED, None)
        fake.rows["Manual"] = copy.deepcopy(HAND)

        async def call(op, args, timeout_s=60.0, inner=fake.call):
            if op == "visu.page":
                fake.calls.append((op, args))
                return Answer({"width": 800, "height": 480, "usage": "visualization"})
            if op == "visu.elements":
                assert args["detail"] is True
                got = await inner(op, args, timeout_s)
                got.data["visu"] = "Device/Plc Logic/Application/Manual"
                return got
            return await inner(op, args, timeout_s)
        fake.call = call
        out = run_tool("codesys.hmi.adopt", {"visu": "Manual", "level": 2}, fake)
        assert out["status"] == "ok", out
        data = out["data"]
        assert data["elements"] == 9 and data["screen"]["pages"][0]["level"] == 2
        assert data["screen"]["pages"][0]["name"] == "Manual"
        assert [f["rule"] for f in data["check"]["errors"]].count("N4") == 1
        assert "Nothing was changed" in data["note"] and "`on_conflict: \"overwrite\"`" \
            in data["note"]
        assert [op for op, _a in fake.calls] == ["visu.info", "visu.elements", "visu.page"]

    def test_without_visualization_scripting_it_says_so_once(self):
        fake = Project(DECLARED, None, fail={"visu.info": "this CODESYS has no visu driver"})
        out = run_tool("codesys.hmi.adopt", {"visu": "Manual"}, fake)
        assert out["status"] == "error" and out["error_kind"] == "NotAvailable"
        assert out["error"].startswith("codesys.hmi.adopt needs the visualization scripting "
                                       "of CODESYS, which this CODESYS does not have")
        assert [op for op, _a in fake.calls] == ["visu.info"]

    def test_a_page_that_is_not_there_is_said(self):
        out = run_tool("codesys.hmi.adopt", {"visu": "Nope"}, Project(DECLARED, None))
        assert out["status"] == "error"
        assert out["error"].startswith("The visualization Nope could not be read")
        assert run_tool("codesys.hmi.adopt", {}, Project(DECLARED, None))["error"].startswith(
            "Give `visu`")


class TestTemplateTool:
    def test_the_process_example_comes_with_its_code(self):
        out = run_tool("codesys.hmi.template", {"template": "process", "panel": "1024x600"})
        assert out["status"] == "ok", out
        data = out["data"]
        assert [p["name"] for p in data["screen"]["pages"]] == ["Process", "Pump"]
        assert data["code"]["function_block"]["name"] == "FB_Pump"
        assert data["code"]["program"]["name"] == "PRG_Station"
        assert data["check"] == {"errors": [], "warnings": []}
        assert data["left_out"] == ["The motor current on the faceplate: the dialog has no "
                                    "room for it on this panel."]
        listed = run_tool("codesys.hmi.template", {})["data"]
        assert [e["name"] for e in listed["examples"]] == ["process"]

    def test_a_panel_it_has_no_room_on_is_said(self):
        out = run_tool("codesys.hmi.template", {"template": "process", "panel": "480x272"})
        assert out["status"] == "error"
        assert out["error"] == ("The example has no room on the panel 480x272. It fits from "
                                "800x480 and 480x800 up.")
        assert out["problems"]


# ---------------------------------------------------------------------------
# What the watcher reads of an input action
# ---------------------------------------------------------------------------

class Node:
    def __init__(self, path, children=()):
        self.Path = path
        self.kids = list(children)
        self.ChildCount = len(self.kids)

    def GetChild(self, i):
        return self.kids[i]

    def FindChildNodeByPath(self, path):
        for kid in self.kids:
            if kid.Path == path:
                return kid
        return None


class Element:
    def __init__(self, root):
        self.root = root
        self.ReadOnlyElement = self

    def GetPropertyRootNode(self):
        return self.root


def test_the_events_and_kinds_of_input_actions_are_read():
    config = Node("Input configuration", [
        Node("Input configuration.OnMouseClick", [
            Node("Input configuration.OnMouseClick.Open Dialog"),
            Node("Input configuration.OnMouseClick.Execute ST-Code")]),
        Node("Input configuration.OnMouseDown", [
            Node("Input configuration.OnMouseDown.Change Shown Visualization")]),
        Node("Input configuration.OnMouseUp"),
        Node("Input configuration.Toggle"),
        Node("Input configuration.OnValueChanged", [
            Node("Input configuration.OnValueChanged.Something New")])])
    el = Element(Node("", [Node("Position"), config]))
    assert visu_h._action_kinds(el) == [
        ["click", "open_dialog"], ["click", "execute_st"], ["down", "change_visualization"],
        ["value_changed", "something_new"]]
    assert visu_h._action_kinds(Element(Node("", [Node("Position")]))) == []

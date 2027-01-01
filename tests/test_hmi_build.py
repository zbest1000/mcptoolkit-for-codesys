"""Building an HMI from a screen description: the components, the helper
program, the plan, the ten templates on every panel, the live values, and
the three tools against a CODESYS that is played by a fake."""
from __future__ import annotations

import asyncio
import copy
import json
import os
import types

import pytest

from mcptoolkit_for_codesys.hmi import (check, components, layout, live, plan, screen,
                                        templates, tokens)
from mcptoolkit_for_codesys.hmi.helper_st import NOTE, Helper, st_real, st_string
from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext, _READ_ONLY

PANELS = tokens.panel_names()


def one_page(widgets, panel="1280x800", **more):
    return dict({"panel": panel, "pages": [{"name": "Main", "title": "Main", "level": 3,
                                            "widgets": widgets}]}, **more)


def elements_of(made, page="Main"):
    for row in made["pages"] + made["dialogs"]:
        if row["name"] == page:
            return {el["name"]: el for el in row["elements"]}
    raise AssertionError("no page %s" % page)


def clean(made):
    """Every planned page passes the design check with no error and no warning."""
    found = []
    for page in made["pages"] + made["dialogs"]:
        result = check.check_elements(
            page["elements"], page["name"], page["width"], page["height"], page["background"],
            page.get("level"), made["panel"]["step"], made["palette"],
            banner=page["usage"] != "dialog", regions=page.get("regions"))
        found += ["%s %s %s" % (page["name"], f["rule"], f["message"])
                  for f in result["findings"] if f["severity"] in ("error", "warning")]
    return found


# ---------------------------------------------------------------------------
# The description
# ---------------------------------------------------------------------------

class TestDescription:
    def test_every_problem_is_reported_at_once_with_its_place(self):
        bad = {"panel": "1280x800", "pages": [
            {"name": "Main", "title": "Main", "widgets": [
                {"id": "a", "type": "value", "at": [1, 1, 2, 2]},
                {"id": "b", "type": "dial", "at": [3, 1, 2, 2]},
                {"id": "c", "type": "buttons", "at": [5, 1, 2, 2],
                 "items": [{"label": "Go"}]}]}]}
        found = screen.problems(bad)
        assert len(found) == 3
        assert "widgets[0]" in found[0] and "'value' is a required property" in found[0]
        assert "widgets[1]" in found[1] and "dial" in found[1] and "analog" in found[1]
        assert "widgets[2].items[0] (Go)" in found[2] and "`var`" in found[2]

    def test_a_button_takes_one_of_var_open_and_user(self):
        both = one_page([{"id": "b", "type": "buttons", "at": [1, 1, 2, 2], "items": [
            {"label": "Go", "var": "P.x", "user": "login"}]}])
        assert "has var and user" in screen.problems(both)[0]
        only = one_page([{"id": "b", "type": "buttons", "at": [1, 1, 2, 2], "items": [
            {"label": "Log in", "user": "login"}]}])
        assert screen.problems(only) == []

    def test_the_check_and_the_plan_agree_on_the_frame(self):
        """No machine command, no command bar: the content takes its room."""
        d = one_page([{"id": "t", "type": "text", "at": [1, 1, 4, 2], "text": "Hello"}])
        assert screen.frame_parts(d, d["pages"][0]) == {
            "title": True, "banner": True, "navigation": False, "commands": False}
        d["machine"] = {"start": "P.xStart"}
        assert screen.frame_parts(d, d["pages"][0])["commands"] is True
        made = plan.make(d)
        assert made["pages"][0]["regions"]["command_bar"] is not None
        assert "frame__cmd_start" in elements_of(made)

    def test_the_time_placeholder_takes_no_variable(self):
        from mcptoolkit_for_codesys.hmi import text
        assert text.placeholders("%t[HH:mm:ss]") == []
        assert text.sample("%t[HH:mm:ss]") == "88:88:88"
        assert [p["kind"] for p in text.placeholders("%t[HH:mm] %d")] == ["d"]


# ---------------------------------------------------------------------------
# The helper program
# ---------------------------------------------------------------------------

class TestHelper:
    def test_the_program_text(self):
        helper = Helper("PRG_HMI")
        helper.where = {"page": "Main", "widget": "level"}
        assert helper.real("GVL.iCount") == "PRG_HMI.rV1"
        assert helper.real("GVL.iCount") == "PRG_HMI.rV1"          # once
        assert helper.offset("GVL.rLevel", 0, 100, 200, negative=True) == "PRG_HMI.iP1"
        assert helper.select(["GVL.rLevel >= 90.0", "GVL.rLevel >= 80.0"]) == "PRG_HMI.iS1"
        assert helper.count(["GVL.xA", "GVL.xB"], "iAlarms2") == "PRG_HMI.iAlarms2"
        text = helper.text()
        assert text["declaration"].split("\n")[:2] == ["PROGRAM PRG_HMI", "VAR"]
        assert "not this program" in text["declaration"].split("\n")[2]
        assert text["declaration"].split("\n")[3:] == [
            "\trV1 : REAL;", "\tiP1 : INT;", "\tiS1 : INT;", "\tiAlarms2 : INT;", "END_VAR"]
        assert text["implementation"].split("\n") == [
            "rV1 := TO_REAL(GVL.iCount);",
            "iP1 := -REAL_TO_INT(LIMIT(0.0, (TO_REAL(GVL.rLevel) - 0.0) / 100.0, 1.0) * 200.0);",
            "IF GVL.rLevel >= 90.0 THEN", "\tiS1 := 1;",
            "ELSIF GVL.rLevel >= 80.0 THEN", "\tiS1 := 2;",
            "ELSE", "\tiS1 := 0;", "END_IF",
            "iAlarms2 := BOOL_TO_INT(GVL.xA) + BOOL_TO_INT(GVL.xB);"]
        # A line of the program leads back to the widget it serves.
        assert text["lines"]["i3"] == {"page": "Main", "widget": "level"}
        assert text["lines"]["d4"] == {"page": "Main", "widget": "level"}

    def test_the_program_only_reads_the_plant(self):
        """A program may not write a variable of another program: commands
        are run by the confirmation dialog, which may."""
        helper = Helper()
        assert helper.command("P.xStop", "tap", None, "Stop?") == 1
        assert helper.command("P.xStop", "tap", None, "Stop?") == 1
        assert helper.command("P.iMode", "write", 1, "Auto?") == 2
        assert helper.command("P.xBypass", "toggle") == 3
        assert not helper.used
        down, up = helper.command_code()
        assert down == ("CASE iCommand OF\n\t1: P.xStop := TRUE;\n\t2: P.iMode := 1;\n"
                        "\t3: P.xBypass := NOT P.xBypass;\nEND_CASE")
        assert up == "CASE iCommand OF\n\t1: P.xStop := FALSE;\nEND_CASE"

    def test_literals(self):
        assert st_real(5) == "5.0" and st_real(0.5) == "0.5" and st_real(1e-9) == "1.0E-9"
        assert st_string("It's $5") == "'It$'s $$5'"


# ---------------------------------------------------------------------------
# Components
# ---------------------------------------------------------------------------

LEVEL = {"var": "P.rLevel", "label": "Level", "unit": "%", "decimals": 1, "min": 0, "max": 100,
         "lo": 20, "hi": 80, "lolo": 10, "hihi": 90}

EVERY_WIDGET = [
    {"id": "val", "type": "value", "at": [1, 1, 2, 2], "value": dict(LEVEL, quality="P.xOk")},
    {"id": "ai", "type": "analog", "at": [3, 1, 2, 4], "value": LEVEL, "setpoint": "P.rSp"},
    {"id": "st", "type": "status", "at": [5, 1, 3, 2], "title": "Pump",
     "items": [{"label": "State", "var": "P.xRun", "on_text": "Running", "off_text": "Stopped"}]},
    {"id": "il", "type": "interlocks", "at": [8, 1, 3, 2],
     "items": [{"label": "Level low", "var": "P.xLow"}]},
    {"id": "bt", "type": "buttons", "at": [1, 3, 2, 2], "title": "Pump", "items": [
        {"label": "Start", "var": "P.xStart", "feedback": "P.xRun"},
        {"label": "Stop", "var": "P.xStop", "confirm": True}]},
    {"id": "sw", "type": "switch", "at": [5, 3, 3, 2], "var": "P.xLight", "label": "Light"},
    {"id": "md", "type": "mode", "at": [8, 3, 3, 2], "var": "P.iMode",
     "options": ["Manual", "Auto"], "values": [0, 1], "confirm": True},
    {"id": "sp", "type": "setpoint", "at": [1, 5, 4, 2], "step": 1, "actual": LEVEL,
     "value": {"var": "P.rSp", "label": "Setpoint", "unit": "%", "decimals": 1, "min": 10,
               "max": 90}},
    {"id": "tr", "type": "trend", "at": [5, 5, 4, 4], "series": [{"value": LEVEL}]},
    {"id": "al", "type": "alarms", "at": [9, 5, 4, 4]},
    {"id": "tx", "type": "text", "at": [1, 7, 4, 2], "text": "A note for the operator."},
    {"id": "ln", "type": "line", "at": [11, 1, 2, 4], "stations": [
        {"name": "Tank", "symbol": "tank_vertical", "value": LEVEL},
        {"name": "Pump", "symbol": "pump_centrifugal", "on": "P.xRun", "fault": "P.xFault"}]},
]
ALARMS = [{"id": 1, "tag": "T-100", "text": "T-100 level very high", "priority": 1,
           "var": "P.rLevel", "kind": "upper", "limit": 90, "min_pending_time": "T#1S"},
          {"id": 2, "tag": "T-100", "text": "T-100 level high", "priority": 3,
           "var": "P.rLevel", "kind": "upper", "limit": 80, "min_pending_time": "T#1S"}]


@pytest.fixture(scope="module")
def made():
    return plan.make(one_page(copy.deepcopy(EVERY_WIDGET), alarms=copy.deepcopy(ALARMS)))


class TestComponents:
    def test_every_element_is_named_after_its_widget_and_stays_in_its_tile(self, made):
        page = made["pages"][0]
        d = one_page(EVERY_WIDGET)
        for widget in EVERY_WIDGET:
            names = page["widgets"][widget["id"]]
            assert names, widget["id"]
            box = layout.tile(made["panel"], widget["at"], None, False, False)
            for name in names:
                assert name.startswith(widget["id"] + "__"), name
                el = elements_of(made)[name]
                if el.get("points"):
                    xs = [p[0] for p in el["points"]]
                    ys = [p[1] for p in el["points"]]
                    x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
                else:
                    x0, y0 = el["x"], el["y"]
                    x1, y1 = x0 + el["width"], y0 + el["height"]
                assert box["x"] <= x0 and x1 <= box["x"] + box["width"], (name, el, box)
                assert box["y"] <= y0 and y1 <= box["y"] + box["height"], (name, el, box)
        assert len(set(e["name"] for e in page["elements"])) == len(page["elements"])
        assert screen.problems(d) == []

    def test_the_page_passes_the_design_check(self, made):
        assert clean(made) == []

    def test_real_elements_where_codesys_has_them(self, made):
        els = elements_of(made)
        assert els["bt__b0"]["type"] == "Button"
        assert els["tr__trend"]["type"] == "Trend"
        assert els["tr__trend"]["properties"] == {"Trend recording": "Trend_Main_tr"}
        assert made["trends"] == [{"trend": "Trend_Main_tr", "variables": [
            {"variable": "P.rLevel", "description": "Level", "color": "#1A1A1A"}]}]
        assert els["al__table"]["type"] == "AlarmTable"
        assert els["frame__banner"]["type"] == "AlarmBanner"
        # Nothing was left out. What the page cannot show is said.
        starts = sorted(n.split(":")[0][:28] for n in made["notes"])
        assert starts == ["Main, widget ln", "Main, widget tr", "The alarm list shows the tim",
                          "The alarm mark and the count"], made["notes"]

    def test_the_fallbacks_say_so(self):
        d = one_page(copy.deepcopy(EVERY_WIDGET), alarms=copy.deepcopy(ALARMS))
        made = plan.make(d, native={"banner": False, "table": False, "trend": False})
        els = elements_of(made)
        assert "tr__trend" not in els and els["tr__v0"]["text_variable"] == "P.rLevel"
        assert "al__table" not in els and els["al__a0_text"]["text"] == "T-100 level very high"
        assert els["frame__banner_t1"]["text"] == "T-100 level very high"
        assert els["frame__banner_t1"]["invisible_variable"] == "PRG_HMI.iBannerLine <> 1"
        notes = " ".join(made["notes"])
        assert "no trend element" in notes and "no alarm table element" in notes
        assert "no alarm banner element" in notes
        assert clean(made) == []

    def test_a_button_is_a_button_with_an_outline_behind_it(self, made):
        els = elements_of(made)
        edge, face = els["bt__b0_edge"], els["bt__b0"]
        assert (edge["x"], edge["y"], edge["width"], edge["height"]) == (
            face["x"] - 1, face["y"] - 1, face["width"] + 2, face["height"] + 2)
        assert face["width"] >= 48 and face["height"] >= 48
        assert face["tap_variable"] == "P.xStart"
        # Feedback is a shape that is there or not, not a colour.
        assert els["bt__b0_fb"]["invisible_variable"] == "NOT P.xRun"

    def test_stop_and_a_mode_change_are_asked_about_first(self, made):
        els = elements_of(made)
        stop = els["bt__b1"]["actions"]
        assert stop == [{"kind": "open_dialog", "dialog": "Dlg_Confirm",
                         "parameters": {"sText": "'Pump: Stop?'", "iCommand": "1"}}]
        auto = els["md__o1"]["actions"][0]
        assert auto["parameters"] == {"sText": "'Mode: change to Auto?'", "iCommand": "3"}
        # The option that is set carries a bar: a shape.
        assert els["md__o1_set"]["invisible_variable"] == "P.iMode <> 1"
        dialog = elements_of(made, "Dlg_Confirm")
        ok = dialog["dlg__ok"]["actions"]
        assert [(a["kind"], a["event"]) for a in ok] == [
            ("execute_st", "down"), ("execute_st", "up"), ("execute_st", "leave"),
            ("close_dialog", "click")]
        assert "\t1: P.xStop := TRUE;" in ok[0]["code"] and "\t3: P.iMode := 1;" in ok[0]["code"]
        assert ok[1]["code"] == "CASE iCommand OF\n\t1: P.xStop := FALSE;\nEND_CASE"
        assert dialog["dlg__text"]["text_variable"] == "sText"
        confirm = [p for p in made["dialogs"] if p["name"] == "Dlg_Confirm"][0]
        assert "sText : STRING(80);" in confirm["interface"]
        assert "iCommand : INT;" in confirm["interface"]

    def test_a_switch_without_confirmation_writes_at_once(self, made):
        els = elements_of(made)
        assert els["sw__o1"]["actions"] == [{"kind": "execute_st", "code": "P.xLight := TRUE;"}]
        assert els["sw__o0_set"]["invisible_variable"] == "P.xLight"

    def test_the_setpoint_opens_the_keypad_of_codesys_with_its_limits(self, made):
        els = elements_of(made)
        assert els["sp__entry"]["actions"] == [{
            "kind": "write_variable", "variable": "P.rSp", "title": "Setpoint",
            "min": "10.0", "max": "90.0"}]
        assert els["sp__entry"]["text"] == "%.1f %%"
        assert els["sp__plus"]["actions"][0]["code"] == \
            "P.rSp := LIMIT(10.0, P.rSp + 1.0, 90.0);"
        assert els["sp__actual"]["text"] == "Actual %.1f %%"

    def test_the_value_has_a_quality_state_and_a_range_state(self, made):
        els = elements_of(made)
        assert els["val__value"]["invisible_variable"] == "NOT P.xOk"
        assert els["val__bad"]["text"] == "****"
        assert els["val__bad"]["invisible_variable"] == "P.xOk"
        assert els["val__range"]["text"] == "Out of range"
        assert "P.rLevel < 0.0 OR P.rLevel > 100.0" in made["helper"]["implementation"]

    def test_the_analog_indicator_moves_and_turns_into_the_alarm_mark(self, made):
        els = elements_of(made)
        track, band, pointer = els["ai__track"], els["ai__band"], els["ai__pointer"]
        length = track["height"]
        # The normal band is the lo to hi part of the track.
        assert band["height"] == round(length * 0.6)
        assert band["y"] == track["y"] + round(length * 0.2)
        assert "ai__lolo" in els and "ai__hihi" in els
        move = pointer["move_y_variable"]
        name = move.split(".")[1]
        assert ("%s := -REAL_TO_INT(LIMIT(0.0, (TO_REAL(P.rLevel) - 0.0) / 100.0, 1.0) * %s);"
                % (name, st_real(length))) in made["helper"]["implementation"]
        # In a limit alarm the pointer is the mark of the alarm's priority:
        # its colour, its shape and its number.
        state = pointer["invisible_variable"].split(" ")[0]
        outer, inner = els["ai__alarm1"], els["ai__alarm2"]
        assert outer["invisible_variable"] == state + " <> 1"
        assert outer["fill_color"] == tokens.alarm(tokens.palette(), 1)["color"]
        assert inner["fill_color"] == tokens.alarm(tokens.palette(), 3)["color"]
        assert len(outer["points"]) == 4 and len(inner["points"]) == 3     # square, triangle
        assert els["ai__alarm1_n"]["text"] == "1" and els["ai__alarm2_n"]["text"] == "3"
        assert outer["move_y_variable"] == move
        # A mark stands for an alarm that is configured: the limits 90 and 80
        # have one each. The low limits have none, and so no mark.
        assert "IF P.rLevel >= 90.0 THEN" in made["helper"]["implementation"]
        assert "P.rLevel <= 10.0" not in made["helper"]["implementation"]
        assert els["ai__setpoint"]["move_y_variable"] != move

    def test_status_and_interlocks_are_words_and_shapes(self, made):
        els = elements_of(made)
        assert els["st__s0_on"]["text"] == "Running"
        assert els["st__s0_on"]["invisible_variable"] == "NOT P.xRun"
        assert els["st__s0_off"]["text"] == "Stopped"
        assert els["st__s0_off"]["invisible_variable"] == "P.xRun"
        assert els["il__s0_on"]["text"] == "Blocks" and els["il__s0_off"]["text"] == "Free"
        # No green, no red: a brighter fill and a dark mark.
        pal = tokens.palette()
        assert els["st__s0_mark"]["alarm_fill_color"] == pal["equip_on"]
        assert els["il__s0_mark"]["alarm_fill_color"] == pal["line"]

    def test_a_symbol_with_a_curve_comes_from_the_image_pool_by_its_hash(self, made):
        els = elements_of(made)
        image = els["ln__st0_sym_off"]
        assert image["type"] == "Image" and image["image"].startswith("IP_HMI.tank_vertical_")
        pictures = made["images"]["pictures"]
        key = image["image"].split(".", 1)[1]
        assert pictures[key].startswith("<svg")
        again = plan.make(one_page(copy.deepcopy(EVERY_WIDGET), alarms=copy.deepcopy(ALARMS)))
        assert sorted(again["images"]["pictures"]) == sorted(pictures)
        # The pump has no curve our elements cannot draw... or it has: either
        # way it shows its state by fill, and its fault by the priority mark.
        assert "ln__st1_fault" in els and els["ln__st1_fault_n"]["text"] == "2"

    def test_a_widget_that_does_not_fit_says_what_it_needs(self):
        d = one_page([{"id": "ai", "type": "analog", "at": [1, 1, 1, 1], "value": LEVEL},
                      {"id": "b", "type": "buttons", "at": [2, 1, 1, 1], "items": [
                          {"label": "Start the long program", "var": "P.x"}]}])
        with pytest.raises(plan.PlanError) as err:
            plan.make(d)
        assert len(err.value.problems) == 2
        assert err.value.problems[0].startswith("Main, widget ai: ")
        assert "needs" in err.value.problems[0] and "more cells" in err.value.problems[0]
        assert err.value.problems[1].startswith("Main, widget b: ")

    def test_the_process_diagram_is_drawn(self):
        # tests/test_hmi_process.py holds the tests of the diagram itself.
        d = one_page([{"id": "p", "type": "process", "at": [1, 1, 6, 4],
                       "items": [{"id": "a", "symbol": "valve", "x": 10, "y": 10}]}])
        assert "p__a_s1" in elements_of(plan.make(d))

    def test_the_type_of_a_variable_picks_the_format(self):
        d = one_page([{"id": "v", "type": "value", "at": [1, 1, 3, 2],
                       "value": {"var": "P.iCount", "unit": "pcs"}}])
        assert elements_of(plan.make(d, {"P.iCount": "INT"}))["v__value"]["text"] == "%d pcs"
        real = elements_of(plan.make(d, {"P.iCount": "REAL"}))["v__value"]
        assert real["text"] == "%.1f pcs" and real["text_variable"] == "P.iCount"
        unknown = plan.make(d, {})
        assert elements_of(unknown)["v__value"]["text_variable"] == "PRG_HMI.rV1"
        assert "rV1 := TO_REAL(P.iCount);" in unknown["helper"]["implementation"]
        with pytest.raises(plan.PlanError) as err:
            plan.make(d, {"P.iCount": "BOOL"})
        assert "is a BOOL" in err.value.problems[0]


# ---------------------------------------------------------------------------
# The frame
# ---------------------------------------------------------------------------

def three_pages(panel="1280x800"):
    return templates.describe(["overview", "unit", "detail", "alarms"], panel)["description"]


class TestFrame:
    def test_every_page_has_the_same_frame(self):
        made = plan.make(three_pages())
        boxes = {}
        for page in made["pages"]:
            els = {e["name"]: e for e in page["elements"]}
            for name in ("frame__top", "frame__title", "frame__clock", "frame__user",
                         "frame__banner", "frame__nav", "frame__nav_home", "frame__nav_back",
                         "frame__commands", "frame__cmd_start", "frame__cmd_stop",
                         "frame__mode0", "frame__banner_open", "frame__alarm_count"):
                el = els[name]
                box = (el["x"], el["y"], el["width"], el["height"])
                assert boxes.setdefault(name, box) == box, (page["name"], name)
        els = elements_of(made, "Detail")
        assert els["frame__title"]["text"] == "Detail"
        assert els["frame__crumb"]["text"] == "Overview / Unit"
        assert els["frame__clock"]["text"] == "%t[HH:mm:ss]"
        assert els["frame__user"]["text_variable"] == "VisuElems.CurrentUserName"
        assert els["frame__state1"]["text"] == "Fault"
        assert els["frame__state1"]["invisible_variable"] == "PRG_HMI.iState <> 1"
        assert els["frame__state0"]["text"] == "Stopped"

    def test_home_up_and_back(self):
        made = plan.make(three_pages())
        detail, home = elements_of(made, "Detail"), elements_of(made, "Overview")
        assert detail["frame__nav_home"]["actions"] == [
            {"kind": "change_visualization", "visualization": "Overview"}]
        assert detail["frame__nav_up"]["actions"] == [
            {"kind": "change_visualization", "visualization": "Unit"}]
        assert detail["frame__nav_back"]["actions"] == [
            {"kind": "change_visualization", "go": "previous"}]
        assert "frame__nav_up" not in home            # no parent: the place stays empty
        assert "frame__nav_here" in home and "frame__nav_here" in detail
        assert home["frame__nav_here"]["y"] != detail["frame__nav_here"]["y"]

    def test_the_banner_counts_marks_and_opens_the_alarm_page(self):
        made = plan.make(three_pages())
        els = elements_of(made, "Unit")
        assert els["frame__banner_open"]["actions"] == [
            {"kind": "change_visualization", "visualization": "Alarms"}]
        assert els["frame__alarm_count"]["text_variable"] == "PRG_HMI.iAlarms"
        assert els["frame__alarm1"]["invisible_variable"] == "PRG_HMI.iAlarmTop <> 1"
        code = made["helper"]["implementation"]
        assert "iAlarms1 := BOOL_TO_INT(PLC_PRG.rLevel >= 90.0);" in code
        assert "iAlarms := iAlarms1 + iAlarms2 + iAlarms3 + iAlarms4;" in code
        # The page an alarm belongs to carries the alarm's mark on its button.
        assert els["frame__nav_p_Unit_a1"]["invisible_variable"] == "PRG_HMI.iPage_Unit <> 1"
        assert els["frame__nav_p_Detail_a2"]["invisible_variable"] == "PRG_HMI.iPage_Detail <> 1"

    def test_stop_and_mode_in_the_command_bar_are_confirmed_start_is_not(self):
        els = elements_of(plan.make(three_pages()), "Overview")
        assert els["frame__cmd_start"]["tap_variable"] == "PLC_PRG.xStart"
        assert els["frame__cmd_stop"]["actions"][0]["parameters"]["sText"] == \
            "'Stop the machine?'"
        assert els["frame__mode1"]["actions"][0]["parameters"]["sText"] == \
            "'Mode: change to Auto?'"

    def test_a_short_navigation_gets_a_menu_page(self):
        got = templates.describe("all", "272x480")
        made = plan.make(got["description"])
        names = [p["name"] for p in made["pages"]]
        assert names[-1] == "Menu" and made["pages"][-1]["generated"] is True
        els = elements_of(made, "Overview")
        assert [n for n in ("frame__nav_home", "frame__nav_back", "frame__nav_menu")
                if n in els] == ["frame__nav_home", "frame__nav_back", "frame__nav_menu"]
        menu = elements_of(made, "Menu")
        opened = [e["actions"][0]["visualization"] for e in menu.values()
                  if e["name"].startswith("menu__b") and e["type"] == "Button"]
        assert sorted(opened) == sorted(n for n in names if n != "Menu")
        assert any("Menu" in note for note in made["notes"])


# ---------------------------------------------------------------------------
# The templates
# ---------------------------------------------------------------------------

class TestTemplates:
    @pytest.mark.parametrize("panel", PANELS)
    def test_every_template_passes_the_check_on_this_panel(self, panel):
        """Zero errors and zero warnings, for the description and for the
        elements it compiles to, alone and as one HMI."""
        for names in [[name] for name in templates.NAMES] + ["all"]:
            got = templates.describe(names, panel)
            d = got["description"]
            assert screen.problems(d) == [], (panel, names)
            result = check.check_screen(d)
            found = [(f["rule"], f["message"]) for f in result["findings"]
                     if f["severity"] in ("error", "warning")]
            assert found == [], (panel, names)
            made = plan.make(d)
            assert clean(made) == [], (panel, names)
            for page in d["pages"]:
                assert page["name"] in [p["name"] for p in made["pages"]]

    def test_portrait_panels_are_in_the_table(self):
        portrait = [name for name in PANELS if tokens.panel(name)["portrait"]]
        assert len(portrait) == 10 and "480x800" in portrait and "1080x1920" in portrait

    def test_what_has_no_room_is_named_not_squeezed(self):
        big = templates.describe("overview", "1920x1080")
        small = templates.describe("overview", "480x272")
        assert big["left_out"] == {}
        assert [w["id"] for w in big["description"]["pages"][0]["widgets"]] == [
            "line", "ai1", "ai2", "ai3", "ai4", "alarms"]
        assert small["left_out"]["Overview"]
        kept = [w["id"] for w in small["description"]["pages"][0]["widgets"]]
        assert kept and set(kept) | set(small["left_out"]["Overview"]) == {
            "line", "ai1", "ai2", "ai3", "ai4", "alarms"}

    def test_the_machine_can_always_be_run(self):
        """A panel too low for a command bar gets the machine commands as
        widgets of the unit page."""
        got = templates.describe("all", "480x272")
        pages = {p["name"]: p for p in got["description"]["pages"]}
        assert all(p["frame"] == {"commands": False} for p in pages.values())
        unit = {w["id"]: w for w in pages["Unit"]["widgets"]}
        assert [i["label"] for i in unit["machine"]["items"]] == ["Start", "Stop", "Reset"]
        assert unit["machine"]["items"][1]["confirm"] is True
        assert unit["machine_mode"]["confirm"] is True
        wide = templates.describe("all", "1280x800")["description"]
        assert all("frame" not in p for p in wide["pages"])

    def test_one_grid_and_one_frame_for_every_page(self):
        d = templates.describe("all", "800x480")["description"]
        assert len({tuple(p["grid"]) for p in d["pages"]}) == 1
        assert d["start"] == "Overview"
        by = {p["name"]: p for p in d["pages"]}
        assert by["Unit"]["parent"] == "Overview" and by["Detail"]["parent"] == "Unit"
        assert by["AlarmHistory"]["parent"] == "Alarms"
        assert [by[n]["level"] for n in ("Overview", "Unit", "Detail", "Service")] == [1, 2, 3, 4]

    def test_an_unknown_template_is_named(self):
        with pytest.raises(ValueError) as err:
            templates.describe("dashboard", "800x480")
        assert "There is no template 'dashboard'" in str(err.value)
        assert "overview" in str(err.value)

    def test_the_demo_program_declares_what_the_demo_reads(self):
        program = templates.demo_program()
        d = templates.describe("all", "1280x800")["description"]
        made = plan.make(d)
        used = set()
        for page in made["pages"] + made["dialogs"]:
            for use in check._element_uses(page["elements"], None):
                used.update(p for p in check._vars_in(use["var"]) if p.startswith("PLC_PRG."))
        for line in made["helper"]["implementation"].split("\n"):
            used.update(p for p in check._vars_in(line) if p.startswith("PLC_PRG."))
        assert len(used) > 25
        for path in sorted(used):
            name = path.split(".")[1]
            assert name in program["declaration"], path

    def test_a_model_from_the_variables_of_a_project(self):
        table = {"PLC_PRG": [
            {"name": "rLevel", "type": "REAL", "section": "VAR"},
            {"name": "rLevelSp", "type": "REAL", "section": "VAR"},
            {"name": "xStart", "type": "BOOL", "section": "VAR"},
            {"name": "xStop", "type": "BOOL", "section": "VAR"},
            {"name": "xRunning", "type": "BOOL", "section": "VAR"},
            {"name": "xPump1Run", "type": "BOOL", "section": "VAR"},
            {"name": "xPump1Fault", "type": "BOOL", "section": "VAR"},
            {"name": "xPump1Start", "type": "BOOL", "section": "VAR"},
            {"name": "xPump1Stop", "type": "BOOL", "section": "VAR"},
            {"name": "xEStop", "type": "BOOL", "section": "VAR"},
            {"name": "xDoorClosed", "type": "BOOL", "section": "VAR"},
            {"name": "cMax", "type": "INT", "section": "VAR CONSTANT"},
            {"name": "tDelay", "type": "TIME", "section": "VAR"}]}
        got = templates.model_from_variables(table, "Line 1")
        model = got["model"]
        assert model["machine"]["start"] == "PLC_PRG.xStart"
        assert model["machine"]["states"] == [{"on": "PLC_PRG.xRunning", "text": "Running"}]
        assert [a["var"] for a in model["analogs"]] == ["PLC_PRG.rLevel"]
        assert model["analogs"][0]["unit"] == "%"
        assert model["setpoints"][0]["value"]["var"] == "PLC_PRG.rLevelSp"
        assert model["setpoints"][0]["actual"]["var"] == "PLC_PRG.rLevel"
        pump = model["equipment"][0]
        assert pump["name"] == "Pump 1" and pump["symbol"] == "pump_centrifugal"
        assert pump["start"] == "PLC_PRG.xPump1Start" and pump["fault"] == "PLC_PRG.xPump1Fault"
        assert model["alarms"] == [{"text": "Pump 1 fault", "priority": 2,
                                    "var": "PLC_PRG.xPump1Fault", "id": 1}]
        assert model["diagnostics"]["signals"] == [{"label": "Door closed",
                                                    "var": "PLC_PRG.xDoorClosed"}]
        why = {row["variable"]: row["because"] for row in got["not_used"]}
        assert "emergency stop" in why["PLC_PRG.xEStop"]
        assert "CONSTANT" in why["PLC_PRG.cMax"] and "TIME" in why["PLC_PRG.tDelay"]
        assert all(row["because"] for row in got["guesses"])
        # The proposal is a description that can be read and checked.
        d = templates.describe("all", "1024x600", model)["description"]
        assert screen.problems(d) == []


# ---------------------------------------------------------------------------
# Plan against what was built, and compiler messages
# ---------------------------------------------------------------------------

_ALIGN_NUMBERS = {"left": 0, "center": 1, "right": 2}
_ROW_TEXTS = ("text", "text_variable", "variable", "alarm_variable", "invisible_variable",
              "toggle_variable", "tap_variable", "switch_variable")
_ROW_DETAIL = ("alarm_fill_color", "alarm_frame_color", "disable_variable",
               "rotation_variable", "move_x_variable", "move_y_variable")


def codesys_rows(specs, first=1):
    """What CODESYS gives back for elements, the way the watcher's
    visu_h._row writes it with `detail`. It is written here from the
    element specs and not through plan.element_view, so a comparison that
    forgets a property is caught: the row holds it."""
    rows = []
    for n, el in enumerate(specs):
        row = {"id": first + n, "type": el.get("type"), "name": el.get("name")}
        if el.get("points"):
            row["points"] = [[int(p[0]), int(p[1])] for p in el["points"]]
        else:
            for key in ("x", "y", "width", "height"):
                row[key] = int(el.get(key, 0))
        for key in _ROW_TEXTS + _ROW_DETAIL:
            if el.get(key) not in (None, ""):
                row[key] = el[key]
        for key in ("fill_color", "frame_color", "color"):
            if el.get(key) is not None:
                row[key] = el[key].upper() if el[key].startswith("#") else el[key]
        if el.get("line_width") is not None:
            row["line_width"] = int(el["line_width"])
        if el.get("h_align") is not None:
            row["h_align"] = _ALIGN_NUMBERS[el["h_align"]]
        if el.get("v_align") in ("top", "bottom"):         # the middle is not given
            row["v_align"] = {"top": 0, "bottom": 2}[el["v_align"]]
        if el.get("font"):
            font = el["font"]
            row["font"] = {"name": font["name"], "size": float(font["size"]),
                           "bold": bool(font.get("bold")), "italic": bool(font.get("italic")),
                           "color": font["color"].upper()}
        if el.get("radius") is not None:
            row["radius"] = int(el["radius"])
        if el.get("wrap") in (True, "wrap", "ellipsis"):
            row["wrap"] = "wrap" if el["wrap"] is True else el["wrap"]
        if el.get("image"):
            row["image"] = el["image"]
        if el.get("actions"):
            row["actions"] = [[a.get("event", "click"), a["kind"]] for a in el["actions"]]
        rows.append(row)
    return rows


def read_back(page):
    """What CODESYS gives back for a planned page, as visu.elements does."""
    return codesys_rows(page["elements"])


class TestCompare:
    def test_equal_and_every_kind_of_difference(self, made):
        page = made["pages"][0]
        built = read_back(page)
        assert plan.compare(page["elements"], built) == []
        moved = copy.deepcopy(built)
        target = [r for r in moved if r["name"] == "sp__entry"][0]
        target["x"] += 4
        target["text_variable"] = "P.rOther"
        gone = [r for r in moved if r["name"] != "bt__b0"]
        gone.append({"name": "extra", "type": "Rectangle", "x": 0, "y": 0, "width": 1,
                     "height": 1})
        found = plan.compare(page["elements"], gone)
        assert "bt__b0 is in the plan and was not built." in found
        assert "extra was built and is not in the plan." in found
        assert any(f.startswith("sp__entry: x is") for f in found)
        assert "sp__entry: text_variable is 'P.rOther' and the plan says 'P.rSp'." in found
        assert len(found) == 4

    def test_a_compiler_message_is_led_back_to_its_widget(self, made):
        helper = made["helper"]
        line = [i + 1 for i, text in enumerate(helper["implementation"].split("\n"))
                if "P.rLevel < 0.0" in text][0]
        where = plan.where_from(made, {"severity": "error", "object": "PRG_HMI",
                                       "text": "Cannot convert", "position":
                                       "Line %d, Column 1 (Impl)" % line})
        assert where == [{"page": "Main", "widget": "val"}]
        where = plan.where_from(made, {"severity": "error",
                                       "text": "Identifier 'P.xStart' not defined"})
        assert {"page": "Main", "widget": "bt"} in where
        where = plan.where_from(made, {"severity": "error", "text": "sp__entry: bad input"})
        assert where == [{"page": "Main", "widget": "sp", "element": "sp__entry"}]
        assert plan.where_from(made, {"severity": "error", "text": "Library missing"}) == []


# ---------------------------------------------------------------------------
# Live values
# ---------------------------------------------------------------------------

class TestLive:
    def test_expressions(self):
        v = {"P.x": "TRUE", "P.n": "INT#3", "P.r": "REAL#12.5", "P.h": "16#1F"}
        assert live.evaluate("P.x", v) == 1 and live.evaluate("NOT P.x", v) == 0
        assert live.evaluate("P.n = 3", v) == 1 and live.evaluate("P.n <> 3", v) == 0
        assert live.evaluate("P.r >= 12.5 OR P.n < 2", v) == 1
        assert live.evaluate("NOT (P.r > 20 AND P.x)", v) == 1
        assert live.evaluate("P.h", v) == 31
        with pytest.raises(ValueError, match="no value for P.y"):
            live.evaluate("P.y", v)
        with pytest.raises(ValueError, match="not one this layer writes"):
            live.evaluate("P.n + 1", v)

    def test_a_page_in_two_states(self, made):
        page = made["pages"][0]
        names = live.variables(page["elements"])
        assert "P.rLevel" in names and "PRG_HMI.iAlarms" in names
        helper_vars = {n: 0 for n in names if n.startswith("PRG_HMI.")}
        plant = {n: False for n in names if n.startswith("P.")}
        normal = dict(helper_vars, **plant)
        normal.update({"P.rLevel": 50.0, "P.rSp": 40.0, "P.xOk": True, "P.iMode": 0})
        els = elements_of(made)
        move = els["ai__pointer"]["move_y_variable"]
        state = els["ai__pointer"]["invisible_variable"].split(" ")[0]
        high = dict(normal, **{"P.rLevel": 95.0, move: -int(els["ai__track"]["height"] * 0.95),
                               state: 1, "P.xRun": True})
        a = {r["name"]: r for r in live.state(page["elements"], normal)}
        b = {r["name"]: r for r in live.state(page["elements"], high)}
        assert a["val__value"]["text"] == "50.0 %" and b["val__value"]["text"] == "95.0 %"
        assert a["ai__pointer"]["visible"] and not b["ai__pointer"]["visible"]
        assert not a["ai__alarm1"]["visible"] and b["ai__alarm1"]["visible"]
        assert b["ai__alarm1"]["dy"] == -int(els["ai__track"]["height"] * 0.95)
        assert a["st__s0_off"]["visible"] and b["st__s0_on"]["visible"]
        assert a["st__s0_mark"]["alarm"] is False and b["st__s0_mark"]["alarm"] is True
        assert a["frame__clock"]["text"] == "--:--:--"
        named = dict(normal, **{"VisuElems.CurrentUserName": '"Service"'})
        shown = {r["name"]: r for r in live.state(page["elements"], named)}
        assert shown["frame__user"]["text"] == "Service"
        assert live.svg(page["elements"], normal) != live.svg(page["elements"], high)
        assert "95.0 %" in live.svg(page["elements"], high)


# ---------------------------------------------------------------------------
# The tools, with CODESYS played by a fake
# ---------------------------------------------------------------------------

class Answer:
    def __init__(self, data=None, error=None):
        self.status = "ok" if error is None else "error"
        self.data = data
        self.error = error


class FakeCodesys:
    """Answers the commands a build sends, and keeps what it was told."""

    def __init__(self, declared, **change):
        self.declared = declared
        self.calls = []
        self.change = change
        self.pages = {}
        self.finished = None
        self.builds = 0
        self.program = None
        self.helper_name = "PRG_HMI"
        self.task_calls = ["PLC_PRG"]
        # What a failed build has to leave as it was: alarms, trend
        # recordings and the start page.
        self.alarms = {}
        self.classes = {}
        self.trends = {}
        self.start = ""

    @staticmethod
    def alarm_row(a):
        """An alarm as the watcher's alarm.read gives it."""
        kind = a.get("type") or "digital"
        if kind == "digital" and a.get("not_equal") not in (None, ""):
            condition = "%s <> %s" % (a["expression"], a["not_equal"])
        elif kind == "digital":
            condition = "%s = %s" % (a["expression"], a.get("equals") or "TRUE")
        elif kind == "change":
            condition = a["expression"]
        else:
            op = {"upper_limit": ">", "lower_limit": "<"}[kind] \
                + ("=" if a.get("inclusive") else "")
            condition = "%s %s %s" % (a["expression"], op, a["limit"])
        row = {"id": str(a["id"]), "class": a.get("class") or "Error", "type": kind,
               "condition": condition}
        for key in ("hysteresis", "min_pending_time", "message"):
            if a.get(key) not in (None, ""):
                row[key] = str(a[key])
        return row

    def state(self):
        """What a build may change besides pages and the helper program."""
        return copy.deepcopy({"alarms": self.alarms, "trends": self.trends,
                              "start": self.start, "task_calls": self.task_calls,
                              "program": self.program})

    async def call(self, op, args, timeout_s=60.0):
        self.calls.append((op, copy.deepcopy(args)))
        if op in self.change.get("fail", {}):
            return Answer(error="Traceback\nRuntimeError: %s" % self.change["fail"][op])
        if op == "visu.info":
            return Answer({"element_types": ["Rectangle", "Button", "AlarmBanner", "AlarmTable",
                                             "Trend", "Polygon", "Line", "Image"]})
        if op == "pou.list_variables":
            if args["target"] in self.declared:
                return Answer({"variables": self.declared[args["target"]]})
            return Answer(error="RuntimeError: Object not found: %s" % args["target"])
        if op == "pou.get_text":
            if args["target"] == self.helper_name and self.program is None:
                return Answer(error="RuntimeError: Object not found: PRG_HMI")
            if args["target"] == self.helper_name:
                return Answer({"declaration": self.program["declaration"],
                               "implementation": self.program["implementation"]})
            return Answer({"declaration": "PROGRAM %s\nVAR\nEND_VAR" % args["target"],
                           "implementation": ";"})
        if op == "pou.set_text" and args["target"] == self.helper_name:
            self.program = dict(self.program, declaration=args["declaration"],
                                implementation=args["implementation"])
            return Answer({})
        if op == "pou.create":
            self.program = args
            return Answer({"name": args["name"]})
        if op == "pou.delete":
            self.program = None
            return Answer({"deleted": True})
        if op == "task.list":
            return Answer({"tasks": [{"name": "MainTask", "pou_calls": list(self.task_calls)},
                                     {"name": "VISU_TASK", "pou_calls": []}]})
        if op == "task.add_call":
            self.task_calls.append(args["pou"])
            return Answer({"added": True})
        if op == "task.remove_call":
            self.task_calls.remove(args["pou"])
            return Answer({})
        if op == "imagepool.read":
            return Answer({"pools": []})
        if op == "hmi.put_pages":
            rows = []
            for page in args["pages"]:
                elements = read_back(page)
                for row in elements:
                    if row["name"] == self.change.get("lose"):
                        row["text_variable"] = "Something.else"
                rows.append({"name": page["name"], "elements": elements, "page": {
                    "width": page["width"], "height": page["height"], "usage": page["usage"],
                    "background": page["background"]}})
                self.pages[page["name"]] = page
            return Answer({"token": "hmi-1", "pages": rows, "replaced": [],
                           "created": [p["name"] for p in args["pages"]],
                           "codesys_also_added": ["Visualization Manager"]})
        if op == "hmi.finish_pages":
            self.finished = args["action"]
            return Answer({"action": args["action"], "state": "ok"})
        if op == "alarm.read":
            return Answer({"groups": [{"name": g, "alarms": list(rows.values())}
                                      for g, rows in self.alarms.items()],
                           "classes": list(self.classes.values())})
        if op == "alarm.write":
            group = self.alarms.setdefault(args["group"], {})
            for row in args.get("classes") or []:
                self.classes[row["name"]] = dict(row)
            for rid in args.get("remove") or []:
                group.pop(str(rid), None)
            for a in args.get("alarms") or []:
                group[str(a["id"])] = self.alarm_row(
                    dict(a, **self.change.get("alarm_as", {})))
            if not group:
                del self.alarms[args["group"]]
            return Answer({})
        if op == "trend.read":
            return Answer({"trends": [{"name": n, "variables": [{"variable": v} for v in rows]}
                                      for n, rows in self.trends.items()]})
        if op == "trend.write":
            rows = self.trends.setdefault(args["trend"], [])
            for name in args.get("remove") or []:
                rows.remove(name)
            for v in args.get("variables") or []:
                if v["variable"] not in rows:
                    rows.append(v["variable"])
            return Answer({})
        if op == "visu.settings":
            return Answer({"manager": {"start_visu": self.start}})
        if op == "visu.set_settings":
            self.start = args.get("start_visu", self.start)
            return Answer({})
        if op == "build.build":
            self.builds += 1
            later = self.change.get("builds")
            if later:
                return Answer(later[min(self.builds, len(later)) - 1])
            return Answer(self.change.get("build", {"errors": 0, "warnings": 0, "messages": []}))
        if op == "visu.screenshot":
            return Answer({"written": args["path"], "drawn_by": "codesys"})
        return Answer({})


DECLARED = {"PLC_PRG": [
    {"name": "rLevel", "type": "REAL", "section": "VAR"},
    {"name": "iCount", "type": "INT", "section": "VAR"},
    {"name": "xStart", "type": "BOOL", "section": "VAR"},
    {"name": "xStop", "type": "BOOL", "section": "VAR"},
    {"name": "xRun", "type": "BOOL", "section": "VAR"},
    {"name": "cLimit", "type": "REAL", "section": "VAR CONSTANT"}]}

SMALL = {"panel": "800x480", "machine": {"start": "PLC_PRG.xStart", "stop": "PLC_PRG.xStop"},
         "pages": [{"name": "Main", "title": "Main", "widgets": [
             {"id": "level", "type": "analog", "at": [1, 1, 3, 4],
              "value": {"var": "PLC_PRG.rLevel", "unit": "%", "min": 0, "max": 100, "lo": 20,
                        "hi": 80}},
             {"id": "count", "type": "value", "at": [4, 1, 3, 2],
              "value": {"var": "PLC_PRG.iCount", "unit": "pcs"}},
             {"id": "list", "type": "alarms", "at": [7, 1, 4, 4]}]}],
         "alarms": [{"id": 1, "tag": "T-100", "text": "T-100 level high", "priority": 2,
                     "var": "PLC_PRG.rLevel", "kind": "upper", "limit": 80,
                     "min_pending_time": "T#1S"}]}


def run_tool(name, args, codesys=None):
    ctx = ToolContext(ipc=codesys, install=None, manager=None)
    return json.loads(asyncio.run(REGISTRY.get(name).handler(ctx, args)))


class TestBuildTool:
    def test_the_tables(self):
        """A tool that changes the project is not in the read-only table:
        the pause gate depends on it. A tool that only reads is."""
        assert "codesys.hmi.build" not in _READ_ONLY
        assert "codesys.hmi.template" in _READ_ONLY
        assert "codesys.hmi.scaffold" in _READ_ONLY
        from mcptoolkit_for_codesys import file_access
        assert file_access.FILE_ARGS["codesys.hmi.build"] == ("render_dir",)
        assert "codesys.hmi.build" in file_access.WRITES

    def test_a_description_that_does_not_fit_never_reaches_codesys(self):
        fake = FakeCodesys(DECLARED)
        out = run_tool("codesys.hmi.build", {"screen": {"pages": [
            {"name": "Main", "title": "Main", "widgets": [
                {"id": "a", "type": "value", "at": [1, 1]},
                {"id": "a b", "type": "text", "at": [1, 3, 2, 2], "text": "x"}]}]}}, fake)
        assert out["status"] == "error" and len(out["problems"]) >= 2
        assert "nothing was sent to CODESYS" in out["error"]
        assert fake.calls == []

    def test_a_design_error_stops_the_build(self):
        fake = FakeCodesys(DECLARED)
        d = copy.deepcopy(SMALL)
        d["pages"][0]["frame"] = {"banner": False}
        out = run_tool("codesys.hmi.build", {"screen": d}, fake)
        assert out["error_kind"] == "DesignCheckFailed"
        assert out["findings"][0]["rule"] == "N4" and fake.calls == []

    def test_dry_run_plans_and_touches_nothing(self):
        fake = FakeCodesys(DECLARED)
        out = run_tool("codesys.hmi.build", {"screen": SMALL, "dry_run": True}, fake)
        assert out["status"] == "ok" and fake.calls == []
        made = out["data"]["plan"]
        assert [p["name"] for p in made["pages"]] == ["Dlg_Confirm", "Main"]
        assert made["helper"]["name"] == "PRG_HMI"
        assert made["alarms"]["groups"][0]["alarms"][0]["class"] == "HmiHigh"
        assert out["data"]["warnings"] == []

    def test_a_build_that_verifies(self, tmp_path):
        fake = FakeCodesys(DECLARED)
        out = run_tool("codesys.hmi.build", {"screen": SMALL,
                                             "render_dir": str(tmp_path)}, fake)
        assert out["status"] == "ok", out
        data = out["data"]
        assert data["built"] is True and data["read_back"] == "equal"
        assert data["compile"] == {"errors": 0, "warnings": 0}
        assert [s["step"] for s in data["steps"]] == [
            "validate", "check", "preconditions", "resolve", "plan", "existing", "helper",
            "pages",
            "alarms", "settings", "compile", "read_back"]
        ops = [op for op, _a in fake.calls]
        # Dialogs first, the start page last, and held until compared.
        sent = [a for op, a in fake.calls if op == "hmi.put_pages"][0]["pages"]
        assert [p["name"] for p in sent] == ["Dlg_Confirm", "Main"]
        assert sent[0]["usage"] == "dialog" and sent[1]["usage"] == "visualization"
        assert ops.index("hmi.put_pages") < ops.index("build.build") < ops.index(
            "hmi.finish_pages")
        assert fake.finished == "keep"
        # The type the project declares picks the format: INT is %d.
        main = {e["name"]: e for e in sent[1]["elements"]}
        assert main["count__value"]["text"] == "%d pcs"
        assert main["count__value"]["text_variable"] == "PLC_PRG.iCount"
        assert fake.task_calls == ["PLC_PRG", "PRG_HMI"]
        assert data["helper"] == {"program": "PRG_HMI", "task": "MainTask"}
        alarm = [a for op, a in fake.calls if op == "alarm.write"][0]
        assert alarm["group"] == "HMI" and alarm["alarms"][0]["expression"] == "PLC_PRG.rLevel"
        assert alarm["alarms"][0]["type"] == "upper_limit" and alarm["alarms"][0]["limit"] == 80
        assert [r["page"] for r in data["renders"]] == ["Dlg_Confirm", "Main"]
        assert data["renders"][1]["path"] == os.path.join(str(tmp_path), "Main.png")

    def test_a_variable_the_project_does_not_have_stops_before_any_change(self):
        fake = FakeCodesys(DECLARED)
        d = copy.deepcopy(SMALL)
        d["pages"][0]["widgets"][1]["value"]["var"] = "PLC_PRG.iCuont"
        d["machine"]["stop"] = "PLC_PRG.cLimit"
        out = run_tool("codesys.hmi.build", {"screen": d}, fake)
        assert out["error_kind"] == "VariablesNotResolved"
        text = json.dumps(out["findings"])
        assert "declares no variable iCuont" in text and "Did you mean iCount" in text
        assert "is a constant" in text
        ops = {op for op, _a in fake.calls}
        assert ops == {"visu.info", "pou.list_variables"}

    def test_a_difference_at_read_back_takes_the_build_back(self):
        fake = FakeCodesys(DECLARED, lose="count__value")
        out = run_tool("codesys.hmi.build", {"screen": SMALL}, fake)
        assert out["error_kind"] == "ReadBackDiffers"
        assert out["differences"][0]["page"] == "Main"
        assert "count__value: text_variable is 'Something.else'" in \
            out["differences"][0]["differences"][0]
        assert fake.finished == "take_back"
        assert fake.program is None and fake.task_calls == ["PLC_PRG"]
        assert out["undone"][:2] == ["new alarms of the group HMI", "pages Dlg_Confirm, Main"]
        assert "helper program PRG_HMI" in out["undone"]
        assert any("Visualization Manager" in row for row in out["left_in_place"])
        assert "taken back" in out["error"]

    def test_a_compile_error_takes_the_build_back_and_names_the_widget(self):
        fake = FakeCodesys(DECLARED, build={"errors": 1, "warnings": 0, "messages": [
            {"severity": "error", "text": "Cannot convert type", "object": "PRG_HMI",
             "position": "Line 1, Column 1 (Impl)"}]})
        out = run_tool("codesys.hmi.build", {"screen": SMALL}, fake)
        assert out["error_kind"] == "CompileFailed" and fake.finished == "take_back"
        assert out["messages"][0]["from"] == [{"widget": "frame", "element": "frame__banner"}]

    def test_a_message_that_names_no_object_is_matched_by_its_line(self):
        made = plan.make(SMALL)
        rows = made["helper"]["implementation"].split("\n")
        n = [i + 1 for i, row in enumerate(rows) if "PLC_PRG.rLevel" in row and "iP" in row][0]
        where = plan.where_from(made, {"severity": "error", "text": "'rLevel' is no input of "
                                       "'PLC_PRG'", "position": "Line %d, Column 1 (Impl)" % n})
        assert {"page": "Main", "widget": "level"} in where
        # The same line number in some other object says nothing about us.
        assert plan.where_from(made, {"severity": "error", "text": "'x' is not defined",
                                      "position": "Line %d, Column 1 (Impl)" % n}) == []

    def test_a_build_whose_messages_cannot_be_read_is_not_called_clean(self):
        fake = FakeCodesys(DECLARED, build={"errors": 0, "warnings": 0, "messages": [],
                                            "diagnostics": "unavailable",
                                            "severity_confirmed": False})
        out = run_tool("codesys.hmi.build", {"screen": SMALL}, fake)
        assert out["error_kind"] == "CompileUnknown" and fake.finished == "take_back"

    # The helper program of a build before: it carries the note of a build,
    # which is how the next one knows it for its own.
    OLD_HELPER = {"name": "PRG_HMI", "implementation": "iP9 := 1;", "declaration":
                  "PROGRAM PRG_HMI\nVAR\n\t" + NOTE + "\n\tiP9 : INT;\n\tiAlarms : INT;\n"
                  "\tsOld : STRING(20) := 'x';\nEND_VAR"}

    def test_the_pages_before_still_compile_while_they_are_held(self):
        """The pages of the build before are compiled until the new ones are
        kept, and they read the variables of the helper program before. So
        those stay declared for that compile, and go after it."""
        fake = FakeCodesys(DECLARED)
        fake.program = dict(self.OLD_HELPER)
        fake.task_calls.append("PRG_HMI")
        out = run_tool("codesys.hmi.build", {"screen": SMALL}, fake)
        assert out["status"] == "ok", out
        written = [a["declaration"] for op, a in fake.calls if op == "pou.set_text"]
        assert len(written) == 2
        assert "\tiP9 : INT;\n\tsOld : STRING(20) := 'x';\nEND_VAR" in written[0]
        assert "Of the build before" in written[0]
        assert written[0].count("iAlarms : INT;") == 1          # not declared twice
        assert "iP9" not in written[1] and "Of the build before" not in written[1]
        assert written[1] == plan.make(SMALL, {
            "PLC_PRG.rLevel": "REAL", "PLC_PRG.iCount": "INT", "PLC_PRG.xStart": "BOOL",
            "PLC_PRG.xStop": "BOOL"})["helper"]["declaration"]
        assert fake.builds == 2
        assert out["data"]["steps"][-1] == {"step": "helper_tidy", "ok": True, "removed": 2}

    def test_variables_something_else_still_reads_stay_and_the_result_says_so(self):
        good = {"errors": 0, "warnings": 0, "messages": []}
        bad = {"errors": 1, "warnings": 0, "messages": [
            {"severity": "error", "text": "Unknown type: 'PRG_HMI.iP9'"}]}
        fake = FakeCodesys(DECLARED, builds=[good, bad])
        fake.program = dict(self.OLD_HELPER)
        fake.task_calls.append("PRG_HMI")
        out = run_tool("codesys.hmi.build", {"screen": SMALL}, fake)
        assert out["status"] == "ok", out
        assert "iP9 : INT;" in fake.program["declaration"]
        note = out["data"]["notes"][-1]
        assert "keeps 2 variables of the build before (iP9, sOld)" in note
        assert "Unknown type: 'PRG_HMI.iP9'" in note and "Delete that page" in note

    def test_a_taken_back_build_gives_the_helper_program_back(self):
        fake = FakeCodesys(DECLARED, lose="count__value")
        fake.program = dict(self.OLD_HELPER)
        fake.task_calls.append("PRG_HMI")
        out = run_tool("codesys.hmi.build", {"screen": SMALL}, fake)
        assert out["error_kind"] == "ReadBackDiffers"
        assert fake.program == self.OLD_HELPER
        assert fake.task_calls == ["PLC_PRG", "PRG_HMI"]

    def test_a_failed_page_write_undoes_the_helper(self):
        fake = FakeCodesys(DECLARED, fail={"hmi.put_pages": "CODESYS does not rename a "
                                           "visualization while it is logged in"})
        out = run_tool("codesys.hmi.build", {"screen": SMALL}, fake)
        assert out["status"] == "error" and "logged in" in out["error"]
        assert fake.program is None and fake.task_calls == ["PLC_PRG"]
        assert fake.finished is None

    def test_a_codesys_without_visualization_scripting_gets_one_sentence(self):
        fake = FakeCodesys(DECLARED, fail={"visu.info": "This CODESYS has no visualization "
                                                        "scripting."})
        out = run_tool("codesys.hmi.build", {"screen": SMALL}, fake)
        assert out["error_kind"] == "NotAvailable"
        assert out["error"].startswith("codesys.hmi.build needs the visualization scripting")
        assert "Nothing was changed" in out["error"]
        assert [op for op, _a in fake.calls] == ["visu.info"]

    def test_several_tasks_need_a_choice(self):
        fake = FakeCodesys(DECLARED)

        async def call(op, args, timeout_s=60.0, inner=fake.call):
            if op == "task.list":
                fake.calls.append((op, args))
                return Answer({"tasks": [{"name": "Fast", "pou_calls": []},
                                         {"name": "Slow", "pou_calls": []}]})
            return await inner(op, args, timeout_s)
        fake.call = call
        out = run_tool("codesys.hmi.build", {"screen": SMALL}, fake)
        assert "Say which task calls the helper program" in out["error"]
        assert "Fast, Slow" in out["error"]
        assert "hmi.put_pages" not in [op for op, _a in fake.calls]


class TestTemplateTool:
    def test_the_list(self):
        out = run_tool("codesys.hmi.template", {})
        assert [t["name"] for t in out["data"]["templates"]] == list(templates.NAMES)
        assert "480x800" in out["data"]["panels"]

    def test_a_template_for_a_panel(self):
        out = run_tool("codesys.hmi.template", {"template": "unit", "panel": "800x480"})
        data = out["data"]
        assert data["screen"]["panel"] == "800x480"
        assert data["check"] == {"errors": [], "warnings": []}
        assert "PROGRAM PLC_PRG" in data["demo_program"]["declaration"]
        assert isinstance(data["left_out"], dict)
        named = run_tool("codesys.hmi.template", {"template": "unit", "program": "Demo"})
        assert named["data"]["screen"]["machine"]["start"] == "Demo.xStart"

    def test_refusals_say_what_is_accepted(self):
        out = run_tool("codesys.hmi.template", {"template": "nope", "panel": "800x480"})
        assert out["status"] == "error" and "overview" in out["error"]
        out = run_tool("codesys.hmi.template", {"template": "unit", "panel": "big"})
        assert "WIDTHxHEIGHT" in out["error"]


class TestScaffoldTool:
    def tree(self):
        pou = "6f9dac99-8de1-4efc-8465-68ac443b7d08"
        return {"tree": [{"name": "Device", "type": "x", "children": [
            {"name": "PLC_PRG", "type": pou}, {"name": "FB_Motor", "type": pou},
            {"name": "PRG_HMI", "type": pou}]}]}

    def fake(self):
        fake = FakeCodesys(DECLARED)
        tree = self.tree()

        async def call(op, args, timeout_s=60.0, inner=fake.call):
            if op == "project.tree":
                fake.calls.append((op, args))
                return Answer(tree)
            if op == "pou.get_text" and args["target"] == "FB_Motor":
                return Answer({"declaration": "FUNCTION_BLOCK FB_Motor\nVAR\nEND_VAR"})
            return await inner(op, args, timeout_s)
        fake.call = call
        return fake

    def test_a_proposal_from_the_variables_and_nothing_built(self):
        fake = self.fake()
        out = run_tool("codesys.hmi.scaffold", {"panel": "1024x600"}, fake)
        assert out["status"] == "ok", out
        data = out["data"]
        assert data["read"] == ["PLC_PRG"]
        assert data["model"]["machine"]["start"] == "PLC_PRG.xStart"
        assert data["problems"] == [] and data["check"]["errors"] == []
        assert "Nothing was built" in data["note"]
        assert any("FB_Motor" in note for note in data["notes"])
        ops = {op for op, _a in fake.calls}
        assert ops == {"project.tree", "pou.get_text", "pou.list_variables"}
        asked = [a["target"] for op, a in fake.calls if op == "pou.get_text"]
        assert "PRG_HMI" not in asked                 # the helper is not plant

    def test_a_project_with_nothing_to_show_says_so(self):
        fake = FakeCodesys({})
        out = run_tool("codesys.hmi.scaffold", {"objects": ["Nope"]}, fake)
        assert out["error_kind"] == "NothingToShow"
        assert "write the program first" in out["error"]

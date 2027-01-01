"""What the review of the HMI layer found, each finding held by a test.

Design (the check and what is drawn), correctness (descriptions that were
accepted and built wrong), loss (what a build replaced without saying)
and the tests that proved less than their names said.
"""
from __future__ import annotations

import copy
import json
import os
import time

import pytest

from mcptoolkit_for_codesys.file_access import FileAccess
from mcptoolkit_for_codesys.hmi import (check, components, plan, process, rebuild, screen,
                                        svgcheck, templates, text as hmi_text, tokens)
from mcptoolkit_for_codesys.hmi.helper_st import NOTE, st_real, st_string
from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext, _DESTRUCTIVE, _READ_ONLY
from mcptoolkit_for_codesys.tools import hmi_build

from .test_hmi_build import (ALARMS, DECLARED, EVERY_WIDGET, SMALL, Answer, FakeCodesys,
                             codesys_rows, elements_of, one_page, run_tool)
from .test_hmi_check import BANNER, VARS, button, els, ids, label, page, scr, shape, widget
from .test_hmi_faceplate_rebuild_adopt import BASE, TWO, Project, build, built, page_of

LEVEL = {"var": "P.rLevel", "unit": "%", "min": 0, "max": 100, "lo": 20, "hi": 80,
         "lolo": 10, "hihi": 90}


def messages(result, rule):
    return [f["message"] for f in result["findings"] if f["rule"] == rule]


# ---------------------------------------------------------------------------
# D1, C05: colour by state is found, whatever green or red it is
# ---------------------------------------------------------------------------

class TestColourByState:
    @pytest.mark.parametrize("green", ["#4CAF50", "#2E7D32", "#66BB6A", "#90EE90", "#006400",
                                       "#388E3C", "#43A047", "#00C000"])
    def test_the_greens_people_use_for_running_are_green(self, green):
        assert tokens.signal_colour(green) == "green"
        got = els(shape("p", fill_color=green), label("t", "Running", y=200))
        assert "C1" in ids(got)

    @pytest.mark.parametrize("grey", ["#BFBFBF", "#5A5A5A", "#D9D9D9", "#1A1A1A", "#2B3A4A"])
    def test_greys_and_dark_blues_are_not(self, grey):
        assert tokens.signal_colour(grey) is None

    @pytest.mark.parametrize("accent", ["#2E7D32", "#006400", "#4CAF50"])
    def test_a_green_brand_accent_is_refused(self, accent):
        with pytest.raises(tokens.PaletteError, match="green"):
            tokens.brand_palette(accent)

    def pump(self, fill, on, variable="PLC_PRG.xPump1Run"):
        return els(shape("p__s", fill_color=fill, alarm_variable=variable, alarm_fill_color=on,
                         alarm_frame_color="#5A5A5A"),
                   label("p__on", "Run", y=200, invisible_variable="NOT " + variable),
                   label("p__off", "Stop", y=200, invisible_variable=variable))

    def test_green_when_running(self):
        got = self.pump("#BFBFBF", "#2E7D32")
        assert messages(got, "C1") == ["p__s turns green (#2E7D32) when PLC_PRG.xPump1Run is "
                                       "TRUE."]

    def test_red_when_running_is_no_alarm(self):
        got = self.pump("#BFBFBF", "#D32F2F")
        assert messages(got, "C2") == ["p__s turns red (#D32F2F) when PLC_PRG.xPump1Run is "
                                       "TRUE, which is no alarm."]

    def test_green_stopped_and_red_running_is_found_twice(self):
        got = self.pump("#2E7D32", "#D32F2F")
        assert messages(got, "C1") == ["p__s is filled green (#2E7D32)."]
        assert len(messages(got, "C2")) == 1 and got["score"] < 100

    @pytest.mark.parametrize("variable", ["PLC_PRG.xPump1Fault", "PLC_PRG.xLevelHigh",
                                          "PRG_HMI.iAlarmTop = 1", "GVL.xTrip"])
    def test_red_on_an_alarm_is_what_red_is_for(self, variable):
        got = self.pump("#BFBFBF", "#D32F2F", variable)
        assert ids(got, "C2") == [] and ids(got, "C4") == []

    def test_a_variable_an_alarm_watches_is_an_alarm_whatever_its_name(self):
        row = shape("p__s", alarm_variable="PLC_PRG.xRunDry", alarm_fill_color="#D32F2F")
        assert "C2" in ids(els(row))
        known = els(row, alarms=[{"id": 1, "text": "P-101 runs dry", "var": "PLC_PRG.xRunDry"}])
        assert "C2" not in ids(known)

    @pytest.mark.parametrize("colour", ["#0f0", "rgb(0,128,0)", 65280])
    def test_a_colour_that_cannot_be_read_is_reported_not_skipped(self, colour):
        got = els(shape("p", fill_color=colour))
        assert any("is not a colour that can be read" in m for m in messages(got, "C2"))


# ---------------------------------------------------------------------------
# D2: an alarm mark stands for an alarm that is configured
# ---------------------------------------------------------------------------

class TestMarksFollowAlarms:
    def made(self, alarms):
        return plan.make(one_page([{"id": "ai", "type": "analog", "at": [1, 1, 2, 4],
                                    "value": dict(LEVEL)}], alarms=alarms))

    def test_limits_without_alarms_draw_no_mark(self):
        made = self.made([])
        names = set(elements_of(made))
        assert "ai__hihi" in names and "ai__lolo" in names and "ai__band" in names
        assert not [n for n in names if n.startswith("ai__alarm")]
        assert "invisible_variable" not in elements_of(made)["ai__pointer"]

    def test_each_mark_has_the_priority_of_its_own_alarm(self):
        made = self.made([
            {"id": 1, "text": "T-100 level low", "priority": 2, "var": "P.rLevel",
             "kind": "lower", "limit": 10},
            {"id": 2, "text": "T-100 level high", "priority": 4, "var": "P.rLevel",
             "kind": "upper", "limit": 80}])
        got = elements_of(made)
        assert got["ai__alarm1_n"]["text"] == "2" and got["ai__alarm2_n"]["text"] == "4"
        text = made["helper"]["implementation"]
        assert "IF P.rLevel <= 10.0 THEN" in text and "ELSIF P.rLevel >= 80.0 THEN" in text
        # 90 and 20 have no alarm: they are in no condition.
        assert "90.0" not in text.split("iS")[1] and "<= 20.0" not in text

    def test_an_alarm_at_another_number_is_not_the_limit(self):
        made = self.made([{"id": 1, "text": "T-100 level high", "priority": 2,
                           "var": "P.rLevel", "kind": "upper", "limit": 85}])
        assert not [n for n in elements_of(made) if n.startswith("ai__alarm")]

    def test_a_fault_mark_takes_the_priority_of_its_alarm(self):
        line = {"id": "ln", "type": "line", "at": [1, 1, 8, 4], "stations": [
            {"name": "Pump", "symbol": "pump_centrifugal", "on": "P.xRun", "fault": "P.xFault"},
            {"name": "Tank", "symbol": "tank_vertical"}]}
        with_alarm = plan.make(one_page([line], alarms=[
            {"id": 1, "text": "P-101 fault", "priority": 1, "var": "P.xFault"}]))
        assert elements_of(with_alarm)["ln__st0_fault_n"]["text"] == "1"
        assert not [n for n in with_alarm["notes"] if "shows priority 2" in n]
        without = plan.make(one_page([line]))
        assert elements_of(without)["ln__st0_fault_n"]["text"] == "2"
        assert any("the alarm mark of the station Pump shows priority 2. No alarm of the "
                   "description watches P.xFault" in n for n in without["notes"])


# ---------------------------------------------------------------------------
# D3, D4, D5, T4: what the page cannot show is said
# ---------------------------------------------------------------------------

class TestWhatIsNotShownIsSaid:
    @pytest.fixture(scope="class")
    def made(self):
        return plan.make(one_page(copy.deepcopy(EVERY_WIDGET), alarms=copy.deepcopy(ALARMS)))

    def test_the_alarm_message_starts_with_its_priority(self, made):
        rows = made["alarms"]["groups"][0]["alarms"]
        assert [r["message"] for r in rows] == ["1 T-100 level very high", "3 T-100 level high"]
        assert any("no column for the priority and the state" in n for n in made["notes"])

    def test_the_marks_follow_the_condition_and_the_plan_says_so(self, made):
        assert any("follow the conditions of the alarms" in n and "acknowledged or not" in n
                   for n in made["notes"])

    def test_a_trend_says_that_its_axes_are_those_of_codesys(self):
        made = plan.make(one_page([{"id": "tr", "type": "trend", "at": [1, 1, 6, 4],
                                    "seconds": 600, "series": [{"value": dict(LEVEL)}]}]))
        note = [n for n in made["notes"] if "the trend keeps the axes" in n]
        assert len(note) == 1 and "`seconds` (600) was not applied" in note[0]

    def test_priorities_are_checked_and_not_drawn_and_the_plan_says_so(self):
        made = plan.make(one_page(copy.deepcopy(EVERY_WIDGET),
                                  priorities=[{"priority": 1, "color": "#C00000"}]))
        assert any("`priorities` is checked (rule C5) and not drawn" in n
                   for n in made["notes"])

    @pytest.mark.parametrize("kind, key, why", [
        ("setpoint", "confirm", "its confirmation"),
        ("switch", "feedback", "shows the state of its own variable")])
    def test_a_key_that_would_be_dropped_is_refused_with_the_reason(self, kind, key, why):
        w = {"id": "w", "type": kind, "at": [1, 1, 3, 2]}
        w.update({"value": dict(LEVEL)} if kind == "setpoint" else {"var": "P.xOn"})
        assert screen.problems(one_page([w])) == []
        w[key] = True if key == "confirm" else "P.xFb"
        found = screen.problems(one_page([w]))
        assert len(found) == 1 and "`%s` is not taken" % key in found[0] and why in found[0]

    def test_keys_nothing_reads_are_no_longer_in_the_schema(self):
        d = one_page([], alarms=[{"text": "P-1 fault", "priority": 2, "var": "P.x",
                                  "blink": True}])
        assert any("blink" in p for p in screen.problems(d))
        d = one_page([], machine={"detail": "P.x"})
        assert any("detail" in p for p in screen.problems(d))

    def test_every_optional_key_changes_the_plan_or_is_named(self):
        """Nothing is accepted and dropped: a key either changes what is
        planned, or a note, a problem or a finding names it."""
        base = one_page(copy.deepcopy(EVERY_WIDGET), alarms=copy.deepcopy(ALARMS))
        plain = plan.make(base)

        def said(description, key):
            found = screen.problems(description)
            if found:
                return any(key in p for p in found)
            made = plan.make(description)
            if json.dumps(made, sort_keys=True, default=str) != json.dumps(
                    plain, sort_keys=True, default=str):
                return True
            return any(key in f["message"] + f["fix"]
                       for f in check.check_screen(description)["findings"])

        by_id = {w["id"]: n for n, w in enumerate(base["pages"][0]["widgets"])}
        cases = []
        for wid, key, value in (("tr", "seconds", 900), ("al", "lines", 3),
                                ("sp", "confirm", True), ("al", "history", True),
                                ("val", "blink", True)):
            d = copy.deepcopy(base)
            d["pages"][0]["widgets"][by_id[wid]][key] = value
            cases.append((key, d))
        d = copy.deepcopy(base)
        d["priorities"] = [{"priority": 2, "shape": "square"}]
        cases.append(("priorities", d))
        d = copy.deepcopy(base)
        d["alarms"][0]["blink"] = True
        cases.append(("blink", d))
        for key, description in cases:
            assert said(description, key), key


# ---------------------------------------------------------------------------
# D6, D10, C10: navigation
# ---------------------------------------------------------------------------

def many_pages(count, panel="800x480", alarm_on=None, titles=None):
    pages = []
    for n in range(count):
        name = "P%d" % n
        pages.append({"name": name, "title": (titles or {}).get(name, "Page %d" % n),
                      "nav": "P%d" % n, "widgets": [
                          {"id": "t", "type": "text", "at": [1, 1, 4, 2], "text": "Page"}]})
    d = {"panel": panel, "pages": pages}
    if alarm_on:
        d["alarms"] = [{"id": 1, "text": "P-101 fault", "priority": 2, "var": "P.xFault",
                        "page": alarm_on}]
    return d


class TestNavigation:
    def test_an_alarm_on_a_page_behind_the_menu_marks_the_menu_button(self):
        made = plan.make(many_pages(12, alarm_on="P11"))
        first = elements_of(made, "P0")
        assert "frame__nav_p_P11" not in first              # not in the bar
        mark = first["frame__nav_menu_a2"]
        assert mark["invisible_variable"].startswith("PRG_HMI.iPage_Menu <> ")
        assert "iPage_Menu := 1" in made["helper"]["implementation"]

    def test_an_alarm_on_a_page_in_the_bar_does_not_mark_the_menu(self):
        made = plan.make(many_pages(12, alarm_on="P1"))
        first = elements_of(made, "P0")
        assert "frame__nav_p_P1_a2" in first and "frame__nav_menu_a2" not in first

    def test_the_menu_page_marks_the_button_of_the_page_with_the_alarm(self):
        made = plan.make(many_pages(12, alarm_on="P11"))
        menu = elements_of(made, "Menu")
        marks = [n for n in menu if n.startswith("menu__b") and n.endswith("_a2")]
        assert marks == ["menu__b11_a2"]
        button_ = menu["menu__b11"]
        xs = [p[0] for p in menu["menu__b11_a2"]["points"]]
        assert button_["x"] <= min(xs) and max(xs) <= button_["x"] + button_["width"]

    def test_the_menu_page_uses_the_full_titles_when_they_fit(self):
        made = plan.make(many_pages(12, panel="1280x800", titles={"P3": "Dosing unit"}))
        if "Menu" in [p["name"] for p in made["pages"]]:
            assert elements_of(made, "Menu")["menu__b3"]["text"] == "Dosing unit"
        made = plan.make(many_pages(12, titles={"P3": "Dosing unit"}))
        assert elements_of(made, "Menu")["menu__b3"]["text"] in ("Dosing unit", "P3")

    @pytest.mark.parametrize("panel", ["800x480", "1920x1080"])
    def test_the_number_in_a_mark_grows_with_the_mark(self, panel):
        made = plan.make(dict(many_pages(3, panel=panel, alarm_on="P1")))
        got = elements_of(made, "P0")
        ys = [p[1] for p in got["frame__nav_p_P1_a2"]["points"]]
        # The mark holds a digit of the smallest text size, so it is at least
        # that tall and a half.
        assert max(ys) - min(ys) >= 1.5 * tokens.MIN_TEXT_PX
        for name in ("frame__nav_p_P1_a2_n", "frame__alarm2_n"):
            assert got[name]["font"]["size"] >= tokens.MIN_TEXT_PX
        if panel == "1920x1080":
            small = elements_of(plan.make(many_pages(3, alarm_on="P1")), "P0")
            ys_small = [p[1] for p in small["frame__nav_p_P1_a2"]["points"]]
            assert max(ys) - min(ys) > max(ys_small) - min(ys_small)
            assert got["frame__nav_p_P1_a2_n"]["font"]["size"] > \
                small["frame__nav_p_P1_a2_n"]["font"]["size"]

    def test_a_title_too_long_for_a_navigation_button_names_nav_once(self):
        d = many_pages(4)
        del d["pages"][2]["nav"]
        d["pages"][2]["title"] = "Dosing and filling unit"
        with pytest.raises(plan.PlanError) as err:
            plan.make(d)
        assert len(err.value.problems) == 1, err.value.problems
        assert err.value.problems[0].startswith("P2: the page needs a `nav` word of at most")
        assert "Its title 'Dosing and filling unit'" in err.value.problems[0]
        d["pages"][2]["nav"] = "Dosing"
        plan.make(d)


# ---------------------------------------------------------------------------
# D7, D8, D9, D13, D14: where things are drawn
# ---------------------------------------------------------------------------

class TestDrawing:
    def line(self, at, value=None, panel="1280x800"):
        stations = [{"name": "Pump", "symbol": "pump_centrifugal", "on": "P.xRun",
                     "fault": "P.xFault", "manual": "P.xMan", "priority": 2},
                    {"name": "Tank", "symbol": "tank_vertical"}]
        if value:
            stations[0]["value"] = value
        return plan.make(one_page([{"id": "ln", "type": "line", "at": at,
                                    "stations": stations}], panel=panel))

    def test_man_and_the_alarm_mark_stand_at_the_symbol(self):
        made = self.line([1, 1, 12, 4])
        got = elements_of(made)
        symbol = [el for n, el in got.items() if n.startswith("ln__st0_sym")]
        body = [el for el in symbol if "x" in el][0]
        right, top = body["x"] + body["width"], body["y"]
        mark = got["ln__st0_fault"]["points"]
        mark_xs, mark_ys = [p[0] for p in mark], [p[1] for p in mark]
        size = max(mark_xs) - min(mark_xs)
        # The mark stands at the top right corner of the symbol, not at the
        # far edge of the station.
        assert 0 <= min(mark_xs) - right <= size
        assert abs(max(mark_ys) - top) <= size
        station_right = got["ln__st0_name"]["x"] + got["ln__st0_name"]["width"]
        assert max(mark_xs) < station_right - 100
        # Man shares the line of the state word.
        assert got["ln__st0_man"]["y"] == got["ln__st0_on"]["y"]
        assert got["ln__st0_on"]["x"] + got["ln__st0_on"]["width"] == got["ln__st0_man"]["x"]

    def test_a_value_wider_than_its_station_keeps_its_unit_on_a_second_line(self):
        value = {"var": "P.rFlow", "unit": "m3/h per line", "decimals": 1}
        made = self.line([1, 1, 3, 6], value)
        got = elements_of(made)
        assert got["ln__st0_value"]["text"] == "%.1f"
        assert got["ln__st0_unit"]["text"] == "m3/h per line"
        assert got["ln__st0_unit"]["y"] == got["ln__st0_value"]["y"] + got["ln__st0_value"]["height"]

    def test_a_unit_that_cannot_be_shown_is_named_in_a_note(self):
        value = {"var": "P.rFlow", "unit": "m3/h per line", "decimals": 1}
        try:
            made = self.line([1, 1, 3, 2], value)
        except plan.PlanError:
            pytest.skip("this card holds no line at all")
        got = elements_of(made)
        if "ln__st0_unit" not in got:
            assert any("is shown without its unit m3/h per line" in n for n in made["notes"])

    def test_the_analog_indicators_of_a_page_stand_the_same_way(self):
        value = dict(LEVEL)
        widgets = [{"id": "a%d" % n, "type": "analog", "at": at, "value": dict(value)}
                   for n, at in enumerate(([1, 1, 3, 4], [4, 1, 3, 4], [7, 1, 3, 3]))]
        page_ = components.Page(tokens.panel("1280x800"), tokens.palette(), plan.Helper())
        made = plan.make(one_page(widgets))
        got = elements_of(made)
        ways = set()
        for n in range(3):
            track = got["a%d__track" % n]
            ways.add("vertical" if track["height"] > track["width"] else "horizontal")
        assert len(ways) == 1, ways
        del page_

    def test_cards_alone_would_have_disagreed(self):
        # The page of the test above, card by card: without the shared
        # choice they do not all stand the same way.
        panel, pal = tokens.panel("1280x800"), tokens.palette()
        page_ = components.Page(panel, pal, plan.Helper())
        from mcptoolkit_for_codesys.hmi import layout
        grid = list(layout.check_grid(panel, None, False, False))
        ways = []
        for at in ([1, 1, 3, 4], [4, 1, 3, 4], [7, 1, 3, 3]):
            box = layout.tile(panel, at, grid, False, False)
            ways.append(components._own_orientation(components._body_of(page_, box, "Level")))
        if len(set(ways)) == 1:
            pytest.skip("these cards agree on this panel")
        assert len(set(ways)) == 2

    def test_an_orientation_that_is_given_is_kept(self):
        widgets = [{"id": "a0", "type": "analog", "at": [1, 1, 3, 4], "value": dict(LEVEL),
                    "orientation": "horizontal"},
                   {"id": "a1", "type": "analog", "at": [4, 1, 3, 4], "value": dict(LEVEL)}]
        got = elements_of(plan.make(one_page(widgets)))
        assert got["a0__track"]["width"] > got["a0__track"]["height"]
        assert got["a1__track"]["height"] > got["a1__track"]["width"]

    def test_a_setpoint_shows_its_range_when_the_card_has_the_line(self):
        w = {"id": "sp", "type": "setpoint", "at": [1, 1, 4, 3],
             "value": {"var": "P.rSp", "unit": "%", "min": 0, "max": 100}}
        got = elements_of(plan.make(one_page([w])))
        assert got["sp__range"]["text"] == "0 to 100 %"

    def test_lines_sizes_the_alarm_list(self):
        def table(lines=None):
            w = {"id": "al", "type": "alarms", "at": [1, 1, 8, 8]}
            if lines:
                w["lines"] = lines
            made = plan.make(one_page([w], alarms=copy.deepcopy(ALARMS)))
            return elements_of(made)["al__table"], made["notes"]
        whole, _notes = table()
        three, notes = table(3)
        row_h = three["properties"]["General table configuration.Row height"]
        assert three["height"] == 4 * row_h < whole["height"]
        assert not [n for n in notes if "`lines`" in n]
        many, notes = table(50)
        assert many["height"] == whole["height"]
        assert any("lines of the 50 asked for with `lines`" in n for n in notes)

    def test_the_stop_buttons_of_the_templates_have_feedback(self):
        made = templates.describe("all", "1280x800", templates.demo())["description"]
        stops = [item for p in made["pages"] for w in p.get("widgets") or []
                 if w["type"] == "buttons" for item in w["items"] if item["label"] == "Stop"]
        assert stops and all(item["feedback"].startswith("NOT ") for item in stops)
        result = check.check_screen(made)
        assert [f for f in result["findings"] if f["rule"] == "A8"] == []

    def test_one_unit_on_one_trend_in_the_templates(self):
        made = templates.describe("trends", "1280x800", templates.demo())["description"]
        trends = [w for p in made["pages"] for w in p.get("widgets") or []
                  if w["type"] == "trend"]
        assert trends
        for w in trends:
            units = {(row["value"].get("unit") or "") for row in w["series"]}
            assert len(units) == 1, w
            assert "seconds" not in w


# ---------------------------------------------------------------------------
# D11, D12, C06: the process diagram
# ---------------------------------------------------------------------------

def diagram(items, pipes):
    return one_page([{"id": "pfd", "type": "process", "at": [1, 1, 10, 6], "items": items,
                      "pipes": pipes}])


PUMP = {"id": "P1", "symbol": "pump_centrifugal", "x": 20, "y": 50}
VALVE = {"id": "V1", "symbol": "valve", "x": 80, "y": 50}
TEE = {"id": "J1", "symbol": "tee", "x": 50, "y": 50}
INSTRUMENT = "instrument_field"


class TestProcessDrawing:
    def test_a_tee_is_drawn_as_its_pipes_are(self):
        made = plan.make(diagram([PUMP, VALVE, TEE,
                                  {"id": "V2", "symbol": "valve", "x": 50, "y": 80}],
                                 [{"from": "P1.out", "to": "J1.a"},
                                  {"from": "J1.b", "to": "V1.in"},
                                  {"from": "J1.c", "to": "V2.in"}]))
        got = elements_of(made)
        tee = [el for n, el in got.items() if n.startswith("pfd__J1_s")]
        lines = [el for el in tee if el["type"] == "Line"]
        assert lines and all(el["line_width"] == process.PIPE_WIDTH for el in lines)
        dot = [el for el in tee if el["type"] == "Ellipse"][0]
        assert dot["width"] == dot["height"] == 2 * process.PIPE_WIDTH + 1

    def test_a_signal_is_dashed_and_a_tap_is_not(self):
        items = [PUMP, VALVE,
                 {"id": "FT", "symbol": INSTRUMENT, "x": 50, "y": 20, "tag": "FT-101",
                  "tap": [50, 50]},
                 {"id": "FC", "symbol": INSTRUMENT, "x": 80, "y": 20, "tag": "FC-101"}]
        made = plan.make(diagram(items, [{"from": "P1.out", "to": "V1.in"},
                                         {"from": "FT.right", "to": "FC.left",
                                          "signal": True}]))
        got = elements_of(made)
        signal, tap = got["pfd__pipe2"], got["pfd__pipe3"]
        assert signal["properties"] == {"Appearance.Line style": process.DASHED}
        assert "properties" not in tap and tap["line_width"] == process.SIGNAL_WIDTH

    @pytest.mark.parametrize("pipe, said", [
        ({"path": [[30, 50], [60, 70]]}, "runs at a slant"),
        ({"path": [[30, 50], [500, 50]]}, "is outside the diagram"),
        ({"via": [[500, -40]]}, None),
        ({"via": [[50, 400]]}, "is outside the diagram"),
    ])
    def test_a_path_and_via_are_held_to_the_diagram(self, pipe, said):
        d = diagram([PUMP, VALVE], [dict({"from": "P1.out", "to": "V1.in"}, **pipe)])
        found = screen.problems(d)
        if said is None:
            assert found                     # refused by the schema or by the span
        else:
            assert any(said in p for p in found), found

    def test_a_path_that_does_not_reach_its_ports_is_a_problem(self):
        d = diagram([PUMP, VALVE], [{"from": "P1.out", "to": "V1.in",
                                     "path": [[40, 20], [60, 20]]}])
        assert screen.problems(d) == []
        with pytest.raises(plan.PlanError) as err:
            plan.make(d)
        assert any("has a `path` that does not start at P1.out and end at V1.in" in p
                   for p in err.value.problems)


# ---------------------------------------------------------------------------
# C03, L6, C08, C09, C11, C12, C13, C14, C04: descriptions that were accepted
# ---------------------------------------------------------------------------

class TestDescriptions:
    def alarms(self, *rows):
        return one_page([], alarms=list(rows))

    def test_a_limit_alarm_needs_its_limit(self):
        found = screen.problems(self.alarms(
            {"text": "T-100 level high", "priority": 2, "var": "P.rLevel", "kind": "upper"}))
        assert len(found) == 1 and "an alarm of the kind upper needs `limit`" in found[0]

    def test_two_alarms_with_one_id_are_refused_with_both_places(self):
        found = screen.problems(self.alarms(
            {"id": 1, "text": "P-1 fault", "priority": 2, "var": "P.x1"},
            {"id": 1, "text": "P-2 fault", "priority": 2, "var": "P.x2"}))
        assert len(found) == 1 and found[0].startswith("alarms[1] (P-2 fault): the id 1 is "
                                                       "also the id of alarms[0]")

    def test_an_alarm_without_an_id_gets_a_number_that_is_free(self):
        rows = [{"id": 1, "text": "P-1 fault", "priority": 2, "var": "P.x1"},
                {"text": "P-2 fault", "priority": 2, "var": "P.x2"},
                {"text": "P-3 fault", "priority": 2, "var": "P.x3"},
                {"id": 3, "text": "P-4 fault", "priority": 2, "var": "P.x4"}]
        assert screen.alarm_ids(rows) == [1, 2, 4, 3]
        assert screen.problems(self.alarms(*rows)) == []
        got = plan.alarm_plan(rows)["groups"][0]["alarms"]
        assert [r["id"] for r in got] == [1, 2, 4, 3]

    def test_an_alarm_on_a_change_is_in_no_count(self):
        made = plan.make(one_page([], alarms=[
            {"text": "M-1 state changed", "priority": 3, "var": "P.iState", "kind": "change"},
            {"text": "P-1 fault", "priority": 2, "var": "P.xFault"}]))
        text = made["helper"]["implementation"]
        assert "P.iState" not in text and "BOOL_TO_INT(P.xFault)" in text
        assert any("Alarms of the kind `change`" in n for n in made["notes"])
        assert [a["type"] for a in made["alarms"]["groups"][0]["alarms"]] == ["change", "digital"]

    def test_a_step_below_one_on_a_whole_number_is_a_problem(self):
        w = {"id": "sp", "type": "setpoint", "at": [1, 1, 4, 2], "step": 0.5,
             "value": {"var": "P.wCount", "min": 0, "max": 10}}
        with pytest.raises(plan.PlanError) as err:
            plan.make(one_page([w]), {"P.wCount": "WORD"})
        assert "the step 0.5 of P.wCount, a WORD, must be a whole number of at least 1" \
            in err.value.problems[0]
        plan.make(one_page([dict(w, step=2)]), {"P.wCount": "WORD"})
        plan.make(one_page([w]), {"P.wCount": "REAL"})

    @pytest.mark.parametrize("step", [0, -1])
    def test_a_step_of_nothing_is_refused(self, step):
        w = {"id": "sp", "type": "setpoint", "at": [1, 1, 4, 2], "step": step,
             "value": {"var": "P.rSp"}}
        assert any("step" in p for p in screen.problems(one_page([w])))

    def test_item_ids_of_a_diagram_are_not_widget_ids(self):
        d = diagram([dict(PUMP, id="T1"), VALVE], [{"from": "T1.out", "to": "V1.in"}])
        d["pages"][0]["widgets"].append({"id": "T1", "type": "text", "at": [11, 1, 2, 2],
                                         "text": "Note"})
        assert screen.problems(d) == []
        d["pages"][0]["widgets"].append({"id": "pfd", "type": "text", "at": [11, 3, 2, 2],
                                         "text": "Note"})
        assert any("the id pfd is also used by widgets[0]" in p for p in screen.problems(d))

    def test_page_names_differ_by_more_than_capitals(self):
        d = {"pages": [{"name": "Main", "title": "Main"}, {"name": "MAIN", "title": "Other"}]}
        found = screen.problems(d)
        assert len(found) == 1 and "the name is also used by pages[0]" in found[0]

    @pytest.mark.parametrize("wid", ["frame", "Frame", "dlg", "a__b"])
    def test_ids_the_layer_uses_itself_are_refused(self, wid):
        d = one_page([{"id": wid, "type": "text", "at": [1, 1, 2, 2], "text": "Note"}])
        found = screen.problems(d)
        assert len(found) == 1 and "the id %s" % wid in found[0]

    def test_real_literals(self):
        assert st_real(1e-7) == "1.0E-7" and st_real(1e-9) == "1.0E-9"
        assert st_real(1e20) == "1.0E+20" or st_real(1e20) == "1.0E20"
        assert st_real(2.5e-7) == "2.5E-7" and st_real(0.001) == "0.001"
        for bad in (float("nan"), float("inf"), float("-inf")):
            with pytest.raises(ValueError):
                st_real(bad)

    def test_string_literals_write_line_breaks_as_st_does(self):
        assert st_string("Stop\nline 2") == "'Stop$Nline 2'"
        assert st_string("a\tb\r") == "'a$Tb$R'"
        assert st_string("5$ 'x'") == "'5$$ $'x$''"

    @pytest.mark.parametrize("number", [float("nan"), float("inf"), 1e300])
    def test_numbers_no_real_holds_are_refused(self, number):
        d = one_page([{"id": "v", "type": "value", "at": [1, 1, 2, 2],
                       "value": {"var": "P.r", "min": 0, "max": number}}])
        assert any("pages[0].widgets[0].value.max" in p and "REAL" in p
                   for p in screen.problems(d))

    @pytest.mark.parametrize("variable", ["P.x; P.y := 1", "P.x (* note *)", "P.x // note",
                                          "P.x := TRUE", "P.x\nP.y"])
    def test_a_variable_is_one_variable(self, variable):
        d = one_page([{"id": "v", "type": "value", "at": [1, 1, 2, 2], "value": variable}])
        found = screen.problems(d)
        assert len(found) == 1 and "is not a variable" in found[0]

    @pytest.mark.parametrize("words", ["50% Last", "100 % erreicht", "Fill 80 % of tank"])
    def test_a_percent_sign_in_a_text_is_no_placeholder(self, words):
        assert hmi_text.placeholders(words) == []
        assert hmi_text.shown(words, False) == words
        got = els(label("t", words, w=300))
        assert "B1" not in ids(got)

    @pytest.mark.parametrize("words", ["%d pcs", "%.1f bar", "%5.2f", "%s", "%x"])
    def test_real_placeholders_still_are(self, words):
        assert len(hmi_text.placeholders(words)) == 1

    def test_a_label_is_measured_as_it_is_written(self):
        # '50% Last' was measured as '5088888ast'.
        size = 14
        wide = int(hmi_text.width("50% Last", size)) + 9
        assert "L5" not in ids(els(label("t", "50% Last", w=wide, h=24)))


TYPED = {"GVL": [
    {"section": "VAR_GLOBAL", "name": "s", "type": "STRING(20)"},
    {"section": "VAR_GLOBAL", "name": "t", "type": "TIME"},
    {"section": "VAR_GLOBAL", "name": "arr", "type": "ARRAY [0..3] OF REAL"},
    {"section": "VAR_GLOBAL", "name": "r", "type": "REAL"},
    {"section": "VAR_GLOBAL", "name": "i", "type": "INT"},
    {"section": "VAR_GLOBAL", "name": "x", "type": "BOOL"},
    {"section": "VAR_GLOBAL", "name": "w", "type": "WORD"},
    {"section": "VAR_GLOBAL CONSTANT", "name": "aC", "type": "ARRAY [0..3] OF INT"},
    {"section": "VAR_GLOBAL", "name": "wIn", "type": "WORD", "address": "%IW2"}]}


class TestTypes:
    def analog(self, variable):
        return scr(page(widgets=[widget("analog", at=(1, 1, 3, 4),
                                        value={"var": variable, "unit": "%", "min": 0,
                                               "max": 10})]), variables=TYPED)

    @pytest.mark.parametrize("variable, said", [
        ("GVL.s", "is a STRING and is used as a number"),
        ("GVL.t", "is a TIME and is used as a number"),
        ("GVL.x", "is a BOOL and is used as a number"),
        ("GVL.arr", "is an array (ARRAY [0..3] OF REAL) and is used without an index")])
    def test_what_is_no_number_is_an_error_in_an_analog_indicator(self, variable, said):
        got = self.analog(variable)
        assert any(said in m for m in messages(got, "B3")), got["findings"]
        assert got["passed"] is False

    @pytest.mark.parametrize("variable", ["GVL.r", "GVL.i", "GVL.w", "GVL.arr[1]"])
    def test_numbers_pass(self, variable):
        assert messages(self.analog(variable), "B3") == []

    def test_a_status_needs_a_bool(self):
        def status(variable):
            return scr(page(widgets=[widget("status", items=[
                {"label": "State", "var": variable}])]), variables=TYPED)
        assert any("is a REAL and is used as a BOOL" in m for m in messages(status("GVL.r"), "B3"))
        assert messages(status("GVL.x"), "B3") == []
        assert messages(status("GVL.w.3"), "B3") == []          # a bit of a word
        assert messages(status("GVL.r > 5"), "B3") == []        # a comparison


# ---------------------------------------------------------------------------
# L9, L10, T9, T11: the rules that decide what is built
# ---------------------------------------------------------------------------

class TestRules:
    @pytest.mark.parametrize("element, said", [
        (dict(button("b", "Set"), tap_variable="GVL.aC[1]"), "is a constant"),
        (dict(button("b", "Set"), toggle_variable="GVL.wIn.3"), "is an input (%IW2)"),
        ({"name": "s", "type": "Slider", "x": 16, "y": 64, "width": 200, "height": 48,
          "variable": "GVL.wIn"}, "is an input (%IW2)"),
        ({"name": "c", "type": "Checkbox", "x": 16, "y": 64, "width": 48, "height": 48,
          "variable": "GVL.aC[2]"}, "is a constant"),
        ({"name": "d", "type": "DipSwitch", "x": 16, "y": 64, "width": 48, "height": 48,
          "switch_variable": "GVL.wIn.0"}, "is an input (%IW2)")])
    def test_every_way_to_write_an_input_or_a_constant_is_an_error(self, element, said):
        got = els(element, variables=TYPED)
        assert any(said in m for m in messages(got, "B4")), got["findings"]

    def test_code_of_ones_own_is_named_as_not_checked(self):
        got = els(dict(button("b", "Calc"), actions=[{"kind": "execute_st",
                                                      "code": "GVL.wIn := 1;"}]),
                  variables=TYPED)
        assert ["b runs Structured Text of its own."] == messages(got, "B4")

    @pytest.mark.parametrize("more", [
        {"actions": [{"kind": "write_variable", "variable": "PLC_PRG.xStop"}]},
        {"actions": [["click", "write_variable"]]},                 # as it is read back
        {"actions": [["click", "write_variable_"]]},                # as SP22 names it
        {"actions": [{"kind": "execute_st", "code": "PLC_PRG.xStop := TRUE;"}]},
        {"tap_variable": "PLC_PRG.xStop"}])
    def test_a_stop_that_acts_at_once_is_found_however_it_writes(self, more):
        got = els(dict(button("b", "Stop"), **more))
        assert ["b (Stop) acts at once, without a confirmation."] == messages(got, "A5")

    def test_a_stop_behind_a_dialog_is_fine(self):
        got = els(dict(button("b", "Stop"), actions=[{"kind": "open_dialog", "dialog": "D"}]))
        assert messages(got, "A5") == []

    @pytest.mark.parametrize("label_, more, found", [
        ("Force outputs", {}, True), ("Unlock door", {}, True), ("Empty tank", {}, True),
        ("Lamp test", {}, False), ("Lamp test", {"consequential": True}, True),
        ("Lamp test", {"consequential": True, "confirm": True}, False)])
    def test_a_command_can_be_named_consequential(self, label_, more, found):
        got = scr(page(widgets=[widget("buttons", items=[
            dict({"label": label_, "var": "P.x", "feedback": "P.y"}, **more)])]))
        assert bool(messages(got, "A5")) is found

    def test_a_banner_is_an_alarm_banner_or_bound_elements_of_that_name(self):
        def has_banner(*elements):
            got = check.check_elements(list(elements), width=800, height=480,
                                       background="#D9D9D9")
            return "N4" not in ids(got)
        unbound = {k: v for k, v in BANNER.items() if k != "invisible_variable"}
        assert has_banner(BANNER)
        assert has_banner({"name": "frame__banner", "type": "AlarmBanner", "x": 0, "y": 400,
                           "width": 800, "height": 48})
        assert has_banner(dict(unbound, text_variable="PRG_HMI.sAlarm", text="%s",
                               font={"size": 14, "color": "#1A1A1A"}))
        # A picture of a banner, a name that only holds the word, an alarm table.
        assert not has_banner(unbound)
        assert not has_banner(dict(BANNER, name="MyBannerPicture"))
        assert not has_banner({"name": "list", "type": "AlarmTable", "x": 0, "y": 100,
                               "width": 800, "height": 200})

    @pytest.mark.parametrize("size, severity", [(39, "error"), (40, "warning"),
                                                (47, "warning"), (48, None)])
    def test_the_touch_thresholds_on_both_sides(self, size, severity):
        got = els(button("b", "Go", w=size, h=size))
        found = [f["severity"] for f in got["findings"] if f["rule"] == "T1"]
        assert found == ([severity] if severity else [])

    @pytest.mark.parametrize("size, severity", [(9, "error"), (10, "warning"),
                                                (13, "warning"), (14, None)])
    def test_the_text_thresholds_on_both_sides(self, size, severity):
        got = els(label("t", "Level", font={"size": size, "color": "#1A1A1A"}))
        found = [f["severity"] for f in got["findings"] if f["rule"] == "L1"]
        assert found == ([severity] if severity else [])

    @pytest.mark.parametrize("gap, found", [(7, True), (8, False)])
    def test_the_gap_threshold_on_both_sides(self, gap, found):
        got = els(button("a", "Go", x=16, w=96), button("b", "On", x=16 + 96 + gap, w=96))
        assert ("T2" in ids(got)) is found


# ---------------------------------------------------------------------------
# T8: the shapes of the four priorities
# ---------------------------------------------------------------------------

class TestShapes:
    def test_the_four_outlines_differ_and_the_triangles_point_opposite_ways(self):
        shapes = components._SHAPES
        used = [tokens.alarm(tokens.palette(), p)["shape"] for p in (1, 2, 3, 4)]
        assert len(set(used)) == 4
        outlines = [tuple(sorted(shapes[name])) for name in used]
        assert len(set(outlines)) == 4

        def apex(points):
            """The y of the one point that has its row to itself."""
            ys = [y for _x, y in points]
            return [y for y in ys if ys.count(y) == 1][0]
        assert apex(shapes["triangle"]) == min(y for _x, y in shapes["triangle"])
        assert apex(shapes["inverted_triangle"]) == max(
            y for _x, y in shapes["inverted_triangle"])

    def test_the_built_marks_of_priorities_two_and_three_are_not_the_same_outline(self):
        panel = tokens.panel("800x480")
        page_ = components.Page(panel, tokens.palette(), plan.Helper())
        page_.widget = "w"
        got = {}
        for priority in (1, 2, 3, 4):
            page_.badge("m%d" % priority, 100, 100, 24, priority, "x", "NOT x")
        for el in page_.elements:
            if el["type"] == "Polygon":
                got[el["name"]] = [tuple(p) for p in el["points"]]
        assert len({tuple(v) for v in got.values()}) == 4
        two, three = got["w__m2"], got["w__m3"]
        assert len(two) == len(three) == 3 and sorted(two) != sorted(three)
        # Two is point up, three is point down.
        assert [p[1] for p in two].count(min(p[1] for p in two)) == 1
        assert [p[1] for p in three].count(max(p[1] for p in three)) == 1


# ---------------------------------------------------------------------------
# L7, L15, L12: the tools around the build
# ---------------------------------------------------------------------------

class TestToolsAround:
    def test_a_transform_list_with_a_wrong_end_is_refused_at_once(self):
        value = " ".join(["rotate(1)"] * 60) + " x"
        svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">' \
              '<path d="M0 0L10 10" transform="%s"/></svg>' % value
        started = time.perf_counter()
        found = svgcheck.check_svg(svg)
        assert time.perf_counter() - started < 2.0
        assert any("transform" in p for p in found)

    @pytest.mark.parametrize("value", ["translate(10 20)", "rotate(45) scale(2)",
                                       "translate(1,2), rotate(3 4 5)",
                                       "matrix(1 0 0 1 0 0)\tskewX(3)"])
    def test_real_transforms_still_pass(self, value):
        svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">' \
              '<path d="M0 0L10 10" transform="%s"/></svg>' % value
        assert svgcheck.check_svg(svg) == []

    def test_a_long_attribute_and_a_long_number_are_refused_before_any_pattern(self):
        long_value = "1" + " 1" * 1500
        svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">' \
              '<path d="M0 0L10 10" stroke-dasharray="%s"/></svg>' % long_value
        assert any("has at most" in p for p in svgcheck.check_svg(svg))
        svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">' \
              '<circle cx="5" cy="5" r="%s"/></svg>' % ("9" * 60)
        assert any("more than 40 digits" in p for p in svgcheck.check_svg(svg))

    def test_a_sheet_asked_as_png_never_replaces_another_file(self, tmp_path, monkeypatch):
        from mcptoolkit_for_codesys.hmi import sheet

        def no_browser(*_args, **_more):
            raise RuntimeError("No browser was found to draw the PNG.")
        monkeypatch.setattr(sheet, "render_png", no_browser)
        mine = tmp_path / "sheet.svg"
        mine.write_text("my own drawing", encoding="utf-8")
        out = run_tool("codesys.hmi.symbols", {"action": "sheet",
                                               "path": str(tmp_path / "sheet.png")})["data"]
        assert mine.read_text(encoding="utf-8") == "my own drawing"
        assert "written" not in out and out["svg"].startswith("<svg")
        assert "was left as it is" in out["note"]
        # With no file in the way the SVG is written beside, as before.
        out = run_tool("codesys.hmi.symbols", {"action": "sheet",
                                               "path": str(tmp_path / "other.png")})["data"]
        assert out["written"] == str(tmp_path / "other.svg")
        assert sorted(os.listdir(str(tmp_path))) == ["other.svg", "sheet.svg"]

    def test_the_build_is_announced_as_destructive_and_not_as_read_only(self):
        assert "codesys.hmi.build" in _DESTRUCTIVE
        assert "codesys.hmi.build" not in _READ_ONLY
        for name in ("codesys.hmi.check", "codesys.hmi.symbols"):
            assert name not in _DESTRUCTIVE


# ---------------------------------------------------------------------------
# C02, T1: the comparison of what was built with the plan
# ---------------------------------------------------------------------------

class TestReadBack:
    @pytest.fixture(scope="class")
    def planned(self):
        made = plan.make(one_page(copy.deepcopy(EVERY_WIDGET), alarms=copy.deepcopy(ALARMS)))
        return made["pages"][0]["elements"] + made["dialogs"][0]["elements"]

    def test_what_codesys_gives_back_for_the_plan_is_equal(self, planned):
        assert plan.compare(planned, codesys_rows(planned)) == []

    def named(self, rows, test):
        return [r for r in rows if test(r)][0]

    @pytest.mark.parametrize("what, change", [
        ("font size", lambda r: r["font"].update(size=3.0)),
        ("font weight", lambda r: r["font"].update(bold=not r["font"]["bold"])),
        ("font colour", lambda r: r["font"].update(color="#FF0000")),
        ("font name", lambda r: r["font"].update(name="Courier")),
    ])
    def test_a_font_that_differs_is_a_difference(self, planned, what, change):
        rows = codesys_rows(planned)
        row = self.named(rows, lambda r: r.get("font") and r.get("text"))
        change(row)
        found = plan.compare(planned, rows)
        assert len(found) == 1 and found[0].startswith("%s: font is" % row["name"]), what

    @pytest.mark.parametrize("key, test, change", [
        ("actions", lambda r: r.get("actions"), lambda r: r.pop("actions")),
        ("actions", lambda r: r.get("actions"),
         lambda r: r.update(actions=[["click", "execute_st"]] if r["actions"] != [
             ["click", "execute_st"]] else [["click", "open_dialog"]])),
        ("h_align", lambda r: r.get("h_align") == 1, lambda r: r.update(h_align=0)),
        ("line_width", lambda r: r.get("line_width"), lambda r: r.update(line_width=9)),
        ("wrap", lambda r: r.get("wrap"), lambda r: r.pop("wrap")),
        ("fill_color", lambda r: str(r.get("fill_color", "")).startswith("#"),
         lambda r: r.update(fill_color="#123456")),
        ("alarm_fill_color", lambda r: r.get("alarm_fill_color"),
         lambda r: r.update(alarm_fill_color="#123456")),
        ("invisible_variable", lambda r: r.get("invisible_variable"),
         lambda r: r.update(invisible_variable="P.xOther")),
        ("move_y_variable", lambda r: r.get("move_y_variable"),
         lambda r: r.pop("move_y_variable")),
        ("width", lambda r: "width" in r, lambda r: r.update(width=r["width"] + 2)),
        ("text", lambda r: r.get("text"), lambda r: r.update(text="Other")),
    ])
    def test_each_property_that_differs_is_a_difference(self, planned, key, test, change):
        rows = codesys_rows(planned)
        try:
            row = self.named(rows, test)
        except IndexError:
            pytest.skip("the page has no element with %s" % key)
        change(row)
        found = plan.compare(planned, rows)
        assert len(found) == 1 and found[0].startswith("%s: %s is" % (row["name"], key)), found

    @pytest.mark.parametrize("key, value", [
        ("toggle_variable", "P.xOther"), ("tap_variable", "P.xOther"),
        ("switch_variable", "P.xOther"), ("disable_variable", "P.xOff"),
        ("actions", [["click", "execute_st"]]), ("wrap", "wrap"), ("image", "Pool.pic")])
    def test_what_the_built_element_has_and_the_plan_does_not_is_a_difference(
            self, planned, key, value):
        rows = codesys_rows(planned)
        row = self.named(rows, lambda r: r["name"] == "val__card")
        row[key] = value
        found = plan.compare(planned, rows)
        assert found == ["val__card: %s is %r and the plan has none." % (key, value)]

    def test_a_picture_that_differs(self):
        specs = [{"type": "Image", "name": "i", "x": 0, "y": 0, "width": 10, "height": 10,
                  "image": "HmiImages.pump_1"}]
        rows = codesys_rows(specs)
        assert plan.compare(specs, rows) == []
        rows[0]["image"] = "HmiImages.valve_1"
        assert plan.compare(specs, rows) == ["i: image is 'HmiImages.valve_1' and the plan "
                                             "says 'hmiimages.pump_1'."]

    def test_the_name_codesys_gives_the_write_action_is_the_same_action(self):
        specs = [{"type": "Button", "name": "b", "x": 0, "y": 0, "width": 50, "height": 50,
                  "actions": [{"kind": "write_variable", "variable": "P.r"}]}]
        rows = codesys_rows(specs)
        rows[0]["actions"] = [["click", "write_variable_"]]
        assert plan.compare(specs, rows) == []

    def test_a_page_of_elements_with_code_of_its_own_is_built(self):
        # The row that names the code has no variable: the build looked for one.
        mine = {"panel": "800x480", "pages": [{"name": "Manual", "title": "Manual", "waive": [
            {"rule": "N4", "reason": "A service page. The banner is on the main page."}],
            "elements": [{"type": "Button", "name": "StartBtn", "x": 200, "y": 200,
                          "width": 96, "height": 48, "text": "Lamp",
                          "actions": [{"kind": "execute_st",
                                       "code": "PLC_PRG.xStart := TRUE;"}]}]}]}
        out = run_tool("codesys.hmi.build", {"screen": mine}, FakeCodesys(DECLARED))
        assert out.get("error_kind") != "BuildInterrupted", out
        assert out["status"] == "ok", out

    def test_what_cannot_be_compared_is_named(self):
        assert "what an input action does" in plan.NOT_COMPARED
        text = REGISTRY.get("codesys.hmi.build").description
        assert "cannot be read back" in text


# ---------------------------------------------------------------------------
# T7: every kind of hand edit is seen by the hash
# ---------------------------------------------------------------------------

EDITS = [
    ("x", lambda r: r.update(x=r["x"] + 4)), ("y", lambda r: r.update(y=r["y"] + 4)),
    ("width", lambda r: r.update(width=r["width"] + 4)),
    ("height", lambda r: r.update(height=r["height"] + 4)),
    ("text", lambda r: r.update(text="By hand")),
    ("fill_color", lambda r: r.update(fill_color="#010203")),
    ("frame_color", lambda r: r.update(frame_color="#010203")),
    ("alarm_fill_color", lambda r: r.update(alarm_fill_color="#010203")),
    ("font", lambda r: r.update(font={"name": "Arial", "size": 20.0, "bold": True,
                                      "italic": False, "color": "#000000"})),
    ("text_variable", lambda r: r.update(text_variable="P.other")),
    ("invisible_variable", lambda r: r.update(invisible_variable="P.hide")),
    ("tap_variable", lambda r: r.update(tap_variable="P.tap")),
    ("toggle_variable", lambda r: r.update(toggle_variable="P.toggle")),
    ("move_x_variable", lambda r: r.update(move_x_variable="P.dx")),
    ("actions", lambda r: r.update(actions=[["click", "execute_st"]])),
    ("radius", lambda r: r.update(radius=6)), ("wrap", lambda r: r.update(wrap="wrap")),
    ("h_align", lambda r: r.update(h_align=2)), ("line_width", lambda r: r.update(line_width=5)),
    ("access", lambda r: r.update(access={"Operators": "visible"})),
    ("image", lambda r: r.update(image="Pool.x")),
]


class TestHandEdits:
    @pytest.mark.parametrize("key, edit", EDITS, ids=[k for k, _e in EDITS])
    def test_the_hash_sees_it(self, key, edit):
        row = codesys_rows([{"type": "Rectangle", "name": "a", "x": 1, "y": 2, "width": 30,
                             "height": 40, "text": "A", "fill_color": "#FFFFFF"}])[0]
        changed_ = copy.deepcopy(row)
        edit(changed_)
        assert rebuild.element_hash(changed_) != rebuild.element_hash(row), key

    @pytest.mark.parametrize("key, edit", EDITS, ids=[k for k, _e in EDITS])
    def test_fail_stops_keep_leaves_and_overwrite_reports(self, key, edit):
        _page, record, rows = built()
        rows = copy.deepcopy(rows)
        edit([r for r in rows if r["name"] == "a__value"][0])
        new = copy.deepcopy(BASE)
        new["a"][1]["text"] = "A2"                      # the description changed too
        def edited(got):
            return [row["element"] for row in got["hand_edited"]]
        failed = rebuild.decide(page_of(new), record, rows, "fail")
        assert edited(failed) == ["a__value"] and failed["conflicts"], key
        kept = rebuild.decide(page_of(new), record, rows, "keep")
        assert edited(kept) == ["a__value"] and kept["conflicts"] == []
        assert kept["remove"] == [] and kept["add"] == []
        over = rebuild.decide(page_of(new), record, rows, "overwrite")
        assert edited(over) == ["a__value"] and over["conflicts"] == []
        assert "a__value" in over["remove"]


# ---------------------------------------------------------------------------
# C01, L2, L5, L8, L11, L1, T10: what a build replaces, and what it leaves
# ---------------------------------------------------------------------------

USER_PROGRAM = {"name": "PRG_HMI", "declaration": "PROGRAM PRG_HMI\nVAR\n\tiMine : INT;\nEND_VAR",
                "implementation": "iMine := iMine + 1;"}


class TestWhoseItIs:
    def test_a_program_of_the_user_with_the_helpers_name_is_not_replaced(self):
        fake = FakeCodesys(DECLARED)
        fake.program = dict(USER_PROGRAM)
        out = run_tool("codesys.hmi.build", {"screen": SMALL}, fake)
        assert out["status"] == "error" and out["error_kind"] == "HandMade", out
        assert out["conflicts"][0]["program"] == "PRG_HMI"
        assert "`helper`" in out["fix"]
        assert fake.program == USER_PROGRAM
        assert not [op for op, _a in fake.calls if op in (
            "pou.set_text", "pou.create", "hmi.put_pages", "alarm.write", "task.add_call",
            "visu.set_settings", "imagepool.set_image")]

    def test_another_helper_name_builds_beside_it(self):
        fake = FakeCodesys(DECLARED)
        fake.helper_name = "PRG_Panel"
        out = run_tool("codesys.hmi.build", {"screen": SMALL, "helper": "PRG_Panel"}, fake)
        assert out["status"] == "ok", out
        assert out["data"]["helper"]["program"] == "PRG_Panel"

    def test_overwrite_replaces_it_and_says_so(self):
        fake = FakeCodesys(DECLARED)
        fake.program = dict(USER_PROGRAM)
        out = run_tool("codesys.hmi.build", {"screen": SMALL, "on_conflict": "overwrite"}, fake)
        assert out["status"] == "ok", out
        assert out["data"]["helper_replaced"] == "PRG_HMI"
        assert any("no build made it" in n for n in out["data"]["notes"])

    def test_a_helper_of_a_build_before_is_written_again_without_a_word(self):
        fake = FakeCodesys(DECLARED)
        fake.program = {"name": "PRG_HMI", "implementation": ";", "declaration":
                        "PROGRAM PRG_HMI\nVAR\n\t" + NOTE + "\nEND_VAR"}
        out = run_tool("codesys.hmi.build", {"screen": SMALL}, fake)
        assert out["status"] == "ok", out
        assert "helper_replaced" not in out["data"]

    def test_a_helper_changed_by_hand_since_the_last_build_stops_the_next(self, tmp_path):
        fake = Project(DECLARED, str(tmp_path / "Plant.project"))
        assert build(fake, SMALL)["status"] == "ok"
        record = json.loads((tmp_path / "Plant.hmi.json").read_text(encoding="utf-8"))
        assert record["helper"]["name"] == "PRG_HMI" and record["helper"]["hash"]
        assert build(fake, SMALL)["status"] == "ok"            # unchanged: no conflict
        fake.program = dict(fake.program,
                            implementation=fake.program["implementation"] + "\n(* mine *)")
        out = build(fake, SMALL)
        assert out["status"] == "error" and out["error_kind"] == "HandMade", out
        assert "was changed by hand since the last build" in out["conflicts"][0]["problems"][0]
        out = build(fake, SMALL, on_conflict="overwrite")
        assert out["status"] == "ok" and out["data"]["helper_replaced"] == "PRG_HMI"

    def user_alarm(self, fake):
        fake.alarms = {"HMI": {"1": FakeCodesys.alarm_row({
            "id": 1, "type": "digital", "expression": "PLC_PRG.xMine", "class": "Error",
            "message": "My own alarm"})}}
        fake.classes = {"Error": {"name": "Error"}}

    def test_an_alarm_of_the_user_with_the_same_id_is_not_redefined(self):
        fake = FakeCodesys(DECLARED)
        self.user_alarm(fake)
        before = fake.state()
        out = run_tool("codesys.hmi.build", {"screen": SMALL}, fake)
        assert out["status"] == "error" and out["error_kind"] == "HandMade", out
        assert out["conflicts"][0]["alarms"] == ["1"] and out["conflicts"][0]["group"] == "HMI"
        assert "ids that are free" in out["fix"]
        assert fake.state() == before

    def test_overwrite_redefines_it_and_says_so(self):
        fake = FakeCodesys(DECLARED)
        self.user_alarm(fake)
        out = run_tool("codesys.hmi.build", {"screen": SMALL, "on_conflict": "overwrite"}, fake)
        assert out["status"] == "ok", out
        assert out["data"]["alarms_replaced"] == [{"group": "HMI", "ids": ["1"]}]
        assert fake.alarms["HMI"]["1"]["condition"] == "PLC_PRG.rLevel >= 80"

    def test_a_failed_overwrite_writes_the_users_alarm_back(self):
        fake = FakeCodesys(DECLARED, build={"errors": 1, "warnings": 0, "messages": [
            {"severity": "error", "text": "Identifier not defined"}]})
        self.user_alarm(fake)
        fake.start = "Visu_Mine"
        before = fake.state()
        out = run_tool("codesys.hmi.build", {"screen": SMALL, "on_conflict": "overwrite"}, fake)
        assert out["error_kind"] == "CompileFailed"
        assert fake.state() == before
        assert "alarms 1 of the group HMI, as they were" in out["undone"]

    def test_the_record_holds_the_alarms_and_the_next_build_knows_them(self, tmp_path):
        fake = Project(DECLARED, str(tmp_path / "Plant.project"))
        assert build(fake, SMALL)["status"] == "ok"
        record = json.loads((tmp_path / "Plant.hmi.json").read_text(encoding="utf-8"))
        assert list(record["alarms"]["HMI"]) == ["1"]
        again = build(fake, SMALL)
        assert again["status"] == "ok" and "alarms_replaced" not in again["data"]
        fewer = copy.deepcopy(SMALL)
        fewer["alarms"] = []
        out = build(fake, fewer)
        assert out["status"] == "ok", out
        assert out["data"]["alarms_not_described"] == [{"group": "HMI", "ids": ["1"]}]
        assert "1" in fake.alarms["HMI"]                       # nothing was deleted


class TestWhatABuildLeaves:
    def test_a_taken_back_build_leaves_alarms_trends_and_the_start_page(self):
        screen_ = copy.deepcopy(SMALL)
        screen_["pages"][0]["widgets"].append(
            {"id": "tr", "type": "trend", "at": [4, 3, 3, 2],
             "series": [{"value": {"var": "PLC_PRG.rLevel", "unit": "%"}}]})
        fake = FakeCodesys(DECLARED, lose="level__value")
        fake.start = "Visu_Mine"
        fake.trends = {"Trend_Main_tr": ["PLC_PRG.iCount"]}
        before = fake.state()
        out = run_tool("codesys.hmi.build", {"screen": screen_}, fake)
        assert out["status"] == "error" and out["error_kind"] == "ReadBackDiffers", out
        assert fake.state() == before
        assert fake.finished == "take_back"

    def test_the_start_page_that_was_replaced_is_named(self):
        fake = FakeCodesys(DECLARED)
        fake.start = "Visu_Mine"
        out = run_tool("codesys.hmi.build", {"screen": SMALL}, fake)
        assert out["status"] == "ok", out
        assert out["data"]["start"] == "Main" and out["data"]["start_was"] == "Visu_Mine"
        assert any("The start page of the project was Visu_Mine" in n
                   for n in out["data"]["notes"])
        fresh = run_tool("codesys.hmi.build", {"screen": SMALL}, FakeCodesys(DECLARED))
        assert "start_was" not in fresh["data"]

    def test_a_page_setting_that_differs_at_read_back_takes_the_build_back(self):
        class Narrow(FakeCodesys):
            async def call(self, op, args, timeout_s=60.0):
                answer = await FakeCodesys.call(self, op, args, timeout_s)
                if op == "hmi.put_pages":
                    answer.data["pages"][0]["page"]["width"] = 640
                return answer
        fake = Narrow(DECLARED)
        out = run_tool("codesys.hmi.build", {"screen": SMALL}, fake)
        assert out["error_kind"] == "ReadBackDiffers" and fake.finished == "take_back"
        assert any("The page's width is 640" in d for row in out["differences"]
                   for d in row["differences"])

    @pytest.mark.parametrize("wrong, said", [
        ({"inclusive": False}, "does not include its limit"),
        ({"limit": 75}, "has the limit 75 and the plan says 80"),
        ({"class": "Error"}, "has the class Error and the plan says HmiHigh"),
        ({"min_pending_time": "T#9S"}, "has the pending time T#9S"),
        ({"expression": "PLC_PRG.rOther"}, "watches PLC_PRG.rOther")])
    def test_an_alarm_that_differs_at_read_back_takes_the_build_back(self, wrong, said):
        fake = FakeCodesys(DECLARED, alarm_as=wrong)
        out = run_tool("codesys.hmi.build", {"screen": SMALL}, fake)
        assert out["status"] == "error" and out["error_kind"] == "ReadBackDiffers", out
        assert any(said in d for d in out["differences"]), out["differences"]
        assert fake.alarms == {} and fake.finished == "take_back"

    def test_the_brackets_codesys_shows_around_a_condition_are_no_difference(self):
        row = {"id": 4, "class": "AlarmConfiguration.HmiHigh", "type": "digital",
               "condition": "(PLC_PRG.xPump1Fault) = TRUE", "message": "2 P-101 fault"}
        spec = hmi_build._alarm_spec(row)
        assert spec["expression"] == "PLC_PRG.xPump1Fault" and spec["equals"] == "TRUE"
        planned = [{"id": 4, "class": "HmiHigh", "type": "digital",
                    "expression": "PLC_PRG.xPump1Fault", "message": "2 P-101 fault"}]
        assert hmi_build.alarm_differences("HMI", planned, [row]) == []
        assert hmi_build._bare("(a) AND (b)") == "(a) AND (b)"
        assert hmi_build._bare("((a.b))") == "a.b"

    def test_the_alarm_condition_includes_its_limit(self):
        upper = {"var": "P.r", "kind": "upper", "limit": 90}
        lower = {"var": "P.r", "kind": "lower", "limit": 10}
        assert components.alarm_condition(upper) == "P.r >= 90.0"
        assert components.alarm_condition(lower) == "P.r <= 10.0"
        rows = plan.alarm_plan([dict(upper, text="T-1 high", priority=2),
                                dict(lower, text="T-1 low", priority=2)])["groups"][0]["alarms"]
        assert [r["inclusive"] for r in rows] == [True, True]


class Dies(FakeCodesys):
    """CODESYS stops answering at one command."""

    def __init__(self, declared, at, back=True):
        FakeCodesys.__init__(self, declared)
        self.at, self.back, self.dead = at, back, False

    async def call(self, op, args, timeout_s=60.0):
        if op == self.at and not self.dead:
            self.dead = True
            raise TimeoutError("no answer to %s within %d s" % (op, timeout_s))
        if self.dead and not self.back:
            raise ConnectionError("the watcher is gone")
        return await FakeCodesys.call(self, op, args, timeout_s)


class TestAnInterruptedBuild:
    def test_a_timeout_in_the_middle_is_taken_back_and_said(self):
        fake = Dies(DECLARED, "build.build")
        fake.start = "Visu_Mine"
        before = fake.state()
        out = run_tool("codesys.hmi.build", {"screen": SMALL}, fake)
        assert out["status"] == "error" and out["error_kind"] == "BuildInterrupted", out
        assert "TimeoutError: no answer to build.build" in out["error"]
        assert "The build was taken back." in out["error"]
        assert fake.state() == before and fake.finished == "take_back"
        assert all("stay" in s for s in out.get("left_in_place") or [])

    def test_when_codesys_is_gone_the_result_says_what_was_left(self):
        fake = Dies(DECLARED, "build.build", back=False)
        out = run_tool("codesys.hmi.build", {"screen": SMALL}, fake)
        assert out["error_kind"] == "BuildInterrupted"
        assert "Not everything could be taken back" in out["error"]
        assert "taken back by CODESYS itself" in out["error"]
        left = " ".join(out["left_in_place"])
        assert "pages Dlg_Confirm, Main" in left and "helper program PRG_HMI" in left
        assert "CODESYS did not answer (ConnectionError)" in left

    def test_before_anything_was_changed_it_says_so(self):
        fake = Dies(DECLARED, "pou.list_variables")
        out = run_tool("codesys.hmi.build", {"screen": SMALL}, fake)
        assert out["error_kind"] == "BuildInterrupted"
        assert "Nothing was changed." in out["error"]
        assert fake.program is None and fake.pages == {}


# ---------------------------------------------------------------------------
# L8: the project's declaration counts, not the description's claim
# ---------------------------------------------------------------------------

class TestTheProjectDeclares:
    def test_a_constant_cannot_be_declared_writable_in_the_description(self):
        d = {"panel": "800x480", "pages": [{"name": "Main", "title": "Main", "widgets": [
            {"id": "b", "type": "buttons", "at": [1, 1, 3, 2],
             "items": [{"label": "Set", "var": "PLC_PRG.xRun", "feedback": "PLC_PRG.xStart"}]}]}]}
        declared = {"PLC_PRG": [dict(row) for row in DECLARED["PLC_PRG"]]}
        for row in declared["PLC_PRG"]:
            if row["name"] == "xRun":
                row["section"] = "VAR CONSTANT"
        claim = dict(d, variables={"PLC_PRG": [
            {"name": "xRun", "type": "BOOL", "section": "VAR"},
            {"name": "xStart", "type": "BOOL", "section": "VAR"}]})
        out = run_tool("codesys.hmi.build", {"screen": claim}, FakeCodesys(declared))
        assert out["status"] == "error" and out["error_kind"] == "VariablesNotResolved", out
        assert any(f["rule"] == "B4" and "is a constant" in f["message"]
                   for f in out["findings"])

    def test_the_result_says_whose_declaration_was_used(self):
        claim = dict(copy.deepcopy(SMALL), variables={"PLC_PRG": DECLARED["PLC_PRG"],
                                                      "Other": []})
        out = run_tool("codesys.hmi.build", {"screen": claim}, FakeCodesys(DECLARED))
        assert out["status"] == "ok", out
        resolve = [s for s in out["data"]["steps"] if s["step"] == "resolve"][0]
        assert resolve["notes"] == ["The project declares PLC_PRG: its declaration was used, "
                                    "not the one in `variables`."]


# ---------------------------------------------------------------------------
# L3, L13, L14, C11: which project and which application the record is for
# ---------------------------------------------------------------------------

class TestTheRecord:
    def test_a_record_of_another_project_is_refused(self, tmp_path):
        fake = Project(DECLARED, str(tmp_path / "Plant.project"))
        assert build(fake)["status"] == "ok"
        other = Project(DECLARED, str(tmp_path / "Plant.project"))
        other.guid = "app-of-another-project"
        other.rows = copy.deepcopy(fake.rows)
        out = build(other)
        assert out["status"] == "error" and out["error_kind"] == "RecordUnreadable", out
        assert "belongs to another project" in out["error"]
        assert other.changing() == []

    def test_two_applications_do_not_share_a_page_of_the_same_name(self, tmp_path):
        path = str(tmp_path / "Plant.project")
        first = Project(DECLARED, path)
        assert build(first)["status"] == "ok"
        second = Project(DECLARED, path)

        async def call(op, args, timeout_s=60.0, _inner=second.call):
            answer = await _inner(op, args, timeout_s)
            if op == "hmi.pages_there":
                answer.data.update(home="Device/Panel2", home_guid="app-2",
                                   elsewhere=[{"name": "Main", "path": "Device/Application/Main"}])
            return answer
        second.call = call
        out = build(second)
        assert out["status"] == "ok", out
        assert [(p["name"], p["change"]) for p in out["data"]["pages"]] == [("Main", "made")]
        assert any("lie in another application and were not touched: Device/Application/Main"
                   in n for n in out["data"]["notes"])
        record = json.loads((tmp_path / "Plant.hmi.json").read_text(encoding="utf-8"))
        assert record["application"] == "Device/Application" and "Main" in record["pages"]
        assert "Main" in record["others"]["Device/Panel2"]["pages"]
        # The first application still knows its own page.
        again = build(first)
        assert [(p["name"], p["change"]) for p in again["data"]["pages"]] == [("Main", "none")]

    def test_a_page_whose_name_differs_by_capitals_is_the_same_page(self, tmp_path):
        fake = Project(DECLARED, str(tmp_path / "Plant.project"))
        fake.rows = {"main": codesys_rows([{"type": "Rectangle", "name": "mine", "x": 0,
                                            "y": 0, "width": 10, "height": 10}])}
        out = build(fake)
        assert out["status"] == "error" and out["error_kind"] == "HandMade", out
        assert out["conflicts"][0]["page"] == "Main" and fake.changing() == []

    def test_the_record_is_held_to_the_file_rules(self, tmp_path):
        protected = tmp_path / "install"
        protected.mkdir()
        fake = Project(DECLARED, str(protected / "Sample.project"))
        ctx = ToolContext(ipc=fake, install=None, manager=None,
                          file_access=FileAccess(protected=[str(protected)]))
        import asyncio
        out = json.loads(asyncio.run(REGISTRY.get("codesys.hmi.build").handler(
            ctx, {"screen": TWO})))
        assert out["status"] == "error" and out["error_kind"] == "FileAccessDenied", out
        assert "The record of the build points into" in out["error"]
        assert "Nothing was changed" in out["error"]
        assert fake.changing() == [] and os.listdir(str(protected)) == []

    def test_outside_the_allowed_folders_too(self, tmp_path):
        allowed = tmp_path / "work"
        allowed.mkdir()
        fake = Project(DECLARED, str(tmp_path / "elsewhere" / "Plant.project"))
        ctx = ToolContext(ipc=fake, install=None, manager=None,
                          file_access=FileAccess(allowed=[allowed]))
        import asyncio
        out = json.loads(asyncio.run(REGISTRY.get("codesys.hmi.build").handler(
            ctx, {"screen": TWO})))
        assert out["error_kind"] == "FileAccessDenied" and "--allow-dir" in out["error"]

    def test_sections_of_a_record(self):
        top = {"format": 1}
        one = rebuild.with_section(None, "A", {"pages": {"Main": 1}}, top)
        assert one == {"format": 1, "application": "A", "pages": {"Main": 1}}
        two = rebuild.with_section(one, "B", {"pages": {"Main": 2}}, top)
        assert rebuild.section(two, "A")["pages"] == {"Main": 1}
        assert rebuild.section(two, "B")["pages"] == {"Main": 2}
        assert rebuild.section(two, "C") == {}
        back = rebuild.with_section(two, "A", {"pages": {"Main": 3}}, top)
        assert rebuild.section(back, "A")["pages"] == {"Main": 3}
        assert rebuild.section(back, "B")["pages"] == {"Main": 2}
        # A record from before names no application: it is the one that is built.
        assert rebuild.section({"format": 1, "pages": {"Main": 9}}, "A")["pages"] == {"Main": 9}

    def test_the_hash_of_a_program_does_not_see_line_ends(self):
        assert rebuild.text_hash("A\r\nB  \r\n", "x;\n") == rebuild.text_hash("A\nB", "x;")
        assert rebuild.text_hash("A\nB", "x;") != rebuild.text_hash("A\nB", "y;")


# ---------------------------------------------------------------------------
# L4: what was made again without a way to compare it
# ---------------------------------------------------------------------------

class TestRemadeBlind:
    def test_a_remade_alarm_table_is_named_as_not_compared(self, tmp_path):
        fake = Project(DECLARED, str(tmp_path / "Plant.project"))
        assert build(fake, SMALL)["status"] == "ok"
        new = copy.deepcopy(SMALL)
        new["pages"][0]["widgets"][2]["at"] = [7, 1, 4, 3]
        out = build(fake, new)
        assert out["status"] == "ok", out
        assert "list__table" in out["data"]["remade_without_comparing"]
        assert any("could not be seen and is gone" in n for n in out["data"]["notes"])
        same = build(fake, new)
        assert "remade_without_comparing" not in same["data"]


# ---------------------------------------------------------------------------
# T13: one sentence from every HMI tool on a CODESYS without the scripting
# ---------------------------------------------------------------------------

class NoVisuScripting(FakeCodesys):
    async def call(self, op, args, timeout_s=60.0):
        if op.startswith(("visu.", "hmi.")):
            self.calls.append((op, args))
            return Answer(error="Traceback\nRuntimeError: This CODESYS has no scripting "
                                "interface for visualizations.")
        return await FakeCodesys.call(self, op, args, timeout_s)


def test_build_adopt_and_check_say_the_same_on_a_codesys_without_visualization_scripting():
    said = {}
    for name, args in (("codesys.hmi.build", {"screen": SMALL}),
                       ("codesys.hmi.adopt", {"visu": "Main"}),
                       ("codesys.hmi.check", {"visu": "Main"})):
        out = run_tool(name, args, NoVisuScripting(DECLARED))
        assert out["status"] == "error" and out["error_kind"] == "NotAvailable", (name, out)
        said[name] = out["error"]
    for name, sentence in said.items():
        assert sentence.startswith(name), sentence
        assert ("needs the visualization scripting of CODESYS, which this CODESYS does not "
                "have (it came with V3.5 SP22). Nothing was changed.") in sentence


# ---------------------------------------------------------------------------
# T12: a pipe that runs through an item had no free way, by another search
# ---------------------------------------------------------------------------

def free_way(a, b, rects, step=1.0):
    """A breadth-first search of its own, on its own lattice: is there a
    way from a to b that enters none of `rects`? It knows nothing of the
    router."""
    from collections import deque
    lines = [i * step for i in range(int(100 / step) + 1)]
    xs, ys = sorted(set(lines + [a[0], b[0]])), sorted(set(lines + [a[1], b[1]]))

    def blocked(p, q):
        return any(max(p[0], q[0]) > x0 and min(p[0], q[0]) < x1
                   and max(p[1], q[1]) > y0 and min(p[1], q[1]) < y1
                   for x0, y0, x1, y1 in rects)
    start, goal = (xs.index(a[0]), ys.index(a[1])), (xs.index(b[0]), ys.index(b[1]))
    seen, todo = {start}, deque([start])
    while todo:
        i, j = todo.popleft()
        if (i, j) == goal:
            return True
        for n in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1)):
            if 0 <= n[0] < len(xs) and 0 <= n[1] < len(ys) and n not in seen \
                    and not blocked((xs[i], ys[j]), (xs[n[0]], ys[n[1]])):
                seen.add(n)
                todo.append(n)
    return False


class TestTheRouterGivesUpOnlyWhenItMust:
    def others(self, made, row):
        """What the pipe does not end at, with the room a pipe keeps from it."""
        room = made["clear"]
        return [(x0 - room, y0 - room, x1 + room, y1 + room)
                for key, p in made["items"].items() if key not in row["owners"]
                for x0, y0, x1, y1 in [p["bounds"]]]

    def test_the_search_itself(self):
        wall = [(40.0, -1.0, 60.0, 101.0)]
        assert free_way((10.0, 50.0), (90.0, 50.0), []) is True
        assert free_way((10.0, 50.0), (90.0, 50.0), wall) is False
        assert free_way((10.0, 50.0), (90.0, 50.0), [(40.0, 10.0, 60.0, 100.0)]) is True

    def test_random_layouts_have_a_free_way_and_the_router_finds_it(self):
        import random
        from .test_hmi_process import item, widget as process_widget
        rng = random.Random(4)
        kinds = ["pump_centrifugal", "valve", "filter", "tank_vertical", "motor"]
        total, crossed = 0, 0
        for _round in range(60):
            spots = [(x, y) for x in (14, 38, 62, 86) for y in (16, 50, 84)]
            rng.shuffle(spots)
            items = [item("I%d" % i, rng.choice(kinds), x, y, rng.choice([10, 12, 14]))
                     for i, (x, y) in enumerate(spots[:rng.randint(3, 7)])]
            pipes = []
            for _n in range(rng.randint(1, 4)):
                a, b = rng.sample(items, 2)
                pa = sorted(process.plan(process_widget([a]))["items"][a["id"]]["ports"])
                pb = sorted(process.plan(process_widget([b]))["items"][b["id"]]["ports"])
                pipes.append({"from": "%s.%s" % (a["id"], rng.choice(pa)),
                              "to": "%s.%s" % (b["id"], rng.choice(pb))})
            made = process.plan(process_widget(items, pipes))
            for row in made["pipes"]:
                total += 1
                if row["crossed"]:
                    crossed += 1
                    # The router gave up: the other search finds no way either.
                    assert not free_way(row["path"][0], row["path"][-1],
                                        self.others(made, row)), (items, pipes, row["n"])
        assert total > 100
        # These layouts leave room between the items: no pipe has to cross.
        assert crossed == 0

    def test_the_fixed_routes_that_cross_have_no_free_way(self):
        from .test_hmi_process import ROUTES, widget as process_widget
        checked = 0
        for name, route in sorted(ROUTES.items()):
            items, pipes = route[0], route[1]
            made = process.plan(process_widget(items, pipes))
            for row in made["pipes"]:
                if row.get("crossed") and not row["pipe"].get("via") \
                        and not row["pipe"].get("path"):
                    checked += 1
                    assert not free_way(row["path"][0], row["path"][-1],
                                        self.others(made, row)), name
        assert checked >= 1

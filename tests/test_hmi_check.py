"""The HMI design check: one failing and one passing case for every rule,
waivers, the score, what the old notes of visu.preview still say, and the
tool."""
from __future__ import annotations

import asyncio
import json
import re

import pytest

from mcptoolkit_for_codesys import visu_svg
from mcptoolkit_for_codesys.hmi import check, tokens
from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext, _READ_ONLY, _DESTRUCTIVE

BG = "#D9D9D9"
FONT = {"size": 14, "color": "#1A1A1A"}


def label(name, text, x=16, y=16, w=160, h=32, **more):
    return dict({"name": name, "type": "Rectangle", "x": x, "y": y, "width": w, "height": h,
                 "text": text, "font": dict(FONT), "fill_color": "transparent",
                 "frame_color": "transparent"}, **more)


def button(name, text, x=16, y=64, w=96, h=48, **more):
    return dict({"name": name, "type": "Button", "x": x, "y": y, "width": w, "height": h,
                 "text": text, "color": "#F2F2F2", "font": dict(FONT)}, **more)


def shape(name, x=16, y=128, w=48, h=48, **more):
    return dict({"name": name, "type": "Rectangle", "x": x, "y": y, "width": w, "height": h,
                 "fill_color": "#BFBFBF", "frame_color": "#5A5A5A"}, **more)


# A banner is there while an alarm is: a rectangle of that name alone is
# a picture of one (see TestBanner in test_hmi_review_fixes.py).
BANNER = {"name": "frame__banner", "type": "Rectangle", "x": 0, "y": 400, "width": 800,
          "height": 48, "fill_color": "#E6E6E6", "frame_color": "#5A5A5A",
          "invisible_variable": "PRG_HMI.iAlarms = 0"}


def els(*elements, **kwargs):
    kwargs.setdefault("width", 800)
    kwargs.setdefault("height", 480)
    kwargs.setdefault("background", BG)
    return check.check_elements(list(elements) + [BANNER], **kwargs)


def page(name="Main", **more):
    return dict({"name": name, "title": name}, **more)


def widget(kind, wid="w1", at=(1, 1, 2, 2), **more):
    return dict({"id": wid, "type": kind, "at": list(at)}, **more)


def scr(*pages, **more):
    return check.check_screen(dict({"pages": list(pages) or [page()]}, **more))


def process(items, pipes=()):
    return scr(page(widgets=[widget("process", at=(1, 1, 6, 4), items=items,
                                    pipes=list(pipes))]))


def item(key, symbol, x, y, size=12, **more):
    return dict({"id": key, "symbol": symbol, "x": x, "y": y, "size": size}, **more)


def ids(result, rule=None):
    return [f["rule"] for f in result["findings"] if rule is None or f["rule"] == rule]


VARS = {"PLC_PRG": [
    {"section": "VAR", "name": "rLevel", "type": "REAL"},
    {"section": "VAR", "name": "iCount", "type": "INT"},
    {"section": "VAR", "name": "xRun", "type": "BOOL"},
    {"section": "VAR", "name": "xIn", "type": "BOOL", "address": "%IX0.0"},
    {"section": "VAR CONSTANT", "name": "cMax", "type": "INT"},
    {"section": "VAR", "name": "fbPump", "type": "FB_Pump"},
], "FB_Pump": [
    {"section": "VAR_INPUT", "name": "xStart", "type": "BOOL"},
    {"section": "VAR_OUTPUT", "name": "xRunning", "type": "BOOL"},
]}

TWO_PAGES = [page("Main", level=1), page("Unit", level=2)]

PUMP_OK = ([item("T1", "tank_vertical", 20, 50, 30), item("P1", "pump_centrifugal", 60, 60)],
           [{"from": [0, 20], "to": "T1.left_high"}, {"from": "T1.right", "to": "P1.in"},
            {"from": "P1.out", "to": [100, 60]}])

# rule -> (a case that breaks it, a case that keeps it). Each is a function
# that returns a check result.
CASES = {
    "S1": (lambda: scr(page(), colour="blue"), lambda: scr(page())),
    "W1": (lambda: scr(page(), waive=[{"rule": "C3", "reason": ""}]),
           lambda: scr(page(), waive=[{"rule": "C3", "reason": "customer standard"}])),
    "C1": (lambda: els(shape("Lamp1", fill_color="#00C000")), lambda: els(shape("Body"))),
    "C2": (lambda: els(shape("Box", fill_color="#D32F2F")),
           lambda: els(shape("Box", alarm_variable="PLC_PRG.xHigh", alarm_fill_color="#D32F2F"),
                       label("Txt", "High", invisible_variable="NOT PLC_PRG.xHigh"))),
    "C3": (lambda: els(*[shape("S%d" % i, x=16 + 64 * i, fill_color=c) for i, c in enumerate(
               ["#101010", "#303030", "#505050", "#707070", "#909090", "#B0B0B0", "#F0F0F0"])]),
           lambda: els(shape("A"), shape("B", x=80, fill_color="#FFFFFF"))),
    "C4": (lambda: els(label("T", "Pressure", font={"size": 14, "color": "#D32F2F"})),
           lambda: els(label("T", "Pressure"))),
    "C5": (lambda: scr(page(), priorities=[{"priority": 2, "color": "#D32F2F"}]),
           lambda: scr(page())),
    "C6": (lambda: els(shape("Pump", alarm_variable="PLC_PRG.xRun", alarm_fill_color="#FFFFFF")),
           lambda: els(shape("Pump", alarm_variable="PLC_PRG.xRun", alarm_fill_color="#FFFFFF"),
                       label("State", "Run", invisible_variable="NOT PLC_PRG.xRun"))),
    "C7": (lambda: els(shape("Box", properties={"Element look.Gradient setting.Use gradient":
                                                  True})),
           lambda: els(shape("Box", properties={"Colors.Transparency": 255}))),
    "L1": (lambda: els(label("T", "Small", font={"size": 11, "color": "#1A1A1A"})),
           lambda: els(label("T", "Fine"))),
    "L2": (lambda: els(label("T", "Faint", font={"size": 14, "color": "#B0B0B0"})),
           lambda: els(label("T", "Clear"))),
    "L3": (lambda: els({"name": "Ln", "type": "Line", "points": [[16, 16], [200, 16]],
                        "color": "#C8C8C8"}),
           lambda: els({"name": "Ln", "type": "Line", "points": [[16, 16], [200, 16]],
                        "color": "#5A5A5A"})),
    "L4": (lambda: els(label("V", "%.5f bar", text_variable="PLC_PRG.rLevel")),
           lambda: els(label("V", "%.1f bar", text_variable="PLC_PRG.rLevel"))),
    "L5": (lambda: els(label("T", "A long text that cannot fit this box", w=64)),
           lambda: els(label("T", "Short", w=64))),
    "L6": (lambda: els(label("T", "PRESSURE HIGH")), lambda: els(label("T", "Pressure high"))),
    "T1": (lambda: els(button("B", "Go", w=40, h=32, tap_variable="G.x"),
                       label("S", "On", x=200, invisible_variable="NOT G.x")),
           lambda: els(button("B", "Go", tap_variable="G.x"),
                       label("S", "On", x=200, invisible_variable="NOT G.x"))),
    "T2": (lambda: els(button("A", "One", x=16, tap_variable="G.a"),
                       button("B", "Two", x=116, tap_variable="G.b")),
           lambda: els(button("A", "One", x=16, tap_variable="G.a"),
                       button("B", "Two", x=120, tap_variable="G.b"))),
    "T3": (lambda: els(label("A", "One", x=16, y=16), label("B", "Two", x=18, y=64)),
           lambda: els(label("A", "One", x=16, y=16), label("B", "Two", x=16, y=64))),
    "T4": (lambda: els(shape("A", x=16, y=128), shape("B", x=40, y=152)),
           lambda: els(shape("A", x=16, y=128), shape("B", x=80, y=128))),
    "T5": (lambda: els(*[label("L%d" % i, "Row", x=16, y=16 + 40 * i) for i in range(5)]
                       + [label("Off", "Row", x=203, y=21)]),
           lambda: els(*[label("L%d" % i, "Row", x=16, y=16 + 40 * i) for i in range(5)])),
    "T6": (lambda: els(label("T", "Out", x=760, w=80)), lambda: els(label("T", "In"))),
    "T7": (lambda: els(*[label("V%d" % i, "%d", x=16 + 96 * (i % 8), y=16 + 40 * (i // 8), w=80,
                               text_variable="G.i%d" % i) for i in range(21)]),
           lambda: els(*[label("V%d" % i, "%d", x=16 + 96 * (i % 8), y=16 + 40 * (i // 8), w=80,
                               text_variable="G.i%d" % i) for i in range(20)])),
    "N1": (lambda: scr(page("Main", level=1), page("Deep", level=3)),
           lambda: scr(page("Main", level=1), page("Deep", level=3, in_navigation=True))),
    "N2": (lambda: scr(*_chain(5)), lambda: scr(*_chain(3))),
    "N3": (lambda: scr(page("Main", level=1), page("Unit", frame={"commands": False})),
           lambda: scr(*TWO_PAGES)),
    "N4": (lambda: scr(page("Main", frame={"banner": False})), lambda: scr(page("Main"))),
    "N5": (lambda: scr(page("Main", widgets=[widget("buttons", items=[
               {"label": "Details", "open": "Nowhere"}])])),
           lambda: scr(page("Main", widgets=[widget("buttons", items=[
               {"label": "Details", "open": "Unit"}])]), page("Unit"))),
    "A1": (lambda: els(shape("Hi", alarm_variable="PLC_PRG.xHigh", alarm_fill_color="#D32F2F")),
           lambda: els(shape("Hi", alarm_variable="PLC_PRG.xHigh", alarm_fill_color="#D32F2F"),
                       label("Txt", "High", invisible_variable="NOT PLC_PRG.xHigh"))),
    "A2": (lambda: scr(page(), alarms=[{"text": "Pressure high", "priority": 2, "var": "G.x"}]),
           lambda: scr(page(), alarms=[{"text": "P-101 pressure high", "priority": 2,
                                        "var": "G.x"}])),
    "A3": (lambda: scr(page(), alarms=[{"text": "P-101 pressure high", "priority": 2,
                                        "var": "G.r", "kind": "upper", "limit": 8}]),
           lambda: scr(page(), alarms=[{"text": "P-101 pressure high", "priority": 2,
                                        "var": "G.r", "kind": "upper", "limit": 8,
                                        "hysteresis": 0.2}])),
    "A4": (lambda: els(shape("Fan", rotation_variable="PLC_PRG.rAngle")), lambda: els(shape("Fan"))),
    "A5": (lambda: scr(page(widgets=[widget("buttons", items=[
               {"label": "Stop pump", "var": "G.xStop", "feedback": "G.xStopped"}])])),
           lambda: scr(page(widgets=[widget("buttons", items=[
               {"label": "Stop pump", "var": "G.xStop", "feedback": "G.xStopped",
                "confirm": True}])]))),
    "A6": (lambda: scr(page(widgets=[widget("buttons", items=[
               {"label": "Start / Stop", "var": "G.xRun", "action": "toggle", "confirm": True,
                "feedback": "G.xRunning"}])])),
           lambda: scr(page(widgets=[widget("buttons", items=[
               {"label": "Start", "var": "G.xStart", "feedback": "G.xRunning"},
               {"label": "Stop", "var": "G.xStop", "confirm": True,
                "feedback": "G.xRunning"}])]))),
    "A7": (lambda: scr(page(widgets=[widget("buttons", items=[
               {"label": "Emergency stop", "var": "G.xEStop"}])])),
           lambda: scr(page(widgets=[widget("status", items=[
               {"label": "Safety circuit", "var": "G.xSafe"}])]))),
    "A8": (lambda: scr(page(widgets=[widget("buttons", items=[
               {"label": "Start", "var": "G.xStart"}])])),
           lambda: scr(page(widgets=[widget("buttons", items=[
               {"label": "Start", "var": "G.xStart", "feedback": "G.xRunning"}])]))),
    "B1": (lambda: els(label("V", "%d pcs")),
           lambda: els(label("V", "%d pcs", text_variable="PLC_PRG.iCount"))),
    "B2": (lambda: els(label("GenElemInst_7", "%d pcs", text_variable="PLC_PRG.iCount")),
           lambda: els(label("Count", "%d pcs", text_variable="PLC_PRG.iCount"))),
    "B3": (lambda: els(label("V", "%d pcs", text_variable="PLC_PRG.iCuont"), variables=VARS),
           lambda: els(label("V", "%d pcs", text_variable="PLC_PRG.iCount"), variables=VARS)),
    "B4": (lambda: els(button("B", "Jog", tap_variable="PLC_PRG.xIn",
                              alarm_variable="PLC_PRG.xRun"), variables=VARS),
           lambda: els(button("B", "Jog", tap_variable="PLC_PRG.xRun",
                              alarm_variable="PLC_PRG.xRun"), variables=VARS)),
    "P1": (lambda: process([item("F1", "filter", 50, 50)]),
           lambda: process([item("F1", "filter", 50, 50)],
                           [{"from": [0, 50], "to": "F1.in"}, {"from": "F1.out", "to": [100, 50]}])),
    "P2": (lambda: process([item("P1", "pump_centrifugal", 50, 50)],
                           [{"from": [0, 50], "to": "P1.in"}]),
           lambda: process([item("P1", "pump_centrifugal", 50, 50)],
                           [{"from": [0, 50], "to": "P1.in"}, {"from": "P1.out", "to": [100, 50]}])),
    "P3": (lambda: process([item("T1", "tank_vertical", 50, 50, 30)],
                           [{"from": [0, 20], "to": "T1.left_high"}]),
           lambda: process(*PUMP_OK)),
    "P4": (lambda: process([item("J1", "tee", 50, 50)], [{"from": [0, 50], "to": "J1.a"}]),
           lambda: process([item("J1", "tee", 50, 50)],
                           [{"from": [0, 50], "to": "J1.a"}, {"from": "J1.b", "to": [100, 50]}])),
    "P5": (lambda: process([item("P1", "pump_centrifugal", 30, 50)],
                           [{"from": [0, 50], "to": "P1.in"}, {"from": "P1.out", "to": [70, 50]}]),
           lambda: process([item("P1", "pump_centrifugal", 30, 50)],
                           [{"from": [0, 50], "to": "P1.in"}, {"from": "P1.out", "to": [100, 50]}])),
    "P6": (lambda: process([item("P1", "pump_centrifugal", 20, 50), item("F1", "filter", 50, 50),
                            item("V1", "valve", 80, 50)],
                           [{"from": [0, 50], "to": "P1.in"},
                            # A pipe finds its own way around equipment, so only a
                            # path that is given can run through the filter.
                            {"from": "P1.out", "to": "V1.in", "path": [[23, 50], [77, 50]]},
                            {"from": "V1.out", "to": [100, 50]},
                            {"from": [50, 0], "to": "F1.in"}, {"from": "F1.out", "to": [50, 100]}]),
           lambda: process([item("P1", "pump_centrifugal", 20, 50), item("V1", "valve", 80, 50)],
                           [{"from": [0, 50], "to": "P1.in"}, {"from": "P1.out", "to": "V1.in"},
                            {"from": "V1.out", "to": [100, 50]}])),
    "P7": (lambda: process(PUMP_OK[0] + [item("LT1", "instrument_field", 20, 50, 8)], PUMP_OK[1]),
           lambda: process(PUMP_OK[0] + [item("LT1", "instrument_field", 44, 30, 8)], PUMP_OK[1])),
    "P8": (lambda: process(PUMP_OK[0] + [item("Txt", "label", 80, 60, text="Outlet")],
                           PUMP_OK[1][:2] + [{"from": "P1.out", "to": [100, 60],
                                              "path": [[65, 60], [100, 60]]}]),
           lambda: process(PUMP_OK[0] + [item("Txt", "label", 80, 70, text="Outlet")], PUMP_OK[1])),
    "P9": (lambda: process(PUMP_OK[0] + [item("M1", "agitator", 80, 20)], PUMP_OK[1]),
           lambda: process(PUMP_OK[0] + [item("M1", "agitator", 20, 34)], PUMP_OK[1])),
    "P10": (lambda: process(PUMP_OK[0] + [item("M1", "motor", 80, 20)], PUMP_OK[1]),
            lambda: process(PUMP_OK[0] + [item("M1", "motor", 49, 60)], PUMP_OK[1])),
    "P11": (lambda: process([item("E1", "heat_exchanger_shell_tube", 50, 50, 20)],
                            [{"from": [0, 50], "to": "E1.tube_in"},
                             {"from": "E1.tube_out", "to": [100, 50]}]),
            lambda: process([item("E1", "heat_exchanger_shell_tube", 50, 50, 20)],
                            [{"from": [0, 50], "to": "E1.tube_in"},
                             {"from": "E1.tube_out", "to": [100, 50]},
                             {"from": [50, 0], "to": "E1.shell_in"},
                             {"from": "E1.shell_out", "to": [50, 100]}])),
    "P12": (lambda: process([item("F1", "filter", 50, 50, on="G.xRun")],
                            [{"from": [0, 50], "to": "F1.in"}, {"from": "F1.out", "to": [100, 50]}]),
            lambda: process([item("P1", "pump_centrifugal", 50, 50, on="G.xRun")],
                            [{"from": [0, 50], "to": "P1.in"},
                             {"from": "P1.out", "to": [100, 50]}])),
    "G1": (lambda: els(shape("Pump", fill_color="#2F6DB5", alarm_variable="PLC_PRG.xRun",
                             alarm_fill_color="#4D6A4D")),
           lambda: els(shape("Pump", alarm_variable="PLC_PRG.xRun", alarm_fill_color="#FFFFFF"))),
}


def _chain(n):
    """Pages that open one another in a row, none in the navigation."""
    pages = []
    for i in range(n + 1):
        widgets = []
        if i < n:
            widgets = [widget("buttons", items=[{"label": "Details", "open": "P%d" % (i + 1)}])]
        pages.append(page("P%d" % i, level=3, in_navigation=False, widgets=widgets))
    return pages


class TestEveryRule:
    def test_the_table_has_a_case_for_every_rule(self):
        assert set(CASES) == set(check.RULES)
        assert len(check.RULES) == 52
        for rule, (area, asks) in check.RULES.items():
            assert re.match(r"^[A-Z]\d{1,2}$", rule) and area and asks.endswith(".")

    @pytest.mark.parametrize("rule", sorted(CASES))
    def test_a_case_that_breaks_the_rule_is_found(self, rule):
        result = CASES[rule][0]()
        found = [f for f in result["findings"] if f["rule"] == rule]
        assert found, (rule, ids(result), result["not_run"])
        for finding in found:
            assert finding["severity"] in ("error", "warning", "info")
            assert finding["message"] and finding["fix"]
            assert not any(key.startswith("_") for key in finding)
        assert result["score"] < 100

    @pytest.mark.parametrize("rule", sorted(CASES))
    def test_a_case_that_keeps_the_rule_passes_and_the_rule_did_run(self, rule):
        result = CASES[rule][1]()
        assert ids(result, rule) == [], [f for f in result["findings"] if f["rule"] == rule]
        assert rule in result["rules_run"], result["not_run"]
        assert rule not in [row["rule"] for row in result["not_run"]]

    def test_messages_are_plain(self):
        for bad, good in CASES.values():
            for finding in bad()["findings"] + good()["findings"]:
                for text in (finding["message"], finding["fix"]):
                    assert "\u2014" not in text and "\u2013" not in text
        for _area, asks in check.RULES.values():
            assert "\u2014" not in asks and "\u2013" not in asks


class TestSeverities:
    def test_text_size(self):
        small = els(label("T", "x", font={"size": 12, "color": "#1A1A1A"}))
        tiny = els(label("T", "x", font={"size": 9, "color": "#1A1A1A"}))
        assert [f["severity"] for f in small["findings"] if f["rule"] == "L1"] == ["warning"]
        assert [f["severity"] for f in tiny["findings"] if f["rule"] == "L1"] == ["error"]

    def test_touch_size(self):
        def run(w, h):
            r = els(button("B", "Go", w=w, h=h, tap_variable="G.x", alarm_variable="G.x"))
            return [f["severity"] for f in r["findings"] if f["rule"] == "T1"]
        assert run(48, 48) == [] and run(44, 48) == ["warning"] and run(36, 48) == ["error"]

    def test_contrast(self):
        def run(colour):
            r = els(label("T", "Text", font={"size": 14, "color": colour}))
            return [f["severity"] for f in r["findings"] if f["rule"] == "L2"]
        assert run("#1A1A1A") == [] and run("#707070") == ["warning"] and run("#B0B0B0") == ["error"]

    def test_what_is_behind_a_text_is_found_by_drawing_order(self):
        dark = shape("Panel", x=0, y=0, w=400, h=200, fill_color="#333333")
        r = els(dark, label("T", "Text", x=16, y=16))
        finding = [f for f in r["findings"] if f["rule"] == "L2"][0]
        assert "Panel" in finding["message"] and "#333333" in finding["message"]
        r = els(dark, label("T", "Text", x=16, y=16, font={"size": 14, "color": "#FFFFFF"}))
        assert ids(r, "L2") == []
        r = els(label("T", "Text", x=16, y=16), dark)          # drawn after: not behind
        assert ids(r, "L2") == []

    def test_a_text_that_cannot_be_read_while_the_alarm_is_on(self):
        r = els(label("V", "%.1f bar", text_variable="G.r", fill_color="#FFFFFF",
                      alarm_variable="G.xHi", alarm_fill_color="#7B1FA2"))
        assert "while the alarm is on" in [f for f in r["findings"] if f["rule"] == "L2"][0]["message"]

    def test_an_emergency_stop_is_an_error_but_its_state_may_be_shown(self):
        r = els(button("btnEStop", "Reset", tap_variable="G.xReset", alarm_variable="G.xReset"))
        assert [f["severity"] for f in r["findings"] if f["rule"] == "A7"] == ["error"]
        r = els(label("EStopState", "Emergency stop pressed", w=240,
                      invisible_variable="NOT G.xEStop"))
        assert ids(r, "A7") == []

    def test_the_brand_accent_is_not_taken_for_an_alarm_colour(self):
        pal = tokens.brand_palette("#006E93")
        r = els(shape("Sel", fill_color="#006E93"), palette=pal)
        assert ids(r, "C2") == [] and ids(r, "C1") == []

    def test_a_dialog_needs_no_banner(self):
        r = check.check_elements([label("T", "Sure?")], banner=False)
        assert ids(r, "N4") == []
        assert "dialog" in [n for n in r["not_run"] if n["rule"] == "N4"][0]["why"]
        r = check.check_elements([label("T", "Hello")])
        assert ids(r, "N4") == ["N4"]

    def test_density_is_for_levels_1_and_2(self):
        many = [label("V%d" % i, "%d", x=16 + 96 * (i % 8), y=16 + 40 * (i // 8), w=80,
                      text_variable="G.i%d" % i) for i in range(25)]
        assert ids(els(*many, level=2), "T7") == ["T7"]
        assert ids(els(*many, level=3), "T7") == []
        assert "waive T7" in [f for f in els(*many)["findings"] if f["rule"] == "T7"][0]["fix"]


class TestBindings:
    def test_a_member_of_an_instance_is_followed(self):
        r = els(label("S", "Run", invisible_variable="NOT PLC_PRG.fbPump.xRunning"),
                variables=VARS)
        assert ids(r, "B3") == []
        r = els(label("S", "Run", invisible_variable="PLC_PRG.fbPump.xRuning"), variables=VARS)
        message = [f for f in r["findings"] if f["rule"] == "B3"][0]["message"]
        assert "FB_Pump declares no variable xRuning" in message and "xRunning" in message

    def test_a_format_that_does_not_fit_the_type(self):
        r = els(label("V", "%d l", text_variable="PLC_PRG.rLevel"), variables=VARS)
        assert "REAL shown with %d" in [f for f in r["findings"] if f["rule"] == "B3"][0]["message"]
        r = els(label("V", "%.1f", text_variable="PLC_PRG.iCount"), variables=VARS)
        assert "INT shown with %f" in [f for f in r["findings"] if f["rule"] == "B3"][0]["message"]

    @pytest.mark.parametrize("variable,why", [
        ("PLC_PRG.xIn", "is an input"), ("PLC_PRG.cMax", "is a constant"),
        ("PLC_PRG.fbPump.xRunning", "VAR_OUTPUT"),
    ])
    def test_what_cannot_be_written(self, variable, why):
        r = els(button("B", "Set", tap_variable=variable, alarm_variable="PLC_PRG.xRun"),
                variables=VARS)
        found = [f for f in r["findings"] if f["rule"] == "B4"]
        assert found and why in found[0]["message"] and found[0]["severity"] == "error"

    def test_an_object_the_project_does_not_have(self):
        r = els(label("V", "%d", text_variable="Nope.i"), variables=dict(VARS, Nope=None))
        assert "The project has no object Nope" in \
            [f for f in r["findings"] if f["rule"] == "B3"][0]["message"]

    def test_what_is_not_in_the_table_is_not_judged(self):
        r = els(label("V", "%d", text_variable="GVL.iOther"), variables=VARS)
        assert ids(r, "B3") == []
        r = els(label("V", "%d", text_variable="GVL.iOther"))
        assert [n["rule"] for n in r["not_run"] if n["rule"] in ("B3", "B4")] == ["B3", "B4"]

    def test_expressions_and_literals(self):
        assert check._vars_in("NOT PLC_PRG.xRun AND (GVL.i > 5)") == ["PLC_PRG.xRun", "GVL.i"]
        assert check._vars_in("TRUE") == [] and check._vars_in("T#5S") == []
        assert check._vars_in("PLC_PRG.arr[3].x") == ["PLC_PRG.arr.x"]
        assert check._vars_in("INT_TO_REAL(GVL.i)") == ["GVL.i"]
        assert check._vars_in(None) == []


class TestWaiversAndScore:
    def test_a_waiver_with_a_reason_sets_the_finding_apart(self):
        bad = shape("Lamp1", fill_color="#00C000")
        plain = els(bad)
        waived = els(bad, waive=[{"rule": "C1", "reason": "customer standard colour"}])
        assert ids(plain, "C1") == ["C1"] and ids(waived, "C1") == []
        assert [w["rule"] for w in waived["waived"]] == ["C1"]
        assert waived["waived"][0]["reason"] == "customer standard colour"
        assert waived["waivers"] == [{"rule": "C1", "reason": "customer standard colour",
                                      "used": 1}]
        assert waived["score"] == plain["score"] + 3

    @pytest.mark.parametrize("waive,needle", [
        ([{"rule": "C1", "reason": ""}], "gives no reason"),
        ([{"rule": "C1"}], "gives no reason"),
        ([{"rule": "X9", "reason": "because"}], "does not exist"),
        ([{"rule": "W1", "reason": "because"}], "cannot be waived"),
        (["C1"], "A waiver is"),
    ])
    def test_a_waiver_without_a_reason_or_a_rule_is_an_error_and_not_taken(self, waive, needle):
        r = els(shape("Lamp1", fill_color="#00C000"), waive=waive)
        assert ids(r, "C1") == ["C1"]
        found = [f for f in r["findings"] if f["rule"] == "W1"]
        assert found and found[0]["severity"] == "error" and needle in found[0]["message"]
        assert r["passed"] is False

    def test_a_waiver_for_one_element_leaves_the_others(self):
        r = els(shape("A", fill_color="#00C000"), shape("B", x=80, fill_color="#00C000"),
                waive=[{"rule": "C1", "reason": "agreed", "element": "A"}])
        assert [f["element"] for f in r["findings"] if f["rule"] == "C1"] == ["B"]

    def test_a_waiver_that_matched_nothing_shows_as_unused(self):
        r = els(shape("A"), waive=[{"rule": "C1", "reason": "agreed"}])
        assert r["waivers"][0]["used"] == 0

    def test_the_score(self):
        clean = els(label("T", "Fine"))
        assert clean["findings"] == [] and clean["score"] == 100 and clean["passed"] is True
        r = els(button("btnEStop", "PRESS NOW", w=30, h=30, tap_variable="G.x"))
        weights = {"error": 10, "warning": 3, "info": 1}
        assert r["score"] == 100 - sum(weights[f["severity"]] for f in r["findings"])
        assert (r["errors"], r["warnings"], r["infos"]) == tuple(
            sum(1 for f in r["findings"] if f["severity"] == s) for s in weights)
        order = [f["severity"] for f in r["findings"]]
        assert order == sorted(order, key=list(weights).index)
        many = els(*[button("B%d" % i, "x", x=10 * i, w=9, h=9, tap_variable="G.x")
                     for i in range(20)])
        assert many["score"] == 0

    def test_a_description_that_does_not_fit_stops_the_check_and_says_so(self):
        r = scr(page(widgets=[widget("gauge")]))
        assert set(ids(r)) == {"S1"} and r["passed"] is False
        assert "type 'gauge' is not a widget" in r["findings"][0]["message"]
        assert len(r["not_run"]) == len(check.RULES) - 2
        assert "stopped there" in r["not_run"][0]["why"]

    def test_every_rule_is_either_run_or_named_as_not_run(self):
        for result in (els(label("T", "Fine")), scr(page()), process(*PUMP_OK)):
            named = set(result["rules_run"]) | {n["rule"] for n in result["not_run"]}
            missing = set(check.RULES) - named
            # P2 to P12 are covered by the one line for P1 on an element read.
            assert missing <= {"P%d" % i for i in range(2, 13)} | {"W1", "S1"}, missing

    def test_the_rule_table(self):
        rows = check.rules()
        assert [r["rule"] for r in rows] == list(check.RULES)
        assert {r["area"] for r in rows} >= {"colour", "legibility", "touch", "navigation",
                                              "alarms", "bindings", "process", "greyscale"}


class TestScreens:
    def test_a_good_screen_passes(self):
        r = scr(
            page("Main", level=1, widgets=[
                widget("value", "level", (1, 1, 2, 2), label="Level",
                       value={"var": "PLC_PRG.rLevel", "unit": "%", "decimals": 1}),
                widget("buttons", "cmd", (3, 1, 2, 2), items=[
                    {"label": "Start", "var": "PLC_PRG.fbPump.xStart",
                     "feedback": "PLC_PRG.xRun"}]),
                widget("process", "flow", (1, 3, 6, 2), items=PUMP_OK[0], pipes=PUMP_OK[1])]),
            page("Unit", level=2, parent="Main"),
            panel="800x480", variables=VARS,
            alarms=[{"id": 1, "tag": "T-100", "text": "T-100 level high", "priority": 2,
                     "var": "PLC_PRG.rLevel", "kind": "upper", "limit": 90, "hysteresis": 2}])
        assert r["findings"] == [] and r["score"] == 100

    def test_one_page_may_be_given_alone(self):
        r = check.check_screen({"name": "Solo", "title": "Solo", "widgets": [
            widget("text", text="Hello")]})
        assert ids(r, "S1") == [] and "N1" in r["rules_run"]

    def test_two_widgets_in_the_same_cells(self):
        r = scr(page(widgets=[widget("text", "a", (1, 1, 2, 2), text="A"),
                              widget("text", "b", (2, 2, 2, 2), text="B")]))
        assert [f["severity"] for f in r["findings"] if f["rule"] == "T4"] == ["error"]

    def test_a_widget_outside_the_grid(self):
        r = scr(page(widgets=[widget("text", "a", (12, 1, 3, 1), text="A")]))
        assert "leaves the grid" in [f for f in r["findings"] if f["rule"] == "T6"][0]["message"]

    def test_a_grid_too_fine_for_the_panel(self):
        r = scr(page(grid=[40, 20]), panel="800x480")
        assert "cells under 48 px" in [f for f in r["findings"] if f["rule"] == "T6"][0]["message"]

    def test_one_variable_with_two_precisions(self):
        r = scr(page("Main", widgets=[
            widget("value", "a", (1, 1, 2, 2), value={"var": "G.r", "unit": "bar", "decimals": 1}),
            widget("value", "b", (3, 1, 2, 2), value={"var": "G.r", "unit": "bar", "decimals": 2})]))
        assert "with 1 decimals on a (Main) and with 2 on b (Main)" in \
            [f for f in r["findings"] if f["rule"] == "L4"][0]["message"]

    def test_a_value_without_a_unit_and_an_analog_without_a_range(self):
        r = scr(page(widgets=[widget("analog", value={"var": "G.r", "decimals": 1})]))
        messages = " ".join(f["message"] for f in r["findings"] if f["rule"] == "L4")
        assert "has no unit" in messages and "has no range" in messages

    def test_machine_commands(self):
        r = scr(page(), machine={"start": "G.xStart", "stop": "G.xStop", "confirm": []})
        assert "machine command stop is not confirmed" in \
            [f for f in r["findings"] if f["rule"] == "A5"][0]["message"]
        assert ids(scr(page(), machine={"start": "G.xStart", "stop": "G.xStop"}), "A5") == []
        r = scr(page(), machine={"stop": "G.xEmergencyStop"})
        assert ids(r, "A7") == ["A7"]

    def test_a_routine_command_with_a_confirmation_is_noted(self):
        r = scr(page("Main", widgets=[widget("buttons", items=[
            {"label": "Details", "open": "Unit", "confirm": True}])]), page("Unit"))
        assert [f["severity"] for f in r["findings"] if f["rule"] == "A5"] == ["info"]

    def test_a_mode_change_is_confirmed(self):
        w = widget("mode", var="G.iMode", options=["Auto", "Manual"])
        assert ids(scr(page(widgets=[w])), "A5") == ["A5"]
        assert ids(scr(page(widgets=[dict(w, confirm=True)])), "A5") == []

    def test_a_blinking_widget_and_an_animated_pipe(self):
        r = scr(page(widgets=[widget("text", text="Hello", blink=True)]))
        assert ids(r, "A4") == ["A4"]
        r = process(PUMP_OK[0], [dict(PUMP_OK[1][0], animate=True)] + PUMP_OK[1][1:])
        assert ids(r, "A4") == ["A4"]

    def test_a_pipe_to_a_port_that_is_not_there(self):
        r = process([item("P1", "pump_centrifugal", 50, 50)],
                    [{"from": [0, 50], "to": "P1.inlet"}, {"from": "P9.out", "to": [100, 50]}])
        messages = [f["message"] for f in r["findings"] if f["rule"] == "N5"]
        assert "P1 has the ports: in, out" in messages[0]
        assert "The items are: P1" in messages[1]

    def test_elements_of_a_page_are_checked_inside_the_frame(self):
        r = scr(page(elements=[label("T", "Under the title", x=200, y=8, w=200)]))
        assert "lies under the top bar" in [f for f in r["findings"] if f["rule"] == "T6"][0]["message"]
        r = scr(page(elements=[label("T", "In the content", x=112, y=120, w=200)]))
        assert ids(r, "T6") == [] and "L2" in r["rules_run"]

    def test_a_page_waiver_stays_on_its_page(self):
        w = [widget("buttons", items=[{"label": "Start", "var": "G.x"}])]
        r = scr(page("Main", level=1, widgets=w, waive=[{"rule": "A8", "reason": "lamp beside"}]),
                page("Unit", widgets=w))
        assert [f["page"] for f in r["findings"] if f["rule"] == "A8"] == ["Unit"]
        assert [f["page"] for f in r["waived"]] == ["Main"]

    def test_a_frame_element_that_moves_between_pages(self):
        a = dict(BANNER, y=48)
        r = scr(page("Main", level=1, elements=[a]), page("Unit", elements=[dict(a, y=56)]))
        assert any("frame__banner sits at" in f["message"] for f in r["findings"]
                   if f["rule"] == "N3")


class TestTheOldNotes:
    """`codesys.visu.preview` keeps giving the notes it always gave."""

    def test_the_notes_come_from_the_rules(self):
        notes = visu_svg.design_notes([
            {"id": 1, "name": "Lamp1", "type": "Rectangle", "x": 0, "y": 0, "width": 50,
             "height": 50, "fill_color": "#00FF00"},
            {"id": 2, "name": "Btn", "type": "Button", "x": 100, "y": 0, "width": 30,
             "height": 20, "text": "Go", "tap_variable": "PLC_PRG.x"},
            {"id": 3, "type": "Rectangle", "x": 0, "y": 100, "width": 50, "height": 20,
             "text": "%d pcs", "font": {"size": 8}},
        ])
        by_rule = {}
        for note in notes:
            by_rule.setdefault(note["rule"], []).append(note)
        assert by_rule["C1"][0] == {
            "note": "is filled green. Do not colour by state: show running by brightness and "
                    "a word, and keep colour for alarms.", "element": "Lamp1", "rule": "C1"}
        assert by_rule["T1"][0]["note"] == "is 30x20: too small for a finger. Make it 48x48 or more."
        assert by_rule["L1"][0]["note"].startswith("text is 8 pt. Use 10 or more")
        assert by_rule["B1"][0]["note"] == "text has a placeholder (%d pcs) but no text_variable."
        assert set(by_rule) <= set(check.LEGACY_RULES)

    def test_a_clean_screen_has_no_note(self):
        assert visu_svg.design_notes([label("T", "Fine"), button("B", "Go", tap_variable="G.x")]) == []

    def test_overlaps_are_rule_t4(self):
        pair = [shape("A", x=0, y=0), shape("B", x=24, y=24)]
        assert visu_svg.overlaps(pair) == [{"a": "A", "b": "B"}]
        assert ids(els(*pair), "T4") == ["T4"]
        inside = [shape("A", x=0, y=0, w=96, h=96), shape("B", x=24, y=24, w=24, h=24)]
        assert visu_svg.overlaps(inside) == []
        parts = [shape("P1__1", x=0, y=0), shape("P1__2", x=24, y=24)]
        assert visu_svg.overlaps(parts) == []

    def test_contrast_is_the_same_number(self):
        assert visu_svg.contrast("#000000", "#FFFFFF") == 21.0
        assert visu_svg.contrast("red", "#FFFFFF") is None

    def test_greyscale(self):
        svg = visu_svg.render([shape("A", fill_color="#D32F2F")], "V")
        grey = check.greyscale(svg)
        assert "#D32F2F" not in grey
        for colour in re.findall(r"#[0-9A-Fa-f]{6}", grey):
            assert colour[1:3] == colour[3:5] == colour[5:7]


class _Result:
    def __init__(self, data=None, status="ok", error=None):
        self.data, self.status, self.error = data, status, error

    def model_dump(self):
        return {"status": self.status, "data": self.data, "error": self.error}


class _Ipc:
    def __init__(self, answers):
        self.answers, self.calls = answers, []

    async def call(self, command, args, timeout_s=None):
        self.calls.append((command, dict(args)))
        answer = self.answers.get(command)
        if callable(answer):
            answer = answer(args)
        return answer if answer is not None else _Result(status="error", error="no " + command)


def _tool(args, ipc=None):
    tool = REGISTRY.get("codesys.hmi.check")
    ctx = ToolContext(ipc=ipc, install=None, manager=None)
    return json.loads(asyncio.run(tool.handler(ctx, args)))


def _variables(args):
    if args["target"] in VARS:
        return _Result({"name": args["target"], "variables": VARS[args["target"]]})
    return _Result(status="error", error="RuntimeError: Object not found: " + args["target"])


class TestCheckTool:
    def test_it_only_reads(self):
        tool = REGISTRY.get("codesys.hmi.check")
        assert "codesys.hmi.check" in _READ_ONLY and "codesys.hmi.check" not in _DESTRUCTIVE
        assert tool.needs_watcher is False and tool.needs_install is False

    def test_a_screen_description_needs_no_codesys(self):
        out = _tool({"screen": {"pages": [page()]}})["data"]
        assert out["checked"] == "screen description" and out["score"] == 100

    def test_a_visualization_is_read_back_with_its_page_variables_and_alarms(self):
        elements = [label("V", "%d pcs", text_variable="PLC_PRG.iCuont"),
                    shape("Lamp1", fill_color="#00C000"),
                    button("Jog", "Jog", tap_variable="PLC_PRG.fbPump.xRunning", x=900)]
        ipc = _Ipc({
            "visu.elements": _Result({"visu": "Main", "elements": elements}),
            "visu.page": _Result({"width": 800, "height": 480, "size": "fixed",
                                  "usage": "visualization", "background": "#D9D9D9"}),
            "pou.list_variables": _variables,
            "alarm.read": _Result({"groups": [{"name": "Alarms", "alarms": [
                {"id": 0, "type": "upper_limit", "message": "Pressure high"}]}]}),
        })
        out = _tool({"visu": "Main", "greyscale": True}, ipc)["data"]
        assert out["checked"] == "visualization" and out["elements"] == 3
        assert out["page"] == {"width": 800, "height": 480, "background": "#D9D9D9"}
        rules = set(ids(out))
        assert {"B3", "B4", "C1", "T6", "A2", "A3", "N4"} <= rules
        assert ipc.calls[0] == ("visu.elements", {"visu": "Main", "detail": True})
        asked = [a["target"] for c, a in ipc.calls if c == "pou.list_variables"]
        assert asked == ["PLC_PRG", "FB_Pump"]
        assert out["greyscale_svg"].startswith("<svg")
        assert all(command in ("visu.elements", "visu.page", "pou.list_variables", "alarm.read")
                   for command, _args in ipc.calls)

    def test_an_install_without_visualization_scripting_answers_as_build_and_adopt_do(self):
        # One sentence and one kind for every HMI tool: the build and adopt
        # say it too (test_hmi_review_fixes.py holds the three side by side).
        message = "RuntimeError: This CODESYS has no scripting interface for visualizations."
        ipc = _Ipc({"visu.elements": _Result(status="error", error=message),
                    "visu.info": _Result(status="error", error=message)})
        out = _tool({"visu": "Main"}, ipc)
        assert out["status"] == "error" and out["error_kind"] == "NotAvailable"
        assert "needs the visualization scripting of CODESYS" in out["error"]
        assert "Nothing was changed" in out["error"] and "no scripting interface" in out["error"]
        assert [c for c, _a in ipc.calls] == ["visu.elements", "visu.info"]

    def test_another_failure_of_the_read_is_passed_on_as_it_is(self):
        ipc = _Ipc({"visu.elements": _Result(status="error", error="RuntimeError: No "
                                             "visualization named 'Main'."),
                    "visu.info": _Result({"element_types": ["Rectangle"]})})
        out = _tool({"visu": "Main"}, ipc)
        assert out["status"] == "error" and "No visualization named" in out["error"]

    def test_what_could_not_be_read_is_said_not_passed_over(self):
        ipc = _Ipc({"visu.elements": _Result({"visu": "Main", "elements": [label("T", "Fine")]})})
        out = _tool({"visu": "Main"}, ipc)["data"]
        assert any("page settings could not be read" in n for n in out["notes"])
        assert any("alarms could not be read" in n for n in out["notes"])
        not_run = {n["rule"] for n in out["not_run"]}
        assert {"A2", "A3", "T6"} <= not_run

    def test_a_dialog_is_not_asked_for_a_banner(self):
        ipc = _Ipc({"visu.elements": _Result({"visu": "Dlg", "elements": [label("T", "Sure?")]}),
                    "visu.page": _Result({"width": 400, "height": 200, "size": "fixed",
                                          "usage": "dialog", "background": None})})
        out = _tool({"visu": "Dlg", "alarms": False, "resolve": False}, ipc)["data"]
        assert "N4" not in ids(out)
        assert [c for c, _a in ipc.calls] == ["visu.elements", "visu.page"]

    def test_the_tables(self):
        assert len(_tool({"list": "rules"})["data"]["rules"]) == len(check.RULES)
        panels = _tool({"list": "panels"})["data"]["panels"]
        assert len(panels) == 20 and all(p["cell"]["width"] >= 48 for p in panels)
        assert [p["name"] for p in _tool({"list": "palettes"})["data"]["palettes"]] == [
            "isa101", "isa101_dark", "isa101_contrast"]

    def test_long_lists_are_cut_and_say_so(self):
        many = [shape("S%d" % i, x=16 + 64 * (i % 10), y=16 + 64 * (i // 10),
                      fill_color="#00C000") for i in range(30)]
        out = _tool({"screen": {"pages": [page(elements=many)]}, "max_findings": 5})["data"]
        assert len(out["findings"]) == 5 and out["findings_not_shown"] > 0
        assert "Raise `max_findings`" in out["note"]

    def test_waivers_given_to_the_tool(self):
        desc = {"pages": [page(widgets=[widget("buttons", items=[{"label": "Start",
                                                                   "var": "G.x"}])])]}
        assert "A8" in ids(_tool({"screen": desc})["data"])
        out = _tool({"screen": desc, "waive": [{"rule": "A8", "reason": "lamp beside"}]})["data"]
        assert "A8" not in ids(out) and out["waived"][0]["rule"] == "A8"

    @pytest.mark.parametrize("args,needle", [
        ({}, "either `screen`"), ({"visu": "A", "screen": {"pages": []}}, "either `screen`"),
        ({"list": "colours"}, "rules, panels or palettes"),
    ])
    def test_a_wrong_call_says_what_to_do(self, args, needle):
        out = _tool(args)
        assert out["status"] == "error" and needle in out["error"]

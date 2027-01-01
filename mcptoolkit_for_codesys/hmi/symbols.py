"""The symbol set: process and machine equipment drawn as data.

Every symbol here was drawn by us for this project, as a list of
primitives in a box of 100 by 100 units, against the public conventions
of ISA-5.1 (instrument bubbles, line types) and of common P&ID and
single-line practice. No third-party symbol file, icon set or path data is
bundled, copied or fetched.

A symbol is {name, title, group, kind, prims, ports}:

- `prims`, in drawing order:
    ("line", x1, y1, x2, y2)
    ("polyline", [(x, y), ...])
    ("polygon", [(x, y), ...], fill)
    ("rect", x, y, width, height, fill)
    ("circle", cx, cy, r, fill)
    ("arc", cx, cy, r, from_degrees, to_degrees)
    ("path", [("M", x, y), ("L", x, y), ("A", r, x, y, sweep), ("Z",)], fill)
  Angles count clockwise on the screen from three o'clock. An "A" segment
  is the short circular arc to (x, y); sweep 1 runs clockwise. A last
  item {"dash": True} or {"thin": True} sets the line style, and
  {"when": "off"} or {"when": "on"} draws the primitive in that state
  only: the blade of a breaker is drawn open or closed.
- fill is "state" (the fill that tells stopped from running), "none",
  "line" (solid, in the outline colour) or "back" (the page behind it).
- `ports` are where a pipe, a shaft or a signal connects:
  {name: (x, y, "left" | "right" | "up" | "down")}. Every port lies on
  the outline.
- `kind` says what states the symbol has: driven (Stop, Run), valve
  (Closed, Open), switch (Open, Closed), sensor (Off, On); a vessel, a
  passive item and an instrument have none.

How a symbol is shown follows ISA-101: the outline in the equipment line
colour, 2 px wide at every size; the fill dark grey when stopped or closed
and white when running or open; a word under the tag says the state.
Green and red are never used for a state. An alarm is a badge of its own
with the colour, the shape and the number of its priority.
"""
from __future__ import annotations

import math
from html import escape
from typing import Any, Iterable

from . import text as _text
from . import tokens

BOX = 100.0
KINDS = ("driven", "valve", "switch", "sensor", "vessel", "passive", "instrument")
# kind -> (word when off, word when on)
STATE_WORDS = {"driven": ("Stop", "Run"), "valve": ("Closed", "Open"),
               "switch": ("Open", "Closed"), "sensor": ("Off", "On")}
MANUAL_WORD = "Man"
DIRECTIONS = ("up", "right", "down", "left")
FILLS = ("state", "none", "line", "back")
GROUPS = ("rotating", "valves", "vessels", "heat", "separation", "lines",
          "instruments", "discrete", "electrical")

_DASH = {"dash": True}
_THIN = {"thin": True}
_THIN_DASH = {"dash": True, "thin": True}
_OFF = {"when": "off"}
_ON = {"when": "on"}


def _sag(r: float, half: float) -> float:
    """How far an arc of radius r rises over a chord of 2 * half."""
    return r - math.sqrt(r * r - half * half)


def _bowtie(fill_left: str = "state", fill_right: str = "state") -> list[tuple]:
    return [("polygon", [(20, 32), (20, 68), (50, 50)], fill_left),
            ("polygon", [(80, 32), (80, 68), (50, 50)], fill_right)]


_IO = {"in": (20, 50, "left"), "out": (80, 50, "right")}
_M = ("polyline", [(39, 61), (39, 39), (50, 54), (61, 39), (61, 61)])
_DOME = _sag(34, 24)          # tank heads
_HEAD = _sag(34, 20)          # reactor heads


def _symbols() -> list[dict[str, Any]]:
    s: list[dict[str, Any]] = []

    def add(name: str, title: str, group: str, kind: str, prims: list, ports: dict) -> None:
        s.append({"name": name, "title": title, "group": group, "kind": kind,
                  "prims": prims, "ports": ports})

    # ---- rotating --------------------------------------------------------
    add("pump_centrifugal", "Centrifugal pump", "rotating", "driven", [
        ("circle", 50, 50, 28, "state"),
        ("line", 50, 22, 78, 50), ("line", 50, 78, 78, 50),
    ], {"in": (22, 50, "left"), "out": (78, 50, "right")})
    add("pump_positive_displacement", "Positive displacement pump", "rotating", "driven", [
        ("circle", 50, 50, 28, "state"),
        ("circle", 50, 39, 11, "none"), ("circle", 50, 61, 11, "none"),
    ], {"in": (22, 50, "left"), "out": (78, 50, "right")})
    add("fan", "Fan or blower", "rotating", "driven", [
        ("circle", 50, 50, 28, "state"),
        ("polygon", [(50, 50), (41, 36), (50, 25), (59, 36)], "none"),
        ("polygon", [(50, 50), (59, 64), (50, 75), (41, 64)], "none"),
        ("circle", 50, 50, 4, "line"),
    ], {"in": (22, 50, "left"), "out": (78, 50, "right")})
    add("compressor", "Compressor", "rotating", "driven", [
        ("circle", 50, 50, 28, "state"),
        ("line", 30.2, 30.2, 76.3, 40.4), ("line", 30.2, 69.8, 76.3, 59.6),
    ], {"in": (22, 50, "left"), "out": (78, 50, "right")})
    add("motor", "Motor", "rotating", "driven", [
        ("circle", 50, 50, 28, "state"), _M, ("line", 78, 50, 92, 50),
    ], {"shaft": (92, 50, "right"), "power": (50, 22, "up")})
    add("agitator", "Agitator", "rotating", "driven", [
        ("circle", 50, 16, 12, "state"),
        ("line", 50, 28, 50, 80),
        ("polygon", [(50, 80), (38, 73), (24, 80), (38, 87)], "none"),
        ("polygon", [(50, 80), (62, 73), (76, 80), (62, 87)], "none"),
    ], {"top": (50, 4, "up"), "mount": (50, 28, "down")})
    add("conveyor_belt", "Belt conveyor", "rotating", "driven", [
        ("path", [("M", 18, 42), ("L", 82, 42), ("A", 14, 82, 70, 1),
                  ("L", 18, 70), ("A", 14, 18, 42, 1), ("Z",)], "state"),
        ("circle", 18, 56, 7, "none"), ("circle", 82, 56, 7, "none"),
    ], {"in": (4, 56, "left"), "out": (96, 56, "right"), "top": (50, 42, "up")})
    add("conveyor_screw", "Screw conveyor", "rotating", "driven", [
        ("rect", 8, 34, 84, 32, "state"),
        ("polyline", [(8, 66), (18.5, 34), (29, 66), (39.5, 34), (50, 66), (60.5, 34),
                      (71, 66), (81.5, 34), (92, 66)]),
    ], {"in": (18.5, 34, "up"), "out": (81.5, 66, "down")})
    add("rotary_feeder", "Rotary feeder", "rotating", "driven", [
        ("circle", 50, 50, 24, "state"),
        ("line", 26, 50, 74, 50), ("line", 38, 29.2, 62, 70.8), ("line", 62, 29.2, 38, 70.8),
        ("line", 38, 14, 38, 29.2), ("line", 62, 14, 62, 29.2), ("line", 38, 14, 62, 14),
        ("line", 38, 70.8, 38, 86), ("line", 62, 70.8, 62, 86), ("line", 38, 86, 62, 86),
    ], {"in": (50, 14, "up"), "out": (50, 86, "down")})

    # ---- valves ----------------------------------------------------------
    add("valve", "Valve, two way", "valves", "valve", _bowtie(), dict(_IO))
    add("valve_three_way", "Three way valve", "valves", "valve",
        _bowtie() + [("polygon", [(32, 80), (68, 80), (50, 50)], "state")],
        dict(_IO, branch=(50, 80, "down")))
    add("valve_control", "Control valve", "valves", "valve", _bowtie() + [
        ("line", 50, 50, 50, 28),
        ("path", [("M", 32, 28), ("A", 18, 68, 28, 1), ("Z",)], "state"),
    ], dict(_IO, signal=(50, 10, "up")))
    add("valve_ball", "Ball valve", "valves", "valve",
        _bowtie() + [("circle", 50, 50, 9, "state")], dict(_IO))
    add("valve_butterfly", "Butterfly valve", "valves", "valve", [
        ("line", 28, 30, 28, 70), ("line", 72, 30, 72, 70),
        ("line", 28, 66, 72, 34, _OFF), ("line", 28, 50, 72, 50, _ON),
        ("circle", 50, 50, 5, "line"),
    ], {"in": (28, 50, "left"), "out": (72, 50, "right")})
    add("valve_check", "Check valve", "valves", "passive",
        _bowtie("line", "none") + [
            ("line", 30, 84, 62, 84), ("polygon", [(60, 78), (72, 84), (60, 90)], "line")],
        dict(_IO))
    add("valve_relief", "Relief valve", "valves", "passive", [
        ("polygon", [(36, 88), (64, 88), (50, 60)], "none"),
        ("polygon", [(82, 46), (82, 74), (50, 60)], "none"),
        ("polyline", [(50, 60), (50, 50), (42, 46), (58, 40), (42, 34), (58, 28),
                      (42, 22), (50, 18), (50, 10)]),
    ], {"in": (50, 88, "down"), "out": (82, 60, "right")})
    add("valve_solenoid", "Solenoid valve", "valves", "valve", _bowtie() + [
        ("line", 50, 50, 50, 32),
        ("rect", 36, 10, 28, 22, "state"), ("line", 36, 32, 64, 10),
    ], dict(_IO, coil=(50, 10, "up")))
    add("valve_hand", "Hand valve", "valves", "valve", _bowtie() + [
        ("line", 50, 50, 50, 24), ("line", 34, 24, 66, 24),
    ], dict(_IO))
    add("actuator_pneumatic", "Actuator, pneumatic", "valves", "passive", [
        ("line", 50, 90, 50, 50),
        ("path", [("M", 24, 50), ("A", 26, 76, 50, 1), ("Z",)], "state"),
    ], {"stem": (50, 90, "down"), "signal": (50, 24, "up")})
    add("actuator_electric", "Actuator, electric", "valves", "passive", [
        ("line", 50, 90, 50, 64),
        ("circle", 50, 40, 24, "state"),
        ("polyline", [(40, 50), (40, 30), (50, 44), (60, 30), (60, 50)]),
    ], {"stem": (50, 90, "down"), "power": (50, 16, "up")})
    add("actuator_manual", "Actuator, manual", "valves", "passive", [
        ("line", 50, 90, 50, 34), ("line", 26, 34, 74, 34),
    ], {"stem": (50, 90, "down")})

    # ---- vessels ---------------------------------------------------------
    add("tank_vertical", "Vertical tank", "vessels", "vessel", [
        ("path", [("M", 26, 24), ("A", 34, 74, 24, 1), ("L", 74, 76),
                  ("A", 34, 26, 76, 1), ("Z",)], "state"),
    ], {"top": (50, 24 - _DOME, "up"), "bottom": (50, 76 + _DOME, "down"),
        "left": (26, 66, "left"), "right": (74, 66, "right"),
        "left_high": (26, 34, "left"), "right_high": (74, 34, "right")})
    add("tank_horizontal", "Horizontal tank", "vessels", "vessel", [
        ("path", [("M", 24, 28), ("L", 76, 28), ("A", 34, 76, 68, 1), ("L", 24, 68),
                  ("A", 34, 24, 28, 1), ("Z",)], "state"),
        ("line", 34, 68, 34, 82), ("line", 26, 82, 42, 82),
        ("line", 66, 68, 66, 82), ("line", 58, 82, 74, 82),
    ], {"left": (24 - _sag(34, 20), 48, "left"), "right": (76 + _sag(34, 20), 48, "right"),
        "top": (50, 28, "up"), "bottom": (50, 68, "down")})
    add("tank_open", "Open tank", "vessels", "vessel", [
        ("rect", 24, 22, 52, 62, "state", {"stroke": False}),
        ("polyline", [(24, 18), (24, 84), (76, 84), (76, 18)]),
    ], {"bottom": (50, 84, "down"), "left": (24, 70, "left"), "right": (76, 70, "right"),
        "rim_left": (24, 18, "up"), "rim_right": (76, 18, "up")})
    add("silo", "Silo or hopper", "vessels", "vessel", [
        ("polygon", [(28, 10), (72, 10), (72, 54), (57, 90), (43, 90), (28, 54)], "state"),
        ("line", 28, 54, 72, 54),
    ], {"top": (50, 10, "up"), "outlet": (50, 90, "down")})
    add("reactor_jacketed", "Reactor, jacketed", "vessels", "vessel", [
        ("path", [("M", 22, 38), ("L", 22, 74), ("A", 40, 78, 74, 0), ("L", 78, 38),
                  ("Z",)], "none"),
        ("path", [("M", 30, 22), ("A", 34, 70, 22, 1), ("L", 70, 72),
                  ("A", 34, 30, 72, 1), ("Z",)], "state"),
    ], {"top": (50, 22 - _HEAD, "up"), "bottom": (50, 74 + _sag(40, 28), "down"),
        "jacket_in": (22, 66, "left"), "jacket_out": (78, 46, "right")})
    add("pressure_vessel", "Pressure vessel", "vessels", "vessel", [
        ("path", [("M", 30, 32), ("A", 20, 70, 32, 1), ("L", 70, 68),
                  ("A", 20, 30, 68, 1), ("Z",)], "state"),
        ("line", 30, 32, 70, 32), ("line", 30, 68, 70, 68),
    ], {"top": (50, 12, "up"), "bottom": (50, 88, "down"),
        "left": (30, 50, "left"), "right": (70, 50, "right")})
    add("column", "Column", "vessels", "vessel", [
        ("path", [("M", 36, 18), ("A", 14, 64, 18, 1), ("L", 64, 82),
                  ("A", 14, 36, 82, 1), ("Z",)], "state"),
        ("line", 36, 30, 56, 30), ("line", 44, 43, 64, 43),
        ("line", 36, 56, 56, 56), ("line", 44, 69, 64, 69),
    ], {"top": (50, 4, "up"), "bottom": (50, 96, "down"),
        "feed": (36, 50, "left"), "side": (64, 50, "right")})

    # ---- heat ------------------------------------------------------------
    add("heat_exchanger_shell_tube", "Shell and tube heat exchanger", "heat", "passive", [
        ("circle", 50, 50, 28, "state"),
        ("polyline", [(8, 50), (36, 50), (44, 34), (56, 66), (64, 50), (92, 50)]),
    ], {"tube_in": (8, 50, "left"), "tube_out": (92, 50, "right"),
        "shell_in": (50, 22, "up"), "shell_out": (50, 78, "down")})
    add("heat_exchanger_plate", "Plate heat exchanger", "heat", "passive", [
        ("rect", 22, 20, 56, 60, "state"),
        ("line", 33, 20, 33, 80), ("line", 44, 20, 44, 80),
        ("line", 56, 20, 56, 80), ("line", 67, 20, 67, 80),
    ], {"hot_in": (22, 32, "left"), "hot_out": (22, 68, "left"),
        "cold_in": (78, 68, "right"), "cold_out": (78, 32, "right")})
    add("heater_electric", "Electric heater", "heat", "driven", [
        ("rect", 18, 32, 64, 36, "state"),
        ("polyline", [(26, 50), (32, 40), (40, 60), (48, 40), (56, 60), (64, 40),
                      (70, 60), (74, 50)]),
        ("line", 50, 10, 50, 32),
    ], {"in": (18, 50, "left"), "out": (82, 50, "right"), "power": (50, 10, "up")})
    add("cooler", "Air cooler", "heat", "driven", [
        ("rect", 14, 18, 72, 26, "state"),
        ("polyline", [(14, 31), (24, 31), (30, 23), (40, 39), (50, 23), (60, 39),
                      (70, 23), (76, 31), (86, 31)]),
        ("line", 50, 44, 50, 84),
        ("polygon", [(50, 66), (36, 58), (22, 66), (36, 74)], "none"),
        ("polygon", [(50, 66), (64, 58), (78, 66), (64, 74)], "none"),
        ("line", 40, 84, 60, 84),
    ], {"in": (14, 31, "left"), "out": (86, 31, "right")})
    add("burner", "Burner", "heat", "driven", [
        ("polygon", [(12, 38), (46, 30), (46, 70), (12, 62)], "state"),
        ("path", [("M", 62, 35), ("A", 15, 62, 65, 0), ("L", 94, 50), ("Z",)], "none"),
        ("path", [("M", 62, 43), ("A", 7, 62, 57, 0), ("L", 78, 50), ("Z",)], "none"),
    ], {"fuel": (12, 50, "left"), "air": (29, 34, "up")})

    # ---- separation ------------------------------------------------------
    add("filter", "Filter", "separation", "passive", [
        ("rect", 24, 26, 52, 48, "state"),
        ("line", 50, 26, 50, 74, _DASH),
    ], {"in": (24, 50, "left"), "out": (76, 50, "right"), "drain": (50, 74, "down")})
    add("strainer", "Strainer", "separation", "passive", [
        ("rect", 22, 34, 56, 32, "state"),
        ("polyline", [(22, 34), (64, 50), (22, 66)], _DASH),
    ], {"in": (22, 50, "left"), "out": (78, 50, "right")})
    add("cyclone", "Cyclone", "separation", "passive", [
        ("polygon", [(30, 24), (70, 24), (70, 50), (55, 90), (45, 90), (30, 50)], "state"),
        ("polyline", [(43, 38), (43, 10), (57, 10), (57, 38)]),
        ("line", 10, 32, 30, 32), ("line", 10, 42, 30, 42), ("line", 10, 32, 10, 42),
    ], {"in": (10, 37, "left"), "gas_out": (50, 10, "up"), "solids_out": (50, 90, "down")})
    add("centrifuge", "Centrifuge", "separation", "driven", [
        ("circle", 50, 46, 30, "state"),
        ("circle", 50, 46, 17, "none", _DASH),
        ("line", 50, 76, 50, 92), ("line", 38, 92, 62, 92),
    ], {"feed": (50, 16, "up"), "liquid_out": (20, 46, "left"),
        "solids_out": (80, 46, "right")})

    # ---- lines -----------------------------------------------------------
    ends = {"a": (10, 50, "left"), "b": (90, 50, "right")}
    add("pipe", "Process pipe", "lines", "passive", [("line", 10, 50, 90, 50)], dict(ends))
    add("signal_line", "Signal line", "lines", "passive",
        [("line", 10, 50, 90, 50, _THIN_DASH)], dict(ends))
    add("electrical_line", "Electrical line", "lines", "passive", [
        ("line", 10, 50, 90, 50, _THIN),
        ("line", 40, 60, 48, 40, _THIN), ("line", 46, 60, 54, 40, _THIN),
        ("line", 52, 60, 60, 40, _THIN),
    ], dict(ends))
    add("flow_arrow", "Flow arrow", "lines", "passive", [
        ("line", 10, 50, 68, 50), ("polygon", [(66, 40), (90, 50), (66, 60)], "line"),
    ], {"tail": (10, 50, "left"), "head": (90, 50, "right")})
    add("tee", "Tee or junction", "lines", "passive", [
        ("line", 10, 50, 90, 50), ("line", 50, 50, 50, 90), ("circle", 50, 50, 5, "line"),
    ], dict(ends, c=(50, 90, "down")))
    add("off_page_connector", "Off page connector", "lines", "passive", [
        ("polygon", [(12, 34), (66, 34), (88, 50), (66, 66), (12, 66)], "back"),
    ], {"in": (12, 50, "left"), "out": (88, 50, "right")})
    add("line_break", "Line break", "lines", "passive", [
        ("line", 10, 50, 40, 50),
        ("polyline", [(40, 50), (46, 34), (54, 66), (60, 50)]),
        ("line", 60, 50, 90, 50),
    ], dict(ends))

    # ---- instruments (ISA-5.1 bubbles) -----------------------------------
    bubble = {"process": (50, 80, "down"), "left": (20, 50, "left"),
              "right": (80, 50, "right"), "top": (50, 20, "up")}
    add("instrument_field", "Instrument, field mounted", "instruments", "instrument",
        [("circle", 50, 50, 30, "back")], dict(bubble))
    add("instrument_panel", "Instrument, panel mounted", "instruments", "instrument",
        [("circle", 50, 50, 30, "back"), ("line", 20, 50, 80, 50)], dict(bubble))
    add("instrument_shared", "Instrument, shared display", "instruments", "instrument", [
        ("rect", 20, 20, 60, 60, "back"), ("circle", 50, 50, 30, "none"),
        ("line", 20, 50, 80, 50),
    ], dict(bubble))

    # ---- discrete --------------------------------------------------------
    add("cylinder", "Cylinder", "discrete", "driven", [
        ("rect", 10, 34, 56, 32, "state"),
        ("line", 46, 34, 46, 66), ("line", 46, 50, 92, 50),
        ("line", 92, 42, 92, 58),
    ], {"a": (20, 66, "down"), "b": (58, 66, "down"), "rod": (92, 50, "right")})
    add("gripper", "Gripper", "discrete", "driven", [
        ("rect", 26, 12, 48, 24, "state"),
        ("polygon", [(30, 36), (42, 36), (42, 88), (36, 88), (30, 76)], "state"),
        ("polygon", [(70, 36), (58, 36), (58, 88), (64, 88), (70, 76)], "state"),
    ], {"mount": (50, 12, "up")})
    add("sensor_proximity", "Proximity sensor", "discrete", "sensor", [
        ("rect", 12, 36, 42, 28, "state"),
        ("arc", 54, 50, 12, -50, 50), ("arc", 54, 50, 23, -50, 50),
        ("arc", 54, 50, 34, -50, 50),
    ], {"cable": (12, 50, "left"), "face": (54, 50, "right")})
    add("light_barrier", "Light barrier", "discrete", "sensor", [
        ("rect", 10, 32, 18, 36, "state"), ("rect", 72, 32, 18, 36, "state"),
        ("line", 28, 50, 64, 50, _DASH),
        ("polygon", [(62, 44), (72, 50), (62, 56)], "line"),
    ], {"emitter": (10, 50, "left"), "receiver": (90, 50, "right")})
    add("stack_light", "Stack light", "discrete", "passive", [
        ("rect", 36, 8, 28, 18, "state"), ("rect", 36, 26, 28, 18, "state"),
        ("rect", 36, 44, 28, 18, "state"),
        ("line", 50, 62, 50, 88), ("line", 34, 88, 66, 88),
    ], {"mount": (50, 88, "down")})

    # ---- electrical (single-line) ----------------------------------------
    feed = {"line": (50, 8, "up"), "load": (50, 92, "down")}
    add("breaker", "Circuit breaker", "electrical", "switch", [
        ("line", 50, 8, 50, 30),
        ("line", 44, 24, 56, 36), ("line", 56, 24, 44, 36),
        ("line", 50, 68, 30, 34, _OFF), ("line", 50, 68, 50, 30, _ON),
        ("line", 50, 68, 50, 92),
    ], dict(feed))
    add("contactor", "Contactor", "electrical", "switch", [
        ("line", 50, 8, 50, 24),
        ("arc", 50, 30, 6, 90, 270),
        ("line", 50, 68, 30, 34, _OFF), ("line", 50, 68, 50, 36, _ON),
        ("line", 50, 68, 50, 92),
    ], dict(feed))
    add("drive_vfd", "Drive (VFD)", "electrical", "driven", [
        ("rect", 20, 20, 60, 60, "state"),
        ("line", 20, 80, 80, 20),
        ("arc", 33, 38, 5, 180, 360), ("arc", 43, 38, 5, 0, 180),
        ("arc", 57, 64, 3, 180, 360), ("arc", 63, 64, 3, 0, 180),
        ("arc", 69, 64, 3, 180, 360), ("arc", 75, 64, 3, 0, 180),
    ], {"line": (50, 20, "up"), "motor": (50, 80, "down")})
    add("transformer", "Transformer", "electrical", "passive", [
        ("line", 50, 6, 50, 20), ("circle", 50, 38, 18, "none"),
        ("circle", 50, 62, 18, "none"), ("line", 50, 80, 50, 94),
    ], {"primary": (50, 6, "up"), "secondary": (50, 94, "down")})
    return s


SYMBOLS: dict[str, dict[str, Any]] = {row["name"]: row for row in _symbols()}


def names() -> list[str]:
    return list(SYMBOLS)


def get(name: str) -> dict[str, Any]:
    """The symbol `name`. Raises KeyError with the names that exist."""
    if name not in SYMBOLS:
        import difflib
        near = difflib.get_close_matches(str(name), list(SYMBOLS), 3, 0.5)
        raise KeyError("There is no symbol %r.%s The symbols are: %s."
                       % (name, " Did you mean %s?" % " or ".join(near) if near else "",
                          ", ".join(SYMBOLS)))
    return SYMBOLS[name]


def _style(prim: tuple) -> dict[str, Any]:
    return prim[-1] if isinstance(prim[-1], dict) else {}


def _body(prim: tuple) -> tuple:
    return prim[:-1] if isinstance(prim[-1], dict) else prim


# Symbols whose two states have words of their own.
OWN_STATE_WORDS = {"cylinder": ("In", "Out"), "gripper": ("Open", "Closed")}


def state_words(symbol: dict[str, Any]) -> tuple[str, str] | None:
    """The words for the two states (off, on) of a symbol, or None when it
    has no state."""
    return OWN_STATE_WORDS.get(symbol["name"]) or STATE_WORDS.get(symbol["kind"])


# ---------------------------------------------------------------------------
# Geometry
# ---------------------------------------------------------------------------

def _arc_points(cx: float, cy: float, r: float, a0: float, a1: float) -> list[tuple[float, float]]:
    steps = max(2, int(abs(a1 - a0) / 3.0) + 1)
    return [(cx + r * math.cos(math.radians(a0 + (a1 - a0) * i / steps)),
             cy + r * math.sin(math.radians(a0 + (a1 - a0) * i / steps)))
            for i in range(steps + 1)]


def _arc_centre(x0: float, y0: float, x1: float, y1: float, r: float, sweep: int):
    """Centre and the two angles of the short arc from (x0, y0) to (x1, y1)."""
    dx, dy = x1 - x0, y1 - y0
    d = math.hypot(dx, dy)
    if d == 0 or d > 2 * r + 1e-9:
        raise ValueError("An arc of radius %g cannot join (%g, %g) and (%g, %g)."
                         % (r, x0, y0, x1, y1))
    h = math.sqrt(max(0.0, r * r - d * d / 4.0))
    nx, ny = -dy / d, dx / d
    sign = 1 if sweep else -1
    cx, cy = (x0 + x1) / 2.0 + sign * h * nx, (y0 + y1) / 2.0 + sign * h * ny
    a0 = math.degrees(math.atan2(y0 - cy, x0 - cx))
    a1 = math.degrees(math.atan2(y1 - cy, x1 - cx))
    if sweep and a1 < a0:
        a1 += 360
    if not sweep and a1 > a0:
        a1 -= 360
    return cx, cy, a0, a1


def outlines(symbol: dict[str, Any]) -> list[list[tuple[float, float]]]:
    """Every stroke of the symbol as a run of points, curves made of short
    straight pieces. Used to test that a port lies on the outline, and by
    the router to keep pipes off a symbol."""
    runs: list[list[tuple[float, float]]] = []
    for prim in symbol["prims"]:
        if _style(prim).get("stroke") is False or _style(prim).get("when") == "on":
            continue
        p = _body(prim)
        kind = p[0]
        if kind == "line":
            runs.append([(p[1], p[2]), (p[3], p[4])])
        elif kind == "polyline":
            runs.append(list(p[1]))
        elif kind == "polygon":
            runs.append(list(p[1]) + [p[1][0]])
        elif kind == "rect":
            x, y, w, h = p[1:5]
            runs.append([(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)])
        elif kind == "circle":
            runs.append(_arc_points(p[1], p[2], p[3], 0, 360))
        elif kind == "arc":
            runs.append(_arc_points(p[1], p[2], p[3], p[4], p[5]))
        elif kind == "path":
            run: list[tuple[float, float]] = []
            for seg in p[1]:
                if seg[0] == "M":
                    if len(run) > 1:
                        runs.append(run)
                    run = [(seg[1], seg[2])]
                elif seg[0] == "L":
                    run.append((seg[1], seg[2]))
                elif seg[0] == "A":
                    cx, cy, a0, a1 = _arc_centre(run[-1][0], run[-1][1], seg[2], seg[3],
                                                 seg[1], seg[4])
                    run.extend(_arc_points(cx, cy, seg[1], a0, a1)[1:])
                elif seg[0] == "Z":
                    run.append(run[0])
            if len(run) > 1:
                runs.append(run)
    return runs


def _to_segment(px: float, py: float, a: tuple[float, float], b: tuple[float, float]) -> float:
    ax, ay, bx, by = a[0], a[1], b[0], b[1]
    dx, dy = bx - ax, by - ay
    length = dx * dx + dy * dy
    t = 0.0 if length == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def distance_to_outline(symbol: dict[str, Any], x: float, y: float) -> float:
    """How far the point is from the nearest stroke of the symbol, in units."""
    best = float("inf")
    for run in outlines(symbol):
        for a, b in zip(run, run[1:]):
            best = min(best, _to_segment(x, y, a, b))
    return best


def bounds(symbol: dict[str, Any]) -> tuple[float, float, float, float]:
    """(left, top, right, bottom) of everything the symbol draws."""
    xs = [pt[0] for run in outlines(symbol) for pt in run]
    ys = [pt[1] for run in outlines(symbol) for pt in run]
    return min(xs), min(ys), max(xs), max(ys)


def _turn(x: float, y: float, turns: int) -> tuple[float, float]:
    for _ in range(turns % 4):
        x, y = BOX - y, x
    return x, y


def rotated(symbol: dict[str, Any], quarter_turns: int) -> dict[str, Any]:
    """The symbol turned clockwise by quarter turns, ports included."""
    turns = int(quarter_turns) % 4
    if turns == 0:
        return symbol

    def pt(point: Iterable[float]) -> tuple[float, float]:
        x, y = point
        return _turn(x, y, turns)

    prims = []
    for prim in symbol["prims"]:
        style, p = _style(prim), _body(prim)
        kind = p[0]
        if kind == "line":
            new: tuple = ("line",) + pt(p[1:3]) + pt(p[3:5])
        elif kind == "polyline":
            new = ("polyline", [pt(q) for q in p[1]])
        elif kind == "polygon":
            new = ("polygon", [pt(q) for q in p[1]], p[2])
        elif kind == "rect":
            corners = [pt((p[1], p[2])), pt((p[1] + p[3], p[2] + p[4]))]
            x0, y0 = min(c[0] for c in corners), min(c[1] for c in corners)
            x1, y1 = max(c[0] for c in corners), max(c[1] for c in corners)
            new = ("rect", x0, y0, x1 - x0, y1 - y0, p[5])
        elif kind == "circle":
            new = ("circle",) + pt(p[1:3]) + (p[3], p[4])
        elif kind == "arc":
            new = ("arc",) + pt(p[1:3]) + (p[3], p[4] + 90 * turns, p[5] + 90 * turns)
        else:
            segs = []
            for seg in p[1]:
                if seg[0] in ("M", "L"):
                    segs.append((seg[0],) + pt(seg[1:3]))
                elif seg[0] == "A":
                    segs.append(("A", seg[1]) + pt(seg[2:4]) + (seg[4],))
                else:
                    segs.append(seg)
            new = ("path", segs, p[2])
        prims.append(new + ((style,) if style else ()))
    ports = {}
    for name, (x, y, direction) in symbol["ports"].items():
        nx, ny = _turn(x, y, turns)
        ports[name] = (nx, ny, DIRECTIONS[(DIRECTIONS.index(direction) + turns) % 4])
    return dict(symbol, prims=prims, ports=ports)


def ports(name: str, x: float = 0, y: float = 0, size: float = BOX,
          rotation: int = 0) -> dict[str, dict[str, Any]]:
    """The ports of a symbol placed at (x, y) with the given size in
    pixels: {port: {x, y, dir}}. `rotation` is in quarter turns clockwise."""
    symbol = rotated(get(name), rotation)
    f = size / BOX
    return {port: {"x": round(x + px * f, 2), "y": round(y + py * f, 2), "dir": direction}
            for port, (px, py, direction) in symbol["ports"].items()}


# ---------------------------------------------------------------------------
# SVG
# ---------------------------------------------------------------------------

def _n(value: float) -> str:
    return ("%.2f" % value).rstrip("0").rstrip(".")


def _fill_colour(role: str, palette: dict[str, Any], state: str | None) -> str:
    if role == "state":
        return palette["equip_on"] if state == "on" else palette["equip_off"]
    if role == "line":
        return palette["line"]
    if role == "back":
        return palette["background"]
    return "none"


def _svg_prims(symbol: dict[str, Any], palette: dict[str, Any], state: str | None,
               unit: float) -> list[str]:
    """The primitives as SVG elements. `unit` is how many units one pixel
    is, so that a line is 2 px wide at every size."""
    out = []
    for prim in symbol["prims"]:
        style, p = _style(prim), _body(prim)
        kind = p[0]
        if style.get("when") and style["when"] != (state or "off"):
            continue
        width = (1.0 if style.get("thin") else 2.0) * unit
        stroke = 'stroke="%s" stroke-width="%s"' % (palette["line"], _n(width))
        if style.get("stroke") is False:
            stroke = 'stroke="none"'
        if style.get("dash"):
            stroke += ' stroke-dasharray="%s %s"' % (_n(5 * unit), _n(3 * unit))
        if kind == "line":
            out.append('<line x1="%s" y1="%s" x2="%s" y2="%s" %s/>'
                       % (_n(p[1]), _n(p[2]), _n(p[3]), _n(p[4]), stroke))
        elif kind == "polyline":
            out.append('<polyline points="%s" fill="none" %s/>'
                       % (" ".join("%s,%s" % (_n(x), _n(y)) for x, y in p[1]), stroke))
        elif kind == "polygon":
            out.append('<polygon points="%s" fill="%s" %s/>'
                       % (" ".join("%s,%s" % (_n(x), _n(y)) for x, y in p[1]),
                          _fill_colour(p[2], palette, state), stroke))
        elif kind == "rect":
            out.append('<rect x="%s" y="%s" width="%s" height="%s" fill="%s" %s/>'
                       % (_n(p[1]), _n(p[2]), _n(p[3]), _n(p[4]),
                          _fill_colour(p[5], palette, state), stroke))
        elif kind == "circle":
            out.append('<circle cx="%s" cy="%s" r="%s" fill="%s" %s/>'
                       % (_n(p[1]), _n(p[2]), _n(p[3]),
                          _fill_colour(p[4], palette, state), stroke))
        elif kind == "arc":
            pts = _arc_points(p[1], p[2], p[3], p[4], p[5])
            sweep = 1 if p[5] > p[4] else 0
            large = 1 if abs(p[5] - p[4]) > 180 else 0
            out.append('<path d="M%s %s A%s %s 0 %d %d %s %s" fill="none" %s/>'
                       % (_n(pts[0][0]), _n(pts[0][1]), _n(p[3]), _n(p[3]), large, sweep,
                          _n(pts[-1][0]), _n(pts[-1][1]), stroke))
        elif kind == "path":
            d = []
            for seg in p[1]:
                if seg[0] in ("M", "L"):
                    d.append("%s%s %s" % (seg[0], _n(seg[1]), _n(seg[2])))
                elif seg[0] == "A":
                    d.append("A%s %s 0 0 %d %s %s" % (_n(seg[1]), _n(seg[1]), seg[4],
                                                      _n(seg[2]), _n(seg[3])))
                else:
                    d.append("Z")
            out.append('<path d="%s" fill="%s" %s/>'
                       % (" ".join(d), _fill_colour(p[2], palette, state), stroke))
    return out


def split_tag(tag: str) -> tuple[str, str]:
    """('TIC', '204') from 'TIC-204': the function letters of an instrument
    tag and its loop number, as ISA-5.1 writes them in a bubble."""
    tag = str(tag or "").strip()
    letters = ""
    for ch in tag:
        if ch.isalpha():
            letters += ch
        else:
            break
    return letters.upper(), tag[len(letters):].lstrip("-_ ")


def badge_svg(priority: int, x: float, y: float, size: float, palette: dict[str, Any]) -> str:
    """The alarm badge of a priority with its top left corner at (x, y):
    its colour, its shape and its number. Square, triangle, inverted
    triangle and diamond for priorities 1 to 4."""
    alarm = tokens.alarm(palette, priority)
    s = float(size)
    shapes = {
        "square": [(0.08, 0.08), (0.92, 0.08), (0.92, 0.92), (0.08, 0.92)],
        "triangle": [(0.5, 0.04), (0.98, 0.92), (0.02, 0.92)],
        "inverted_triangle": [(0.02, 0.08), (0.98, 0.08), (0.5, 0.96)],
        "diamond": [(0.5, 0.0), (1.0, 0.5), (0.5, 1.0), (0.0, 0.5)],
    }
    pts = " ".join("%s,%s" % (_n(x + px * s), _n(y + py * s)) for px, py in shapes[alarm["shape"]])
    centre = {"triangle": 0.66, "inverted_triangle": 0.40}.get(alarm["shape"], 0.5)
    return ('<g><title>Alarm priority %d: %s</title>'
            '<polygon points="%s" fill="%s" stroke="%s" stroke-width="1.5"/>'
            '<text x="%s" y="%s" font-family="%s" font-size="%s" font-weight="bold" '
            'fill="%s" text-anchor="middle" dominant-baseline="central">%d</text></g>'
            % (priority, alarm["name"], pts, alarm["color"], palette["alarm_outline"],
               _n(x + s / 2), _n(y + s * centre), tokens.FONT, _n(s * 0.5),
               alarm["on_color"], priority))


def to_svg(name: str, size: int = 96, state: str | None = "off", palette: Any = None,
           tag: str | None = None, show_state: bool = False, manual: bool = False,
           alarm: int | None = None, rotation: int = 0, background: bool = False) -> str:
    """One symbol as an SVG picture of `size` pixels, shown by the ISA-101
    rule. `state` is 'off', 'on' or None for a symbol without a state.
    `tag` is written under it (for an instrument, into the bubble as
    function letters over the loop number), `show_state` adds the state
    word, `manual` adds 'Man', and `alarm` (1 to 4) adds the badge of that
    priority. `rotation` is in quarter turns clockwise."""
    pal = palette if isinstance(palette, dict) else tokens.palette(palette)
    symbol = rotated(get(name), rotation)
    if state not in (None, "off", "on"):
        raise ValueError("state is 'off', 'on' or None, got %r." % (state,))
    if alarm is not None and alarm not in (1, 2, 3, 4):
        raise ValueError("alarm is a priority from 1 to 4, got %r." % (alarm,))
    if size < 24 or size > 2048:
        raise ValueError("size is from 24 to 2048 pixels, got %r." % (size,))
    unit = BOX / float(size)
    font = max(tokens.MIN_TEXT_PX, int(size * 0.16 + 0.5))
    instrument = symbol["kind"] == "instrument"
    lines = []
    if tag and not instrument:
        lines.append((str(tag), pal["text"], True))
    words = state_words(symbol)
    word = ""
    if show_state and words and state in ("off", "on"):
        word = words[1 if state == "on" else 0]
    if manual:
        word = (word + " " + MANUAL_WORD).strip()
    if word:
        lines.append((word, pal["label"], False))
    row = int(font * _text.LINE_HEIGHT + 0.5)
    widest = max([_text.width(t, font, bold) for t, _c, bold in lines] or [0])
    width = max(size, int(widest + 8.5))
    height = size + row * len(lines)
    ox = (width - size) / 2.0
    out = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">'
           % (width, height, width, height),
           "<title>%s</title>" % escape(symbol["title"] + (" " + tag if tag else ""))]
    if background:
        out.append('<rect width="%d" height="%d" fill="%s"/>' % (width, height, pal["background"]))
    out.append('<g transform="translate(%s 0) scale(%s)" stroke-linejoin="round" '
               'stroke-linecap="round">' % (_n(ox), _n(1.0 / unit)))
    out.extend(_svg_prims(symbol, pal, state, unit))
    out.append("</g>")
    if tag and instrument:
        letters, number = split_tag(tag)
        inner = max(tokens.MIN_TEXT_PX, int(size * 0.2 + 0.5))
        for part, cy in ((letters, 0.37), (number, 0.65)):
            if part:
                out.append('<text x="%s" y="%s" font-family="%s" font-size="%d" fill="%s" '
                           'text-anchor="middle" dominant-baseline="central">%s</text>'
                           % (_n(ox + size / 2.0), _n(size * cy), tokens.FONT, inner,
                              pal["text"], escape(part)))
    for i, (line, colour, bold) in enumerate(lines):
        out.append('<text x="%s" y="%s" font-family="%s" font-size="%d" fill="%s"%s '
                   'text-anchor="middle" dominant-baseline="central">%s</text>'
                   % (_n(width / 2.0), _n(size + row * (i + 0.5)), tokens.FONT, font, colour,
                      ' font-weight="bold"' if bold else "", escape(line)))
    if alarm is not None:
        b = max(16, int(size * 0.3 + 0.5))
        out.append(badge_svg(alarm, ox + size - b, 0, b, pal))
    out.append("</svg>")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Native elements
# ---------------------------------------------------------------------------

def native(name: str) -> bool:
    """True when the symbol can be drawn with native visualization elements:
    it has straight lines, polygons, rectangles and circles only. A symbol
    with an arc or a dashed line goes into the image pool as SVG."""
    for prim in get(name)["prims"]:
        if _body(prim)[0] in ("arc", "path") or _style(prim):
            return False
    return True


def to_elements(name: str, x: int, y: int, size: int, element_name: str,
                palette: Any = None, state_variable: str | None = None,
                rotation: int = 0) -> list[dict[str, Any]]:
    """The symbol as element descriptions for `codesys.visu.add_elements`,
    with its top left corner at (x, y) and `size` pixels wide and high.
    Each element is named `<element_name>__<n>`, so the symbol is found
    again as one thing. With `state_variable` (a BOOL) the state fill turns
    from the off colour to the on colour. Raises ValueError for a symbol
    that needs a curve: use `to_svg` and an Image element for those."""
    if not native(name):
        raise ValueError("The symbol %s has a curve or a dashed line, which native "
                         "elements cannot draw. Put to_svg() of it into an image pool "
                         "and show it with an Image element." % name)
    pal = palette if isinstance(palette, dict) else tokens.palette(palette)
    symbol = rotated(get(name), rotation)
    f = size / BOX

    def px(value: float, origin: int) -> int:
        return int(origin + value * f + 0.5)

    out = []
    for i, prim in enumerate(symbol["prims"]):
        kind = prim[0]
        el: dict[str, Any] = {"name": "%s__%d" % (element_name, i + 1), "line_width": 2}
        role = None
        if kind == "line":
            el.update(type="Line", points=[[px(prim[1], x), px(prim[2], y)],
                                           [px(prim[3], x), px(prim[4], y)]],
                      color=pal["line"])
        elif kind == "polyline":
            el.update(type="Polyline", points=[[px(a, x), px(b, y)] for a, b in prim[1]],
                      color=pal["line"])
        elif kind == "polygon":
            el.update(type="Polygon", points=[[px(a, x), px(b, y)] for a, b in prim[1]],
                      frame_color=pal["line"])
            role = prim[2]
        elif kind == "rect":
            el.update(type="Rectangle", x=px(prim[1], x), y=px(prim[2], y),
                      width=max(1, int(prim[3] * f + 0.5)), height=max(1, int(prim[4] * f + 0.5)),
                      frame_color=pal["line"])
            role = prim[5]
        else:
            r = prim[3]
            el.update(type="Ellipse", x=px(prim[1] - r, x), y=px(prim[2] - r, y),
                      width=max(1, int(2 * r * f + 0.5)), height=max(1, int(2 * r * f + 0.5)),
                      frame_color=pal["line"])
            role = prim[4]
        if role is not None:
            colour = _fill_colour(role, pal, "off")
            el["fill_color"] = "transparent" if colour == "none" else colour
            if role == "state" and state_variable:
                el["alarm_variable"] = state_variable
                el["alarm_fill_color"] = pal["equip_on"]
                el["alarm_frame_color"] = pal["line"]
        out.append(el)
    return out


def catalogue() -> list[dict[str, Any]]:
    """The symbol set as a list: name, title, group, kind, state words,
    ports and whether native elements can draw it."""
    rows = []
    for name, symbol in SYMBOLS.items():
        words = state_words(symbol)
        rows.append({
            "name": name, "title": symbol["title"], "group": symbol["group"],
            "kind": symbol["kind"],
            "states": list(words) if words else [],
            "ports": {port: {"x": round(px, 2), "y": round(py, 2), "dir": direction}
                      for port, (px, py, direction) in symbol["ports"].items()},
            "native": native(name),
        })
    return rows

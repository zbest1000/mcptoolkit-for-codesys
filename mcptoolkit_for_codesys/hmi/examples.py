"""A worked example of the process diagram and of a faceplate by type.

`station()` gives a screen description, a function block and a program
that belong together: a tank with an inlet valve, two pumps of the type
FB_Pump and an outlet valve, drawn as a process diagram, and one faceplate
that serves both pumps. Build the function block and the program, call
the program from a task, then pass the description to codesys.hmi.build.
"""
from __future__ import annotations

from typing import Any

from . import tokens

PROGRAM = "PRG_Station"
BLOCK = "FB_Pump"

BLOCK_DECLARATION = """FUNCTION_BLOCK FB_Pump
VAR_INPUT
\txLevelLow : BOOL;          (* interlock: nothing to pump *)
\txOutletClosed : BOOL;      (* interlock: nowhere to pump to *)
\txAutoRun : BOOL;           (* the request of the automatic mode *)
\txStart : BOOL;             (* commands, written by the faceplate *)
\txStop : BOOL;
\txReset : BOOL;
\txTrip : BOOL;              (* set to try the fault *)
\tiMode : INT := 1;          (* 0 manual, 1 auto *)
END_VAR
VAR_OUTPUT
\txRun : BOOL;
\txFault : BOOL;
\txManual : BOOL;
\txBlocked : BOOL;
\trCurrent : REAL;
END_VAR
"""

BLOCK_IMPLEMENTATION = """xManual := iMode = 0;
xBlocked := xLevelLow OR xOutletClosed OR xFault;
IF xTrip THEN
\txFault := TRUE;
END_IF
IF xReset THEN
\txFault := FALSE;
\txTrip := FALSE;
\txReset := FALSE;
END_IF
IF xManual THEN
\tIF xStart AND NOT xBlocked THEN
\t\txRun := TRUE;
\tEND_IF
ELSE
\txRun := xAutoRun AND NOT xBlocked;
END_IF
IF xStop OR xBlocked THEN
\txRun := FALSE;
END_IF
xStart := FALSE;
xStop := FALSE;
IF xRun THEN
\trCurrent := 4.2;
ELSE
\trCurrent := 0.0;
END_IF
"""

PROGRAM_DECLARATION = """PROGRAM {name}
VAR
\tfbP101 : FB_Pump;
\tfbP102 : FB_Pump;
\trLevel : REAL := 55.0;
\trFlow : REAL;
\txValveInOpen : BOOL := TRUE;
\txValveOutOpen : BOOL := TRUE;
\txFlowing : BOOL;
\txRunning : BOOL;
\txFaulted : BOOL;
\txStart : BOOL;
\txStop : BOOL;
\txReset : BOOL;
\txAuto : BOOL;
END_VAR
"""

PROGRAM_IMPLEMENTATION = """IF xStart THEN
\txAuto := TRUE;
\txStart := FALSE;
END_IF
IF xStop THEN
\txAuto := FALSE;
\txStop := FALSE;
END_IF
fbP101(xLevelLow := rLevel < 10.0, xOutletClosed := NOT xValveOutOpen, xAutoRun := xAuto);
fbP102(xLevelLow := rLevel < 10.0, xOutletClosed := NOT xValveOutOpen,
\txAutoRun := xAuto AND rLevel > 80.0);
IF xReset THEN
\tfbP101.xReset := TRUE;
\tfbP102.xReset := TRUE;
\txReset := FALSE;
END_IF
xRunning := fbP101.xRun OR fbP102.xRun;
xFaulted := fbP101.xFault OR fbP102.xFault;
xFlowing := xRunning AND xValveOutOpen;
rFlow := BOOL_TO_REAL(fbP101.xRun) * 12.5 + BOOL_TO_REAL(fbP102.xRun) * 12.5;
IF NOT xValveOutOpen THEN
\trFlow := 0.0;
END_IF
"""


def code(program: str = PROGRAM) -> dict[str, Any]:
    """The function block and the program the example reads."""
    return {
        "function_block": {"name": BLOCK, "pou_type": "function_block", "language": "st",
                           "declaration": BLOCK_DECLARATION,
                           "implementation": BLOCK_IMPLEMENTATION},
        "program": {"name": program, "pou_type": "program", "language": "st",
                    "declaration": PROGRAM_DECLARATION.replace("{name}", program),
                    "implementation": PROGRAM_IMPLEMENTATION}}


def diagram(program: str = PROGRAM, faceplate: str | None = "Pump") -> dict[str, Any]:
    """The process widget: feed, inlet valve, tank with its level, two
    pumps side by side, a flow measurement and the outlet valve."""
    p = program + "."
    level = {"var": p + "rLevel", "unit": "%", "decimals": 1, "min": 0, "max": 100,
             "lo": 20, "hi": 80, "lolo": 10, "hihi": 90}

    def pump(key: str, tag: str, y: int) -> dict[str, Any]:
        inst = p + "fb" + key
        row = {"id": key, "symbol": "pump_centrifugal", "x": 120, "y": y, "size": 16,
               "tag": tag, "on": inst + ".xRun", "fault": inst + ".xFault",
               "manual": inst + ".xManual", "priority": 2}
        if faceplate:
            row["page"], row["instance"] = faceplate, inst
        return row
    return {
        "id": "pfd", "type": "process", "at": [1, 1, 6, 4], "title": "Tank station",
        "span": [200, 132],
        "items": [
            {"id": "IN", "symbol": "off_page_connector", "x": 12, "y": 10, "size": 12,
             "tag": "Feed"},
            {"id": "V101", "symbol": "valve", "x": 40, "y": 10, "size": 14, "tag": "V-101",
             "on": p + "xValveInOpen"},
            {"id": "T100", "symbol": "tank_vertical", "x": 80, "y": 36, "size": 44,
             "tag": "T-100", "level": level, "label": "left"},
            {"id": "LT100", "symbol": "instrument_field", "x": 112, "y": 14, "size": 14,
             "tag": "LT-100", "tap": "T100.right_high"},
            pump("P101", "P-101", 66), pump("P102", "P-102", 104),
            {"id": "J1", "symbol": "tee", "x": 100, "y": 66, "size": 6},
            {"id": "J2", "symbol": "tee", "x": 146, "y": 66, "size": 6},
            {"id": "FT101", "symbol": "instrument_field", "x": 160, "y": 44, "size": 14,
             "tag": "FT-101", "tap": [160, 66],
             "value": {"var": p + "rFlow", "unit": "m3/h", "decimals": 1}},
            {"id": "V102", "symbol": "valve", "x": 174, "y": 66, "size": 14, "tag": "V-102",
             "on": p + "xValveOutOpen"},
            {"id": "OUT", "symbol": "off_page_connector", "x": 192, "y": 66, "size": 12,
             "tag": "To line"},
        ],
        "pipes": [
            {"from": "IN.out", "to": "V101.in"},
            {"from": "V101.out", "to": "T100.top"},
            {"from": "T100.bottom", "to": "J1.a"},
            {"from": "J1.b", "to": "P101.in"},
            {"from": "J1.c", "to": "P102.in"},
            {"from": "P101.out", "to": "J2.a"},
            {"from": "P102.out", "to": "J2.c"},
            {"from": "J2.b", "to": "V102.in", "flow": p + "xFlowing"},
            {"from": "V102.out", "to": "OUT.in"},
        ]}


def faceplate(name: str = "Pump", block: str | None = BLOCK, tall: bool = True) -> dict[str, Any]:
    """The faceplate of a pump: what it does, why it cannot start, and its
    commands. With `block` it is one dialog for every instance. A dialog
    that is not `tall` has no room for the motor current and leaves it out."""
    face: dict[str, Any] = {"type": block} if block else {}
    rows = 6 if tall else 5
    top = rows - 2
    widgets = [
        {"id": "state", "type": "status", "at": [1, 1, 2, 2 if tall else top],
         "title": "State", "items": [
            {"label": "Running", "var": "inst.xRun", "on_text": "Yes", "off_text": "No"},
            {"label": "Fault", "var": "inst.xFault", "on_text": "Yes", "off_text": "No"}]},
        {"id": "why", "type": "interlocks", "at": [3, 1, 3, top], "summary": "Start",
         "items": [{"label": "Level low", "var": "inst.xLevelLow"},
                   {"label": "Outlet closed", "var": "inst.xOutletClosed"},
                   {"label": "Fault", "var": "inst.xFault"}]}]
    if tall:
        widgets.append({"id": "current", "type": "value", "at": [1, 3, 2, 2],
                        "label": "Current",
                        "value": {"var": "inst.rCurrent", "unit": "A", "decimals": 1}})
    widgets += [
        {"id": "mode", "type": "mode", "at": [1, top + 1, 2, 2], "var": "inst.iMode",
         "options": ["Manual", "Auto"], "values": [0, 1], "confirm": True},
        {"id": "cmd", "type": "buttons", "at": [3, top + 1, 3, 2], "items": [
            {"label": "Start", "var": "inst.xStart", "feedback": "inst.xRun"},
            {"label": "Stop", "var": "inst.xStop", "confirm": True, "feedback": "inst.xRun"},
            {"label": "Reset", "var": "inst.xReset", "feedback": "inst.xFault"}]}]
    return {"name": name, "title": "Pump", "usage": "dialog", "level": 4, "grid": [5, rows],
            "faceplate": face, "widgets": widgets}


def station(panel: Any = None, program: str = PROGRAM, typed: bool = True) -> dict[str, Any]:
    """{description, code, note}: the example for a panel."""
    p = program + "."
    size = tokens.panel(panel or "1280x800")
    name = size["name"]
    left_out = []
    tall = size["height"] >= 700 and not size["portrait"]
    if not tall:
        left_out.append("The motor current on the faceplate: the dialog has no room for it "
                        "on this panel.")
    description = {
        "name": "TankStation", "title": "Tank station", "panel": panel or name,
        "machine": {"states": [{"on": p + "xFaulted", "text": "Fault"},
                               {"on": p + "xRunning", "text": "Running"}],
                    "idle": "Stopped", "start": p + "xStart", "stop": p + "xStop",
                    "reset": p + "xReset"},
        "alarms": [
            {"id": 1, "tag": "P-101", "text": "P-101 motor fault", "priority": 2,
             "var": p + "fbP101.xFault", "page": "Process"},
            {"id": 2, "tag": "P-102", "text": "P-102 motor fault", "priority": 2,
             "var": p + "fbP102.xFault", "page": "Process"},
            {"id": 3, "tag": "T-100", "text": "T-100 level high", "priority": 3,
             "var": p + "rLevel", "kind": "upper", "limit": 90, "hysteresis": 2,
             "min_pending_time": "T#2S", "page": "Process"}],
        "pages": [
            # The machine commands are on the overview of a plant, so this
            # page gives their bar to the diagram.
            {"name": "Process", "title": "Process", "level": 2, "grid": [6, 4],
             "frame": {"commands": False}, "widgets": [diagram(program)]},
            faceplate("Pump", BLOCK if typed else None, tall)]}
    return {"description": description, "code": code(program), "left_out": left_out,
            "note": "Create the function block and the program with codesys.pou.create, "
                    "call the program from a task (codesys.task.add_call), then pass the "
                    "description to codesys.hmi.build. Touch a pump to open its faceplate: "
                    "one dialog serves both."}

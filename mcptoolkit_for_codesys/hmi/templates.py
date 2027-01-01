"""Ten page templates, each a function of the panel.

A template is not a fixed layout. It is a list of blocks in the order of
their weight, and a packer that gives each block the fewest grid cells it
needs on the panel at hand, row by row. A panel that has no room for a
block gets the page without it, and the result says which block was left
out: nothing is squeezed under the touch size or the text size to make it
fit. So one template serves a 480x272 panel, a 1920x1200 one and both
turned on their side.

The templates work on a model: what the plant has, as data. `DEMO` is a
tank with two pumps and two valves. `model_from_variables` proposes a model
from the variables a project declares, for `codesys.hmi.scaffold`.

The pages follow the display hierarchy of ISA-101: overview (level 1),
unit (2), equipment detail (3), and the support pages (4).
"""
from __future__ import annotations

import copy
import math
import re
from typing import Any, Callable

from . import components, layout, plan as _plan, screen as _screen, tokens
from .helper_st import Helper

NAMES = ("overview", "unit", "detail", "alarms", "alarm_history", "trends", "parameters",
         "service", "diagnostics", "user")
# The order of the pages in the navigation, the most used first.
NAV_ORDER = ("overview", "unit", "alarms", "trends", "detail", "parameters", "alarm_history",
             "service", "diagnostics", "user")

TITLES = {
    "overview": ("Overview", "Home", 1, "The plant at a glance: the stations on the product "
                 "path, the key values as analog indicators and the alarms."),
    "unit": ("Unit", "Unit", 2, "One unit: its equipment, its values, its setpoints and its "
             "commands."),
    "detail": ("Detail", "Detail", 3, "One piece of equipment: state, commands, interlocks "
               "and a trend."),
    "alarms": ("Alarms", "Alarms", 2, "The active alarms, with acknowledgement."),
    "alarm_history": ("Alarm history", "History", 3, "The alarms that were."),
    "trends": ("Trends", "Trends", 2, "The key values over time."),
    "parameters": ("Parameters", "Setup", 3, "The setpoints and parameters of the recipe."),
    "service": ("Service", "Service", 4, "Mode, bypass and service commands."),
    "diagnostics": ("Diagnostics", "Diag", 4, "Inputs and outputs, communication and task "
                    "times."),
    "user": ("User", "User", 4, "Log in, log out and change the password."),
}
PARENTS = {"unit": "overview", "detail": "unit", "alarm_history": "alarms"}
# A panel whose content area would be lower than this with a command bar
# gets the machine commands as widgets of the unit page instead.
LOW_CONTENT_PX = 240


def _page_name(name: str) -> str:
    return "".join(part.capitalize() for part in name.split("_"))


# ---------------------------------------------------------------------------
# The demo model
# ---------------------------------------------------------------------------

DEMO_PROGRAM = "PLC_PRG"


def demo(program: str = DEMO_PROGRAM) -> dict[str, Any]:
    """A tank with an inlet valve, two pumps and an outlet valve."""
    p = program + "."
    level = {"var": p + "rLevel", "label": "Level", "unit": "%", "decimals": 1, "min": 0,
             "max": 100, "lo": 20, "hi": 80, "lolo": 10, "hihi": 90}
    flow = {"var": p + "rFlow", "label": "Flow", "unit": "m3/h", "decimals": 1, "min": 0,
            "max": 50, "lo": 5, "hi": 40, "hihi": 45}
    pressure = {"var": p + "rPressure", "label": "Pressure", "unit": "bar", "decimals": 2,
                "min": 0, "max": 10, "lo": 1, "hi": 6, "hihi": 8}
    temp = {"var": p + "rTemp", "label": "Temperature", "unit": "\u00b0C", "decimals": 1,
            "min": 0, "max": 120, "hi": 80, "hihi": 95, "lo": 5}
    return {
        "name": "TankStation", "title": "Tank station",
        "machine": {
            "states": [{"on": p + "xFaulted", "text": "Fault"},
                       {"on": p + "xRunning", "text": "Running"}],
            "idle": "Stopped",
            "start": p + "xStart", "stop": p + "xStop", "reset": p + "xReset",
            "mode": {"var": p + "iMode", "options": ["Manual", "Auto"], "values": [0, 1]},
        },
        "analogs": [level, flow, pressure, temp],
        "setpoints": [
            {"value": {"var": p + "rLevelSp", "label": "Level setpoint", "unit": "%",
                       "decimals": 1, "min": 10, "max": 90}, "step": 1, "actual": level},
            {"value": {"var": p + "rFlowSp", "label": "Flow setpoint", "unit": "m3/h",
                       "decimals": 1, "min": 0, "max": 45}, "step": 0.5, "actual": flow},
            {"value": {"var": p + "iBatch", "label": "Batch size", "unit": "", "min": 1,
                       "max": 500}, "step": 1},
        ],
        "equipment": [
            {"name": "Inlet", "tag": "V-101", "symbol": "valve", "on": p + "xValveInOpen",
             "command": p + "xValveInCmd"},
            {"name": "Tank", "tag": "T-100", "symbol": "tank_vertical", "value": level},
            {"name": "Pump 1", "tag": "P-101", "symbol": "pump_centrifugal",
             "on": p + "xPump1Run", "fault": p + "xPump1Fault", "manual": p + "xPump1Man",
             "start": p + "xPump1Start", "stop": p + "xPump1Stop", "value": flow,
             "interlocks": [{"label": "Level low", "var": p + "xLevelLow"},
                            {"label": "Outlet closed", "var": p + "xValveOutOpen",
                             "invert": True},
                            {"label": "Motor fault", "var": p + "xPump1Fault"}]},
            {"name": "Pump 2", "tag": "P-102", "symbol": "pump_centrifugal",
             "on": p + "xPump2Run", "fault": p + "xPump2Fault", "manual": p + "xPump2Man",
             "start": p + "xPump2Start", "stop": p + "xPump2Stop"},
            {"name": "Outlet", "tag": "V-102", "symbol": "valve", "on": p + "xValveOutOpen",
             "command": p + "xValveOutCmd"},
        ],
        "detail": "Pump 1",
        "service": {"switches": [{"var": p + "xBypass", "label": "Level bypass"}],
                    "commands": [{"label": "Reset counters", "var": p + "xResetCounters",
                                  "feedback": p + "xCountersZero"}]},
        "diagnostics": {
            "signals": [{"label": "Fieldbus", "var": p + "xBusOk", "on_text": "OK",
                         "off_text": "Down"},
                        {"label": "I/O module", "var": p + "xIoOk", "on_text": "OK",
                         "off_text": "Down"},
                        {"label": "Door closed", "var": p + "xDoorClosed", "on_text": "Yes",
                         "off_text": "No"},
                        {"label": "Level switch high", "var": p + "xLevelHigh",
                         "on_text": "On", "off_text": "Off"},
                        {"label": "Level switch low", "var": p + "xLevelLow",
                         "on_text": "On", "off_text": "Off"},
                        {"label": "Pump 1 runs", "var": p + "xPump1Run", "on_text": "On",
                         "off_text": "Off"},
                        {"label": "Pump 2 runs", "var": p + "xPump2Run", "on_text": "On",
                         "off_text": "Off"}],
            "values": [{"var": p + "diCycle", "label": "Cycle time", "unit": "us",
                        "min": 0, "max": 20000},
                       {"var": p + "diHours", "label": "Hours run", "unit": "h"}]},
        "alarms": [
            {"id": 1, "tag": "T-100", "text": "T-100 level very high", "priority": 1,
             "var": p + "rLevel", "kind": "upper", "limit": 90, "min_pending_time": "T#1S",
             "page": "unit"},
            {"id": 2, "tag": "T-100", "text": "T-100 level high", "priority": 3,
             "var": p + "rLevel", "kind": "upper", "limit": 80, "min_pending_time": "T#1S",
             "page": "unit"},
            {"id": 3, "tag": "T-100", "text": "T-100 level very low", "priority": 2,
             "var": p + "rLevel", "kind": "lower", "limit": 10, "min_pending_time": "T#1S",
             "page": "unit"},
            {"id": 4, "tag": "P-101", "text": "P-101 motor fault", "priority": 2,
             "var": p + "xPump1Fault", "page": "detail"},
            {"id": 5, "tag": "P-102", "text": "P-102 motor fault", "priority": 2,
             "var": p + "xPump2Fault", "page": "unit"},
            {"id": 6, "tag": "NET-1", "text": "NET-1 fieldbus down", "priority": 4,
             "var": p + "xBusDown", "page": "diagnostics"},
        ],
    }


DEMO_DECLARATION = """PROGRAM {name}
VAR
\trLevel : REAL := 50.0;
\trFlow : REAL := 20.0;
\trPressure : REAL := 3.0;
\trTemp : REAL := 40.0;
\trLevelSp : REAL := 50.0;
\trFlowSp : REAL := 20.0;
\tiBatch : INT := 100;
\tiMode : INT;
\txStart, xStop, xReset : BOOL;
\txRunning, xFaulted : BOOL;
\txValveInOpen, xValveInCmd, xValveOutOpen, xValveOutCmd : BOOL;
\txPump1Run, xPump1Fault, xPump1Man, xPump1Start, xPump1Stop : BOOL;
\txPump2Run, xPump2Fault, xPump2Man, xPump2Start, xPump2Stop : BOOL;
\txLevelHigh, xLevelLow, xDoorClosed : BOOL;
\txBypass, xResetCounters, xCountersZero : BOOL;
\txBusOk : BOOL := TRUE;
\txIoOk : BOOL := TRUE;
\txBusDown : BOOL;
\tdiCycle : DINT := 2000;
\tdiHours : DINT;
END_VAR"""

DEMO_IMPLEMENTATION = """IF xStart AND NOT xFaulted THEN
\txRunning := TRUE;
END_IF
IF xStop OR xFaulted THEN
\txRunning := FALSE;
END_IF
xFaulted := (xPump1Fault OR xPump2Fault) AND NOT xReset;
IF xPump1Start THEN
\txPump1Run := TRUE;
END_IF
IF xPump1Stop OR xPump1Fault THEN
\txPump1Run := FALSE;
END_IF
IF xPump2Start THEN
\txPump2Run := TRUE;
END_IF
IF xPump2Stop OR xPump2Fault THEN
\txPump2Run := FALSE;
END_IF
xValveInOpen := xValveInCmd;
xValveOutOpen := xValveOutCmd;
xLevelHigh := rLevel >= 80.0;
xLevelLow := rLevel <= 20.0;
xBusDown := NOT xBusOk;"""


def demo_program(name: str = DEMO_PROGRAM) -> dict[str, str]:
    """The demo program the demo model reads: declaration and implementation."""
    return {"name": name, "declaration": DEMO_DECLARATION.replace("{name}", name),
            "implementation": DEMO_IMPLEMENTATION}


# ---------------------------------------------------------------------------
# The packer
# ---------------------------------------------------------------------------

class _Block:
    def __init__(self, widget: dict[str, Any], shape: float = 1.0, grow: bool = True,
                 tall: bool = True, max_cells: tuple[int, int] | None = None,
                 group: str | None = None, full: bool = False):
        self.widget = widget
        self.full = full              # takes a row of the page to itself
        self.group = group            # blocks of one group are there together or not at all
        self.shape = shape            # the width to height ratio it looks best at
        self.grow = grow              # takes spare columns
        self.tall = tall              # takes spare rows
        self.max_cells = max_cells
        self.at: list[int] | None = None


class _Packer:
    """Places blocks on the grid of one page of one panel."""

    def __init__(self, screen: dict[str, Any], page: dict[str, Any]):
        self.panel = tokens.panel(screen.get("panel") or _screen.DEFAULT_PANEL)
        self.palette = tokens.palette(screen.get("palette"))
        self.screen = screen
        parts = _screen.frame_parts(screen, page)
        self.nav, self.cmds = parts["navigation"], parts["commands"]
        cols, rows = layout.default_grid(self.panel)
        most = layout.largest_grid(self.panel, self.nav, self.cmds)
        if rows < 3:
            rows = max(rows, min(most[1], 4))
        if self.panel["portrait"] and cols < 4:
            cols = max(cols, min(most[0], 4))
        self.grid = (min(cols, most[0]), min(rows, most[1]))
        self.info = {p["name"]: {"usage": p.get("usage") or "page"} for p in screen["pages"]}
        self._memo: dict[tuple, bool] = {}

    def box(self, at: list[int]) -> dict[str, int]:
        return layout.tile(self.panel, at, list(self.grid), self.nav, self.cmds)

    def fits(self, widget: dict[str, Any], at: list[int]) -> bool:
        key = (widget["id"], tuple(at))
        if key not in self._memo:
            page = components.Page(self.panel, self.palette, Helper(), None, None,
                                   self.screen.get("alarms") or [], pages=self.info)
            page.widget = widget["id"]
            components.COMPILERS[widget["type"]](page, dict(widget), self.box(at))
            self._memo[key] = not page.problems
        return self._memo[key]

    def smallest(self, block: _Block, max_w: int, max_h: int) -> tuple[int, int] | None:
        """The span with the fewest cells the block fits into, nearest its
        shape among those."""
        best = None
        if block.max_cells:
            max_w, max_h = min(max_w, block.max_cells[0]), min(max_h, block.max_cells[1])
        for h in range(1, max_h + 1):
            for w in range(1, max_w + 1):
                if best is not None and w * h > best[0] * 1.5:
                    break
                if self.fits(block.widget, [1, 1, w, h]):
                    box = self.box([1, 1, w, h])
                    off = abs(math.log((box["width"] / float(box["height"])) / block.shape))
                    score = w * h * (1.0 + 0.35 * off)
                    if best is None or score < best[0]:
                        best = (score, w, h)
                    break
        return (best[1], best[2]) if best else None

    def pack(self, blocks: list[_Block]) -> tuple[list[dict[str, Any]], list[str]]:
        """(widgets with `at`, ids of the blocks that found no room)."""
        widgets, left_out = self._pack(blocks)
        groups = {b.group for b in blocks if b.group and b.widget["id"] in left_out}
        if groups:
            keep = [b for b in blocks if b.group not in groups]
            gone = [b.widget["id"] for b in blocks if b.group in groups]
            widgets, left_out = self._pack(keep)
            left_out = gone + left_out
        return widgets, left_out

    def _pack(self, blocks: list[_Block]) -> tuple[list[dict[str, Any]], list[str]]:
        cols, rows = self.grid
        shelves: list[dict[str, Any]] = []
        left_out: list[str] = []
        row = 1
        for block in blocks:
            placed = False
            # Into a shelf that has the columns and the height, else a new one.
            for shelf in shelves:
                if block.full or shelf.get("full"):
                    continue
                # A shelf may grow by the rows that are still free.
                for more in range(0, rows - row + 2):
                    span = self.smallest(block, cols - shelf["used"], shelf["height"] + more)
                    if span:
                        grown = max(0, span[1] - shelf["height"])
                        shelf["height"] += grown
                        row += grown
                        shelf["blocks"].append((block, span))
                        shelf["used"] += span[0]
                        placed = True
                        break
                if placed:
                    break
            if not placed and row <= rows:
                span = self.smallest(block, cols, rows - row + 1)
                if span and block.full:
                    span = None
                    for h in range(1, rows - row + 2):
                        if self.fits(block.widget, [1, 1, cols, h]):
                            span = (cols, h)
                            break
                if span:
                    shelves.append({"row": row, "height": span[1], "used": span[0],
                                    "blocks": [(block, span)], "full": block.full})
                    row += span[1]
                    placed = True
            if not placed:
                left_out.append(block.widget["id"])
        # Spare rows go to the shelves that hold a block that grows tall.
        spare = rows - sum(s["height"] for s in shelves)
        takers = [s for s in shelves if any(b.tall for b, _s in s["blocks"])]
        while spare > 0 and takers:
            for shelf in takers:
                if spare <= 0:
                    break
                shelf["height"] += 1
                spare -= 1
        at_row = 1
        widgets = []
        grows: set[str] = set()
        for shelf in shelves:
            spare_c = cols - shelf["used"]
            growers = [i for i, (b, _s) in enumerate(shelf["blocks"]) if b.grow] \
                or list(range(len(shelf["blocks"])))
            extra = [0] * len(shelf["blocks"])
            i = 0
            while spare_c > 0:
                extra[growers[i % len(growers)]] += 1
                spare_c -= 1
                i += 1
            col = 1
            # A row with a block that grows tall is even: every card in it
            # has the height of the row. A row without one stays as low as
            # its cards need, and the page keeps its room.
            any_tall = any(b.tall for b, _s in shelf["blocks"])
            even = shelf["height"] if any_tall else max(s[1] for _b, s in shelf["blocks"])
            for n, (block, span) in enumerate(shelf["blocks"]):
                w = span[0] + extra[n]
                h = even
                at = [col, at_row, w, h]
                # A larger box holds what a smaller one held. Where the
                # rounding of the grid says otherwise, keep the proven span.
                if not self.fits(block.widget, at):
                    at = [col, at_row, span[0], span[1]]
                    if not self.fits(block.widget, at):
                        left_out.append(block.widget["id"])
                        col += w
                        continue
                widgets.append(dict(block.widget, at=at))
                if any_tall:
                    grows.add(block.widget["id"])
                col += w
            at_row += shelf["height"]
        self._fill(widgets, grows)
        return widgets, left_out

    def _fill(self, widgets: list[dict[str, Any]], grows: set[str]) -> None:
        """Let each widget take the free cells beside it, and those under
        it when it is in a row that grows, so the page has no holes."""
        cols, rows = self.grid
        taken = {}
        for widget in widgets:
            for cell in layout.cells(widget["at"]):
                taken[cell] = widget["id"]
        changed = True
        while changed:
            changed = False
            for widget in widgets:
                c, r, w, h = widget["at"]
                below = [(x, r + h) for x in range(c, c + w)]
                right = [(c + w, y) for y in range(r, r + h)]
                for cells, at in ((below, [c, r, w, h + 1]), (right, [c, r, w + 1, h])):
                    if cells is below and widget["id"] not in grows:
                        continue
                    inside = all(x <= cols and y <= rows for x, y in cells)
                    if inside and not any(cell in taken for cell in cells) \
                            and self.fits(widget, at):
                        widget["at"] = at
                        for cell in cells:
                            taken[cell] = widget["id"]
                        changed = True
                        break


# ---------------------------------------------------------------------------
# The blocks of each template
# ---------------------------------------------------------------------------

def _station(item: dict[str, Any], pages: dict[str, str]) -> dict[str, Any]:
    out = {"name": item["name"]}
    for key in ("symbol", "on", "fault", "manual", "value"):
        if item.get(key):
            out[key] = item[key]
    if not item.get("on") and item.get("tag"):
        out["tag"] = item["tag"]
    return out


def _analog(ref: dict[str, Any], n: int, setpoint: Any = None) -> _Block:
    widget = {"id": "ai%d" % n, "type": "analog", "value": ref}
    if setpoint:
        widget["setpoint"] = setpoint
    return _Block(widget, shape=0.6, grow=False)


def _overview(model: dict[str, Any], pages: dict[str, str]) -> list[_Block]:
    blocks = []
    equipment = model.get("equipment") or []
    if len(equipment) >= 2:
        stations = [_station(item, pages) for item in equipment[:12]]
        if "unit" in pages:
            for station in stations:
                station["page"] = pages["unit"]
        blocks.append(_Block({"id": "line", "type": "line", "title": "Product path",
                              "stations": stations}, shape=4.0, tall=False, full=True))
    for n, ref in enumerate((model.get("analogs") or [])[:4]):
        blocks.append(_analog(ref, n + 1))
    blocks.append(_Block({"id": "alarms", "type": "alarms", "title": "Active alarms"},
                         shape=2.5))
    return blocks


def _unit(model: dict[str, Any], pages: dict[str, str]) -> list[_Block]:
    blocks = []
    equipment = model.get("equipment") or []
    detail = model.get("detail")
    in_frame = _screen.frame_parts(model["_screen"], model["_page"])["commands"]
    if not in_frame:
        # No command bar on this panel: the machine commands come first,
        # so that the machine can always be run from the unit page.
        blocks.extend(_machine_blocks(model))
    if len(equipment) >= 2:
        stations = [_station(item, pages) for item in equipment[:12]]
        if "detail" in pages:
            for station, item in zip(stations, equipment):
                if item["name"] == detail:
                    station["page"] = pages["detail"]
        blocks.append(_Block({"id": "line", "type": "line", "title": "Equipment",
                              "stations": stations}, shape=4.0, tall=False, full=in_frame))
    setpoints = model.get("setpoints") or []
    analogs = model.get("analogs") or []
    for n, ref in enumerate(analogs[:2]):
        match = [s["value"] for s in setpoints if s.get("actual") is ref]
        blocks.append(_analog(ref, n + 1, match[0] if match else None))
    for n, item in enumerate(equipment):
        if item.get("start") and item.get("stop"):
            blocks.append(_Block({"id": "cmd%d" % (n + 1), "type": "buttons",
                                  "title": item["name"], "items": [
                                      {"label": "Start", "var": item["start"],
                                       "feedback": item.get("on")},
                                      dict({"label": "Stop", "var": item["stop"],
                                            "confirm": True,
                                            "question": "Stop %s?" % item["name"]},
                                           **_stopped(item))]},
                                 shape=2.5, tall=False, group="commands"))
    for n, sp in enumerate(setpoints[:2]):
        # The keypad only: a unit page keeps to about ten commands.
        blocks.append(_Block(dict({"id": "sp%d" % (n + 1), "type": "setpoint"},
                                  **{k: v for k, v in sp.items() if k != "step"}),
                             shape=3.0, tall=False))
    return blocks


def _machine_blocks(model: dict[str, Any]) -> list[_Block]:
    """The machine commands as widgets, for a panel whose command bar has
    no room for them."""
    machine = model.get("machine") or {}
    confirm = machine.get("confirm")

    def asked(key: str) -> bool:
        return key in confirm if confirm is not None else key in ("stop", "mode")

    items = []
    for key, label in (("start", "Start"), ("stop", "Stop"), ("reset", "Reset")):
        if machine.get(key):
            item = {"label": label, "var": machine[key]}
            if asked(key):
                item["confirm"] = True
                item["question"] = "%s the machine?" % label
            items.append(item)
    out = []
    if items:
        out.append(_Block({"id": "machine", "type": "buttons", "title": "Machine",
                           "items": items}, shape=3.0, tall=False))
    if machine.get("mode"):
        mode = machine["mode"]
        widget = {"id": "machine_mode", "type": "mode", "title": "Mode", "var": mode["var"],
                  "options": mode["options"], "confirm": asked("mode")}
        if mode.get("values"):
            widget["values"] = mode["values"]
        out.append(_Block(widget, shape=3.0, tall=False))
    return out


def _detail_item(model: dict[str, Any]) -> dict[str, Any] | None:
    equipment = model.get("equipment") or []
    for item in equipment:
        if item["name"] == model.get("detail"):
            return item
    for item in equipment:
        if item.get("start"):
            return item
    return equipment[0] if equipment else None


def _detail(model: dict[str, Any], pages: dict[str, str]) -> list[_Block]:
    item = _detail_item(model)
    if item is None:
        return [_Block({"id": "note", "type": "text", "title": "Detail",
                        "text": "The model names no equipment."})]
    blocks = []
    rows = []
    if item.get("on"):
        rows.append({"label": "State", "var": item["on"], "on_text": "Running",
                     "off_text": "Stopped"})
    if item.get("manual"):
        rows.append({"label": "Operation", "var": item["manual"], "on_text": "Manual",
                     "off_text": "Auto"})
    if item.get("fault"):
        rows.append({"label": "Fault", "var": item["fault"], "on_text": "Yes",
                     "off_text": "No"})
    if rows:
        blocks.append(_Block({"id": "state", "type": "status", "title": item["name"],
                              "items": rows}, shape=1.6, tall=False))
    if item.get("start") and item.get("stop"):
        blocks.append(_Block({"id": "cmd", "type": "buttons", "title": "Commands", "items": [
            {"label": "Start", "var": item["start"], "feedback": item.get("on")},
            dict({"label": "Stop", "var": item["stop"], "confirm": True,
                  "question": "Stop %s?" % item["name"]}, **_stopped(item))]},
            shape=2.5, tall=False))
    elif item.get("command"):
        blocks.append(_Block({"id": "cmd", "type": "switch", "title": item["name"],
                              "var": item["command"]}, shape=2.5, tall=False))
    if item.get("interlocks"):
        blocks.append(_Block({"id": "locks", "type": "interlocks",
                              "title": "Interlocks: why it does not start",
                              "items": item["interlocks"]}, shape=1.6, tall=False))
    if item.get("value"):
        blocks.append(_Block({"id": "value", "type": "value", "value": item["value"]},
                             shape=1.6, grow=False, tall=False))
        blocks.append(_Block({"id": "trend", "type": "trend", "title": "Last minutes",
                              "recording": "Trend_Detail", "seconds": 600,
                              "series": [{"value": item["value"]}]}, shape=2.2, full=True))
    return blocks


def _alarms(model: dict[str, Any], pages: dict[str, str]) -> list[_Block]:
    blocks = [_Block({"id": "alarms", "type": "alarms", "title": "Active alarms"}, shape=2.0)]
    return blocks


def _alarm_history(model: dict[str, Any], pages: dict[str, str]) -> list[_Block]:
    return [_Block({"id": "history", "type": "alarms", "title": "Alarm history",
                    "history": True}, shape=2.0)]


def _stopped(item: dict[str, Any]) -> dict[str, str]:
    """The feedback of a Stop button: the equipment no longer runs."""
    return {"feedback": "NOT %s" % item["on"]} if item.get("on") else {}


def _trends(model: dict[str, Any], pages: dict[str, str]) -> list[_Block]:
    analogs = model.get("analogs") or []
    blocks = []
    # One unit on one trend: two values of different units share no scale.
    groups: list[list[dict[str, Any]]] = []
    for row in analogs[:4]:
        for group in groups:
            if len(group) < 2 and (group[0].get("unit") or "") == (row.get("unit") or ""):
                group.append(row)
                break
        else:
            groups.append([row])
    for n, group in enumerate(groups, 1):
        title = " and ".join(r.get("label") or r["var"] for r in group)
        if group[0].get("unit"):
            title += ", " + group[0]["unit"]
        blocks.append(_Block({"id": "trend%d" % n, "type": "trend", "title": title,
                              "recording": "Trend_%d" % n,
                              "series": [{"value": r} for r in group]}, shape=2.4))
    if not blocks:
        blocks.append(_Block({"id": "note", "type": "text", "title": "Trends",
                              "text": "The model names no analog value."}))
    return blocks


def _parameters(model: dict[str, Any], pages: dict[str, str]) -> list[_Block]:
    blocks = []
    for n, sp in enumerate((model.get("setpoints") or [])[:12]):
        blocks.append(_Block(dict({"id": "sp%d" % (n + 1), "type": "setpoint"}, **sp),
                             shape=3.0, tall=False))
    if not blocks:
        blocks.append(_Block({"id": "note", "type": "text", "title": "Parameters",
                              "text": "The model names no setpoint."}))
    return blocks


def _service(model: dict[str, Any], pages: dict[str, str]) -> list[_Block]:
    service = model.get("service") or {}
    blocks = []
    for n, row in enumerate(service.get("switches") or []):
        blocks.append(_Block({"id": "sw%d" % (n + 1), "type": "switch", "title": row["label"],
                              "var": row["var"], "confirm": True}, shape=3.0, tall=False))
    if service.get("commands"):
        blocks.append(_Block({"id": "cmd", "type": "buttons", "title": "Service",
                              "items": service["commands"]}, shape=3.0, tall=False))
    for n, item in enumerate(model.get("equipment") or []):
        if item.get("manual"):
            blocks.append(_Block({"id": "man%d" % (n + 1), "type": "status",
                                  "title": item["name"], "items": [
                                      {"label": "Operation", "var": item["manual"],
                                       "on_text": "Manual", "off_text": "Auto"}]},
                                 shape=3.0, tall=False))
    if not blocks:
        blocks.append(_Block({"id": "note", "type": "text", "title": "Service",
                              "text": "The model names no service function."}))
    return blocks


def _diagnostics(model: dict[str, Any], pages: dict[str, str]) -> list[_Block]:
    diag = model.get("diagnostics") or {}
    blocks = []
    signals = diag.get("signals") or []
    for n in range(0, len(signals), 4):
        blocks.append(_Block({"id": "io%d" % (n // 4 + 1), "type": "status",
                              "title": "Signals" if n == 0 else "Signals, continued",
                              "items": signals[n:n + 4]}, shape=1.6, tall=False))
    for n, ref in enumerate(diag.get("values") or []):
        blocks.append(_Block({"id": "v%d" % (n + 1), "type": "value", "value": ref},
                             shape=1.6, tall=False))
    if not blocks:
        blocks.append(_Block({"id": "note", "type": "text", "title": "Diagnostics",
                              "text": "The model names no signal."}))
    return blocks


def _user(model: dict[str, Any], pages: dict[str, str]) -> list[_Block]:
    return [
        _Block({"id": "session", "type": "buttons", "title": "User", "items": [
            {"label": "Log in", "user": "login"}, {"label": "Log out", "user": "logout"}]},
            shape=3.0, tall=False),
        _Block({"id": "password", "type": "buttons", "title": "Password", "items": [
            {"label": "Change", "user": "change_password"}]}, shape=3.0, tall=False),
        _Block({"id": "note", "type": "text", "title": "Access",
                "text": "The user groups and their rights are set in the user management "
                        "of the project."}, shape=3.0, tall=False),
    ]


_BLOCKS: dict[str, Callable[[dict[str, Any], dict[str, str]], list[_Block]]] = {
    "overview": _overview, "unit": _unit, "detail": _detail, "alarms": _alarms,
    "alarm_history": _alarm_history, "trends": _trends, "parameters": _parameters,
    "service": _service, "diagnostics": _diagnostics, "user": _user,
}


# ---------------------------------------------------------------------------
# Descriptions
# ---------------------------------------------------------------------------

def _problem_if_unknown(names: list[str]) -> None:
    unknown = [n for n in names if n not in NAMES]
    if unknown:
        raise ValueError("There is no template %s. The templates are: %s."
                         % (", ".join(repr(n) for n in unknown), ", ".join(NAMES)))


def describe(names: Any = None, panel: Any = None, model: dict[str, Any] | None = None,
             palette: Any = None) -> dict[str, Any]:
    """{description, left_out}: the screen description of one template or
    of several as one HMI, for a panel. `names` is a template name, a list
    of them, or None for all ten. `left_out` names the blocks the panel had
    no room for, by page."""
    if names is None or names == "all":
        names = list(NAV_ORDER)
    elif isinstance(names, str):
        names = [names]
    names = list(names)
    _problem_if_unknown(names)
    model = copy.deepcopy(model) if model is not None else demo()
    panel_row = tokens.panel(panel or _screen.DEFAULT_PANEL)
    pages_by = {name: _page_name(name) for name in names}
    start = "overview" if "overview" in names else names[0]
    screen: dict[str, Any] = {"name": model.get("name") or "HMI", "panel": panel_row["name"]}
    if model.get("title"):
        screen["title"] = model["title"]
    if palette is not None:
        screen["palette"] = palette
    screen["start"] = pages_by[start]
    if model.get("machine"):
        screen["machine"] = copy.deepcopy(model["machine"])
    pages = []
    for name in names:
        title, nav, level, _what = TITLES[name]
        page: dict[str, Any] = {"name": pages_by[name], "title": title, "nav": nav,
                                "level": level}
        parent = PARENTS.get(name)
        while parent and parent not in names:
            parent = PARENTS.get(parent)
        if parent:
            page["parent"] = pages_by[parent]
        elif name != start and level > 2:
            page["parent"] = pages_by[start]
        # Every page is in the navigation; where the bar is short the Menu
        # page lists them.
        page["in_navigation"] = True
        pages.append(page)
    screen["pages"] = pages
    alarms = []
    for alarm in model.get("alarms") or []:
        row = dict(alarm)
        if row.get("page") in pages_by:
            row["page"] = pages_by[row["page"]]
        else:
            row.pop("page", None)
        alarms.append(row)
    if alarms:
        screen["alarms"] = alarms
    # A command bar that cannot hold the machine commands is turned off on
    # every page, and the commands become widgets of the unit page.
    if _screen.machine_commands(screen):
        nav = len(_screen.navigation_pages(screen)) > 1
        room = layout.regions(panel_row, nav, True)["content"]["height"]
        if not _plan.command_bar_fits(screen) or room < LOW_CONTENT_PX:
            for page in pages:
                page["frame"] = {"commands": False}
    left_out: dict[str, list[str]] = {}
    grid = None
    for name, page in zip(names, pages):
        packer = _Packer(screen, page)
        if grid is None:
            grid = packer.grid
        packer.grid = grid                  # one grid for every page of the HMI
        page["grid"] = list(grid)
        model["_screen"], model["_page"] = screen, page
        blocks = _BLOCKS[name](model, pages_by)
        widgets, out = packer.pack(blocks)
        page["widgets"] = widgets
        if out:
            left_out[page["name"]] = out
    model.pop("_screen", None)
    model.pop("_page", None)
    # A link to a page that is not there, or to a widget that was left out.
    for page in pages:
        for widget in page["widgets"]:
            for station in widget.get("stations") or []:
                if station.get("page") and station["page"] not in pages_by.values():
                    station.pop("page")
    return {"description": screen, "left_out": left_out}


def catalogue() -> list[dict[str, Any]]:
    return [{"name": name, "title": TITLES[name][0], "level": TITLES[name][2],
             "what": TITLES[name][3]} for name in NAMES]


# ---------------------------------------------------------------------------
# A model from the variables of a project
# ---------------------------------------------------------------------------

_NUMBERS = ("REAL", "LREAL", "INT", "DINT", "SINT", "LINT", "UINT", "UDINT", "USINT", "ULINT",
            "WORD", "DWORD", "BYTE")
_WORDS = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")
_PREFIX = re.compile(r"^(?:[a-z]{1,3}(?=[A-Z])|[a-z]_|g_|G_)")


def _label(name: str) -> str:
    bare = _PREFIX.sub("", name.split(".")[-1])
    words = _WORDS.findall(bare.replace("_", " "))
    text = " ".join(words) if words else bare
    return text[:1].upper() + text[1:].lower() if text else name


def _has(name: str, *needles: str) -> bool:
    low = name.lower()
    return any(n in low for n in needles)


def model_from_variables(table: dict[str, Any], title: str | None = None) -> dict[str, Any]:
    """{model, guesses, not_used}: a model for the templates from what the
    project declares. `table` maps an object name to the list
    `codesys.pou.list_variables` gives for it. Every choice is a guess from
    a name and a type, and `guesses` says which rule placed each variable,
    so the person can correct the description before anything is built."""
    analogs: list[dict[str, Any]] = []
    setpoints: list[dict[str, Any]] = []
    signals: list[dict[str, Any]] = []
    values: list[dict[str, Any]] = []
    alarms: list[dict[str, Any]] = []
    equipment: dict[str, dict[str, Any]] = {}
    machine: dict[str, Any] = {}
    states: list[dict[str, Any]] = []
    guesses: list[dict[str, str]] = []
    not_used: list[dict[str, str]] = []

    def guess(path: str, placed: str, why: str) -> None:
        guesses.append({"variable": path, "as": placed, "because": why})

    def unit_of(name: str) -> str:
        for needles, unit in ((("level", "percent", "pct"), "%"), (("temp",), "\u00b0C"),
                              (("press",), "bar"), (("flow",), "m3/h"),
                              (("speed", "rpm"), "rpm"), (("current",), "A"),
                              (("volt",), "V"), (("power",), "kW"), (("freq",), "Hz")):
            if _has(name, *needles):
                return unit
        return ""

    def member(name: str) -> tuple[str, str] | None:
        """('Pump 1', 'run') for xPump1Run."""
        bare = _PREFIX.sub("", name)
        m = re.match(r"^([A-Z][a-z]+\d*)(?:_)?([A-Z][A-Za-z]*)$", bare)
        if not m:
            return None
        key = re.sub(r"(\D)(\d)", r"\1 \2", m.group(1))
        return key, m.group(2).lower()

    for obj in sorted(table):
        rows = table[obj]
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict) or not row.get("name"):
                continue
            name, kind = str(row["name"]), str(row.get("type") or "").upper()
            section = str(row.get("section") or "VAR").upper()
            path = "%s.%s" % (obj, name)
            if "CONSTANT" in section or "TEMP" in section or section == "VAR_INST":
                not_used.append({"variable": path, "because": "It is declared in %s." % section})
                continue
            writable = section not in ("VAR_OUTPUT", "VAR_IN_OUT") \
                and not str(row.get("address") or "").upper().startswith("%I")
            if kind == "BOOL":
                low = name.lower()
                part = member(name)
                if _has(low, "estop", "emergency", "notaus", "e_stop"):
                    not_used.append({"variable": path, "because": "It looks like an emergency "
                                     "stop, which is hardware and never on a screen."})
                elif low in ("xstart", "start", "bstart"):
                    machine["start"] = path
                    guess(path, "machine.start", "A BOOL named start.")
                elif low in ("xstop", "stop", "bstop"):
                    machine["stop"] = path
                    guess(path, "machine.stop", "A BOOL named stop.")
                elif low in ("xreset", "reset", "breset", "xack", "xquit"):
                    machine["reset"] = path
                    guess(path, "machine.reset", "A BOOL named reset.")
                elif low in ("xrunning", "running", "brunning", "xrun"):
                    states.append({"on": path, "text": "Running"})
                    guess(path, "machine.states", "A BOOL named running.")
                elif low in ("xfaulted", "xfault", "fault", "xerror", "berror"):
                    states.insert(0, {"on": path, "text": "Fault"})
                    guess(path, "machine.states", "A BOOL named fault.")
                elif part and part[1] in ("run", "running", "on", "open", "fault", "error",
                                          "man", "manual", "start", "stop", "cmd"):
                    item = equipment.setdefault(part[0], {"name": part[0]})
                    key = {"run": "on", "running": "on", "on": "on", "open": "on",
                           "fault": "fault", "error": "fault", "man": "manual",
                           "manual": "manual", "start": "start", "stop": "stop",
                           "cmd": "command"}[part[1]]
                    item[key] = path
                    guess(path, "equipment %s, %s" % (part[0], key),
                          "The name is an equipment name and %s." % part[1])
                    if key == "fault":
                        alarms.append({"text": "%s fault" % part[0], "priority": 2, "var": path})
                        guess(path, "alarm, priority 2", "A fault of a piece of equipment.")
                elif _has(low, "alarm", "fault", "error", "trip"):
                    alarms.append({"text": _label(name), "priority": 3, "var": path})
                    guess(path, "alarm, priority 3", "A BOOL with alarm, fault, error or trip "
                          "in its name.")
                else:
                    signals.append({"label": _label(name), "var": path})
                    guess(path, "diagnostics signal", "A BOOL with no other reading.")
            elif kind in _NUMBERS:
                low = name.lower()
                ref: dict[str, Any] = {"var": path, "label": _label(name), "unit": unit_of(name)}
                if kind in ("REAL", "LREAL"):
                    ref["decimals"] = 1
                if low.endswith(("mode",)) and kind not in ("REAL", "LREAL") and writable:
                    machine["mode"] = {"var": path, "options": ["Manual", "Auto"],
                                       "values": [0, 1]}
                    guess(path, "machine.mode", "A whole number named mode. The values 0 "
                          "and 1 are a guess.")
                elif writable and (_has(low, "setpoint", "preset", "param", "target", "limit")
                                   or re.search(r"(?:sp|set)$", low)):
                    setpoints.append({"value": ref})
                    guess(path, "setpoint", "A number with setpoint, sp, set, preset, target, "
                          "limit or param in its name.")
                elif kind in ("REAL", "LREAL"):
                    analogs.append(ref)
                    guess(path, "analog value", "A REAL. Its range is not known: give min, "
                          "max, lo and hi.")
                else:
                    values.append(ref)
                    guess(path, "diagnostics value", "A whole number with no other reading.")
            else:
                not_used.append({"variable": path, "because": "The type %s has no widget of "
                                 "its own." % (kind or "is not known")})
    # A setpoint whose name matches an analog value shows that value as actual.
    for sp in setpoints:
        base = re.sub(r"(?i)(setpoint|sp|set|target)$", "", sp["value"]["var"])
        for ref in analogs:
            if ref["var"].lower() == base.lower():
                sp["actual"] = ref
    for ref in analogs:
        ref.setdefault("min", 0)
        ref.setdefault("max", 100)
    model: dict[str, Any] = {"name": "HMI", "title": title or "Plant"}
    if states:
        machine["states"] = states[:6]
        machine["idle"] = "Stopped"
    if machine:
        model["machine"] = machine
    model["analogs"] = analogs
    model["setpoints"] = setpoints
    items = [item for item in equipment.values() if item.get("on") or item.get("start")]
    for item in items:
        item.setdefault("symbol", "pump_centrifugal" if _has(item["name"], "pump")
                        else "valve" if _has(item["name"], "valve")
                        else "motor" if _has(item["name"], "motor", "conveyor", "drive")
                        else "fan" if _has(item["name"], "fan") else "motor")
    model["equipment"] = items
    if items:
        model["detail"] = items[0]["name"]
    model["diagnostics"] = {"signals": signals[:16], "values": values[:4]}
    for n, alarm in enumerate(alarms):
        alarm["id"] = n + 1
    model["alarms"] = alarms
    return {"model": model, "guesses": guesses, "not_used": not_used}

"""The design check: what on a screen departs from ISA-101 practice.

It runs on two things. `check_elements` takes the elements of one
visualization, as `codesys.visu.elements` reads them back or as they are
about to be written, so it also judges a page somebody drew by hand in
CODESYS. `check_screen` takes a screen description (see `screen.py`) and
looks at what only a description knows: the levels, the navigation, the
alarms, the commands and the process diagram.

Every rule has an id that does not change (`RULES`), so a finding can be
waived by id with a reason: `waive: [{"rule": "C3", "reason": "customer
standard"}]`. A waiver without a reason is not taken. Waived findings are
reported apart, never dropped. Rules that could not look at the input say
so under `not_run`: nothing is passed over silently.

The process diagram rules (P1 to P12) follow the plausibility checks of
johannesPettersson80/codesys-mcp-toolkit (MIT licence); the code is ours.
"""
from __future__ import annotations

import difflib
import math
import re
from typing import Any, Iterable

from . import layout, screen as _screen, symbols, text as _text, tokens

ERROR, WARNING, INFO = "error", "warning", "info"
_WEIGHT = {ERROR: 10, WARNING: 3, INFO: 1}

# id -> (area, what the rule asks for)
RULES: dict[str, tuple[str, str]] = {
    "S1": ("description", "The screen description fits its schema."),
    "W1": ("description", "A waiver names a rule that exists and gives a reason."),
    "C1": ("colour", "No fill is green: a state is not shown by colour."),
    "C2": ("colour", "Red, orange, yellow and magenta fills belong to an alarm."),
    "C3": ("colour", "A page has at most six fill colours."),
    "C4": ("colour", "An alarm colour is used for alarms only, also on text and lines."),
    "C5": ("colour", "Every alarm priority has its own colour and its own shape."),
    "C6": ("colour", "Two states of an element differ by more than colour."),
    "C7": ("colour", "No gradient, shadow or 3D look."),
    "L1": ("legibility", "Text is 10 pt (14 px) or more."),
    "L2": ("legibility", "Text has a contrast of 4.5 to 1 against what is behind it."),
    "L3": ("legibility", "A graphic has a contrast of 3 to 1 against what is behind it."),
    "L4": ("legibility", "A value has a unit, at most 3 decimals, and the same decimals "
                         "everywhere."),
    "L5": ("legibility", "Text fits its element."),
    "L6": ("legibility", "Text is in mixed case, not in capitals."),
    "T1": ("touch", "An operated element is 48 by 48 px or more, never under 40."),
    "T2": ("touch", "Operated elements are 8 px or more apart."),
    "T3": ("layout", "Edges that almost line up do line up."),
    "T4": ("layout", "Elements do not overlap by accident, and nothing filled lies over a "
                     "text."),
    "T5": ("layout", "Elements sit on the grid."),
    "T6": ("layout", "Everything is inside the canvas and outside the frame."),
    "T7": ("layout", "A page has at most about 20 live values and 10 commands."),
    "N1": ("navigation", "Every page is reachable from the start page and has a way back."),
    "N2": ("navigation", "Every page is at most three steps from the start page."),
    "N3": ("navigation", "The frame is the same on every page."),
    "N4": ("navigation", "Every page shows the alarm banner."),
    "N5": ("navigation", "A navigation target exists."),
    "A1": ("alarms", "An alarm is shown by colour, shape and text, not by colour alone."),
    "A2": ("alarms", "An alarm text names the equipment tag."),
    "A3": ("alarms", "A limit alarm has a hysteresis or a minimum pending time."),
    "A4": ("alarms", "Nothing blinks or moves except an unacknowledged alarm."),
    "A5": ("commands", "A command that stops, changes mode or bypasses is confirmed; a "
                       "routine command is not."),
    "A6": ("commands", "Start and stop are two buttons, not one that changes its text."),
    "A7": ("commands", "No emergency stop on a screen."),
    "A8": ("commands", "An operated element has a visible result."),
    "B1": ("bindings", "A placeholder has a text variable and a text variable a placeholder."),
    "B2": ("bindings", "A bound or operated element has a name."),
    "B3": ("bindings", "Every bound variable exists and its type fits how it is shown."),
    "B4": ("bindings", "A written variable can be written."),
    "P1": ("process", "Equipment is connected to a pipe."),
    "P2": ("process", "What has a pipe in has a pipe out."),
    "P3": ("process", "A vessel has a feed and an outlet."),
    "P4": ("process", "A junction joins two pipes or more."),
    "P5": ("process", "A pipe ends at equipment or at the edge of the diagram."),
    "P6": ("process", "A pipe does not run through equipment it is not connected to."),
    "P7": ("process", "An instrument is not drawn inside a vessel."),
    "P8": ("process", "A text does not lie across a pipe."),
    "P9": ("process", "An agitator sits on a vessel."),
    "P10": ("process", "A motor shaft ends at what it drives."),
    "P11": ("process", "A heat exchanger has both circuits connected."),
    "P12": ("process", "Passive equipment has no run state."),
    "G1": ("greyscale", "Two states of an element can be told apart without colour."),
}

LEGACY_RULES = ("C1", "C2", "C3", "L1", "L2", "T1", "T3", "B1", "B2")

_FILLED = ("Rectangle", "RoundedRectangle", "Ellipse", "Polygon", "Pie")
_LINES = ("Line", "Polyline", "BezierCurve")
_INPUTS = ("Slider", "Scrollbar", "Checkbox", "SpinBox", "TextField", "InvisibleInput")
# Elements the style draws as a picture of a real lamp or switch.
_PICTURED = ("Lamp", "DipSwitch", "PowerSwitch", "PushSwitch", "PushSwitchLed",
             "RockerSwitch", "RotarySwitch", "Meter", "Meter180", "Meter90")
_BINDINGS = ("text_variable", "variable", "alarm_variable", "invisible_variable",
             "toggle_variable", "tap_variable", "switch_variable")

_TAG = re.compile(r"\b[A-Z]{1,5}[- ]?\d{2,5}[A-Z]?\b")
_ESTOP = re.compile(r"e[-_ ]?stop|emergency|not[-_ ]?aus|not[-_ ]?halt|arr[eê]t d'urgence", re.I)
_CONSEQUENT = re.compile(r"\b(stop|halt|abort|bypass|override|overrid|discard|delete|"
                         r"shut ?down|trip|manual|auto|mode|purge|drain|dump|force|"
                         r"disable|unlock|empty|erase)\b", re.I)
# How the name of a BOOL reads: as an alarm, or as a state of equipment.
_ALARM_WORDS = {"alarm", "alm", "fault", "flt", "error", "err", "trip", "tripped", "fail",
                "failed", "failure", "warn", "warning", "hi", "hihi", "lo", "lolo", "high",
                "low", "limit", "overload", "alert", "alarms", "sel", "prio", "priority"}
_STATE_WORDS = {"run", "running", "runs", "on", "open", "opened", "close", "closed", "start",
                "started", "active", "enable", "enabled", "auto", "manual", "ready", "busy",
                "fb", "feedback", "state", "status", "stopped", "off"}


def _name_words(path: str) -> set[str]:
    leaf = str(path).split(".")[-1]
    return {w.lower() for w in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+", leaf)}


def reads_as_alarm(expression: Any, alarm_vars: set[str] | None = None) -> bool:
    """False when the expression an alarm colour is bound to is plainly a
    state of equipment (xPump1Run, xValveOpen) and no alarm. True for a
    variable an alarm of the description watches, for a name that reads as
    an alarm, and for a name that says neither."""
    names = _vars_in(expression)
    if alarm_vars and any(n.lower() in alarm_vars for n in names):
        return True
    state = False
    for name in names:
        words = _name_words(name)
        if words & _ALARM_WORDS:
            return True
        # The first letter of xRun is its type, not a word.
        if words & _STATE_WORDS:
            state = True
    return not state


def _alarm_vars(alarms: Any) -> set[str] | None:
    """The variables the alarms of a list watch, in small letters."""
    if not alarms:
        return None
    out: set[str] = set()
    for alarm in alarms:
        if isinstance(alarm, dict):
            for key in ("var", "expression", "condition"):
                out.update(n.lower() for n in _vars_in(alarm.get(key)))
    return out


def _action_kind(action: Any) -> str | None:
    """The kind of an action as it was given ({kind: ...}) or as it is
    read back ([event, kind])."""
    if isinstance(action, dict):
        return action.get("kind")
    if isinstance(action, (list, tuple)) and len(action) == 2:
        return str(action[1]).strip().rstrip("_")
    return None


_ROUTINE = re.compile(r"^\s*(ack|acknowledge|ok|next|back|home|up|menu|details?|show|"
                      r"open page|close)\b", re.I)
_START = re.compile(r"\b(start|run|on|open)\b", re.I)
_STOP = re.compile(r"\b(stop|off|close|halt)\b", re.I)
_GRADIENT = re.compile(r"gradient|shadow|3d|bevel|glow", re.I)
_BLINK = re.compile(r"blink|flash", re.I)


# ---------------------------------------------------------------------------
# The run: findings, waivers, score
# ---------------------------------------------------------------------------

class _Run:
    def __init__(self) -> None:
        self.findings: list[dict[str, Any]] = []
        self.not_run: dict[str, str] = {}
        self.ran: set[str] = set()

    def add(self, rule: str, severity: str, message: str, fix: str, page: str | None = None,
            element: Any = None, widget: str | None = None, legacy: str | None = None) -> None:
        row: dict[str, Any] = {"rule": rule, "severity": severity}
        if page:
            row["page"] = page
        if element is not None:
            row["element"] = element
        if widget:
            row["widget"] = widget
        row["message"] = message
        row["fix"] = fix
        if legacy:
            row["_legacy"] = legacy
        self.findings.append(row)

    def skipped(self, rule: str, why: str) -> None:
        if rule not in self.ran:
            self.not_run.setdefault(rule, why)

    def did(self, *rules: str) -> None:
        self.ran.update(rules)
        for rule in rules:
            self.not_run.pop(rule, None)


def _waivers(run: _Run, lists: Iterable[tuple[str | None, Any]]) -> list[dict[str, Any]]:
    out = []
    for page, waive in lists:
        for row in waive or []:
            if not isinstance(row, dict):
                run.add("W1", ERROR, "A waiver is {rule, reason}, got %r." % (row,),
                        "Write it as {\"rule\": \"C3\", \"reason\": \"why\"}.", page)
                continue
            rule, reason = row.get("rule"), str(row.get("reason") or "").strip()
            if rule not in RULES or rule in ("S1", "W1"):
                run.add("W1", ERROR, "The waiver names the rule %r, which does not exist or "
                        "cannot be waived." % (rule,),
                        "Use a rule id of the check, such as C3 or T5.", page)
                continue
            if len(reason) < 3:
                run.add("W1", ERROR, "The waiver of %s gives no reason, so it is not taken."
                        % rule, "Say why the rule does not apply here.", page)
                continue
            out.append({"rule": rule, "reason": reason, "page": row.get("page") or page,
                        "widget": row.get("widget"), "element": row.get("element"), "used": 0})
    return out


def _result(run: _Run, waivers: list[dict[str, Any]], legacy: bool = False) -> dict[str, Any]:
    kept, waived = [], []
    for row in run.findings:
        hit = None
        for waiver in waivers:
            if waiver["rule"] != row["rule"]:
                continue
            if waiver["page"] and row.get("page") and waiver["page"] != row["page"]:
                continue
            if waiver["element"] and str(row.get("element")) != str(waiver["element"]):
                continue
            if waiver["widget"] and row.get("widget") != waiver["widget"]:
                continue
            hit = waiver
            break
        clean = {k: v for k, v in row.items() if legacy or not k.startswith("_")}
        if hit is not None:
            hit["used"] += 1
            waived.append(dict(clean, reason=hit["reason"]))
        else:
            kept.append(clean)
    order = {ERROR: 0, WARNING: 1, INFO: 2}
    kept.sort(key=lambda r: order[r["severity"]])
    counts = {s: sum(1 for r in kept if r["severity"] == s) for s in (ERROR, WARNING, INFO)}
    score = max(0, 100 - sum(_WEIGHT[r["severity"]] for r in kept))
    return {
        "score": score, "errors": counts[ERROR], "warnings": counts[WARNING],
        "infos": counts[INFO], "passed": counts[ERROR] == 0,
        "findings": kept, "waived": waived,
        "waivers": [{k: v for k, v in w.items() if v is not None} for w in waivers],
        "rules_run": sorted(run.ran, key=_rule_order),
        "not_run": [{"rule": rule, "why": why}
                    for rule, why in sorted(run.not_run.items(), key=lambda kv: _rule_order(kv[0]))],
    }


def _rule_order(rule: str) -> tuple[str, int]:
    return rule[0], int(rule[1:])


def rules() -> list[dict[str, str]]:
    """The rule table: id, area and what the rule asks for."""
    return [{"rule": rule, "area": area, "asks": asks} for rule, (area, asks) in RULES.items()]


# ---------------------------------------------------------------------------
# Elements: helpers
# ---------------------------------------------------------------------------

def _box(el: dict[str, Any]) -> tuple[float, float, float, float]:
    points = el.get("points")
    if points:
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)
    return (float(el.get("x") or 0), float(el.get("y") or 0),
            float(el.get("width") or 0), float(el.get("height") or 0))


def _id(el: dict[str, Any]) -> Any:
    return el.get("name") or el.get("id")


def _kind(el: dict[str, Any]) -> str:
    return str(el.get("type") or "")


def _widget_of(el: dict[str, Any]) -> str | None:
    name = str(el.get("name") or "")
    return name.split("__", 1)[0] if "__" in name else None


def _operated(el: dict[str, Any]) -> bool:
    kind = _kind(el)
    return bool(kind == "Button" or kind.endswith("Switch") or kind in _INPUTS
                or el.get("tap_variable") or el.get("toggle_variable") or el.get("actions"))


def _bound(el: dict[str, Any]) -> bool:
    return any(el.get(k) for k in ("text_variable", "variable", "alarm_variable",
                                   "tap_variable", "toggle_variable"))


def _fill(el: dict[str, Any]) -> Any:
    """The colour that fills the element: `fill_color`, or `color` for a
    Button, whose face it is."""
    if _kind(el) == "Button":
        return el.get("color")
    return el.get("fill_color")


def _alarm_fill(el: dict[str, Any]) -> Any:
    if _kind(el) == "Button":
        return el.get("alarm_color")
    return el.get("alarm_fill_color")


def _behind(index: int, elements: list[dict[str, Any]], background: Any) -> tuple[Any, str | None]:
    """The colour behind element `index` and what has it: the nearest filled
    element drawn before it that covers its middle, else the page."""
    x, y, w, h = _box(elements[index])
    cx, cy = x + w / 2.0, y + h / 2.0
    for other in reversed(elements[:index]):
        kind = _kind(other)
        if kind not in _FILLED and kind != "Button":
            continue
        ox, oy, ow, oh = _box(other)
        if not (ox <= cx <= ox + ow and oy <= cy <= oy + oh):
            continue
        fill = _fill(other)
        if fill is None:
            if kind == "Button":
                return None, None          # the style's own button colour: not known
            continue
        if tokens.opaque(fill):
            return tokens.hex_of(fill), str(_id(other))
    if background is not None and tokens.opaque(background):
        return tokens.hex_of(background), "the page background"
    return None, None


def _vars_in(expression: Any) -> list[str]:
    """The variable paths an expression names."""
    if not isinstance(expression, str):
        return []
    text = re.sub(r"'[^']*'|\"[^\"]*\"", " ", expression)
    text = re.sub(r"\b(?:T|TIME|D|DATE|TOD|DT|LTIME)#[\w.:-]+|\b\d+#[\w]+", " ", text, flags=re.I)
    text = re.sub(r"\[[^\]]*\]", "", text)
    out = []
    for m in re.finditer(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", text):
        path = m.group(0)
        rest = text[m.end():].lstrip()
        if "." not in path and (path.upper() in _ST_WORDS or rest.startswith("(")
                                or "_TO_" in path.upper()):
            continue
        if path not in out:
            out.append(path)
    return out


_ST_WORDS = {"AND", "OR", "NOT", "XOR", "MOD", "TRUE", "FALSE", "SEL", "LIMIT", "MAX", "MIN",
             "ABS", "MUX", "SHL", "SHR", "ROL", "ROR", "CONCAT", "LEN", "LEFT", "RIGHT", "MID",
             "IF", "THEN", "ELSE", "END_IF", "ANDN", "ORN", "TRUNC", "SQRT", "EXPT"}


def _mentions(expression: Any, variable: str) -> bool:
    return variable in _vars_in(expression)


# ---------------------------------------------------------------------------
# Elements: the rules
# ---------------------------------------------------------------------------

def _element_rules(run: _Run, elements: list[dict[str, Any]], page: str | None,
                   width: float | None, height: float | None, background: Any,
                   level: int | None, grid_step: int | None, palette: dict[str, Any],
                   frame: dict[str, Any] | None, banner: bool,
                   alarm_vars: set[str] | None = None) -> None:
    accent = tokens.hex_of(palette.get("accent")) if palette.get("accent") else None
    families = {tokens.signal_colour(a["color"]) for a in palette["alarms"]}
    fills: set[str] = set()
    bindings: dict[str, list[tuple[dict[str, Any], str]]] = {}
    for el in elements:
        for key in _BINDINGS:
            for name in _vars_in(el.get(key)):
                bindings.setdefault(name, []).append((el, key))

    def shown_elsewhere(el: dict[str, Any], variable: str) -> bool:
        """True when another element shows `variable` by a text or by being
        there or not: a word or a shape, not a colour."""
        for other, key in bindings.get(variable, []):
            if other is el:
                continue
            if key in ("text_variable", "invisible_variable"):
                return True
        return False

    run.did("C1", "C2", "C3", "C4", "C6", "C7", "L1", "L2", "L3", "L4", "L5", "L6",
            "T1", "T2", "T3", "T4", "A1", "A4", "A5", "A6", "A7", "A8", "B1", "B2", "G1")
    live = commands = 0
    operated_boxes = []
    for index, el in enumerate(elements):
        kind = _kind(el)
        who = _id(el)
        x, y, w, h = _box(el)
        operated = _operated(el)
        font = el.get("font") if isinstance(el.get("font"), dict) else {}
        text = el.get("text") if isinstance(el.get("text"), str) else None
        fill = _fill(el)
        alarm_var = el.get("alarm_variable")
        state_vars = _vars_in(alarm_var) + (_vars_in(el.get("variable")) if kind == "Lamp" else [])

        # ---- touch ------------------------------------------------------
        if operated:
            # The frame is the same on every page: its navigation and its
            # command bar are not what T7 counts as the commands of a page.
            if _widget_of(el) != "frame":
                commands += 1
            if w and h:
                operated_boxes.append((el, x, y, x + w, y + h))
                if w < tokens.HARD_MIN_TOUCH_PX or h < tokens.HARD_MIN_TOUCH_PX:
                    run.add("T1", ERROR, "%s is %gx%g px: too small for a finger." % (who, w, h),
                            "Make it 48x48 px or more.", page, who,
                            legacy="is %gx%g: too small for a finger. Make it 48x48 or more."
                                   % (w, h))
                elif w < tokens.MIN_TOUCH_PX or h < tokens.MIN_TOUCH_PX:
                    run.add("T1", WARNING, "%s is %gx%g px. A finger needs 48x48." % (who, w, h),
                            "Make it 48x48 px or more.", page, who)
        elif (el.get("text_variable") or (el.get("variable") and not kind.endswith("Switch"))) \
                and _widget_of(el) != "frame":
            live += 1

        # ---- text -------------------------------------------------------
        size = None
        if font.get("size") is not None:
            try:
                size = float(font["size"])
            except (TypeError, ValueError):
                size = None
        if text and size is not None:
            if size < 10:
                run.add("L1", ERROR, "The text of %s is %g px, under 10 px." % (who, size),
                        "Use 14 px (10 pt) or more.", page, who,
                        legacy="text is %g pt. Use 10 or more; 11 to 12 for labels, 14 to 16 "
                               "for values." % size)
            elif size < tokens.MIN_TEXT_PX:
                run.add("L1", WARNING, "The text of %s is %g px. CODESYS font sizes are pixels: "
                        "10 pt is %d px." % (who, size, tokens.MIN_TEXT_PX),
                        "Use %d px or more." % tokens.MIN_TEXT_PX, page, who)
        fill_hex = tokens.hex_of(fill) if tokens.opaque(fill) else None
        ink = font.get("color") or "#000000"
        if text:
            own = fill_hex if (kind in _FILLED or kind == "Button") else None
            if own is not None:
                ratio = tokens.contrast(own, ink)
                if ratio is not None and ratio < tokens.TEXT_CONTRAST:
                    legacy = None
                    if kind == "Button":
                        legacy = ("text contrast is %g to 1 against the button. It needs 4.5 "
                                  "to 1. The CODESYS default button is dark grey: set `color`, "
                                  "for example #F2F2F2." % ratio)
                    elif kind in ("Rectangle", "RoundedRectangle", "Ellipse") and font.get("color"):
                        legacy = ("text contrast is %g to 1 against its fill. It needs 4.5 to 1."
                                  % ratio)
                    run.add("L2", ERROR if ratio < 3 else WARNING,
                            "The text of %s (%s) has a contrast of %g to 1 against its fill "
                            "(%s)." % (who, tokens.hex_of(ink), ratio, own),
                            "It needs 4.5 to 1: dark text on a light fill, white text only on "
                            "a dark fill.", page, who, legacy=legacy)
            elif kind != "Button":
                back, source = _behind(index, elements, background)
                if back is not None:
                    ratio = tokens.contrast(back, ink)
                    if ratio is not None and ratio < tokens.TEXT_CONTRAST:
                        run.add("L2", ERROR if ratio < 3 else WARNING,
                                "The text of %s (%s) has a contrast of %g to 1 against %s "
                                "behind it (%s)." % (who, tokens.hex_of(ink), ratio, source, back),
                                "It needs 4.5 to 1. Change the text colour or what is behind "
                                "it.", page, who,
                                legacy="text contrast is %g to 1 against %s behind it. It needs "
                                       "4.5 to 1." % (ratio, source))
            alarm_fill = _alarm_fill(el)
            if alarm_var and tokens.opaque(alarm_fill):
                ratio = tokens.contrast(alarm_fill, ink)
                if ratio is not None and ratio < tokens.TEXT_CONTRAST:
                    run.add("L2", WARNING,
                            "The text of %s (%s) has a contrast of %g to 1 against its alarm "
                            "fill (%s): it cannot be read while the alarm is on."
                            % (who, tokens.hex_of(ink), ratio, tokens.hex_of(alarm_fill)),
                            "Pick a text colour that reads on both fills, or show the alarm "
                            "with a badge beside the value.", page, who)

        # ---- graphics ---------------------------------------------------
        if kind in _LINES or (kind in ("Polygon", "Ellipse", "Pie") and not text):
            back, source = _behind(index, elements, background)
            line = el.get("color") if kind in _LINES else el.get("frame_color")
            seen = [c for c in (line, fill if kind not in _LINES else None)
                    if c is not None and tokens.opaque(c)]
            if back is not None and seen:
                best = max(tokens.contrast(c, back) or 0 for c in seen)
                if best < tokens.GRAPHIC_CONTRAST:
                    run.add("L3", WARNING,
                            "%s has a contrast of %g to 1 against %s behind it (%s)."
                            % (who, best, source, back),
                            "A graphic needs 3 to 1: use the equipment line colour %s for "
                            "the outline." % palette["line"], page, who)

        # ---- colour -----------------------------------------------------
        for key in ("fill_color", "frame_color", "color", "alarm_fill_color",
                    "alarm_frame_color", "alarm_color"):
            value = el.get(key)
            if isinstance(value, bool) or value in (None, "", "transparent"):
                continue
            if tokens.rgba(value) is None:
                run.add("C2", WARNING, "The %s of %s is %r, which is not a colour that can be "
                        "read: it was not checked." % (key, who, value),
                        "Write a colour as #RRGGBB.", page, who)
        signal = tokens.signal_colour(fill)
        # A green fill is colour by state with or without an alarm colour.
        if signal and (signal == "green" or not alarm_var) and tokens.hex_of(fill) != accent:
            if signal == "green":
                run.add("C1", WARNING, "%s is filled green (%s)." % (who, tokens.hex_of(fill)),
                        "Do not colour by state: show running by brightness and a word, and "
                        "keep colour for alarms.", page, who,
                        legacy="is filled green. Do not colour by state: show running by "
                               "brightness and a word, and keep colour for alarms.")
            else:
                run.add("C2", WARNING, "%s is filled %s (%s) without an alarm."
                        % (who, signal, tokens.hex_of(fill)),
                        "Keep red, orange, yellow and magenta for alarms: use "
                        "alarm_fill_color with alarm_variable.", page, who,
                        legacy="is filled %s without an alarm. Keep red, orange and yellow "
                               "for alarms (alarm_fill_color with alarm_variable)." % signal)
        alarm_fill = _alarm_fill(el)
        if tokens.signal_colour(alarm_fill) == "green":
            run.add("C1", WARNING, "%s turns green (%s) when %s is TRUE."
                    % (who, tokens.hex_of(alarm_fill), alarm_var or "its variable"),
                    "Do not colour by state: turn the fill from %s to %s and show a word."
                    % (palette["equip_off"], palette["equip_on"]), page, who)
        if alarm_var and not reads_as_alarm(alarm_var, alarm_vars):
            for key, rule, what in (("fill", "C2", "turns"), ("alarm_frame_color", "C4",
                                                              "gets a frame of")):
                value = alarm_fill if key == "fill" else el.get(key)
                family = tokens.signal_colour(value)
                if family in families and family != "green":
                    run.add(rule, WARNING, "%s %s %s (%s) when %s is TRUE, which is no alarm."
                            % (who, what, family, tokens.hex_of(value), alarm_var),
                            "A state is shown by brightness and a word: turn the fill from %s "
                            "to %s. Keep %s for alarms."
                            % (palette["equip_off"], palette["equip_on"], family), page, who)
        if fill_hex:
            fills.add(fill_hex)
        if not alarm_var:
            for key, what in (("font", "text"), ("frame_color", "frame"), ("color", "line")):
                if key == "color" and kind == "Button":
                    continue
                value = font.get("color") if key == "font" else el.get(key)
                family = tokens.signal_colour(value)
                if family in families and tokens.hex_of(value) != accent:
                    run.add("C4", WARNING, "The %s of %s is %s (%s), an alarm colour, and the "
                            "element shows no alarm." % (what, who, family, tokens.hex_of(value)),
                            "Use %s for text and %s for lines. Alarm colours are for alarms "
                            "only." % (palette["text"], palette["line"]), page, who)
        if kind in _PICTURED:
            run.add("C7", INFO, "%s is a %s, which the style draws as a picture of the real "
                    "thing." % (who, kind),
                    "On an ISA-101 screen use a flat shape with a word beside it.", page, who)
        for path, value in (el.get("properties") or {}).items() \
                if isinstance(el.get("properties"), dict) else ():
            if _GRADIENT.search(str(path)) and value not in (False, 0, "0", "", None, "FALSE"):
                run.add("C7", WARNING, "%s sets %s." % (who, path),
                        "Remove it: no gradient, shadow or 3D look.", page, who)
            if _BLINK.search(str(path)) and value not in (False, 0, "0", "", None, "FALSE"):
                run.add("A4", WARNING, "%s sets %s." % (who, path),
                        "Only an unacknowledged alarm blinks. Remove it.", page, who)
        if el.get("rotation_variable"):
            run.add("A4", WARNING, "%s turns with %s." % (who, el["rotation_variable"]),
                    "Nothing spins on an ISA-101 screen: show running by the fill and a word.",
                    page, who)

        # ---- states -----------------------------------------------------
        if state_vars and not text and not el.get("text_variable"):
            other_way = any(shown_elsewhere(el, v) for v in state_vars)
            alarm_family = tokens.signal_colour(alarm_fill) in families \
                or tokens.signal_colour(el.get("alarm_frame_color")) in families
            if not other_way:
                if alarm_family:
                    run.add("A1", ERROR, "%s shows the alarm %s by colour alone."
                            % (who, state_vars[0]),
                            "Add the shape of the priority and a short text beside it, shown "
                            "with the same variable.", page, who)
                else:
                    run.add("C6", WARNING, "%s shows %s by colour alone." % (who, state_vars[0]),
                            "Add a word (Run, Stop, Open, Closed) or a shape that changes "
                            "with the same variable.", page, who)
        if alarm_var and tokens.opaque(fill) and tokens.opaque(alarm_fill):
            apart = tokens.contrast(tokens.grey(fill), tokens.grey(alarm_fill))
            if apart is not None and apart < tokens.GREY_DISTINCT \
                    and not any(shown_elsewhere(el, v) for v in state_vars):
                run.add("G1", WARNING, "In greyscale %s looks the same in both states: %s "
                        "and %s are %g to 1 apart." % (who, tokens.hex_of(fill),
                                                       tokens.hex_of(alarm_fill), apart),
                        "Make the two fills differ in brightness, or add a shape or a word "
                        "that changes with the state.", page, who)

        # ---- values and texts -------------------------------------------
        if text is not None:
            marks = _text.placeholders(text)
            if marks and not el.get("text_variable"):
                run.add("B1", WARNING, "The text of %s has a placeholder (%s) but no "
                        "text_variable." % (who, text), "Set text_variable.", page, who,
                        legacy="text has a placeholder (%s) but no text_variable." % text)
            if el.get("text_variable") and "%" not in text.replace("%%", ""):
                run.add("B1", WARNING, "%s has a text_variable but its text has no placeholder."
                        % who, "Put a placeholder such as %d or %2.1f into the text.", page, who,
                        legacy="has a text_variable but its text has no placeholder such as "
                               "%d or %2.1f.")
            for mark in marks:
                if mark["kind"] in "feEgG" and (mark["decimals"] or 0) > 3:
                    run.add("L4", WARNING, "%s shows %d decimals (%s)."
                            % (who, mark["decimals"], mark["raw"]),
                            "Show the precision the process needs, 3 decimals at most.",
                            page, who)
                if mark["kind"] == "f" and mark["decimals"] is None:
                    run.add("L4", WARNING, "%s shows a value with %s, which prints six "
                            "decimals." % (who, mark["raw"]),
                            "Give the decimals, such as %.1f.", page, who)
            if marks and all(m["kind"] in "feEgG" for m in marks) \
                    and not re.sub(_text.PLACEHOLDER, "", text).strip():
                run.add("L4", INFO, "%s shows a value without a unit." % who,
                        "Write the unit after the placeholder, such as '%.1f bar'. Waive this "
                        "for a number without a unit.", page, who)
            letters = [c for c in re.sub(_text.PLACEHOLDER, "", text) if c.isalpha()]
            if len(letters) > 6 and all(c.isupper() for c in letters) \
                    and not _TAG.fullmatch(text.strip()):
                run.add("L6", INFO, "The text of %s is in capitals (%s)." % (who, text),
                        "Write it in mixed case: capitals are slower to read.", page, who)
            if size is not None and w and h and not el.get("points"):
                shown = _text.shown(text, bool(el.get("text_variable")))
                if shown is not None:
                    need = max(_text.width(line, size, bool(font.get("bold")))
                               for line in shown.split("\n"))
                    lines = shown.count("\n") + 1
                    room = w - 8
                    if el.get("wrap") in (True, "wrap") and need > room:
                        lines = int(math.ceil(need / max(1.0, room)))
                        need = room
                    if need > room:
                        run.add("L5", WARNING, "The text of %s needs about %d px and the "
                                "element is %g px wide." % (who, int(need + 8.5), w),
                                "Widen the element, shorten the text or set wrap.", page, who)
                    elif lines * size * _text.LINE_HEIGHT > h + 0.5:
                        run.add("L5", WARNING, "The text of %s needs %d px of height and the "
                                "element is %g px high."
                                % (who, int(lines * size * _text.LINE_HEIGHT + 0.5), h),
                                "Make the element higher or the text shorter.", page, who)
        if (_bound(el) or operated) and (not el.get("name")
                                         or str(el.get("name")).startswith("GenElemInst_")):
            run.add("B2", WARNING, "%s is bound or operated but has no name of its own." % who,
                    "Give it a name, so it can be found and changed later.", page, who,
                    legacy="is bound or operated but has no name. Give it one.")

        # ---- commands ---------------------------------------------------
        if operated:
            words = " ".join(str(v) for v in (text, el.get("name"), el.get("tap_variable"),
                                              el.get("toggle_variable")) if v)
            if _ESTOP.search(words):
                run.add("A7", ERROR, "%s looks like an emergency stop on the screen." % who,
                        "Emergency stop is hardware. Remove the command; showing its state "
                        "is fine.", page, who)
            label = text or ""
            actions = el.get("actions") if isinstance(el.get("actions"), list) else []
            asks = any(_action_kind(a) == "open_dialog" for a in actions)
            direct = bool(el.get("tap_variable") or el.get("toggle_variable")) or any(
                _action_kind(a) in ("execute_st", "write_variable") for a in actions)
            if _CONSEQUENT.search(label) and direct and not asks and not _ESTOP.search(words):
                run.add("A5", WARNING, "%s (%s) acts at once, without a confirmation."
                        % (who, label.strip()),
                        "Let it open a confirmation dialog (an open_dialog action) whose OK "
                        "button does the command.", page, who)
            if _ROUTINE.search(label) and asks and not direct:
                run.add("A5", INFO, "%s (%s) is a routine command behind a dialog."
                        % (who, label.strip()),
                        "Do not confirm routine actions: people learn to press OK without "
                        "reading.", page, who)
            if el.get("toggle_variable") and ((_START.search(label) and _STOP.search(label))
                                              or (el.get("text_variable") and "%s" in label)):
                run.add("A6", WARNING, "%s is one button for two commands (%s)."
                        % (who, label.strip()),
                        "Make two buttons, Start and Stop, in a fixed order.", page, who)
            written = _vars_in(el.get("tap_variable")) + _vars_in(el.get("toggle_variable"))
            for action in actions:
                if isinstance(action, dict) and action.get("kind") == "write_variable":
                    written += _vars_in(action.get("variable"))
            own_state = el.get("alarm_variable") or el.get("text_variable") \
                or (el.get("variable") and kind.endswith("Switch")) or kind in _INPUTS
            if written and not own_state and not any(
                    other is not el for v in written for other, _k in bindings.get(v, [])):
                run.add("A8", INFO, "Nothing on the page shows the result of %s (%s)."
                        % (who, written[0]),
                        "Show the state the command leads to next to it, or bind "
                        "alarm_variable of the button to it.", page, who)

        # ---- canvas -----------------------------------------------------
        if width and height and (x < 0 or y < 0 or x + w > width or y + h > height):
            run.did("T6")
            run.add("T6", ERROR, "%s reaches outside the page of %gx%g px." % (who, width, height),
                    "Move or shrink it.", page, who)
        if frame and w and h and not str(el.get("name") or "").startswith("frame__"):
            for part in ("top_bar", "banner", "navigation", "command_bar"):
                region = frame.get(part)
                if region and x < region["x"] + region["width"] and region["x"] < x + w \
                        and y < region["y"] + region["height"] and region["y"] < y + h:
                    run.add("T6", ERROR, "%s lies under the %s of the frame."
                            % (who, part.replace("_", " ")),
                            "Keep page content inside the content area.", page, who)
                    break
    if width and height or frame:
        run.did("T6")
    else:
        run.skipped("T6", "The page size is not known.")

    if len(fills) > 6:
        run.add("C3", INFO, "The page uses %d fill colours." % len(fills),
                "Keep to about six, alarm colours included.", page,
                legacy="The screen uses %d fill colours. Keep to about six, alarm colours "
                       "included." % len(fills))

    # ---- T2: operated elements too close --------------------------------
    for i, (a, ax1, ay1, ax2, ay2) in enumerate(operated_boxes):
        for b, bx1, by1, bx2, by2 in operated_boxes[i + 1:]:
            if _widget_of(a) and _widget_of(a) == _widget_of(b) and (
                    (ax1 >= bx1 and ay1 >= by1 and ax2 <= bx2 and ay2 <= by2)
                    or (bx1 >= ax1 and by1 >= ay1 and bx2 <= ax2 and by2 <= ay2)):
                continue
            gap_x = max(bx1 - ax2, ax1 - bx2)
            gap_y = max(by1 - ay2, ay1 - by2)
            gap = max(gap_x, gap_y)
            if 0 <= gap < tokens.MIN_TOUCH_GAP_PX:
                run.add("T2", WARNING, "%s and %s are %g px apart." % (_id(a), _id(b), gap),
                        "Leave 8 px or more between operated elements.", page, _id(b))

    # ---- T3: edges that almost line up ----------------------------------
    for axis, label in ((0, "left edges"), (1, "top edges")):
        edges = sorted(((_box(el)[axis], i, el) for i, el in enumerate(elements)
                        if not el.get("points")), key=lambda row: row[:2])
        for (a, _i, el_a), (b, _j, el_b) in zip(edges, edges[1:]):
            if 0 < b - a <= 3:
                run.add("T3", INFO, "The %s of %s and %s differ by %g px."
                        % (label, _id(el_b), _id(el_a), b - a), "Align them.", page, _id(el_b),
                        legacy="%s of this and %s differ by %g px. Align them."
                               % (label, _id(el_a), b - a))

    # ---- T4: overlaps ---------------------------------------------------
    for pair in overlap_pairs(elements):
        run.add("T4", WARNING, "%s and %s overlap." % (pair["a"], pair["b"]),
                "Move one of them, or put one fully inside the other if that is meant.",
                page, pair["b"])
    # One element inside another is meant, and the parts of a widget may
    # overlap: but not a filled part that lies over the words of another.
    for pair in cover_pairs(elements):
        run.add("T4", WARNING, "%s lies over the text of %s." % (pair["a"], pair["b"]),
                "Move it clear of the text, or place the text away from it (h_align, "
                "v_align, a smaller box).", page, pair["a"])

    # ---- T5: the grid ---------------------------------------------------
    placed = [el for el in elements if not el.get("points") and _box(el)[2] and _box(el)[3]
              and not _widget_of(el)]
    if placed:
        run.did("T5")
        step = grid_step
        if not step:
            for candidate in (10, 8, 5, 4):
                on = sum(1 for el in placed if _box(el)[0] % candidate == 0
                         and _box(el)[1] % candidate == 0)
                if on >= 0.8 * len(placed):
                    step = candidate
                    break
        if not step:
            if len(placed) >= 4:
                run.add("T5", INFO, "The elements follow no grid of 10, 8, 5 or 4 px.",
                        "Place everything on one grid, 8 px for most panels.", page)
        else:
            for el in placed:
                bx, by = _box(el)[0], _box(el)[1]
                if bx % step or by % step:
                    run.add("T5", INFO, "%s at (%g, %g) is off the %d px grid."
                            % (_id(el), bx, by, step),
                            "Move it to a multiple of %d." % step, page, _id(el))
    else:
        run.skipped("T5", "The page has no placed element to measure a grid on.")

    # ---- T7: density ----------------------------------------------------
    run.did("T7")
    if level in (None, 1, 2):
        tail = "" if level else " If this is a detail or support page, waive T7."
        if live > 20:
            run.add("T7", WARNING, "The page shows %d live values." % live,
                    "Keep to about 20 on an overview or unit page: split the page." + tail, page)
        if commands > 10:
            run.add("T7", WARNING, "The page has %d operated elements." % commands,
                    "Keep to about 10 on an overview or unit page: split the page." + tail, page)

    # ---- N4: the banner -------------------------------------------------
    if banner:
        run.did("N4")
        # A banner is an AlarmBanner element, or elements named frame__banner
        # of which one is bound: its text or its being there follows an alarm.
        # A name alone is a picture of a banner.
        if not any(_kind(el) == "AlarmBanner"
                   or (str(el.get("name") or "").lower().startswith("frame__banner")
                       and (el.get("text_variable") or el.get("invisible_variable")))
                   for el in elements):
            run.add("N4", WARNING, "The page has no alarm banner.",
                    "Show the newest unacknowledged alarm of the highest priority on every "
                    "page: an AlarmBanner element, or elements named frame__banner whose "
                    "text or visibility follows the alarms.", page)

    # ---- L4: one variable, one precision --------------------------------
    _precision(run, [(page, el) for el in elements])


def _precision(run: _Run, rows: list[tuple[str | None, dict[str, Any]]]) -> None:
    seen: dict[str, tuple[int, str | None, Any]] = {}
    for page, el in rows:
        text = el.get("text")
        variable = el.get("text_variable")
        if not isinstance(text, str) or not isinstance(variable, str):
            continue
        marks = [m for m in _text.placeholders(text) if m["kind"] in "feEgG"]
        if len(marks) != 1 or marks[0]["decimals"] is None:
            continue
        decimals = marks[0]["decimals"]
        first = seen.setdefault(variable, (decimals, page, _id(el)))
        if first[0] != decimals:
            run.add("L4", WARNING, "%s is shown with %d decimals on %s and with %d on %s."
                    % (variable, first[0], first[2], decimals, _id(el)),
                    "Show one variable with the same decimals everywhere.", page, _id(el))


def overlap_pairs(elements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pairs of elements whose boxes overlap without one containing the
    other: usually a layout slip. Frames, lines and zero-size boxes are left
    out, and so are the parts of one widget (names `<widget>__<part>`) and
    a see-through element laid over another to take the touch."""
    boxes = []
    for el in elements:
        if _kind(el) in ("Frame", "Line", "Polyline", "BezierCurve"):
            continue
        if el.get("fill_color") == "transparent" and el.get("frame_color") == "transparent" \
                and not el.get("text"):
            continue
        x, y, w, h = _box(el)
        if w > 0 and h > 0:
            boxes.append((el, x, y, x + w, y + h))
    found = []
    for i, (a, ax1, ay1, ax2, ay2) in enumerate(boxes):
        for b, bx1, by1, bx2, by2 in boxes[i + 1:]:
            if ax1 >= bx2 or bx1 >= ax2 or ay1 >= by2 or by1 >= ay2:
                continue
            a_in_b = ax1 >= bx1 and ay1 >= by1 and ax2 <= bx2 and ay2 <= by2
            b_in_a = bx1 >= ax1 and by1 >= ay1 and bx2 <= ax2 and by2 <= ay2
            if a_in_b or b_in_a:
                continue
            if _widget_of(a) and _widget_of(a) == _widget_of(b):
                continue
            found.append({"a": _id(a), "b": _id(b)})
    return found


_CONDITION_WORDS = {"NOT", "AND", "OR", "XOR", "TRUE", "FALSE", "MOD", "AND_THEN", "OR_ELSE"}


def _condition_names(expression: Any) -> set[str]:
    """The variables a condition reads, in small letters."""
    names = re.findall(r"[A-Za-z_][A-Za-z0-9_]*(?:\s*\.\s*[A-Za-z_][A-Za-z0-9_]*)*",
                       re.sub(r"\[[^\]]*\]", "", str(expression or "")))
    return {re.sub(r"\s+", "", n).lower() for n in names
            if n.upper() not in _CONDITION_WORDS and "#" not in n}


def _one_selector(a: Any, b: Any) -> bool:
    """Whether two `invisible_variable` conditions are states of one
    place: they differ and read a variable in common."""
    if not a or not b or a == b:
        return False
    return bool(_condition_names(a) & _condition_names(b))


def cover_pairs(elements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pairs {a, b} where the filled element `a`, drawn later and so in
    front, lies over the text of `b` as it is measured (`text.box`). It
    looks inside a widget too: an alarm mark on the word of its button is
    such a pair. An element that covers the whole of a text element
    hides it, and is such a pair too, unless a variable hides the cover:
    then it is a state laid over the place. Two elements that are each
    hidden by a variable are states drawn in one place, of which one
    shows, when their conditions read the same variable (`i <> 1` and
    `i <> 2`, `x` and `NOT x`). With conditions that share no variable
    both can show together, and the pair is reported. The width of a
    text is measured from a table and not drawn, so an overlap of a
    pixel or less is not counted."""
    slack = 1.0
    texts, found = [], []
    for el in elements:
        x, y, w, h = _box(el)
        filled = (w > 0 and h > 0 and _kind(el) not in ("Frame", "Line", "Polyline",
                                                        "BezierCurve")
                  and tokens.opaque(_fill(el)))
        if filled:
            for behind, (left, top, right, bottom), (bx, by, bw, bh) in texts:
                if x + slack >= right or left + slack >= x + w \
                        or y + slack >= bottom or top + slack >= y + h:
                    continue
                if x <= bx and y <= by and x + w >= bx + bw and y + h >= by + bh \
                        and el.get("invisible_variable"):
                    continue
                if _one_selector(el.get("invisible_variable"),
                                 behind.get("invisible_variable")):
                    continue
                found.append({"a": _id(el), "b": _id(behind)})
        measured = _text.box(el)
        if measured is not None:
            texts.append((el, measured, _box(el)))
    return found


# ---------------------------------------------------------------------------
# Variables: B3 and B4
# ---------------------------------------------------------------------------

_INTS = {"SINT", "INT", "DINT", "LINT", "USINT", "UINT", "UDINT", "ULINT", "BYTE", "WORD",
         "DWORD", "LWORD"}
_REALS = {"REAL", "LREAL"}
_STRINGS = {"STRING", "WSTRING"}
_ELEMENTARY = _INTS | _REALS | _STRINGS | {"BOOL", "BIT", "TIME", "LTIME", "DATE", "TOD", "DT",
                                           "DATE_AND_TIME", "TIME_OF_DAY"}
_NOT_WRITABLE = ("VAR_TEMP", "VAR_OUTPUT", "VAR_IN_OUT", "VAR_STAT")


def _base_type(declared: str) -> str:
    t = re.sub(r"\(\*.*?\*\)", "", str(declared or "")).strip()
    t = re.sub(r"(?i)^(ARRAY\s*\[[^\]]*\]\s*OF|POINTER\s+TO|REFERENCE\s+TO)\s+", "", t).strip()
    t = re.sub(r"[\(\[].*$", "", t).strip()
    return t


def resolve(path: str, table: dict[str, Any]) -> dict[str, Any]:
    """Look a variable path up in what the project declares. `table` maps an
    object name to the list `codesys.pou.list_variables` gives for it, or to
    None for a name the project does not have. Returns {found: True, type,
    entry, declared_in}, {found: False, problem} or {found: None} when the
    table does not reach that far."""
    lookup = {str(k).lower(): (k, v) for k, v in table.items()}
    parts = path.split(".")
    if parts[0].lower() not in lookup:
        return {"found": None}
    name, entries = lookup[parts[0].lower()]
    if entries is None:
        return {"found": False, "problem": "The project has no object %s." % parts[0]}
    if len(parts) == 1:
        return {"found": None}
    entry = None
    for depth, part in enumerate(parts[1:], 1):
        if part.isdigit():
            break                                   # bit access: x.3
        if not entries:
            return {"found": None}
        match = [e for e in entries if str(e.get("name", "")).lower() == part.lower()]
        if not match:
            near = difflib.get_close_matches(part, [str(e.get("name")) for e in entries], 3, 0.6)
            return {"found": False,
                    "problem": "%s declares no variable %s.%s" % (
                        name, part, " Did you mean %s?" % " or ".join(near) if near else
                        " It declares: %s." % ", ".join(str(e.get("name")) for e in entries[:12]))}
        entry = match[0]
        kind = _base_type(entry.get("type", ""))
        if depth == len(parts) - 1:
            break
        if kind.upper() in _ELEMENTARY:
            if parts[depth + 1].isdigit():
                break
            return {"found": False,
                    "problem": "%s.%s is a %s and has no member %s."
                               % (name, part, kind, parts[depth + 1])}
        if kind.lower() not in lookup:
            return {"found": None}
        name, entries = lookup[kind.lower()]
        if entries is None:
            return {"found": None}
    if entry is None:
        return {"found": None}
    return {"found": True, "type": _base_type(entry.get("type", "")), "entry": entry,
            "declared_in": name}


def _format_problem(kind: str, declared: str) -> str | None:
    t = declared.upper()
    k = kind.lower()
    if t in _REALS and k in "diuxo":
        return "is a %s shown with %%%s, which is for whole numbers" % (declared, kind)
    if t in _INTS and k in "feg":
        return "is a %s shown with %%%s, which is for REAL values" % (declared, kind)
    if t == "BOOL" and k in "fegdiux":
        return "is a BOOL shown with %%%s. Show a word instead" % kind
    if t in _STRINGS and k != "s":
        return "is a %s shown with %%%s. A text needs %%s" % (declared, kind)
    if t in (_INTS | _REALS | {"BOOL"}) and k == "s":
        return "is a %s shown with %%s, which is for a STRING" % declared
    return None


def _variable_rules(run: _Run, uses: list[dict[str, Any]], table: dict[str, Any] | None) -> None:
    """`uses`: {var, page, element/widget, written: bool, format: kind or None}."""
    if table is None:
        run.skipped("B3", "No variable table was given, so the variables were not looked up. "
                          "The compiler checks them at build.build.")
        run.skipped("B4", "No variable table was given.")
        return
    run.did("B3", "B4")
    for use in uses:
        where = {"page": use.get("page"), "element": use.get("element"),
                 "widget": use.get("widget")}
        if use.get("code"):
            run.add("B4", INFO, "%s runs Structured Text of its own." % use.get("element"),
                    "What that code writes was not checked: read it, and keep it from "
                    "writing inputs and constants.", **where)
            continue
        for path in _vars_in(use["var"]):
            found = resolve(path, table)
            if found["found"] is False:
                run.add("B3", ERROR, "%s: %s" % (path, found["problem"]),
                        "Correct the name. project.search finds where a variable is "
                        "declared.", **where)
                continue
            if not found["found"]:
                continue
            entry = found["entry"]
            if use.get("format") and path == str(use["var"]).strip():
                problem = _format_problem(use["format"], found["type"])
                if problem:
                    run.add("B3", WARNING, "%s (declared in %s) %s."
                            % (path, found["declared_in"], problem),
                            "Use %d for whole numbers, %.1f for REAL and %s for STRING.",
                            **where)
            expression = str(use["var"]).strip()
            plain = re.sub(r"\[[^\]]*\]", "", expression).strip()
            bit = re.search(r"\.\d+$", plain)
            root = plain[:bit.start()] if bit else plain
            if path == root:
                declared = str(entry.get("type") or "")
                kind = "BOOL" if bit else found["type"].upper()
                structured = kind.lower() in {str(k).lower() for k in table}
                if re.match(r"(?i)\s*ARRAY\b", declared) and "[" not in expression:
                    run.add("B3", ERROR, "%s (declared in %s) is an array (%s) and is used "
                            "without an index." % (path, found["declared_in"], declared),
                            "Name one element, such as %s[1]." % path, **where)
                elif use.get("needs") == "number" and (
                        structured or (kind in _ELEMENTARY and kind not in _INTS | _REALS)):
                    run.add("B3", ERROR, "%s (declared in %s) is a %s and is used as a "
                            "number." % (path, found["declared_in"], found["type"]),
                            "A value with a range, an analog indicator, a trend and a "
                            "setpoint need an integer or a REAL.", **where)
                elif use.get("needs") == "bool" and (
                        structured or (kind in _ELEMENTARY and kind not in ("BOOL", "BIT"))):
                    run.add("B3", ERROR, "%s (declared in %s) is a %s and is used as a BOOL."
                            % (path, found["declared_in"], found["type"]),
                            "A state, a switch and a button need a BOOL: write a comparison, "
                            "such as %s > 0, or name a BOOL." % path, **where)
            if use.get("written") and path == root:
                section = str(entry.get("section") or "").upper()
                qualifiers = [str(q).upper() for q in entry.get("qualifiers") or []]
                address = str(entry.get("address") or "").upper().replace(" ", "")
                reason = None
                if address.startswith("%I"):
                    reason = "is an input (%s): the controller overwrites it every cycle" \
                             % entry["address"]
                elif "CONSTANT" in qualifiers or "CONSTANT" in section:
                    reason = "is a constant"
                elif section in _NOT_WRITABLE:
                    reason = "is declared in %s, which cannot be written from outside" % section
                if reason:
                    run.add("B4", ERROR, "%s (declared in %s) %s."
                            % (path, found["declared_in"], reason),
                            "Write a variable of your own and let the program use it.", **where)


def _element_uses(elements: list[dict[str, Any]], page: str | None) -> list[dict[str, Any]]:
    uses = []
    for el in elements:
        who = _id(el)
        text = el.get("text") if isinstance(el.get("text"), str) else ""
        marks = _text.placeholders(text)
        for key in ("text_variable", "variable", "alarm_variable", "invisible_variable",
                    "disable_variable", "switch_variable", "toggle_variable", "tap_variable",
                    "move_x_variable", "move_y_variable", "rotation_variable"):
            if isinstance(el.get(key), str) and el[key].strip():
                uses.append({"var": el[key], "page": page, "element": who,
                             "written": key in ("toggle_variable", "tap_variable",
                                                "switch_variable")
                             or (key == "variable" and (_kind(el) in _INPUTS
                                                        or _kind(el).endswith("Switch"))),
                             "format": marks[0]["kind"] if key == "text_variable"
                             and len(marks) == 1 else None})
        for action in el.get("actions") or [] if isinstance(el.get("actions"), list) else []:
            if isinstance(action, dict) and action.get("kind") == "write_variable" \
                    and isinstance(action.get("variable"), str):
                uses.append({"var": action["variable"], "page": page, "element": who,
                             "written": True, "format": None})
            # Code the layer wrote itself is generated and checked there.
            if _action_kind(action) == "execute_st" and "__" not in str(who or ""):
                uses.append({"code": True, "var": "", "page": page, "element": who})
    return uses


# ---------------------------------------------------------------------------
# Alarms: A2, A3, C5
# ---------------------------------------------------------------------------

def _alarm_rules(run: _Run, alarms: list[dict[str, Any]] | None) -> None:
    if alarms is None:
        run.skipped("A2", "No alarm list was given.")
        run.skipped("A3", "No alarm list was given.")
        return
    run.did("A2", "A3")
    for alarm in alarms:
        who = "alarm %s" % (alarm.get("id") if alarm.get("id") is not None else alarm.get("text"))
        text = str(alarm.get("text") or alarm.get("message") or "")
        tag = str(alarm.get("tag") or "")
        if not text.strip():
            run.add("A2", WARNING, "%s has no text." % who,
                    "Say what is wrong and where: 'P-101 discharge pressure high'.", element=who)
        elif not ((tag and tag.lower() in text.lower()) or _TAG.search(text)):
            run.add("A2", WARNING, "The text of %s (%s) does not name the equipment." % (who, text),
                    "Start it with the tag: 'P-101 discharge pressure high'.", element=who)
        kind = str(alarm.get("kind") or alarm.get("type") or "digital").lower()
        if kind in ("upper", "lower", "upper_limit", "lower_limit", "limit") \
                or "limit" in kind:
            if not alarm.get("hysteresis") and not alarm.get("min_pending_time"):
                run.add("A3", WARNING, "%s is a limit alarm without hysteresis and without a "
                        "minimum pending time." % who,
                        "Give it `hysteresis` or `min_pending_time`, so a value at the limit "
                        "does not chatter.", element=who)


# ---------------------------------------------------------------------------
# Process diagram: P1 to P12
# ---------------------------------------------------------------------------

def _segment_hits_box(a: tuple[float, float], b: tuple[float, float],
                      box: tuple[float, float, float, float], margin: float) -> bool:
    x0, y0 = box[0] + margin, box[1] + margin
    x1, y1 = box[0] + box[2] - margin, box[1] + box[3] - margin
    if x1 <= x0 or y1 <= y0:
        return False
    dx, dy = b[0] - a[0], b[1] - a[1]
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, a[0] - x0), (dx, x1 - a[0]), (-dy, a[1] - y0), (dy, y1 - a[1])):
        if p == 0:
            if q < 0:
                return False
            continue
        r = q / p
        if p < 0:
            t0 = max(t0, r)
        else:
            t1 = min(t1, r)
        if t0 > t1:
            return False
    return True


def _process_rules(run: _Run, widget: dict[str, Any], page: str) -> None:
    from . import process as _process
    run.did(*["P%d" % i for i in range(1, 13)])
    wid = widget["id"]
    items = {item["id"]: item for item in widget["items"]}
    connected: dict[str, set[str]] = {key: set() for key in items}
    arriving: dict[str, int] = {key: 0 for key in items}
    leaving: dict[str, int] = {key: 0 for key in items}
    paths = []
    # The diagram in its own units: where the items stand and the way
    # every pipe takes. A pipe without `path` finds its own way around the
    # equipment, so it runs through something only when there is no free
    # way.
    made = _process.plan(widget)
    placed = made["items"]
    span = made["space"].span

    def _item_box(item: dict[str, Any]) -> tuple[float, float, float, float]:
        box = placed[item["id"]]["box"]
        return box[0], box[1], box[2] - box[0], box[3] - box[1]

    def _item_ports(item: dict[str, Any]) -> dict[str, dict[str, Any]]:
        return placed[item["id"]]["ports"]

    def add(rule: str, message: str, fix: str) -> None:
        run.add(rule, WARNING, message, fix, page, widget=wid)

    for row in made["pipes"]:
        n, pipe = row["n"] - 1, row["pipe"]
        if row.get("problem"):
            run.did("N5")
            run.add("N5", ERROR, row["problem"],
                    "Name an item and one of its ports as ITEM.port.", page, widget=wid)
            continue
        for side, end in zip(("from", "to"), row["ends"]):
            owner = end.get("owner")
            if owner is not None:
                connected[owner].add(end["port"])
                if pipe.get("tap"):
                    continue                    # a tap measures: no feed and no outlet
                if side == "from":
                    leaving[owner] += 1
                else:
                    arriving[owner] += 1
            else:
                point = (float(end["x"]), float(end["y"]))
                at_edge = point[0] <= 5 or point[0] >= span[0] - 5 or point[1] <= 5 \
                    or point[1] >= span[1] - 5
                on_item = any(b[0] <= point[0] <= b[0] + b[2] and b[1] <= point[1] <= b[1] + b[3]
                              for b in (_item_box(i) for i in items.values()))
                if not at_edge and not on_item and not pipe.get("tap"):
                    add("P5", "Pipe %d ends at (%g, %g), in the middle of the diagram."
                        % (n + 1, point[0], point[1]),
                        "End a pipe at a port (ITEM.port) or at the edge of the diagram.")
        paths.append((n, row))
        if pipe.get("animate"):
            run.add("A4", WARNING, "Pipe %d is animated." % (n + 1),
                    "Nothing moves on an ISA-101 screen. Show flow by a value or an arrow.",
                    page, widget=wid)

    for key, item in items.items():
        name = item["symbol"]
        symbol = symbols.SYMBOLS.get(name)
        if symbol is None:
            continue
        kind, group = symbol["kind"], symbol["group"]
        ports = set(symbol["ports"])
        used = connected[key]
        if item.get("on") and kind in ("passive", "vessel", "instrument"):
            add("P12", "%s (%s) has a run state, and a %s does not run."
                % (key, name, symbol["title"].lower()),
                "Remove `on`, or use the symbol of what runs.")
        if group == "lines":
            if name == "tee" and len(used) < 2:
                add("P4", "The junction %s joins %d pipe(s)." % (key, len(used)),
                    "A junction joins two pipes or more. Remove it or connect it.")
            continue
        if kind == "instrument" or name.startswith("actuator_") or group in ("electrical",
                                                                              "discrete"):
            pass
        elif kind == "vessel":
            if not arriving[key] or not leaving[key]:
                add("P3", "The vessel %s has %s." % (
                    key, "no pipe at all" if not used else
                    "no feed" if not arriving[key] else "no outlet"),
                    "A vessel has a pipe in (`to`) and a pipe out (`from`).")
        elif name == "agitator":
            pass
        elif name == "motor":
            pass
        elif name.startswith("heat_exchanger"):
            circuits = [("tube_in", "tube_out"), ("shell_in", "shell_out")] \
                if "tube_in" in ports else [("hot_in", "hot_out"), ("cold_in", "cold_out")]
            done = [c for c in circuits if c[0] in used and c[1] in used]
            if not used:
                add("P1", "%s (%s) has no pipe." % (key, name), "Connect it or remove it.")
            elif len(done) < 2:
                add("P11", "The heat exchanger %s has %d of its two circuits connected."
                    % (key, len(done)),
                    "Connect in and out of both sides: %s."
                    % ", ".join("%s and %s" % c for c in circuits))
        elif {"in", "out"} <= ports:
            if not used:
                add("P1", "%s (%s) has no pipe." % (key, name), "Connect it or remove it.")
            elif ("in" in used) != ("out" in used):
                add("P2", "%s (%s) has a pipe at `%s` and none at `%s`."
                    % (key, name, "in" if "in" in used else "out",
                       "out" if "in" in used else "in"),
                    "Connect both sides.")
        elif not used and ports:
            add("P1", "%s (%s) has no pipe." % (key, name), "Connect it or remove it.")

        box = _item_box(item)
        centre = (item["x"], item["y"])
        if kind == "instrument":
            for other_key, other in items.items():
                other_symbol = symbols.SYMBOLS.get(other["symbol"])
                if other_symbol and other_symbol["kind"] == "vessel":
                    ob = _item_box(other)
                    if ob[0] < centre[0] < ob[0] + ob[2] and ob[1] < centre[1] < ob[1] + ob[3]:
                        add("P7", "The instrument %s is drawn inside the vessel %s."
                            % (key, other_key),
                            "Put the bubble beside the vessel and join it with a signal line.")
        if name == "agitator":
            seated = False
            for other in items.values():
                other_symbol = symbols.SYMBOLS.get(other["symbol"])
                if other_symbol and other_symbol["kind"] == "vessel":
                    ob = _item_box(other)
                    if ob[0] <= centre[0] <= ob[0] + ob[2] \
                            and box[1] < ob[1] + ob[3] and ob[1] < box[1] + box[3] + 2:
                        seated = True
            if not seated:
                add("P9", "The agitator %s is not on a vessel." % key,
                    "Put it at the top centre of the vessel it stirs.")
        if name == "motor":
            shaft = _item_ports(item)["shaft"]
            touches = False
            for other_key, other in items.items():
                if other_key == key:
                    continue
                ob = _item_box(other)
                if ob[0] - 3 <= shaft["x"] <= ob[0] + ob[2] + 3 \
                        and ob[1] - 3 <= shaft["y"] <= ob[1] + ob[3] + 3:
                    touches = True
            if not touches and "shaft" not in used:
                add("P10", "The shaft of the motor %s touches nothing." % key,
                    "Put the motor against what it drives, shaft first.")

    for n, row in paths:
        free = "" if row.get("given") else ": there is no free way around it"
        for key in row["crossed"]:
            if items[key].get("symbol") in _screen.PROCESS_EXTRA:
                add("P8", "The text %s lies across pipe %d%s." % (key, n + 1, free),
                    "Move the text beside the pipe.")
            else:
                add("P6", "Pipe %d runs through %s, which it is not connected to%s."
                    % (n + 1, key, free),
                    "Remove `path` and the pipe finds its own way." if row.get("given")
                    else "Move %s, or make room for the pipe to pass." % key)


# ---------------------------------------------------------------------------
# Public: elements
# ---------------------------------------------------------------------------

def check_elements(elements: list[dict[str, Any]], name: str = "", width: float | None = None,
                   height: float | None = None, background: Any = None,
                   level: int | None = None, grid_step: int | None = None,
                   palette: Any = None, waive: Any = None, variables: dict[str, Any] | None = None,
                   alarms: list[dict[str, Any]] | None = None, banner: bool = True,
                   regions: dict[str, Any] | None = None) -> dict[str, Any]:
    """Check the elements of one visualization. `width`, `height` and
    `background` are the page's, when known (`codesys.visu.page` gives
    them). `variables` maps object names to their declarations, for B3 and
    B4. `alarms` is a list of alarms, for A2 and A3. `banner` False is for a
    dialog, which shows no alarm banner. `regions` is the frame of the page
    (`layout.regions`), so that T6 keeps the content out of it."""
    run = _Run()
    waivers = _waivers(run, [(None, waive)])
    pal = palette if isinstance(palette, dict) else tokens.palette(palette)
    elements = [el for el in elements if isinstance(el, dict)]
    _element_rules(run, elements, name or None, width, height, background, level, grid_step,
                   pal, regions, banner, _alarm_vars(alarms))
    if not banner:
        run.skipped("N4", "A dialog shows no alarm banner.")
    _variable_rules(run, _element_uses(elements, name or None), variables)
    _alarm_rules(run, alarms)
    for rule, why in _ELEMENT_ONLY.items():
        run.skipped(rule, why)
    return _result(run, waivers)


_ELEMENT_ONLY = {
    "C5": "The alarm priorities are a matter of the palette: check a screen description.",
    "N1": "Navigation is checked on a screen description, which knows all pages.",
    "N2": "Navigation is checked on a screen description, which knows all pages.",
    "N3": "The frame is compared between the pages of a screen description.",
    "N5": "Navigation is checked on a screen description, which knows all pages.",
    "P1": "The process diagram rules P1 to P12 run on a `process` widget of a screen "
          "description.",
}


def legacy_notes(elements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The notes `codesys.visu.preview` has always given (`design_notes`),
    now produced by the rules of this check."""
    run = _Run()
    _element_rules(run, [el for el in elements if isinstance(el, dict)], None, None, None,
                   None, 3, None, tokens.palette(), None, False)
    notes = []
    first = [r for r in run.findings if r["rule"] != "T3"]
    last = [r for r in run.findings if r["rule"] == "T3"]
    for row in first + last:
        if row.get("_legacy") and row["rule"] in LEGACY_RULES:
            note: dict[str, Any] = {"note": row["_legacy"]}
            if row.get("element") is not None:
                note["element"] = row["element"]
            note["rule"] = row["rule"]
            notes.append(note)
    notes.sort(key=lambda n: 1 if n["rule"] == "C3" else 2 if n["rule"] == "T3" else 0)
    return notes


def greyscale(svg: str) -> str:
    """An SVG with every colour turned into the grey of the same brightness:
    the screen as a person without colour vision sees it."""
    return re.sub(r"#[0-9a-fA-F]{6}\b", lambda m: tokens.grey(m.group(0)) or m.group(0), svg)


# ---------------------------------------------------------------------------
# Public: a screen description
# ---------------------------------------------------------------------------

def _refs(widget: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(values shown, commands) of a widget: {var, ref, label, written, ...}."""
    kind = widget["type"]
    values: list[dict[str, Any]] = []
    commands: list[dict[str, Any]] = []

    def value(ref: Any, label: str = "") -> None:
        if ref is not None and _screen.var_name(ref):
            values.append({"var": _screen.var_name(ref), "label": label,
                           "ref": ref if isinstance(ref, dict) else {}})

    if kind in ("value", "analog"):
        value(widget.get("value"), widget.get("label") or widget.get("title") or "")
        value(widget.get("setpoint"), "setpoint")
    elif kind == "status":
        for item in widget["items"]:
            value(item["var"], item["label"])
    elif kind == "interlocks":
        for item in widget["items"]:
            value(item["var"], item["label"])
    elif kind == "setpoint":
        commands.append({"var": _screen.var_name(widget["value"]), "label": widget.get("label")
                         or widget.get("title") or "Setpoint", "confirm": widget.get("confirm"),
                         "feedback": True, "kind": "setpoint"})
        value(widget.get("actual"), "actual")
    elif kind == "trend":
        for row in widget["series"]:
            value(row["value"], row.get("label") or "")
    elif kind == "buttons":
        for item in widget["items"]:
            commands.append({"var": item.get("var"), "label": item["label"],
                             "confirm": item.get("confirm"), "feedback": item.get("feedback"),
                             "action": item.get("action") or "tap", "open": item.get("open"),
                             "consequential": item.get("consequential"), "kind": "button"})
    elif kind == "switch":
        commands.append({"var": widget["var"], "label": widget.get("label") or "",
                         "confirm": widget.get("confirm"), "feedback": True, "kind": "switch"})
    elif kind == "mode":
        commands.append({"var": widget["var"], "label": widget.get("label") or "Mode",
                         "confirm": widget.get("confirm"), "feedback": True, "kind": "mode"})
    elif kind == "line":
        for station in widget["stations"]:
            value(station.get("value"), station["name"])
    elif kind == "process":
        for item in widget["items"]:
            value(item.get("value"), item.get("tag") or item["id"])
    return values, commands


def check_screen(screen: Any) -> dict[str, Any]:
    """Check a screen description: the description itself, then every page.
    A page with `elements` gets the element rules too."""
    run = _Run()
    screen = _screen.normalise(screen)
    found = _screen.problems(screen)
    if found:
        for problem in found:
            run.add("S1", ERROR, problem, "Correct the description. Nothing else was checked.")
        run.did("S1")
        for rule in RULES:
            if rule not in ("S1", "W1"):
                run.skipped(rule, "The description does not fit, so the check stopped there.")
        return _result(run, [])
    run.did("S1", "W1")
    pages = screen["pages"]
    waivers = _waivers(run, [(None, screen.get("waive"))]
                       + [(page["name"], page.get("waive")) for page in pages])
    panel = tokens.panel(screen.get("panel") or _screen.DEFAULT_PANEL)
    palette = tokens.palette(screen.get("palette"))
    names = {page["name"]: page for page in pages}
    start = screen.get("start") or pages[0]["name"]
    machine = screen.get("machine") or {}
    table = screen.get("variables")
    uses: list[dict[str, Any]] = []
    precision: dict[str, tuple[int, str, str]] = {}

    # ---- C5: the priorities ---------------------------------------------
    run.did("C5")
    alarms_table = [dict(a) for a in palette["alarms"]]
    for row in screen.get("priorities") or []:
        for alarm in alarms_table:
            if alarm["priority"] == row["priority"]:
                alarm.update({k: v for k, v in row.items() if k in ("color", "shape")})
    for problem in tokens.alarm_problems(alarms_table):
        run.add("C5", ERROR, problem,
                "Keep the four priorities of the palette: red square, orange triangle, yellow "
                "inverted triangle, magenta diamond.")

    # ---- navigation ------------------------------------------------------
    run.did("N1", "N2", "N3", "N4", "N5")

    def is_dialog(page: dict[str, Any]) -> bool:
        return page.get("usage") == "dialog"

    def part(page: dict[str, Any], key: str) -> bool:
        return bool((page.get("frame") or {}).get(key, not is_dialog(page)))

    if start not in names:
        run.add("N5", ERROR, "The start page %s is not a page." % start,
                "Name one of: %s." % ", ".join(names))
    in_nav = [p["name"] for p in pages
              if p.get("in_navigation", p.get("level", 2) <= 2 and not is_dialog(p))]
    edges: dict[str, set[str]] = {p["name"]: set() for p in pages}
    for page in pages:
        here = page["name"]

        def target(name: Any, what: str, widget: str | None = None) -> None:
            if not name:
                return
            if name not in names:
                near = difflib.get_close_matches(str(name), list(names), 3, 0.5)
                run.add("N5", ERROR, "%s of %s leads to the page %s, which is not there."
                        % (what, here, name),
                        "Name one of: %s.%s" % (", ".join(names), " Did you mean %s?"
                                                % " or ".join(near) if near else ""),
                        here, widget=widget)
            else:
                edges[here].add(name)

        if page.get("parent"):
            if page["parent"] not in names:
                target(page["parent"], "`parent`")
            elif part(page, "navigation"):
                edges[here].add(page["parent"])
        if part(page, "navigation"):
            edges[here].update(n for n in in_nav if n != here)
            if start in names:
                edges[here].add(start)
        for widget in page.get("widgets") or []:
            if widget["type"] == "buttons":
                for item in widget["items"]:
                    target(item.get("open"), "The button %s" % item["label"], widget["id"])
            elif widget["type"] == "line":
                for station in widget["stations"]:
                    target(station.get("page"), "The station %s" % station["name"], widget["id"])
            elif widget["type"] == "process":
                for item in widget["items"]:
                    target(item.get("page"), "The item %s" % item["id"], widget["id"])
    distance = {start: 0} if start in names else {}
    queue = [start] if start in names else []
    while queue:
        here = queue.pop(0)
        for there in sorted(edges[here]):
            if there not in distance:
                distance[there] = distance[here] + 1
                queue.append(there)
    for page in pages:
        here = page["name"]
        if start in names and here not in distance:
            run.add("N1", ERROR, "The page %s cannot be reached from the start page %s."
                    % (here, start),
                    "Put it into the navigation (`in_navigation`), or open it from a button, "
                    "a station or a process item (`open`, `page`).", here)
        elif distance.get(here, 0) > 3:
            run.add("N2", WARNING, "The page %s is %d steps from the start page."
                    % (here, distance[here]),
                    "Every page is reachable in at most three steps: put it into the "
                    "navigation or open it from a page nearer the start.", here)
        if not is_dialog(page) and here != start and not part(page, "navigation"):
            back = {start, page.get("parent")} & edges[here]
            if not back:
                run.add("N1", ERROR, "The page %s has no navigation and no way back." % here,
                        "Keep the frame's navigation, or add a button that opens %s."
                        % (page.get("parent") or start), here)
        if not is_dialog(page) and not part(page, "banner"):
            run.add("N4", ERROR, "The page %s has the alarm banner turned off." % here,
                    "The banner is on every page: remove `frame.banner: false`.", here)
    plain = [p for p in pages if not is_dialog(p)]
    if plain:
        first = plain[0]
        for page in plain[1:]:
            differs = [key for key in ("title", "navigation", "commands")
                       if part(page, key) != part(first, key)]
            if (page.get("grid") or None) != (first.get("grid") or None):
                differs.append("grid")
            if differs:
                run.add("N3", WARNING, "The frame of %s differs from %s in: %s."
                        % (page["name"], first["name"], ", ".join(differs)),
                        "Keep title, banner, navigation, commands and grid the same on "
                        "every page.", page["name"])
    frame_boxes: dict[str, tuple[str, tuple]] = {}
    for page in plain:
        for el in page.get("elements") or []:
            name = str(el.get("name") or "")
            if name.startswith("frame__"):
                seen = frame_boxes.setdefault(name, (page["name"], _box(el)))
                if seen[1] != _box(el):
                    run.add("N3", WARNING, "%s sits at %s on %s and at %s on %s."
                            % (name, list(seen[1]), seen[0], list(_box(el)), page["name"]),
                            "A frame element has the same place on every page.",
                            page["name"], name)

    # ---- machine commands -----------------------------------------------
    run.did("A5", "A6", "A7", "A8", "A4", "L4", "T4", "T6", "T7")
    confirm = machine.get("confirm")
    machine_commands = [key for key in ("start", "stop", "reset") if machine.get(key)]
    if machine.get("mode"):
        machine_commands.append("mode")
    for key in machine_commands:
        var = machine["mode"]["var"] if key == "mode" else machine[key]
        uses.append({"var": var, "written": True, "format": None, "element": "machine." + key})
        confirmed = key in confirm if confirm is not None else key in ("stop", "mode")
        if key in ("stop", "mode") and not confirmed:
            run.add("A5", WARNING, "The machine command %s is not confirmed." % key,
                    "Leave it in `machine.confirm` (stop and mode are confirmed by default).",
                    element="machine." + key)
        if key in ("start", "reset") and confirmed and key == "reset":
            run.add("A5", INFO, "The machine command reset is confirmed.",
                    "Do not confirm routine actions.", element="machine.reset")
        if _ESTOP.search(str(var)):
            run.add("A7", ERROR, "The machine command %s writes %s, which looks like an "
                    "emergency stop." % (key, var),
                    "Emergency stop is hardware. Never put it on a screen.",
                    element="machine." + key)
    for state in machine.get("states") or []:
        uses.append({"var": state["on"], "written": False, "format": None,
                     "element": "machine.states"})

    # ---- pages -----------------------------------------------------------
    shown_vars = {value["var"] for page in pages for widget in page.get("widgets") or []
                  for value in _refs(widget)[0]}
    for page in pages:
        here = page["name"]
        dialog = is_dialog(page)
        level = page.get("level", 2)
        parts = _screen.frame_parts(screen, page)
        nav, cmds = parts["navigation"], parts["commands"]
        try:
            grid = layout.check_grid(panel, page.get("grid"), nav, cmds)
        except ValueError as exc:
            run.add("T6", ERROR, "%s: %s" % (here, exc), "Use the default grid or a coarser one.",
                    here)
            grid = None
        taken: dict[tuple[int, int], str] = {}
        commands_n = len(machine_commands) if cmds and not dialog else 0
        live = 0
        for widget in page.get("widgets") or []:
            wid = widget["id"]
            if grid is not None and not dialog:
                try:
                    layout.tile(panel, widget["at"], list(grid), nav, cmds)
                except ValueError as exc:
                    run.add("T6", ERROR, "The widget %s: %s" % (wid, exc),
                            "Keep `at` inside the grid of %d by %d." % grid, here, widget=wid)
                else:
                    clash = sorted({taken[c] for c in layout.cells(widget["at"]) if c in taken})
                    if clash:
                        run.add("T4", ERROR, "The widgets %s and %s take the same cells."
                                % (wid, " and ".join(clash)),
                                "Give each widget cells of its own.", here, widget=wid)
                    for cell in layout.cells(widget["at"]):
                        taken.setdefault(cell, wid)
            values, cmd_list = _refs(widget)
            live += len(values)
            commands_n += len(cmd_list)
            if widget.get("blink") and widget["type"] != "alarms":
                run.add("A4", WARNING, "The widget %s blinks." % wid,
                        "Only an unacknowledged alarm blinks. Remove `blink`.", here, widget=wid)
            for value in values:
                ref = value["ref"]
                needs = None
                if widget["type"] in ("analog", "trend") or (
                        widget["type"] == "value" and ("min" in ref or "max" in ref)):
                    needs = "number"
                elif widget["type"] in ("status", "interlocks"):
                    needs = "bool"
                uses.append({"var": value["var"], "page": here, "widget": wid, "written": False,
                             "format": None, "needs": needs})
                if ref.get("quality"):
                    uses.append({"var": ref["quality"], "page": here, "widget": wid,
                                 "written": False, "format": None})
                if widget["type"] in ("value", "analog", "trend", "setpoint") and ref \
                        and "unit" not in ref:
                    run.add("L4", INFO, "%s on %s has no unit." % (value["var"], wid),
                            "Give `unit`, or \"unit\": \"\" for a number without one.",
                            here, widget=wid)
                if "decimals" in ref:
                    if ref["decimals"] > 3:
                        run.add("L4", WARNING, "%s on %s is shown with %d decimals."
                                % (value["var"], wid, ref["decimals"]),
                                "Show the precision the process needs, 3 decimals at most.",
                                here, widget=wid)
                    first = precision.setdefault(value["var"], (ref["decimals"], here, wid))
                    if first[0] != ref["decimals"]:
                        run.add("L4", WARNING, "%s is shown with %d decimals on %s (%s) and "
                                "with %d on %s (%s)." % (value["var"], first[0], first[2],
                                                         first[1], ref["decimals"], wid, here),
                                "Show one variable with the same decimals everywhere.",
                                here, widget=wid)
                if widget["type"] == "analog" and ref and not ("min" in ref and "max" in ref):
                    run.add("L4", WARNING, "The analog indicator %s has no range for %s."
                            % (wid, value["var"]),
                            "Give `min` and `max`, and `lo` and `hi` for the normal band.",
                            here, widget=wid)
            for cmd in cmd_list:
                label = str(cmd.get("label") or "")
                if cmd.get("var"):
                    uses.append({"var": cmd["var"], "page": here, "widget": wid,
                                 "written": True, "format": None,
                                 "needs": {"setpoint": "number", "switch": "bool",
                                           "button": "bool"}.get(cmd["kind"])})
                    if isinstance(cmd.get("feedback"), str):
                        uses.append({"var": cmd["feedback"], "page": here, "widget": wid,
                                     "written": False, "format": None})
                if _ESTOP.search(label + " " + str(cmd.get("var") or "")):
                    run.add("A7", ERROR, "%s on %s looks like an emergency stop." % (label, wid),
                            "Emergency stop is hardware. Never put it on a screen.",
                            here, widget=wid)
                    continue
                consequential = cmd["kind"] == "mode" or (cmd.get("var") and (
                    _CONSEQUENT.search(label) or cmd.get("consequential")))
                if consequential and not cmd.get("confirm"):
                    run.add("A5", WARNING, "%s on %s acts without a confirmation."
                            % (label or "The command", wid),
                            "Set `confirm: true`: it stops, changes a mode or bypasses.",
                            here, widget=wid)
                if cmd.get("confirm") and (cmd.get("open") and not cmd.get("var")
                                           or _ROUTINE.search(label)):
                    run.add("A5", INFO, "%s on %s is a routine command with a confirmation."
                            % (label, wid),
                            "Do not confirm routine actions: people learn to press OK without "
                            "reading.", here, widget=wid)
                if cmd["kind"] == "button" and cmd.get("action") == "toggle" \
                        and _START.search(label) and _STOP.search(label):
                    run.add("A6", WARNING, "%s on %s is one button for two commands."
                            % (label, wid),
                            "Make two buttons, Start and Stop, in a fixed order.",
                            here, widget=wid)
                if cmd["kind"] == "button" and cmd.get("var") and not cmd.get("feedback"):
                    if cmd["var"] not in shown_vars:
                        run.add("A8", INFO, "%s on %s has no `feedback`: nothing shows that "
                                "the command was taken." % (label, wid),
                                "Give `feedback`, the BOOL that is TRUE once the command has "
                                "had its effect.", here, widget=wid)
            if widget["type"] == "process":
                _process_rules(run, widget, here)
                for item in widget["items"]:
                    for key in ("on", "fault", "manual"):
                        if item.get(key):
                            uses.append({"var": item[key], "page": here, "widget": wid,
                                         "written": False, "format": None})
            if widget["type"] == "line":
                for station in widget["stations"]:
                    for key in ("on", "fault", "manual"):
                        if station.get(key):
                            uses.append({"var": station[key], "page": here, "widget": wid,
                                         "written": False, "format": None})
        if level <= 2 and not dialog:
            if live > 20:
                run.add("T7", WARNING, "The page %s shows %d live values." % (here, live),
                        "Keep to about 20 on a level %d page: move detail to a level 3 page."
                        % level, here)
            if commands_n > 10:
                run.add("T7", WARNING, "The page %s has %d commands." % (here, commands_n),
                        "Keep to about 10 on a level %d page." % level, here)
        elements = [el for el in page.get("elements") or [] if isinstance(el, dict)]
        if elements:
            regions = None if dialog else layout.shown(layout.regions(panel, nav, cmds), parts)
            _element_rules(run, elements, here,
                           None if dialog else panel["width"], None if dialog else panel["height"],
                           palette["background"], level, panel["step"], palette, regions, False,
                           _alarm_vars(screen.get("alarms")))
            uses.extend(_element_uses(elements, here))
    for rule in ("C1", "C2", "C3", "C4", "C6", "C7", "L1", "L2", "L3", "L5", "L6", "T1", "T2",
                 "T3", "T5", "B1", "B2", "G1"):
        run.skipped(rule, "This rule looks at elements. The description has none: it runs on "
                          "the built page (`visu`) or on a page with `elements`.")
    if not any(w["type"] == "process" for p in pages for w in p.get("widgets") or []):
        for i in range(1, 13):
            run.skipped("P%d" % i, "The description has no process diagram.")

    for alarm in screen.get("alarms") or []:
        uses.append({"var": alarm["var"], "written": False, "format": None,
                     "element": "alarm %s" % alarm.get("id", alarm["text"])})
    run.did("A1")
    _alarm_rules(run, screen.get("alarms") if "alarms" in screen else None)
    # A faceplate names its equipment by a parameter (inst.xRun). With a
    # type the parameter stands for the type; without one the page is made
    # once for each instance, and each copy is checked when it is planned.
    faces = {p["name"]: _screen.face_of(p) for p in pages if _screen.face_of(p)}
    _variable_rules(run, [use for use in uses if use.get("page") not in faces], table)
    if table is not None:
        lookup = {str(k).lower(): v for k, v in table.items()}
        for name, face in faces.items():
            entries = lookup.get(str(face["type"] or "").lower())
            if entries:
                _variable_rules(run, [use for use in uses if use.get("page") == name],
                                dict(table, **{face["param"]: entries}))
        for site in _screen.open_sites(screen):
            face = faces.get(site["target"])
            if not face or not site["instance"]:
                continue
            got = resolve(site["instance"], table)
            where = {"page": site["page"], "widget": site["widget"]}
            if got["found"] is False:
                run.add("B3", ERROR, "%s: %s" % (site["instance"], got["problem"]),
                        "Name the instance the faceplate %s is to show." % site["target"],
                        **where)
            elif got["found"] and face["type"] and lookup.get(str(face["type"]).lower()) \
                    and str(got["type"]).lower() != str(face["type"]).lower():
                run.add("B3", ERROR, "%s is a %s, and the faceplate %s takes a %s."
                        % (site["instance"], got["type"], site["target"], face["type"]),
                        "Open the faceplate of that type, or name an instance of %s."
                        % face["type"], **where)
    return _result(run, waivers)

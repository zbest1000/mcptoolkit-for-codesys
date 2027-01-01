"""The components of a page: each compiles to named native elements.

A widget of the screen description becomes a list of element descriptions
in the form `codesys.visu.add_elements` takes. Every element is named
`<widget id>__<part>`, so a built page stays ordinary elements that can be
read, checked and changed one at a time, and one widget is found again as
one thing.

Real CODESYS elements are used where they were proven on V3.5 SP22: the
Button, the numeric input dialog with limits (a `write_variable` action),
the alarm table, the alarm banner and the trend. Where a CODESYS does not
have one of them the component falls back to plain elements and the plan
says so.

Everything follows ISA-101: grey is normal, a state is shown by brightness
and a word, and an alarm by the colour, the shape and the number of its
priority.

The process diagram is drawn by `process.py`. A faceplate is a dialog page
with `faceplate`: what opens it gives the instance (`open_action`).

The idea of a page made of cards (a value with its scale, a status list, a
set-point, a line of stations) follows johannesPettersson80/
codesys-mcp-toolkit (MIT licence). The drawing, the names, the alarm marks
and the code are ours.
"""
from __future__ import annotations

import math
from typing import Any, Callable

from . import symbols, text as _text, tokens
from .helper_st import Helper, st_real, st_string, st_value
from .screen import var_name

CONFIRM_DIALOG = "Dlg_Confirm"
IMAGE_POOL = "IP_HMI"
USER_VARIABLE = "VisuElems.CurrentUserName"
CLOCK = "%t[HH:mm:ss]"
SERIES_COLOURS = ("#1A1A1A", "#2F6DB5", "#00838F", "#6D4C41", "#455A64", "#5E35B1")
SERIES_COLOURS_DARK = ("#F2F2F2", "#5B9BE0", "#4DD0E1", "#BCAAA4", "#B0BEC5", "#B39DDB")
_INTS = ("SINT", "INT", "DINT", "LINT", "USINT", "UINT", "UDINT", "ULINT", "BYTE", "WORD",
         "DWORD", "LWORD")
_REALS = ("REAL", "LREAL")
_STRINGS = ("STRING", "WSTRING")

# Shapes of the four alarm priorities in a box of 1 by 1.
_SHAPES = {
    "square": [(0.08, 0.08), (0.92, 0.08), (0.92, 0.92), (0.08, 0.92)],
    "triangle": [(0.5, 0.02), (0.98, 0.94), (0.02, 0.94)],
    "inverted_triangle": [(0.02, 0.06), (0.98, 0.06), (0.5, 0.98)],
    "diamond": [(0.5, 0.0), (1.0, 0.5), (0.5, 1.0), (0.0, 0.5)],
}


def line_height(size: float) -> int:
    """The height one line of text of `size` pixels needs, even."""
    need = int(math.ceil(size * _text.LINE_HEIGHT))
    return need + (need % 2)


def text_width(words: str, size: float, bold: bool = False) -> int:
    """The width an element needs to show `words` on one line."""
    return int(math.ceil(_text.width(words, size, bold))) + 8


def _even(value: float) -> int:
    v = int(value)
    return v - (v % 2)


class Problem(Exception):
    """A widget that cannot be drawn as described. The text says why and
    what to do."""


class Page:
    """What a component draws on: the panel, the palette, the sizes, the
    helper program and the list of elements of the page being made."""

    def __init__(self, panel: dict[str, Any], palette: dict[str, Any], helper: Helper,
                 types: dict[str, str] | None = None, native: dict[str, bool] | None = None,
                 alarms: list[dict[str, Any]] | None = None,
                 groups: list[str] | None = None, pages: dict[str, dict[str, Any]] | None = None):
        self.panel = panel
        self.pal = palette
        self.helper = helper
        self.types = types
        self.native = dict({"banner": True, "table": True, "trend": True}, **(native or {}))
        self.alarms = alarms or []
        self.groups = groups or []
        self.pages = pages or {}
        k = panel["k"]
        self.k = k
        self.font = tokens.type_scale(k)
        self.touch = tokens.space("touch", k)
        self.touch += self.touch % 2
        self.gap = max(tokens.MIN_TOUCH_GAP_PX, _even(tokens.space("touch_gap", k)))
        self.inset = max(4, _even(tokens.space("inset", k)))
        self.badge_px = max(20, _even(tokens.space("badge", k)))
        self.elements: list[dict[str, Any]] = []
        self.problems: list[str] = []
        self.notes: list[str] = []
        self.trends: list[dict[str, Any]] = []
        self.images: dict[str, str] = {}
        self.confirm_texts: list[str] = []
        # The dialog a confirmed command opens, and what it is given besides
        # the question and the number of the command.
        self.confirm: tuple[str, dict[str, str]] = (CONFIRM_DIALOG, {})
        self.widget = ""
        self.page_name = ""
        self.place = ""
        self.access: dict[str, str] | None = None
        # The orientation the analog indicators of this page share, by widget id.
        self.orient: dict[str, str] = {}
        self.dark = (tokens.luminance(palette["background"]) or 0) < 0.3

    # ---- names and fonts ---------------------------------------------------
    def name(self, part: str) -> str:
        return "%s__%s" % (self.widget, part)

    def fnt(self, role: str, colour: str | None = None, bold: bool = False) -> dict[str, Any]:
        return {"name": tokens.FONT, "size": self.font[role], "bold": bool(bold),
                "italic": False, "color": colour or self.pal["text"]}

    def problem(self, sentence: str) -> None:
        self.problems.append("%s: %s" % (self.place, sentence) if self.place else sentence)

    def add(self, el: dict[str, Any]) -> dict[str, Any]:
        if self.access and (el.get("actions") or el.get("tap_variable")
                            or el.get("toggle_variable") or el.get("type") == "Button"):
            el["access"] = dict(self.access)
        self.elements.append(el)
        return el

    # ---- element makers -----------------------------------------------------
    def rect(self, part: str, x: int, y: int, w: int, h: int, fill: str | None = None,
             frame: str | None = None, **more: Any) -> dict[str, Any]:
        el = {"type": "Rectangle", "name": self.name(part), "x": int(x), "y": int(y),
              "width": int(w), "height": int(h),
              "fill_color": fill or "transparent", "frame_color": frame or "transparent"}
        el.update(more)
        return self.add(el)

    def words(self, part: str, x: int, y: int, w: int, h: int, words: str, role: str = "label",
              colour: str | None = None, align: str = "left", bold: bool = False,
              wrap: bool = False, **more: Any) -> dict[str, Any]:
        """A text without a box of its own. A text that does not fit on
        one line is wrapped when there is room for the lines, and reported
        when there is not."""
        size = self.font[role]
        el = {"type": "Rectangle", "name": self.name(part), "x": int(x), "y": int(y),
              "width": int(w), "height": int(h), "text": words,
              "font": self.fnt(role, colour or self.pal["text"], bold),
              "fill_color": "transparent", "frame_color": "transparent", "h_align": align}
        shown = _text.shown(words, bool(more.get("text_variable")))
        if shown is not None:
            need = max(_text.width(part_, size, bold) for part_ in shown.split("\n"))
            room = w - 8
            if need > room:
                lines = int(math.ceil(need / max(1.0, room)))
                longest = max(_text.width(word, size, bold) for word in shown.split())
                if (wrap or " " in shown) and longest <= room \
                        and lines * size * _text.LINE_HEIGHT <= h + 0.5:
                    el["wrap"] = "wrap"
                else:
                    self.problem("the text %r needs %d px and has %d. Shorten it or give "
                                 "the widget more cells." % (words, int(need + 8.5), w))
            elif wrap and "\n" not in shown:
                pass
        if size * _text.LINE_HEIGHT > h + 0.5:
            self.problem("the text %r needs %d px of height and has %d."
                         % (words, line_height(size), h))
        el.update(more)
        return self.add(el)

    def button(self, part: str, x: int, y: int, w: int, h: int, label: str, **more: Any) -> dict[str, Any]:
        """A real Button, with an outline behind it: the Button of CODESYS
        has a face colour and no frame."""
        self.rect(part + "_edge", x - 1, y - 1, w + 2, h + 2, self.pal["button_outline"],
                  self.pal["button_outline"])
        size = self.font["body"]
        need = max(_text.width(word, size) for word in label.split()) if label.split() else 0
        el = {"type": "Button", "name": self.name(part), "x": int(x), "y": int(y),
              "width": int(w), "height": int(h), "text": label,
              "color": self.pal["button"], "font": self.fnt("body", self.pal["button_text"])}
        full = _text.width(label, size)
        if full > w - 10:
            # The lines as CODESYS breaks them: at the spaces.
            lines = len(_text.lines(label, size, False, w))
            if need <= w - 10 and lines * size * _text.LINE_HEIGHT <= h - 2:
                el["wrap"] = "wrap"
            else:
                self.problem("the button text %r needs %d px and has %d. Shorten it or give "
                             "the widget more cells." % (label, int(full + 10.5), w))
        el.update(more)
        return self.add(el)

    def polygon(self, part: str, points: list[tuple[float, float]], fill: str,
                frame: str | None = None, **more: Any) -> dict[str, Any]:
        el = {"type": "Polygon", "name": self.name(part),
              "points": [[int(round(px)), int(round(py))] for px, py in points],
              "fill_color": fill, "frame_color": frame or fill}
        el.update(more)
        return self.add(el)

    def line(self, part: str, x1: float, y1: float, x2: float, y2: float,
             colour: str | None = None, width: int = 2, **more: Any) -> dict[str, Any]:
        el = {"type": "Line", "name": self.name(part),
              "points": [[int(round(x1)), int(round(y1))], [int(round(x2)), int(round(y2))]],
              "color": colour or self.pal["line"], "line_width": width}
        el.update(more)
        return self.add(el)

    def badge(self, part: str, x: int, y: int, size: int, priority: int, shown: str,
              hidden: str, **more: Any) -> None:
        """The mark of an alarm priority: its shape in its colour with its
        number. `shown` is the expression that is TRUE while it shows and
        `hidden` the one that is TRUE while it does not."""
        alarm = tokens.alarm(self.pal, priority)
        points = [(x + px * size, y + py * size) for px, py in _SHAPES[alarm["shape"]]]
        self.polygon(part, points, alarm["color"], self.pal["alarm_outline"],
                     alarm_variable=shown, alarm_fill_color=alarm["color"],
                     alarm_frame_color=self.pal["alarm_outline"], invisible_variable=hidden,
                     **more)
        centre = {"triangle": 0.64, "inverted_triangle": 0.40}.get(alarm["shape"], 0.5)
        box = max(18, size - 2)
        cx, cy = x + size / 2.0, y + size * centre
        # The number grows with the mark, so it is read on a large panel too.
        font = dict(self.fnt("small", alarm["on_color"], True),
                    size=max(tokens.MIN_TEXT_PX, int(size * 0.6)))
        el = {"type": "Rectangle", "name": self.name(part + "_n"),
              "x": int(cx - box / 2.0), "y": int(cy - box / 2.0), "width": box, "height": box,
              "text": str(priority), "font": font, "fill_color": "transparent",
              "frame_color": "transparent", "h_align": "center", "invisible_variable": hidden}
        el.update(more)
        self.add(el)

    # ---- values ---------------------------------------------------------------
    def kind_of(self, variable: str) -> str | None:
        if self.types is None:
            return "REAL"
        found = self.types.get(variable)
        return found.upper() if isinstance(found, str) else None

    def number(self, ref: Any) -> tuple[str, str, dict[str, Any]]:
        """(text with a placeholder and the unit, the variable to bind, the
        reference as an object) for a value shown as a number."""
        info = ref if isinstance(ref, dict) else {"var": ref}
        variable = info["var"]
        kind = self.kind_of(variable)
        unit = str(info.get("unit") or "")
        tail = (" " + unit.replace("%", "%%")) if unit else ""
        if kind in _INTS and "decimals" not in info:
            return "%d" + tail, variable, info
        if kind in _STRINGS:
            return "%s", variable, info
        if kind == "BOOL":
            self.problem("%s is a BOOL and cannot be shown as a number. Show it in a "
                         "`status` widget." % variable)
        decimals = int(info.get("decimals", 1))
        bound = variable if kind in _REALS else self.helper.real(variable)
        return "%%.%df%s" % (decimals, tail), bound, info

    def is_bool(self, variable: str) -> bool:
        return self.types is not None and self.kind_of(variable) == "BOOL"


# ---------------------------------------------------------------------------
# An alarm mark in the corner of a button
# ---------------------------------------------------------------------------

# The clear space between a corner mark and the word of its button.
MARK_GAP = 2


def corner_mark_px(page: Page) -> int:
    """The side of the alarm mark in the top right corner of a button.
    Small, and never so small that the number is lost in the outline."""
    return max(22, _even(18 * page.k))


def corner_mark_box(page: Page, x: int, y: int, w: int) -> tuple[int, int, int, int]:
    """(left, top, right, bottom) of the corner a mark takes on a button
    at x, y that is `w` wide: one pixel inside its top and right edges."""
    b = corner_mark_px(page)
    return x + w - b - 1, y + 1, x + w - 1, y + 1 + b


def label_lines(page: Page, label: str, w: int) -> tuple[float, int]:
    """(width of the widest line, number of lines) of the word of a button
    `w` wide: one line when it fits, else broken at its spaces."""
    size = page.font["body"]
    full = _text.width(label, size)
    if full <= max(1.0, w - 10):
        return full, 1
    rows = _text.lines(label, size, False, w)
    return max(_text.width(row, size) for row in rows), len(rows)


def label_beside_mark(page: Page, label: str, w: int, h: int) -> tuple[bool, bool]:
    """Where the word of a button w by h can stand when an alarm mark
    takes its top right corner: (in the middle, as on a button without a
    mark; low, in the band under the mark). The word is measured, and a
    word that does not fit on one line is broken at its spaces, as
    CODESYS breaks it: it is as wide as its widest line and as high as
    its lines. Neither is a word that does not fit beside its mark."""
    size = page.font["body"]
    wide, lines = label_lines(page, label, w)
    high = lines * size * _text.LINE_HEIGHT
    b = corner_mark_px(page)
    mark_left, mark_bottom = w - b - 1, 1 + b
    middle = (w + wide) / 2.0 + MARK_GAP <= mark_left \
        or (h - high) / 2.0 >= mark_bottom + MARK_GAP
    low = mark_bottom + MARK_GAP + high <= h
    return middle, low


def _not(expression: str) -> str:
    expression = expression.strip()
    if expression.upper().startswith("NOT ") and "(" not in expression \
            and " " not in expression[4:].strip():
        return expression[4:].strip()
    simple = all(c.isalnum() or c in "._[]" for c in expression)
    return "NOT %s" % expression if simple else "NOT (%s)" % expression


def _on(variable: str, invert: bool = False) -> tuple[str, str]:
    """(expression that is TRUE while on, expression that is TRUE while off)."""
    return (_not(variable), variable) if invert else (variable, _not(variable))


# ---------------------------------------------------------------------------
# The card every widget sits on
# ---------------------------------------------------------------------------

def _card(page: Page, widget: dict[str, Any], box: dict[str, int],
          title: str | None = None) -> dict[str, int]:
    """Draw the card and its title. Returns the room inside."""
    page.rect("card", box["x"], box["y"], box["width"], box["height"], page.pal["panel"],
              page.pal["track"])
    inset = page.inset
    x, y = box["x"] + inset, box["y"] + inset
    w, h = box["width"] - 2 * inset, box["height"] - 2 * inset
    heading = widget.get("title") if title is None else title
    if heading:
        th = line_height(page.font["label"])
        page.words("title", x, y, w, th, heading, "label", page.pal["label"])
        y += th + 4
        h -= th + 4
    return {"x": x, "y": y, "width": w, "height": h}


def _need(page: Page, body: dict[str, int], width: int, height: int, what: str) -> bool:
    if body["width"] < width or body["height"] < height:
        page.problem("%s needs %d by %d px inside its card and has %d by %d. Give it more "
                     "cells in `at`." % (what, width, height, body["width"], body["height"]))
        return False
    return True


# ---------------------------------------------------------------------------
# value
# ---------------------------------------------------------------------------

def value(page: Page, widget: dict[str, Any], box: dict[str, int]) -> None:
    ref = widget["value"]
    info = ref if isinstance(ref, dict) else {"var": ref}
    label = widget.get("title") or widget.get("label") or info.get("label") or info["var"]
    body = _card(page, widget, box, label)
    shown, bound, info = page.number(ref)
    variable = info["var"]
    state_h = line_height(page.font["label"])
    has_state = "min" in info and "max" in info
    big = "value_large" if body["height"] >= line_height(page.font["value_large"]) \
        + (state_h if has_state else 0) else "value"
    vh = line_height(page.font[big])
    if not _need(page, body, 48, vh + (state_h if has_state else 0), "A value"):
        return
    more: dict[str, Any] = {"text_variable": bound}
    quality = info.get("quality")
    if quality:
        more["invisible_variable"] = _not(quality)
        page.words("bad", body["x"], body["y"], body["width"], vh, "****", big, bold=True,
                   invisible_variable=quality)
    page.words("value", body["x"], body["y"], body["width"], vh, shown, big, bold=True, **more)
    if has_state:
        outside = "%s < %s OR %s > %s" % (variable, st_real(info["min"]), variable,
                                          st_real(info["max"]))
        flag = page.helper.flag(outside)
        page.words("range", body["x"], body["y"] + vh, body["width"], state_h, "Out of range",
                   "label", invisible_variable=_not(flag))


# ---------------------------------------------------------------------------
# analog: the moving analog indicator of ISA-101
# ---------------------------------------------------------------------------

LIMIT_KINDS = {"hihi": "upper", "hi": "upper", "lo": "lower", "lolo": "lower"}


def limit_alarm(alarms: list[dict[str, Any]], variable: str, key: str,
                number: Any) -> dict[str, Any] | None:
    """The alarm of the description that the limit `key` of a value stands
    for: the same variable, the same direction and the same number. None
    when no alarm is configured there: a limit without an alarm is a line
    on the scale and nothing more."""
    for alarm in alarms:
        limit = alarm.get("limit")
        if alarm.get("var") == variable and alarm.get("kind") == LIMIT_KINDS[key] \
                and isinstance(limit, (int, float)) and not isinstance(limit, bool) \
                and abs(float(limit) - float(number)) < 1e-9:
            return alarm
    return None


def fault_priority(page: Page, expression: str, given: Any, what: str) -> int:
    """The priority of the alarm mark of a fault: the one given, else that
    of the alarm of the description on the same variable. Without either
    the mark shows High, and a note says that no alarm stands behind it."""
    if given:
        return int(given)
    for alarm in page.alarms:
        if alarm.get("var") == expression and (alarm.get("kind") or "digital") == "digital":
            return int(alarm["priority"])
    note = ("%s: the alarm mark of %s shows priority 2. No alarm of the description watches "
            "%s: describe the alarm, or give `priority`." % (page.place, what, expression))
    if note not in page.notes:
        page.notes.append(note)
    return 2


def _body_of(page: Page, box: dict[str, int], heading: Any) -> dict[str, int]:
    """The room inside a card, as _card leaves it."""
    inset = page.inset
    w, h = box["width"] - 2 * inset, box["height"] - 2 * inset
    if heading:
        h -= line_height(page.font["label"]) + 4
    return {"width": w, "height": h}


def _analog_needs(page: Page, info: dict[str, Any], shown: str) -> dict[str, tuple[int, int]]:
    """The room an analog indicator needs inside its card, each way."""
    vh = line_height(page.font["value"])
    lh = line_height(page.font["label"])
    track = max(16, _even(20 * page.k))
    mark = max(10, _even(12 * page.k))
    b = page.badge_px
    low, high = float(info["min"]), float(info["max"])
    span_text = max(text_width(_scale_text(low, info), page.font["label"]),
                    text_width(_scale_text(high, info), page.font["label"]))
    need_w = mark + 2 + track + 2 + b + 4 + span_text
    return {
        "vertical": (int(max(need_w, text_width(_text.sample(shown) or "0",
                                                page.font["value"]))),
                     vh + 4 + max(64, 2 * lh + 8)),
        "horizontal": (96 + b, vh + 2 + b + 2 + track + mark + 2 + lh)}


def _own_orientation(body: dict[str, int]) -> str:
    return "vertical" if body["height"] >= body["width"] * 0.9 else "horizontal"


def share_orientation(page: Page, placed: list[tuple[dict[str, Any], dict[str, int]]]) -> None:
    """One orientation for the analog indicators of a page that were not
    given one. Each card alone would pick by its own shape, and a page
    then shows bars standing and lying side by side. When the cards
    disagree, all take the way every card has the room for."""
    rows = []
    for widget, box in placed:
        if widget.get("type") != "analog" or widget.get("orientation"):
            continue
        ref = widget["value"]
        info = ref if isinstance(ref, dict) else {"var": ref}
        try:
            if "min" not in info or "max" not in info \
                    or float(info["max"]) <= float(info["min"]):
                continue
        except (TypeError, ValueError):
            continue
        heading = widget.get("title") or widget.get("label") or info.get("label") or info["var"]
        body = _body_of(page, box, heading)
        unit = str(info.get("unit") or "")
        shown = "%%.%df%s" % (int(info.get("decimals", 1)),
                              (" " + unit.replace("%", "%%")) if unit else "")
        rows.append((widget["id"], body, _analog_needs(page, info, shown)))
    ways = [_own_orientation(body) for _id, body, _needs in rows]
    if len(set(ways)) < 2:
        return
    first = max(set(ways), key=lambda way: (ways.count(way), way == "vertical"))
    for way in (first, "horizontal" if first == "vertical" else "vertical"):
        if all(body["width"] >= needs[way][0] and body["height"] >= needs[way][1]
               for _id, body, needs in rows):
            for wid, _body, _needs in rows:
                page.orient[wid] = way
            return


def analog(page: Page, widget: dict[str, Any], box: dict[str, int]) -> None:
    ref = widget["value"]
    info = ref if isinstance(ref, dict) else {"var": ref}
    label = widget.get("title") or widget.get("label") or info.get("label") or info["var"]
    body = _card(page, widget, box, label)
    if "min" not in info or "max" not in info or float(info["max"]) <= float(info["min"]):
        page.problem("an analog indicator needs `min` and `max` on its value, with max above "
                     "min: {\"var\": ..., \"min\": 0, \"max\": 100}.")
        return
    shown, bound, info = page.number(ref)
    variable = info["var"]
    low, high = float(info["min"]), float(info["max"])
    vertical = (widget.get("orientation") or page.orient.get(widget.get("id", ""))
                or _own_orientation(body)) == "vertical"
    vh = line_height(page.font["value"])
    lh = line_height(page.font["label"])
    track = max(16, _even(20 * page.k))
    mark = max(10, _even(12 * page.k))            # the pointer
    b = page.badge_px
    span_text = max(text_width(_scale_text(low, info), page.font["label"]),
                    text_width(_scale_text(high, info), page.font["label"]))
    if vertical:
        need_w = mark + 2 + track + 2 + b + 4 + span_text
        if not _need(page, body, max(need_w, text_width(_text.sample(shown) or "0", page.font["value"])),
                     vh + 4 + max(64, 2 * lh + 8), "A vertical analog indicator"):
            return
        page.words("value", body["x"], body["y"], body["width"], vh, shown, "value", bold=True,
                   text_variable=bound)
        length = _even(body["height"] - vh - 4 - b)
        top = body["y"] + vh + 4 + b // 2
        left = body["x"] + mark + 2

        def at(along: float, across: float) -> tuple[float, float]:
            return left + across, top + length - along
        scale_x = left + track + 2 + b + 4
        page.words("max", scale_x, top - lh // 2, body["x"] + body["width"] - scale_x, lh,
                   _scale_text(high, info), "label", page.pal["label"])
        page.words("min", scale_x, top + length - lh // 2, body["x"] + body["width"] - scale_x,
                   lh, _scale_text(low, info), "label", page.pal["label"])
    else:
        need_w = 96 + b
        if not _need(page, body, need_w, vh + 2 + b + 2 + track + mark + 2 + lh,
                     "A horizontal analog indicator"):
            return
        page.words("value", body["x"], body["y"], body["width"], vh, shown, "value", bold=True,
                   text_variable=bound)
        length = _even(body["width"] - b)
        left0 = body["x"] + b // 2
        top0 = body["y"] + vh + 2 + b + 2

        def at(along: float, across: float) -> tuple[float, float]:
            return left0 + along, top0 + across
        half = (body["width"] - 8) // 2
        page.words("min", body["x"], top0 + track + mark + 2, half, lh, _scale_text(low, info),
                   "label", page.pal["label"])
        page.words("max", body["x"] + body["width"] - half, top0 + track + mark + 2, half, lh,
                   _scale_text(high, info), "label", page.pal["label"], align="right")

    def along(number: float) -> float:
        return max(0.0, min(1.0, (float(number) - low) / (high - low))) * length

    def bar(part: str, a0: float, a1: float, fill: str, frame: str) -> None:
        (x0, y0), (x1, y1) = at(a0, 0), at(a1, track)
        page.rect(part, int(min(x0, x1)), int(min(y0, y1)), int(abs(x1 - x0)),
                  int(abs(y1 - y0)), fill, frame)

    bar("track", 0, length, page.pal["track"], page.pal["line"])
    lo, hi = info.get("lo", low), info.get("hi", high)
    if ("lo" in info or "hi" in info) and along(hi) - along(lo) >= 2:
        bar("band", along(lo), along(hi), page.pal["equip_on"], page.pal["line"])
    for key in ("lolo", "hihi"):
        if key in info:
            (x0, y0), (x1, y1) = at(along(info[key]), -2), at(along(info[key]), track + 2)
            page.line(key, x0, y0, x1, y1, page.pal["line"], 2)

    # The pointer moves with the value. In an alarm it is the mark of the
    # alarm's priority instead.
    move = page.helper.offset(variable, low, high, length, negative=vertical)
    key_move = "move_y_variable" if vertical else "move_x_variable"
    # A mark only where an alarm is configured, with that alarm's own
    # priority. The worst comes first: the selector takes the first that holds.
    found = []
    for order, key in enumerate(("hihi", "lolo", "hi", "lo")):
        alarm = limit_alarm(page.alarms, variable, key, info[key]) if key in info else None
        if alarm is not None:
            found.append((int(alarm["priority"]), order, alarm_condition(alarm)))
    found.sort()
    conditions, marks = [], []
    for priority, _order, condition in found:
        if marks and marks[-1] == priority:
            conditions[-1] += " OR " + condition
        else:
            conditions.append(condition)
            marks.append(priority)
    state = page.helper.select(conditions) if conditions else None
    if vertical:
        tip = at(0, track + 1)
        pointer = [tip, (tip[0] + mark, tip[1] - mark // 2), (tip[0] + mark, tip[1] + mark // 2)]
        badge_at = (int(tip[0] + 1), int(tip[1] - b // 2))
    else:
        tip = at(0, -1)
        pointer = [tip, (tip[0] - mark // 2, tip[1] - mark), (tip[0] + mark // 2, tip[1] - mark)]
        badge_at = (int(tip[0] - b // 2), int(tip[1] - b - 1))
    more: dict[str, Any] = {key_move: move}
    if state:
        more["invisible_variable"] = "%s <> 0" % state
    page.polygon("pointer", pointer, page.pal["pointer"], page.pal["pointer"], **more)
    for n, priority in enumerate(marks):
        page.badge("alarm%d" % (n + 1), badge_at[0], badge_at[1], b, priority,
                   "%s = %d" % (state, n + 1), "%s <> %d" % (state, n + 1), **{key_move: move})
    setpoint = widget.get("setpoint")
    if setpoint:
        sp_var = var_name(setpoint)
        sp_move = page.helper.offset(sp_var, low, high, length, negative=vertical)
        if vertical:
            tip = at(0, -1)
            shape = [tip, (tip[0] - mark, tip[1] - mark // 2), (tip[0] - mark, tip[1] + mark // 2)]
        else:
            tip = at(0, track + 1)
            shape = [tip, (tip[0] - mark // 2, tip[1] + mark), (tip[0] + mark // 2, tip[1] + mark)]
        page.polygon("setpoint", shape, page.pal["selection"], page.pal["line"],
                     **{key_move: sp_move})


def _scale_text(number: float, info: dict[str, Any]) -> str:
    decimals = int(info.get("decimals", 1))
    words = ("%.*f" % (decimals, float(number)))
    if "." in words:
        words = words.rstrip("0").rstrip(".")
    return words


# ---------------------------------------------------------------------------
# status and interlocks: a word and a shape per line
# ---------------------------------------------------------------------------

def _rows(page: Page, body: dict[str, int], count: int, row_h: int, what: str,
          min_w: int) -> list[tuple[int, int, int]] | None:
    """Places for `count` lines: (x, y, width). More than one column when
    the card is wide enough."""
    per_col = max(1, body["height"] // row_h)
    cols = int(math.ceil(count / float(per_col)))
    col_w = _even((body["width"] - (cols - 1) * page.gap) / cols)
    if count > per_col * cols or col_w < min_w or body["height"] < row_h:
        page.problem("%s with %d lines needs %d by %d px inside its card and has %d by %d. "
                     "Give it more cells in `at` or fewer lines."
                     % (what, count, min_w, row_h * min(count, per_col), body["width"],
                        body["height"]))
        return None
    out = []
    for i in range(count):
        col, row = divmod(i, per_col)
        out.append((body["x"] + col * (col_w + page.gap), body["y"] + row * row_h, col_w))
    return out


def _state_lines(page: Page, widget: dict[str, Any], box: dict[str, int], what: str,
                 words: Callable[[dict[str, Any]], tuple[str, str]], blocking: bool) -> None:
    body = _card(page, widget, box)
    items = widget["items"]
    size = page.font["body"]
    row_h = line_height(size) + 6
    mark = max(12, _even(size * 0.8))
    widest = 0
    for item in items:
        on_word, off_word = words(item)
        state_w = max(text_width(on_word, size, True), text_width(off_word, size, True))
        widest = max(widest, mark + 6 + text_width(item["label"], size) + state_w)
    places = _rows(page, body, len(items), row_h, what, widest)
    if places is None:
        return
    for i, (item, (x, y, w)) in enumerate(zip(items, places)):
        on_word, off_word = words(item)
        is_on, is_off = _on(item["var"], bool(item.get("invert")))
        state_w = max(text_width(on_word, size, True), text_width(off_word, size, True))
        top = y + (row_h - mark) // 2
        if blocking:
            # An interlock that holds is a dark mark that is there or not.
            page.rect("s%d_mark" % i, x, top, mark, mark, page.pal["equip_off"], page.pal["line"],
                      alarm_variable=is_on, alarm_fill_color=page.pal["line"],
                      alarm_frame_color=page.pal["line"])
        else:
            page.rect("s%d_mark" % i, x, top, mark, mark, page.pal["equip_off"], page.pal["line"],
                      alarm_variable=is_on, alarm_fill_color=page.pal["equip_on"],
                      alarm_frame_color=page.pal["line"])
        page.words("s%d_label" % i, x + mark + 6, y, w - mark - 6 - state_w, row_h,
                   item["label"], "body", page.pal["label"])
        page.words("s%d_on" % i, x + w - state_w, y, state_w, row_h, on_word, "body",
                   align="right", bold=True, invisible_variable=is_off)
        page.words("s%d_off" % i, x + w - state_w, y, state_w, row_h, off_word, "body",
                   align="right", invisible_variable=is_on)


def status(page: Page, widget: dict[str, Any], box: dict[str, int]) -> None:
    _state_lines(page, widget, box, "A status list",
                 lambda item: (item.get("on_text") or "On", item.get("off_text") or "Off"),
                 False)


def interlocks(page: Page, widget: dict[str, Any], box: dict[str, int]) -> None:
    """Why a command cannot run: one line for each interlock, with a mark
    and the word Blocks or Free. With `summary` (the command, such as
    Start) a first line says whether anything blocks it."""
    if not widget.get("title"):
        widget = dict(widget, title="Interlocks")
    command = widget.get("summary")
    if not command:
        _state_lines(page, widget, box, "An interlock list",
                     lambda item: ("Blocks", "Free"), True)
        return
    blocks = " OR ".join("(%s)" % _on(item["var"], bool(item.get("invert")))[0]
                         if " " in _on(item["var"], bool(item.get("invert")))[0]
                         else _on(item["var"], bool(item.get("invert")))[0]
                         for item in widget["items"])
    flag = page.helper.flag(blocks)
    head = line_height(page.font["body"]) + 6
    inset = page.inset
    top = box["y"] + inset + line_height(page.font["label"]) + 4
    width = box["width"] - 2 * inset
    lower = dict(box, height=box["height"] - head)
    if lower["height"] < 2 * head:
        page.problem("an interlock list with a summary needs %d px more height. Give it "
                     "more cells in `at`." % (2 * head - lower["height"]))
        return
    # The card is drawn once, by the list, over the whole box.
    before = len(page.elements)
    _state_lines(page, widget, dict(box, y=box["y"] + head, height=box["height"] - head),
                 "An interlock list", lambda item: ("Blocks", "Free"), True)
    for el in page.elements[before:]:
        if el["name"] == page.name("card"):
            el["y"], el["height"] = box["y"], box["height"]
        elif el["name"] == page.name("title"):
            el["y"] -= head
    page.words("sum_blocked", box["x"] + inset, top, width, head, "%s is blocked" % command,
               "body", bold=True, invisible_variable=_not(flag))
    page.words("sum_free", box["x"] + inset, top, width, head, "%s is free" % command, "body",
               invisible_variable=flag)


# ---------------------------------------------------------------------------
# Commands: buttons, switch, mode, setpoint
# ---------------------------------------------------------------------------

def _confirm(page: Page, question: str, variable: str, action: str, value_: Any = None) -> list[dict[str, Any]]:
    """The actions of an element whose command is asked about first."""
    number = page.helper.command(variable, action, value_, question)
    page.confirm_texts.append(question)
    dialog, more = page.confirm
    return [{"kind": "open_dialog", "dialog": dialog,
             "parameters": dict(more, sText=st_string(question), iCommand=str(number))}]


def open_action(page: Page, target: str, instance: str | None, what: str) -> dict[str, Any] | None:
    """The action that shows the page `target`: a change of page, a
    dialog, or a faceplate opened for `instance`. A faceplate by type is
    one dialog that takes the instance as its parameter; without a type
    there is one dialog for each instance."""
    info = page.pages.get(target) or {}
    face = info.get("faceplate")
    if face:
        if not instance:
            page.problem("%s opens the faceplate %s and does not say which equipment. "
                         "Give `instance`." % (what, target))
            return None
        if face.get("typed"):
            return {"kind": "open_dialog", "dialog": target,
                    "parameters": {face["param"]: instance}}
        if instance not in face["dialogs"]:
            page.problem("%s opens the faceplate %s for %s from a page that is itself made "
                         "for each instance. Give both faceplates a `faceplate.type`."
                         % (what, target, instance))
            return None
        return {"kind": "open_dialog", "dialog": face["dialogs"][instance]}
    if info.get("usage") == "dialog":
        return {"kind": "open_dialog", "dialog": target}
    return {"kind": "change_visualization", "visualization": target}


def _command(page: Page, item: dict[str, Any], question: str) -> dict[str, Any]:
    """What a command button does, as keys of its element."""
    if item.get("user"):
        return {"actions": [{"kind": "user_management", "dialog": item["user"]}]}
    variable = item.get("var")
    if not variable:
        action_ = open_action(page, item["open"], item.get("instance"),
                              "the button %s" % item["label"])
        return {"actions": [action_]} if action_ else {}
    action = item.get("action") or "tap"
    if item.get("confirm"):
        return {"actions": _confirm(page, question, variable, action)}
    if action == "tap":
        return {"tap_variable": variable}
    if action == "toggle":
        return {"toggle_variable": variable}
    return {"actions": [{"kind": "execute_st",
                         "code": "%s := %s;" % (variable, "TRUE" if action == "set" else "FALSE")}]}


def _button_grid(page: Page, body: dict[str, int], labels: list[str], what: str) -> list[dict[str, int]] | None:
    """Boxes for buttons: one row when they fit, else as many rows as needed."""
    gap, touch = page.gap, page.touch
    size = page.font["body"]
    count = len(labels)
    need = max(touch, max(max(text_width(word, size) for word in label.split() or [""]) + 8
                          for label in labels))
    best = None
    for cols in range(count, 0, -1):
        rows = int(math.ceil(count / float(cols)))
        w = _even((body["width"] - (cols - 1) * gap) / cols)
        h = min(touch + 8, _even((body["height"] - (rows - 1) * gap) / rows))
        if w >= need and h >= touch:
            one_line = all(text_width(label, size) + 2 <= w for label in labels)
            if one_line or best is None:
                best = (cols, rows, w, h)
            if one_line:
                break
    if best is None:
        page.problem("%s with %d buttons needs more room: each is at least %d by %d px and "
                     "its card has %d by %d inside. Give it more cells in `at`."
                     % (what, count, need, touch, body["width"], body["height"]))
        return None
    cols, rows, w, h = best
    return [{"x": body["x"] + (i % cols) * (w + gap), "y": body["y"] + (i // cols) * (h + gap),
             "width": w, "height": h} for i in range(count)]


def _label_fits(page: Page, label: str, w: int, h: int) -> bool:
    """Whether Page.button puts this label on a button of w by h."""
    size = page.font["body"]
    full = _text.width(label, size)
    if full <= w - 10:
        return True
    longest = max(_text.width(word, size) for word in label.split()) if label.split() else 0
    lines = len(_text.lines(label, size, False, w))
    return longest <= w - 10 and lines * size * _text.LINE_HEIGHT <= h - 2


def buttons(page: Page, widget: dict[str, Any], box: dict[str, int]) -> None:
    body = _card(page, widget, box)
    items = widget["items"]
    said = len(page.problems)
    boxes = _button_grid(page, body, [item["label"] for item in items], "A button row")
    if any(item.get("short") for item in items) and (boxes is None or not all(
            _label_fits(page, item["label"], place["width"], place["height"])
            for item, place in zip(items, boxes))):
        # The full titles do not fit: the short words of the navigation do.
        del page.problems[said:]
        items = [dict(item, label=item.get("short") or item["label"]) for item in items]
        boxes = _button_grid(page, body, [item["label"] for item in items], "A button row")
    if boxes is None:
        return
    subject = widget.get("title") or ""
    for i, (item, place) in enumerate(zip(items, boxes)):
        question = item.get("question") or ("%s: %s?" % (subject, item["label"]) if subject
                                            else "%s?" % item["label"])
        more = _command(page, item, question)
        face = page.button("b%d" % i, place["x"], place["y"], place["width"],
                           place["height"], item["label"], **more)
        feedback = item.get("feedback")
        if isinstance(feedback, str):
            mark = max(8, _even(page.font["body"] * 0.6))
            fx, fy, fh = place["x"] + 6, place["y"] + 6, mark
            words = _text.box(face)
            if words and fx + mark + MARK_GAP > words[0] and fy + mark + MARK_GAP > words[1]:
                # The words of the button reach into the corner of the
                # mark: it moves to the edge and is as flat as the room
                # above the words.
                fx, fy = place["x"] + 3, place["y"] + 3
                if fx + mark + MARK_GAP > words[0]:
                    fh = max(4, min(mark, int(words[1] - fy - MARK_GAP)))
            page.rect("b%d_fb" % i, fx, fy, mark, fh, page.pal["line"],
                      page.pal["line"], invisible_variable=_not(feedback))


def _segments(page: Page, prefix: str, x: int, y: int, w: int, h: int, variable: str,
              options: list[str], values: list[Any], confirm: bool, subject: str) -> bool:
    """A row of segments, one per option. The option that is set carries a
    bar: a shape, not only a colour."""
    count = len(options)
    gap = page.gap
    seg_w = _even((w - (count - 1) * gap) / count)
    size = page.font["body"]
    need = max(page.touch, max(text_width(option, size) for option in options) + 4)
    if seg_w < need or h < page.touch:
        page.problem("%d options need %d by %d px each and have %d by %d. Give the widget "
                     "more cells in `at`." % (count, need, page.touch, seg_w, h))
        return False
    bar = max(4, _even(6 * page.k))
    for i, (option, value_) in enumerate(zip(options, values)):
        sx = x + i * (seg_w + gap)
        if isinstance(value_, bool):
            is_set = variable if value_ else _not(variable)
            not_set = _not(variable) if value_ else variable
        else:
            is_set = "%s = %s" % (variable, st_value(value_))
            not_set = "%s <> %s" % (variable, st_value(value_))
        if confirm:
            question = "%s: change to %s?" % (subject, option) if subject \
                else "Change to %s?" % option
            more = {"actions": _confirm(page, question, variable, "write", value_)}
        else:
            more = {"actions": [{"kind": "execute_st",
                                 "code": "%s := %s;" % (variable, st_value(value_))}]}
        page.button("%s%d" % (prefix, i), sx, y, seg_w, h, option, **more)
        page.rect("%s%d_set" % (prefix, i), sx + 4, y + h - bar - 3, seg_w - 8, bar,
                  page.pal["selection"], page.pal["selection"], invisible_variable=not_set)
        del is_set
    return True


def switch(page: Page, widget: dict[str, Any], box: dict[str, int]) -> None:
    body = _card(page, widget, box, widget.get("title") or widget.get("label") or widget["var"])
    h = min(body["height"], page.touch + 8)
    _segments(page, "o", body["x"], body["y"], body["width"], h, widget["var"], ["Off", "On"],
              [False, True], bool(widget.get("confirm")),
              widget.get("title") or widget.get("label") or "")


def mode(page: Page, widget: dict[str, Any], box: dict[str, int]) -> None:
    body = _card(page, widget, box, widget.get("title") or widget.get("label") or "Mode")
    options = widget["options"]
    values = widget.get("values") or list(range(len(options)))
    if len(values) != len(options):
        page.problem("`values` has %d entries and `options` has %d. They go in pairs."
                     % (len(values), len(options)))
        return
    h = min(body["height"], page.touch + 8)
    _segments(page, "o", body["x"], body["y"], body["width"], h, widget["var"], options,
              values, bool(widget.get("confirm")),
              widget.get("title") or widget.get("label") or "Mode")


def setpoint(page: Page, widget: dict[str, Any], box: dict[str, int]) -> None:
    ref = widget["value"]
    info = ref if isinstance(ref, dict) else {"var": ref}
    label = widget.get("title") or widget.get("label") or info.get("label") or info["var"]
    body = _card(page, widget, box, label)
    shown, bound, info = page.number(ref)
    variable = info["var"]
    touch, gap = page.touch, page.gap
    step = widget.get("step")
    entry_need = max(touch + 16, text_width(_text.sample(shown) or "0", page.font["value"]) + 8)
    lh = line_height(page.font["label"])
    actual = widget.get("actual")
    if not _need(page, body, entry_need + (2 * (touch + gap) if step else 0),
                 touch + (lh if actual else 0), "A setpoint"):
        return
    x, w = body["x"], body["width"]
    if step:
        low = st_real(info["min"]) if "min" in info else None
        high = st_real(info["max"]) if "max" in info else None
        whole = page.kind_of(variable) in _INTS
        if whole and (float(step) < 1 or float(step) != int(step)):
            page.problem("the step %g of %s, a %s, must be a whole number of at least 1."
                         % (step, variable, page.kind_of(variable)))
            return

        def stepped(sign: str) -> str:
            amount = str(int(step)) if whole else st_real(step)
            new = "%s %s %s" % (variable, sign, amount)
            if low is not None and high is not None and not whole:
                new = "LIMIT(%s, %s, %s)" % (low, new, high)
            elif low is not None and high is not None:
                new = "LIMIT(%d, %s, %d)" % (int(float(info["min"])), new, int(float(info["max"])))
            return "%s := %s;" % (variable, new)
        page.button("minus", x, body["y"], touch, touch, "-",
                    actions=[{"kind": "execute_st", "code": stepped("-")}])
        page.button("plus", x + w - touch, body["y"], touch, touch, "+",
                    actions=[{"kind": "execute_st", "code": stepped("+")}])
        x += touch + gap
        w -= 2 * (touch + gap)
    action: dict[str, Any] = {"kind": "write_variable", "variable": variable, "title": label}
    if "min" in info:
        action["min"] = _limit_text(info["min"], page.kind_of(variable) in _INTS)
    if "max" in info:
        action["max"] = _limit_text(info["max"], page.kind_of(variable) in _INTS)
    # The native input dialog of CODESYS: a keypad with the limits.
    entry = page.rect("entry", x, body["y"], w, touch, page.pal["entry"],
                      page.pal["entry_outline"], text=shown, text_variable=bound,
                      font=page.fnt("value", page.pal["entry_text"], True), actions=[action])
    del entry
    below = body["y"] + touch
    if actual:
        a_shown, a_bound, _a = page.number(actual)
        page.words("actual", body["x"], below, body["width"], lh,
                   "Actual " + a_shown, "label", page.pal["label"], text_variable=a_bound)
        below += lh
    # The range the entry takes, when the card has the line for it.
    if "min" in info and "max" in info and below + lh <= body["y"] + body["height"]:
        unit = str(info.get("unit") or "")
        span = "%s to %s%s" % (_scale_text(float(info["min"]), info),
                               _scale_text(float(info["max"]), info),
                               (" " + unit) if unit else "")
        if text_width(span, page.font["label"]) + 8 <= body["width"]:
            page.words("range", body["x"], below, body["width"], lh, span, "label",
                       page.pal["label"])


def _limit_text(number: Any, whole: bool) -> str:
    return str(int(float(number))) if whole else st_real(number)


# ---------------------------------------------------------------------------
# trend, alarms, text, frame
# ---------------------------------------------------------------------------

def trend(page: Page, widget: dict[str, Any], box: dict[str, int]) -> None:
    body = _card(page, widget, box)
    series = widget["series"]
    if page.native["trend"]:
        if not _need(page, body, 160, 96, "A trend"):
            return
        # The page is part of the name: widget ids are unique on a page only.
        recording = widget.get("recording") or "Trend_%s_%s" % (page.page_name or "P",
                                                                page.widget)
        note = ("%s: the trend keeps the axes CODESYS gives a new trend, -10 to 10 and a "
                "short time span. Set the value range and the time span of the element in "
                "the editor.%s" % (page.place, " `seconds` (%s) was not applied."
                                   % widget["seconds"] if widget.get("seconds") else ""))
        if note not in page.notes:
            page.notes.append(note)
        colours = SERIES_COLOURS_DARK if page.dark else SERIES_COLOURS
        page.trends.append({"trend": recording, "seconds": widget.get("seconds"), "variables": [
            {"variable": var_name(row["value"]),
             "description": row.get("label") or (
                 row["value"].get("label") if isinstance(row["value"], dict) else None)
             or var_name(row["value"]),
             "color": colours[i % len(colours)]} for i, row in enumerate(series)]})
        page.add({"type": "Trend", "name": page.name("trend"), "x": body["x"], "y": body["y"],
                  "width": body["width"], "height": body["height"],
                  "properties": {"Trend recording": recording}})
        return
    # No trend element in this CODESYS: the values now, and a line that says so.
    lh = line_height(page.font["label"])
    row_h = line_height(page.font["body"]) + 4
    if not _need(page, body, 120, lh + row_h * len(series), "A trend without the trend element"):
        return
    page.words("note", body["x"], body["y"], body["width"], lh, "Values now. No trend element.",
               "label", page.pal["label"])
    page.notes.append("%s: this CODESYS has no trend element, so the widget shows the values "
                      "now." % page.place)
    for i, row in enumerate(series):
        shown, bound, info = page.number(row["value"])
        page.words("v%d" % i, body["x"], body["y"] + lh + i * row_h, body["width"], row_h,
                   "%s %s" % (row.get("label") or info["var"], shown), "body",
                   text_variable=bound)


def alarms(page: Page, widget: dict[str, Any], box: dict[str, int]) -> None:
    body = _card(page, widget, box)
    history = bool(widget.get("history"))
    touch, gap = page.touch, page.gap
    size = page.font["body"]
    if page.native["table"]:
        row_h = max(28, _even(32 * page.k))
        labels = ["Acknowledge", "Acknowledge all"]
        button_w = max(text_width(label, size) for label in labels) + 24
        # The buttons sit under the table, or beside it on a low panel.
        beside = not history and body["height"] < touch + gap + 4 * row_h
        buttons_h = 0 if history or beside else touch + gap
        buttons_w = button_w + gap if beside else 0
        if not _need(page, body, 200 + buttons_w,
                     max(buttons_h + 3 * row_h, 2 * touch + gap if beside else 0),
                     "An alarm list"):
            return
        table_w = body["width"] - buttons_w
        stamp = min(text_width("2026-12-29 12:34:56", size) + 8, table_w // 2)
        props: dict[str, Any] = {
            "Text properties.Font": page.fnt("body"),
            "General table configuration.Row height": row_h,
            "General table configuration.Show row header": False,
            "Columns.Column.[0].Width": stamp,
            "Columns.Column.[1].Width": table_w - stamp - 2,
        }
        if history:
            props["Control variables.History"] = page.helper.fixed("xTrue", "BOOL", "TRUE")
        else:
            props["Control variables.Acknowledge selected"] = page.helper.fixed("xAckSelected", "BOOL")
            # The table acknowledges, by its own control variables: the way
            # CODESYS documents. A call of AlarmManager.g_AlarmHandler.
            # AcknowledgeAll() from the helper program compiles, and is not
            # used because its effect could not be read back.
            ack_all = page.helper.fixed("xAckVisible", "BOOL")
            props["Control variables.Acknowledge all visible"] = ack_all
        table_h = body["height"] - buttons_h
        lines = widget.get("lines")
        if lines:
            fit = max(1, table_h // row_h - 1)
            if lines > fit:
                page.notes.append("%s: the alarm list shows %d lines of the %d asked for "
                                  "with `lines`: the card has no more room."
                                  % (page.place, fit, lines))
            else:
                table_h = (lines + 1) * row_h         # one more for the header
        page.add({"type": "AlarmTable", "name": page.name("table"), "x": body["x"],
                  "y": body["y"], "width": table_w,
                  "height": table_h, "properties": props})
        if beside:
            x = body["x"] + table_w + gap
            page.button("ack", x, body["y"], button_w, touch, labels[0],
                        tap_variable=page.helper.path("xAckSelected"))
            page.button("ack_all", x, body["y"] + touch + gap, button_w, touch, labels[1],
                        tap_variable=ack_all)
        elif not history:
            w = min(_even((body["width"] - gap) / 2), button_w)
            y = body["y"] + body["height"] - touch
            page.button("ack", body["x"], y, w, touch, labels[0],
                        tap_variable=page.helper.path("xAckSelected"))
            page.button("ack_all", body["x"] + w + gap, y, w, touch, labels[1],
                        tap_variable=ack_all)
        return
    # No alarm table in this CODESYS: one line per alarm of the description,
    # shown while its condition holds.
    rows = page.alarms
    row_h = max(page.badge_px + 4, line_height(size) + 4)
    fit = max(0, body["height"] // row_h)
    page.notes.append("%s: this CODESYS has no alarm table element, so the list is built "
                      "from lines, one per alarm of the description, without history and "
                      "acknowledgement." % page.place)
    if len(rows) > fit:
        page.problem("the alarm list built from lines has room for %d alarms and the "
                     "description has %d. Give it more cells." % (fit, len(rows)))
        return
    for i, alarm in enumerate(rows):
        on = alarm_condition(alarm)
        if on is None:
            page.notes.append("%s: the alarm %r comes on a change and has no line in the "
                              "list built from lines." % (page.place, alarm["text"]))
            continue
        flag = page.helper.flag(on)
        y = body["y"] + i * row_h
        page.badge("a%d" % i, body["x"], y + (row_h - page.badge_px) // 2, page.badge_px,
                   alarm["priority"], flag, _not(flag))
        page.words("a%d_text" % i, body["x"] + page.badge_px + 6, y,
                   body["width"] - page.badge_px - 6, row_h, alarm["text"], "body",
                   invisible_variable=_not(flag))


def alarm_condition(alarm: dict[str, Any]) -> str | None:
    """The expression that is TRUE while the alarm's condition holds. None
    for an alarm of the kind `change`: it comes when its variable changes,
    which no expression of the moment says."""
    kind = alarm.get("kind") or "digital"
    variable = alarm["var"]
    if kind == "change":
        return None
    if kind == "upper":
        return "%s >= %s" % (variable, _limit_st(alarm.get("limit")))
    if kind == "lower":
        return "%s <= %s" % (variable, _limit_st(alarm.get("limit")))
    return variable


def _limit_st(limit: Any) -> str:
    if isinstance(limit, (int, float)) and not isinstance(limit, bool):
        return st_real(limit)
    return str(limit)


def text(page: Page, widget: dict[str, Any], box: dict[str, int]) -> None:
    body = _card(page, widget, box)
    page.words("text", body["x"], body["y"], body["width"], body["height"], widget["text"],
               "body", wrap=True, v_align="top")


def frame(page: Page, widget: dict[str, Any], box: dict[str, int]) -> None:
    body = _card(page, widget, box)
    el: dict[str, Any] = {"type": "Frame", "name": page.name("frame"), "x": body["x"],
                          "y": body["y"], "width": body["width"], "height": body["height"],
                          "visualizations": [widget["visu"]]}
    if widget.get("params"):
        el["parameters"] = {widget["visu"]: {str(k): str(v)
                                             for k, v in widget["params"].items()}}
    page.add(el)


# ---------------------------------------------------------------------------
# line: stations on a product path
# ---------------------------------------------------------------------------

def symbol(page: Page, part: str, name: str, x: int, y: int, size: int,
           on: str | None = None) -> None:
    """One symbol of the set: native elements when it has no curve, else a
    picture from the image pool (two, off and on, when it has a state)."""
    if symbols.native(name):
        for el in symbols.to_elements(name, x, y, size, page.name(part), page.pal,
                                      state_variable=on):
            el["name"] = el["name"].replace("__", "_").replace(page.widget + "_", page.widget + "__", 1)
            page.add(el)
        return
    stateful = symbols.state_words(symbols.get(name)) is not None and on
    for state in (("off", "on") if stateful else ("off",)):
        svg = symbols.to_svg(name, size, state if stateful else "off", page.pal)
        image = image_id(name, size, state, svg)
        page.images[image] = svg
        el = {"type": "Image", "name": page.name("%s_%s" % (part, state)), "x": x, "y": y,
              "width": size, "height": size, "image": "%s.%s" % (IMAGE_POOL, image)}
        if stateful:
            el["invisible_variable"] = on if state == "off" else _not(on)
        page.add(el)


def image_id(name: str, size: int, state: str, svg: str) -> str:
    """The id of a picture in the image pool. It carries a hash of the
    picture, so a picture that did not change is not written again."""
    import hashlib
    digest = hashlib.sha256(svg.encode("utf-8")).hexdigest()[:10]
    return "%s_%d_%s_%s" % (name, size, state, digest)


def line(page: Page, widget: dict[str, Any], box: dict[str, int]) -> None:
    body = _card(page, widget, box)
    stations = widget["stations"]
    count = len(stations)
    size_f = page.font["body"]
    lh = line_height(size_f)
    llh = line_height(page.font["label"])
    gap = max(16, _even(24 * page.k))
    across = body["width"] >= body["height"] * 1.2 or body["width"] >= count * 64 + (count - 1) * gap
    if across:
        tile_w = _even((body["width"] - (count - 1) * gap) / count)
        tile_h = body["height"]
    else:
        tile_w = body["width"]
        tile_h = _even((body["height"] - (count - 1) * gap) / count)
    texts_h = lh + llh + llh
    sym = _even(min(tile_w - 8, tile_h - texts_h - 8, 96 * page.k))
    # A value that is wider than its station goes on two lines, the number
    # and under it the unit, when the stations have the height for that.
    wide = [s["name"] for s in stations if s.get("value") is not None
            and " " in page.number(s["value"])[0]
            and text_width(_text.sample(page.number(s["value"])[0]) or "",
                           page.font["label"]) > tile_w]
    two_lines = False
    if wide:
        smaller = _even(min(tile_w - 8, tile_h - texts_h - llh - 8, 96 * page.k))
        if smaller >= 32:
            two_lines, sym = True, smaller
    widest = max(text_width(s["name"], size_f, True) for s in stations)
    if sym < 32 or tile_w < max(page.touch, widest) or tile_h < page.touch:
        need_w = max(page.touch, widest, 40)
        page.problem("a line of %d stations needs %d by %d px for each and has %d by %d. "
                     "Give it more cells in `at`, fewer stations or shorter names."
                     % (count, need_w, 40 + texts_h, tile_w, tile_h))
        return
    for i, station in enumerate(stations):
        if across:
            x, y = body["x"] + i * (tile_w + gap), body["y"]
        else:
            x, y = body["x"], body["y"] + i * (tile_h + gap)
        # The path to the next station, with an arrow head.
        if i < count - 1:
            if across:
                my = y + 4 + sym // 2
                x0, x1 = x + (tile_w + sym) // 2 + 2, x + tile_w + gap + (tile_w - sym) // 2 - 2
                page.line("path%d" % i, x0, my, x1, my, page.pal["line"], 2)
                page.polygon("head%d" % i, [(x1, my), (x1 - 8, my - 5), (x1 - 8, my + 5)],
                             page.pal["line"], page.pal["line"])
            else:
                mx = x + tile_w // 2
                y0, y1 = y + tile_h, y + tile_h + gap
                page.line("path%d" % i, mx, y0, mx, y1, page.pal["line"], 2)
                page.polygon("head%d" % i, [(mx, y1), (mx - 5, y1 - 8), (mx + 5, y1 - 8)],
                             page.pal["line"], page.pal["line"])
        name = station.get("symbol") or "tank_vertical"
        sx = x + (tile_w - sym) // 2
        symbol(page, "st%d_sym" % i, name, sx, y + 4, sym, station.get("on"))
        ty = y + 4 + sym + 2
        page.words("st%d_name" % i, x, ty, tile_w, lh, station["name"], "body", align="center",
                   bold=True)
        ty += lh
        words = symbols.state_words(symbols.get(name))
        # `Man` shares the line of the state word, beside it, under the
        # station it belongs to: the way the process diagram shows it.
        man_w = 0
        if station.get("manual"):
            man_w = text_width(symbols.MANUAL_WORD, page.font["label"], True) + 8
            man_w += man_w % 2
        state_w = tile_w - man_w
        if station.get("on") and words:
            is_on, is_off = _on(station["on"])
            page.words("st%d_on" % i, x, ty, state_w, llh, words[1], "label", align="center",
                       invisible_variable=is_off)
            page.words("st%d_off" % i, x, ty, state_w, llh, words[0], "label", align="center",
                       invisible_variable=is_on)
        elif station.get("tag"):
            page.words("st%d_tag" % i, x, ty, state_w, llh, station["tag"], "label",
                       page.pal["label"], align="center")
        if station.get("manual"):
            page.words("st%d_man" % i, x + state_w, ty, man_w, llh, symbols.MANUAL_WORD,
                       "label", align="center", bold=True,
                       invisible_variable=_not(station["manual"]))
        ty += llh
        if station.get("value") is not None:
            shown, bound, s_info = page.number(station["value"])
            if station["name"] in wide:
                number, unit = shown.split(" ", 1)
                page.words("st%d_value" % i, x, ty, tile_w, llh, number, "label",
                           align="center", text_variable=bound)
                if two_lines:
                    page.words("st%d_unit" % i, x, ty + llh, tile_w, llh,
                               unit.replace("%%", "%"), "label", page.pal["label"],
                               align="center")
                else:
                    page.notes.append(
                        "%s: the value of the station %s is shown without its unit %s: the "
                        "station is %d px wide and has no height for a second line. Give "
                        "the line more cells." % (page.place, station["name"],
                                                  s_info.get("unit"), tile_w))
            else:
                page.words("st%d_value" % i, x, ty, tile_w, llh, shown, "label",
                           align="center", text_variable=bound)
        if station.get("fault"):
            # At the top right corner of the symbol, not of the tile: on a
            # wide tile the mark would stand far from what it marks.
            b = page.badge_px
            priority = fault_priority(page, station["fault"], station.get("priority"),
                                      "the station %s" % station["name"])
            page.badge("st%d_fault" % i, min(sx + sym - b // 2, x + tile_w - b),
                       max(y, y + 4 - b // 2), b, priority, station["fault"],
                       _not(station["fault"]))
        if station.get("page"):
            action_ = open_action(page, station["page"], station.get("instance"),
                                  "the station %s" % station["name"])
            if action_:
                page.rect("st%d_open" % i, x, y, tile_w, tile_h, actions=[action_])


def process(page: Page, widget: dict[str, Any], box: dict[str, int]) -> None:
    from . import process as _process
    _process.compile(page, widget, box)


COMPILERS: dict[str, Callable[[Page, dict[str, Any], dict[str, int]], None]] = {
    "value": value, "analog": analog, "status": status, "interlocks": interlocks,
    "buttons": buttons, "switch": switch, "mode": mode, "setpoint": setpoint,
    "trend": trend, "alarms": alarms, "text": text, "frame": frame, "line": line,
    "process": process,
}

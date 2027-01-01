"""The plan of an HMI: what `codesys.hmi.build` is going to make, worked
out from the screen description before CODESYS is touched.

`make()` returns the pages with every element by name, the dialogs, the
helper program, the alarms, the trend recordings, the pictures for the
image pool and the settings of the visualization manager. Nothing in here
talks to CODESYS: the plan is data that can be read, checked with
`check.check_elements` and compared with what was built.

The frame is the same on every page: the top bar with the title, the
breadcrumb, the machine state, the user and the clock; the alarm banner;
the navigation with Home, Up and Back; and the command bar, where stop and
a change of mode are asked about first. Every frame element is named
`frame__<part>`.
"""
from __future__ import annotations

import math
from typing import Any

from . import components, layout, screen as _screen, text as _text, tokens
from .components import (CLOCK, CONFIRM_DIALOG, IMAGE_POOL, USER_VARIABLE, Page, _not,
                         alarm_condition, line_height, text_width)
from .helper_st import DEFAULT_NAME, Helper, Inline, st_string

MENU_PAGE = "Menu"
ALARM_GROUP = "HMI"
ALARM_CLASSES = ("HmiCritical", "HmiHigh", "HmiMedium", "HmiLow")
# The acknowledgement an alarm class asks for, by priority. A low alarm
# goes when its cause goes; the others stay until somebody has seen them.
ALARM_ACK = ("ACK", "ACK", "ACK", "ACK")
MAX_BANNER_LINES = 40


class PlanError(Exception):
    """The description cannot be planned. `problems` is the list of
    sentences, each with its place."""

    def __init__(self, problems: list[str]):
        Exception.__init__(self, " ".join(problems))
        self.problems = problems


def _even(value: float) -> int:
    v = int(value)
    return v - (v % 2)


def _alarm_page(pages: list[dict[str, Any]]) -> str | None:
    """The page the banner opens: the one made for the alarm list, which
    is the page with a list of active alarms and the fewest other widgets."""
    best = None
    for page in pages:
        if page.get("usage") == "dialog":
            continue
        widgets = page.get("widgets") or []
        if any(w.get("type") == "alarms" and not w.get("history") for w in widgets):
            if best is None or len(widgets) < best[0]:
                best = (len(widgets), page["name"])
    return best[1] if best else None


def _groups(alarms: list[dict[str, Any]]) -> list[tuple[int, list[str]]]:
    """[(priority, [conditions])] from the most urgent priority down."""
    out = []
    for priority in (1, 2, 3, 4):
        # An alarm on a change has no condition of the moment: it is in
        # the alarm list of CODESYS and in no count.
        found = [c for c in (alarm_condition(a) for a in alarms if a["priority"] == priority)
                 if c is not None]
        if found:
            out.append((priority, found))
    return out


def _any(conditions: list[str]) -> str:
    return " OR ".join("(%s)" % c if " " in c else c for c in conditions)


class _Frame:
    """What every page of one HMI shares."""

    def __init__(self, screen: dict[str, Any], panel: dict[str, Any], palette: dict[str, Any],
                 helper: Helper):
        self.screen = screen
        self.panel = panel
        self.pal = palette
        self.helper = helper
        self.pages = [p for p in screen["pages"]]
        self.by_name = {p["name"]: p for p in self.pages}
        self.start = screen.get("start") or self.pages[0]["name"]
        self.machine = screen.get("machine") or {}
        self.alarms = list(screen.get("alarms") or [])
        self.alarm_page = _alarm_page(self.pages)
        self.in_nav = _screen.navigation_pages(screen)
        self.notes: list[str] = []
        self.problems: list[str] = []
        self.menu: dict[str, Any] | None = None
        self._alarm_vars()
        self._state_var()

    def note(self, sentence: str) -> None:
        if sentence not in self.notes:
            self.notes.append(sentence)

    def problem(self, sentence: str) -> None:
        """A problem of the frame, said once and not once for every page."""
        if sentence not in self.problems:
            self.problems.append(sentence)

    # ---- helper variables every page uses -----------------------------------
    def _alarm_vars(self) -> None:
        self.groups = _groups(self.alarms)
        self.top = None
        self.total = None
        if not self.alarms:
            return
        # Said on every build: the marks are computed beside the alarm
        # manager of CODESYS, not read from it.
        self.note("The alarm mark and the count in the banner, and the marks on the navigation "
                  "buttons, follow the conditions of the alarms as the description gives "
                  "them, not the state of the alarm manager: they come without the pending "
                  "time and the hysteresis and go when the condition goes, acknowledged or "
                  "not. The alarm list and the native banner show the alarm manager's state.")
        if any((a.get("kind") or "digital") == "change" for a in self.alarms):
            self.note("Alarms of the kind `change` are in the alarm list and in no count or "
                      "mark: a change is no condition that holds.")
        if not self.groups:
            return
        self.helper.where = {"widget": "frame", "element": "frame__banner"}
        for priority, conditions in self.groups:
            self.helper.count(conditions, "iAlarms%d" % priority)
        self.total = self.helper.assign(
            "iAlarms", "INT", " + ".join("iAlarms%d" % p for p, _c in self.groups))
        self.top = self.helper.select(["iAlarms%d > 0" % p for p, _c in self.groups],
                                      "iAlarmTop")
        self.helper.where = {}

    def _state_var(self) -> None:
        self.state = None
        states = self.machine.get("states") or []
        if states:
            self.helper.where = {"widget": "frame", "element": "frame__state"}
            self.state = self.helper.select(
                [_not(s["on"]) if s.get("invert") else s["on"] for s in states], "iState")
            self.helper.where = {}

    # ---- which parts a page has -----------------------------------------------
    def parts(self, page: dict[str, Any]) -> dict[str, bool]:
        return _screen.frame_parts(self.screen, page)

    def regions(self, page: dict[str, Any]) -> dict[str, Any]:
        parts = self.parts(page)
        return layout.regions(self.panel, parts["navigation"], parts["commands"])

    # ---- the navigation slots ----------------------------------------------------
    def nav_slots(self, region: dict[str, int], touch: int, gap: int) -> list[dict[str, int]]:
        if region["width"] > region["height"]:          # a bar along the bottom
            # Wide enough for a short word: 60 px, the touch size at least.
            count = max(1, (region["width"] - 8 + gap) // (max(touch, 60) + gap))
            count = min(count, 10)
            w = _even((region["width"] - 8 - (count - 1) * gap) / count)
            h = min(region["height"] - 8, touch + 8)
            y = region["y"] + (region["height"] - h) // 2
            return [{"x": region["x"] + 4 + i * (w + gap), "y": y, "width": w, "height": h}
                    for i in range(count)]
        # A rail: the first button keeps the touch gap to the banner above.
        count = max(1, (region["height"] - 2 * gap + gap) // (touch + gap))
        w = region["width"] - 8
        return [{"x": region["x"] + 4, "y": region["y"] + gap + i * (touch + gap), "width": w,
                 "height": touch} for i in range(count)]

    def nav_plan(self, slots: int) -> tuple[list[str], bool]:
        """(pages shown in the navigation, whether a Menu page is needed)."""
        others = [name for name in self.in_nav if name != self.start]
        room = slots - 3
        if len(others) <= room:
            return others, False
        return others[:max(0, room - 1)], True


def _nav_title(page: dict[str, Any]) -> str:
    return page.get("nav") or page["title"]


def nav_bar_px(page: Page) -> int:
    """The thickness of the bar that marks the button of the page the
    operator is on."""
    return max(4, _even(6 * page.k))


def _nav_room(slot: dict[str, int], rail_bar: int = 0) -> float:
    """The width a navigation word may have. On a rail the bar of the
    current page stands at the left edge of the button, over its whole
    height, and the word is in the middle: the bar and its gap are kept
    free on both sides."""
    room = slot["width"] - 10
    if rail_bar:
        room = min(room, slot["width"] - 2 * (3 + rail_bar + components.MARK_GAP))
    return float(room)


def nav_word_fits(page: Page, label: str, slot: dict[str, int], rail_bar: int = 0) -> bool:
    """Whether Page.button can put this word on a navigation button.
    `rail_bar` is the thickness of the current-page bar when the
    navigation is a rail: the word must stay clear of it. The lines are
    counted as CODESYS breaks them, at the spaces."""
    size = page.font["body"]
    room = _nav_room(slot, rail_bar)
    wide, lines = components.label_lines(page, label, slot["width"])
    if lines == 1:
        return wide <= room
    return wide <= room and lines * size * _text.LINE_HEIGHT <= slot["height"] - 2


def nav_word_room(page: Page, slot: dict[str, int], rail_bar: int = 0) -> int:
    """About how many characters a navigation button holds on one line."""
    per = _text.width("Overview page", page.font["body"]) / 13.0
    return max(1, int(_nav_room(slot, rail_bar) / per))


def _words_low(page: Page, frame: "_Frame", buttons: list[dict[str, Any]], where: str) -> bool:
    """Whether the words of a row of buttons stand low, under the alarm
    marks: when the word of one button that has a mark would reach into
    the corner of the mark from the middle of the button. Each row
    {label, slot, marked, leads} gains `low` (its word has room under a
    mark) and `no_room` (it has a mark and its word fits neither in the
    middle nor under it, which is a problem of the frame with the way
    out)."""
    low = False
    for row in buttons:
        slot = row["slot"]
        middle, under = components.label_beside_mark(page, row["label"], slot["width"],
                                                     slot["height"])
        row["low"] = under
        row["no_room"] = False
        if not row["marked"] or middle:
            continue
        if under:
            low = True
            continue
        row["no_room"] = True
        _wide, count = components.label_lines(page, row["label"], slot["width"])
        frame.problem(
            "%s: the alarm mark of its %s button and the word %r do not both fit: the button "
            "is %d by %d px on this panel and the word %s. Give the page a "
            "`nav` word that fits on one line, of at most about %d characters."
            % (row["leads"], where, row["label"], slot["width"], slot["height"],
               "takes %d lines" % count if count > 1 else "has no room beside the mark",
               nav_word_room(page, slot)))
    return low


def page_marks(page: Page, part: str, x: int, y: int, size: int,
               alarms: list[dict[str, Any]], selector: str) -> None:
    """The alarm marks of a navigation or Menu button: the mark of the
    most urgent priority among `alarms` whose condition holds."""
    groups = _groups(alarms)
    if not groups:
        return
    which = page.helper.select([_any(c) for _p, c in groups], selector)
    for n, (priority, _c) in enumerate(groups):
        page.badge("%s%d" % (part, priority), x, y, size, priority,
                   "%s = %d" % (which, n + 1), "%s <> %d" % (which, n + 1))


def _draw_frame(page: Page, frame: _Frame, this: dict[str, Any], regions: dict[str, Any],
                parts: dict[str, bool]) -> None:
    pal = page.pal
    page.widget = "frame"
    page.place = "%s, frame" % this["name"]
    page.access = None
    helper = frame.helper
    helper.where = {"page": this["name"], "widget": "frame"}

    # ---- top bar ---------------------------------------------------------
    top = regions["top_bar"]
    if parts["title"]:
        page.rect("top", top["x"], top["y"], top["width"], top["height"], pal["panel"],
                  pal["track"])
        inset = max(4, _even(8 * page.k))
        left, right = top["x"] + inset, top["x"] + top["width"] - inset
        title_h = line_height(page.font["title"])
        crumb_h = line_height(page.font["label"])
        title_w = text_width(this["title"], page.font["title"], True)
        gap = max(8, _even(16 * page.k))
        # From the right: clock, user, machine state. Each is there when it
        # leaves the title its room.
        body_h = line_height(page.font["body"])
        clock_w = text_width("88:88:88", page.font["body"])
        if right - clock_w - gap >= left + title_w:
            page.words("clock", right - clock_w, top["y"] + (top["height"] - body_h) // 2,
                       clock_w, body_h, CLOCK, "body", align="right")
            right -= clock_w + gap
        else:
            frame.note("The clock does not fit into the top bar of this panel and is left out.")
        states = frame.machine.get("states") or []
        if states or frame.machine.get("idle"):
            texts = [s["text"] for s in states] + [frame.machine.get("idle") or "Idle"]
            state_w = max(text_width(t, page.font["heading"], True) for t in texts)
            state_h = line_height(page.font["heading"])
            if right - state_w - gap >= left + title_w:
                x, y = right - state_w, top["y"] + (top["height"] - state_h) // 2
                for i, s in enumerate(states):
                    page.words("state%d" % (i + 1), x, y, state_w, state_h, s["text"], "heading",
                               align="right", bold=True,
                               invisible_variable="%s <> %d" % (frame.state, i + 1))
                idle = {"invisible_variable": "%s <> 0" % frame.state} if states else {}
                page.words("state0", x, y, state_w, state_h, texts[-1], "heading", align="right",
                           bold=True, **idle)
                right -= state_w + gap
            else:
                frame.note("The machine state does not fit into the top bar of this panel "
                           "and is left out. Show it with a `status` widget.")
        user_w = _even(120 * page.k)
        if frame.screen.get("user", True) and right - user_w - gap >= left + title_w:
            page.words("user", right - user_w, top["y"] + (top["height"] - body_h) // 2, user_w,
                       body_h, "%s", "body", pal["label"], align="right",
                       text_variable=USER_VARIABLE)
            right -= user_w + gap
        # Breadcrumb over the title, when the bar is high enough for two lines.
        crumbs = []
        at = this
        seen = set()
        while at.get("parent") in frame.by_name and at["parent"] not in seen:
            seen.add(at["parent"])
            at = frame.by_name[at["parent"]]
            crumbs.insert(0, at["title"])
        crumb = " / ".join(crumbs) if crumbs else (frame.screen.get("title") or "")
        two = bool(crumb) and top["height"] >= title_h + crumb_h \
            and text_width(crumb, page.font["label"]) <= right - left
        y = top["y"] + (top["height"] - title_h - (crumb_h if two else 0)) // 2
        if two:
            page.words("crumb", left, y, right - left, crumb_h, crumb, "label", pal["label"])
            y += crumb_h
        elif crumbs:
            frame.note("The breadcrumb does not fit into the top bar of this panel and is "
                       "left out. Up leads to the parent page.")
        page.words("title", left, y, right - left, title_h, this["title"], "title", bold=True)

    # ---- alarm banner ------------------------------------------------------
    if parts["banner"]:
        box = regions["banner"]
        page.rect("banner_bg", box["x"], box["y"], box["width"], box["height"], pal["panel"],
                  pal["track"])
        b = min(page.badge_px, box["height"] - 8)
        x = box["x"] + 6
        if frame.top:
            for n, (priority, _conditions) in enumerate(frame.groups):
                page.badge("alarm%d" % priority, x, box["y"] + (box["height"] - b) // 2, b,
                           priority, "%s = %d" % (frame.top, n + 1),
                           "%s <> %d" % (frame.top, n + 1))
            x += b + 4
            count_w = text_width("88888", page.font["body"], True)
            count_h = line_height(page.font["body"])
            page.words("alarm_count", x, box["y"] + (box["height"] - count_h) // 2, count_w,
                       count_h, "%d", "body", bold=True, text_variable=frame.total,
                       invisible_variable="%s = 0" % frame.total)
            x += count_w + 4
        room = box["x"] + box["width"] - x - 4
        if page.native["banner"]:
            stamp = text_width("12:34:56", page.font["body"]) + 12
            wide = room >= 2 * stamp + 160
            page.add({"type": "AlarmBanner", "name": "frame__banner", "x": x, "y": box["y"] + 2,
                      "width": room, "height": box["height"] - 4,
                      "properties": {
                          "Text properties.Font": page.fnt("body"),
                          "Columns.Column.[0].Width": stamp if wide else 0,
                          "Columns.Column.[1].Width": room - (stamp if wide else 0) - 2}})
        else:
            # No alarm banner element here: the text of the most urgent
            # alarm whose condition holds, from the description.
            rows = sorted((a for a in frame.alarms if alarm_condition(a) is not None),
                          key=lambda a: a["priority"])[:MAX_BANNER_LINES]
            text_h = line_height(page.font["body"])
            y = box["y"] + (box["height"] - text_h) // 2
            if rows:
                which = helper.select([alarm_condition(a) for a in rows], "iBannerLine")
                for i, alarm in enumerate(rows):
                    page.words("banner_t%d" % (i + 1), x, y, room, text_h, alarm["text"],
                               "body", invisible_variable="%s <> %d" % (which, i + 1))
                page.words("banner", x, y, room, text_h, "No alarm", "body", pal["label"],
                           invisible_variable="%s <> 0" % which)
            else:
                page.words("banner", x, y, room, text_h, "No alarm", "body", pal["label"])
            frame.note("This CODESYS has no alarm banner element: the banner is built from "
                       "text lines and shows the most urgent alarm of the description whose "
                       "condition holds. It does not show acknowledgement.")
        if frame.alarm_page:
            page.rect("banner_open", box["x"], box["y"], box["width"], box["height"],
                      actions=[{"kind": "change_visualization",
                                "visualization": frame.alarm_page}])

    # ---- navigation -----------------------------------------------------------
    nav = regions.get("navigation")
    if parts["navigation"] and nav:
        page.rect("nav", nav["x"], nav["y"], nav["width"], nav["height"], pal["panel"],
                  pal["track"])
        slots = frame.nav_slots(nav, page.touch, page.gap)
        shown, menu = frame.nav_plan(len(slots))
        if len(slots) < 4 and menu:
            page.problem("the navigation has room for %d buttons and needs 4: Home, Up, Back "
                         "and Menu. Use a larger panel." % len(slots))
        entries: list[tuple[str, str, dict[str, Any] | None, str | None]] = [
            ("home", "Home", {"kind": "change_visualization", "visualization": frame.start},
             frame.start),
            ("up", "Up", {"kind": "change_visualization", "visualization": this["parent"]}
             if this.get("parent") in frame.by_name else None, None),
            ("back", "Back", {"kind": "change_visualization", "go": "previous"}, None),
        ]
        for name in shown:
            entries.append(("p_" + name, _nav_title(frame.by_name[name]),
                            {"kind": "change_visualization", "visualization": name}, name))
        if menu:
            entries.append(("menu", "Menu", {"kind": "change_visualization",
                                             "visualization": MENU_PAGE}, MENU_PAGE))
            frame.menu = {"shown": shown}
        bar = nav_bar_px(page)
        # On a rail the bar of the current page stands beside the word.
        rail_bar = bar if nav["width"] <= nav["height"] else 0
        b = components.corner_mark_px(page)
        buttons: list[dict[str, Any]] = []
        for (part, label, action, leads), slot in zip(entries, slots):
            if action is None:
                continue               # no parent: the place of Up stays empty
            if part.startswith("p_") and not nav_word_fits(page, label, slot, rail_bar):
                # Said once, for the page whose word it is, with the way out.
                target = frame.by_name[leads]
                frame.problem(
                    "%s: the page needs a `nav` word of at most about %d characters. %s is "
                    "used for its navigation button, which is %d px wide on this panel, and "
                    "does not fit." % (leads, nav_word_room(page, slot, rail_bar),
                                       "Its `nav` %r" % target["nav"] if target.get("nav")
                                       else "Its title %r" % target["title"], slot["width"]))
                continue
            mine = []
            if part == "menu":
                # The Menu button stands for every page the bar does not
                # show: an alarm on one of them marks it.
                behind = [n for n in frame.in_nav if n not in shown and n != frame.start]
                mine = [a for a in frame.alarms if a.get("page") in behind]
            elif leads and leads in frame.by_name:
                mine = [a for a in frame.alarms if a.get("page") == leads]
            buttons.append({"part": part, "label": label, "action": action, "leads": leads,
                            "slot": slot, "alarms": mine, "marked": bool(_groups(mine))})
        # The mark has the top right corner of its button and the word
        # never stands in it. Where a word in the middle of its button
        # would reach into the corner, the words of the whole navigation
        # stand low, under the marks, so they stay on one line of sight.
        low = _words_low(page, frame, buttons, "navigation")
        for row in buttons:
            part, leads, slot = row["part"], row["leads"], row["slot"]
            if row.get("no_room"):
                continue
            more: dict[str, Any] = {"v_align": "bottom"} if low and row["low"] else {}
            page.button("nav_" + part, slot["x"], slot["y"], slot["width"], slot["height"],
                        row["label"], actions=[row["action"]], **more)
            if leads == this["name"]:
                # Where the operator is: a bar, a shape and not only a colour.
                if nav["width"] <= nav["height"]:
                    page.rect("nav_here", slot["x"] + 3, slot["y"] + 4, bar,
                              slot["height"] - 8, pal["selection"], pal["selection"])
                elif low:
                    # The words stand where the bar was: it lies along the
                    # top edge and ends before the corner of the mark.
                    page.rect("nav_here", slot["x"] + 4, slot["y"] + 3,
                              slot["width"] - 8 - b - components.MARK_GAP, bar,
                              pal["selection"], pal["selection"])
                else:
                    page.rect("nav_here", slot["x"] + 4, slot["y"] + slot["height"] - bar - 3,
                              slot["width"] - 8, bar, pal["selection"], pal["selection"])
            left, top, _right, _bottom = components.corner_mark_box(page, slot["x"], slot["y"],
                                                                    slot["width"])
            page_marks(page, "nav_%s_a" % part, left, top, b, row["alarms"],
                       "iPage_%s" % leads)

    # ---- command bar -------------------------------------------------------------
    bar_box = regions.get("command_bar")
    if parts["commands"] and bar_box:
        _command_bar(page, frame, bar_box)
    helper.where = {}


def _command_bar(page: Page, frame: _Frame, box: dict[str, int]) -> None:
    pal = page.pal
    machine = frame.machine
    page.rect("commands", box["x"], box["y"], box["width"], box["height"], pal["panel"],
              pal["track"])
    confirm = machine.get("confirm")

    def confirmed(key: str) -> bool:
        return key in confirm if confirm is not None else key in ("stop", "mode")

    touch, gap = page.touch, page.gap
    size = page.font["body"]
    h = min(box["height"] - 8, touch + 8)
    y = box["y"] + (box["height"] - h) // 2
    labels = {"start": "Start", "stop": "Stop", "reset": "Reset"}
    questions = {"start": "Start the machine?", "stop": "Stop the machine?",
                 "reset": "Reset the machine?"}
    keys = [key for key in ("start", "stop", "reset") if machine.get(key)]
    mode = machine.get("mode")
    options = (mode or {}).get("options") or []
    button_w = max(touch + 16, max([text_width(labels[k], size) + 16 for k in keys] or [0]))
    seg_w = max([max(touch, text_width(o, size) + 12) for o in options] or [0])
    mode_w = len(options) * seg_w + max(0, len(options) - 1) * gap
    need = len(keys) * button_w + max(0, len(keys) - 1) * gap + (mode_w + 2 * gap if mode else 0)
    inner = box["width"] - 2 * gap
    if need > inner:
        page.problem("the command bar needs %d px for %s and has %d. Set `frame.commands` "
                     "to false on every page and put the commands on a page as `buttons` "
                     "and `mode` widgets, or use a wider panel."
                     % (need, ", ".join(keys + (["mode"] if mode else [])), inner))
        return
    # Wider buttons where there is room, up to three times the touch size.
    spare = inner - need
    if keys:
        button_w = min(3 * touch, button_w + _even(spare / (len(keys) + (1 if mode else 0))))
    x = box["x"] + gap
    for key in keys:
        if confirmed(key):
            more: dict[str, Any] = {"actions": components._confirm(page, questions[key],
                                                                    machine[key], "tap")}
        else:
            more = {"tap_variable": machine[key]}
        page.button("cmd_" + key, x, y, button_w, h, labels[key], **more)
        x += button_w + gap
    if mode:
        values = mode.get("values") or list(range(len(options)))
        if len(values) != len(options):
            page.problem("machine.mode: `values` has %d entries and `options` has %d. They "
                         "go in pairs." % (len(values), len(options)))
            return
        mx = box["x"] + box["width"] - gap - mode_w
        components._segments(page, "mode", mx, y, mode_w, h, mode["var"], options, values,
                             confirmed("mode"), "Mode")


def command_bar_fits(screen: dict[str, Any]) -> bool:
    """Whether the command bar of the panel holds the machine commands."""
    panel = tokens.panel(screen.get("panel") or _screen.DEFAULT_PANEL)
    palette = tokens.palette(screen.get("palette"))
    helper = Helper()
    frame = _Frame(screen, panel, palette, helper)
    plain = [p for p in frame.pages if p.get("usage") != "dialog"]
    if not plain or not _screen.machine_commands(screen):
        return True
    nav = len(frame.in_nav) > 1
    box = layout.regions(panel, nav, True)["command_bar"]
    page = Page(panel, palette, helper)
    page.widget = "frame"
    _command_bar(page, frame, box)
    return not page.problems


# ---------------------------------------------------------------------------
# Generated pages
# ---------------------------------------------------------------------------

def _menu_page(frame: _Frame, grid: tuple[int, int]) -> dict[str, Any]:
    """The page the Menu button opens: every page of the navigation."""
    names = [frame.start] + [n for n in frame.in_nav if n != frame.start]
    first = [p for p in frame.pages if p.get("usage") != "dialog"][0]
    page: dict[str, Any] = {
        "name": MENU_PAGE, "title": "Menu", "level": 1, "in_navigation": False,
        "widgets": [{"id": "menu", "type": "buttons", "at": [1, 1, grid[0], grid[1]],
                     "items": [{"label": frame.by_name[n]["title"], "open": n,
                                "short": _nav_title(frame.by_name[n])}
                               for n in names]}]}
    if first.get("frame"):
        page["frame"] = dict(first["frame"])
    if first.get("grid"):
        page["grid"] = list(first["grid"])
    return page


def _menu_marks(page: Page, frame: _Frame, widget: dict[str, Any]) -> None:
    """On the Menu page, the alarm mark of each page on its button."""
    by_name = {el["name"]: el for el in page.elements}
    b = components.corner_mark_px(page)
    rows = []
    for i, item in enumerate(widget["items"]):
        button = by_name.get(page.name("b%d" % i))
        mine = [a for a in frame.alarms if a.get("page") == item.get("open")]
        if button is not None:
            rows.append({"part": "b%d_a" % i, "button": button, "label": button["text"],
                         "slot": button, "alarms": mine, "marked": bool(_groups(mine)),
                         "leads": item.get("open")})
    # As in the navigation: the mark has its corner, and where a word
    # would reach into it the words of the page stand under the marks.
    low = _words_low(page, frame, rows, "Menu page")
    for row in rows:
        button = row["button"]
        if low and row["low"]:
            button["v_align"] = "bottom"
        if row["marked"] and not row["no_room"]:
            left, top, _right, _bottom = components.corner_mark_box(
                page, button["x"], button["y"], button["width"])
            page_marks(page, row["part"], left, top, b, row["alarms"],
                       "iPage_%s" % row["leads"])


def _confirm_dialog(panel: dict[str, Any], palette: dict[str, Any], helper: Helper,
                    texts: list[str], name: str = CONFIRM_DIALOG,
                    takes: str = "") -> dict[str, Any]:
    """The confirmation dialog: the question, OK and Cancel. It is opened
    with the question and the number of the command, and OK runs that
    command. `takes` is what its interface has besides those two: the
    dialog of a faceplate takes the equipment."""
    page = Page(panel, palette, helper)
    page.widget = "dlg"
    page.place = name
    size = page.font["heading"]
    touch, gap, pad = page.touch, page.gap, max(12, _even(16 * page.k))
    width = min(panel["width"] - 16, max(280, _even(440 * page.k)))
    inner = width - 2 * pad
    lines = 1
    for words in texts:
        lines = max(lines, int(math.ceil(text_width(words, size, True) / float(inner - 8))))
    lines += 1 if lines > 1 else 0          # a wrapped line breaks early at a word
    text_h = line_height(size) * max(2, lines)
    height = pad + text_h + pad + touch + pad
    page.rect("box", 0, 0, width, height, palette["panel"], palette["line"], line_width=2)
    page.add({"type": "Rectangle", "name": "dlg__text", "x": pad, "y": pad, "width": inner,
              "height": text_h, "text": "%s", "text_variable": "sText",
              "font": page.fnt("heading", bold=True), "fill_color": "transparent",
              "frame_color": "transparent", "h_align": "left", "wrap": "wrap"})
    button_w = _even((inner - gap) / 2)
    y = pad + text_h + pad
    page.button("cancel", pad, y, button_w, touch, "Cancel",
                actions=[{"kind": "close_dialog", "dialog": name}])
    # OK runs the command while it is held, as a tap on a button does, and
    # closes the dialog when it is let go.
    down, up = helper.command_code()
    actions: list[dict[str, Any]] = [{"kind": "execute_st", "code": down, "event": "down"}]
    if up:
        actions.append({"kind": "execute_st", "code": up, "event": "up"})
        actions.append({"kind": "execute_st", "code": up, "event": "leave"})
    actions.append({"kind": "close_dialog", "dialog": name, "event": "click"})
    page.button("ok", pad + button_w + gap, y, button_w, touch, "OK", actions=actions)
    longest = max([len(t) for t in texts] or [0])
    return {"name": name, "title": "Confirm", "usage": "dialog", "generated": True,
            "width": width, "height": height, "background": palette["panel"],
            "interface": takes + "VAR_INPUT\n\tsText : STRING(%d);\n\tiCommand : INT;\nEND_VAR"
                         % max(80, longest + 8),
            "elements": page.elements, "widgets": {"dlg": [e["name"] for e in page.elements]}}


# ---------------------------------------------------------------------------
# The plan
# ---------------------------------------------------------------------------

def _dialog_box(panel: dict[str, Any], page: dict[str, Any]) -> tuple[int, int]:
    step = panel["step"]
    # A faceplate holds more than a question, so on a small panel it takes
    # nearly the whole screen.
    least = (480, 420) if page.get("faceplate") is not None else (320, 240)
    width = min(panel["width"] - 2 * step, max(least[0], _even(panel["width"] * 0.6)))
    height = min(panel["height"] - 2 * step, max(least[1], _even(panel["height"] * 0.7)))
    return width - width % step, height - height % step


def _dialog_tile(panel: dict[str, Any], size: tuple[int, int], grid: list[int], at: list[int],
                 head: int, foot: int) -> dict[str, int]:
    pad = gap = max(panel["step"], 8)
    cols, rows = grid
    c, r, w, h = at
    if c + w - 1 > cols or r + h - 1 > rows:
        raise ValueError("`at` %s reaches outside the dialog's grid of %d by %d."
                         % (at, cols, rows))
    cell_w = (size[0] - 2 * pad + gap) / float(cols)
    cell_h = (size[1] - head - foot - 2 * pad + gap) / float(rows)
    x0, x1 = pad + int((c - 1) * cell_w), pad + int((c - 1 + w) * cell_w) - gap
    y0, y1 = head + pad + int((r - 1) * cell_h), head + pad + int((r - 1 + h) * cell_h) - gap
    return {"x": x0, "y": y0, "width": x1 - x0, "height": y1 - y0}


def _face_name(base: str, instance: str, taken: set[str]) -> str:
    """The name of the dialog of one instance of a faceplate without a
    type: the page name and the last part of the instance."""
    import re
    tail = re.sub(r"[^A-Za-z0-9_]", "_", instance.split(".")[-1]).strip("_") or "x"
    name = ("%s_%s" % (base, tail))[:56]
    made, n = name, 1
    while made.lower() in taken:
        n += 1
        made = "%s%d" % (name, n)
    taken.add(made.lower())
    return made


def make(screen: Any, types: dict[str, str] | None = None, native: dict[str, bool] | None = None,
         helper_name: str = DEFAULT_NAME, missing_types: Any = ()) -> dict[str, Any]:
    """The plan for a screen description that fits (`screen.problems()` is
    empty). `types` maps a variable path to its IEC type, when the project
    was asked; without it a value is taken through TO_REAL, which works for
    every number. `native` says which of the alarm banner, the alarm table
    and the trend this CODESYS has. Raises PlanError with every problem at
    once when a widget does not fit its place."""
    screen = _screen.normalise(screen)
    found = _screen.problems(screen)
    if found:
        raise PlanError(found)
    panel = tokens.panel(screen.get("panel") or _screen.DEFAULT_PANEL)
    palette = tokens.palette(screen.get("palette"))
    helper = Helper(helper_name)
    frame = _Frame(screen, panel, palette, helper)
    problems: list[str] = []
    notes: list[str] = []
    out_pages: list[dict[str, Any]] = []
    trends: list[dict[str, Any]] = []
    images: dict[str, str] = {}
    confirm_texts: list[str] = []
    pages = list(frame.pages)
    plain = [p for p in pages if p.get("usage") != "dialog"]
    info = {name: {"usage": p.get("usage") or "page"} for name, p in frame.by_name.items()}

    # ---- faceplates: one dialog for a type, or one for each instance ----------
    missing = {str(name).lower() for name in missing_types or ()}
    taken = {name.lower() for name in frame.by_name} | {CONFIRM_DIALOG.lower(),
                                                        MENU_PAGE.lower()}
    sites = _screen.open_sites(screen)
    for this in pages:
        face = _screen.face_of(this)
        if face is None:
            continue
        instances: list[str] = []
        for site in sites:
            if site["target"] == this["name"] and site["instance"] \
                    and site["instance"] not in instances:
                instances.append(site["instance"])
        typed = bool(face["type"]) and str(face["type"]).lower() not in missing
        row = {"param": face["param"], "type": face["type"], "typed": typed,
               "instances": instances, "dialogs": {}}
        if not typed:
            for instance in instances:
                row["dialogs"][instance] = _face_name(this["name"], instance, taken)
            why = "has no `faceplate.type`" if not face["type"] else \
                "names the type %s, which the project does not have" % face["type"]
            if instances:
                notes.append(
                    "The faceplate %s %s, so one dialog was made for each instance (%d): "
                    "%s. Put the equipment into a function block and name it with "
                    "`faceplate.type`: then one dialog serves every instance."
                    % (this["name"], why, len(instances),
                       ", ".join(row["dialogs"][i] for i in instances)))
            else:
                notes.append("The faceplate %s %s and nothing opens it, so no dialog was "
                             "made for it." % (this["name"], why))
        info[this["name"]]["faceplate"] = row

    def compile_page(this: dict[str, Any], face: dict[str, Any] | None = None) -> dict[str, Any]:
        dialog = this.get("usage") == "dialog"
        own = types
        if face is not None and types is not None:
            # The types of a faceplate's variables are those of its type,
            # given under "@" and the page name.
            own = dict(types, **(types.get("@" + this["name"]) or {}))
        page = Page(panel, palette, helper, own, native, frame.alarms, pages=info)
        page.page_name = this["name"]
        if face is not None:
            # A page with an interface: its values are expressions in the
            # elements, and its confirmed commands run in a dialog that
            # takes the same equipment.
            page.helper = Inline()
            page.confirm = (this["name"] + "_Confirm", {face["param"]: face["param"]})
        widgets: dict[str, list[str]] = {}
        if dialog:
            size = _dialog_box(panel, this)
            grid = list(this.get("grid") or [4, 4])
            head = line_height(page.font["heading"]) + 16
            foot = page.touch + 16
            page.widget, page.place = "frame", "%s, frame" % this["name"]
            page.rect("box", 0, 0, size[0], size[1], palette["panel"], palette["line"],
                      line_width=2)
            page.words("title", 12, 8, size[0] - 24, head - 16, this["title"], "heading",
                       bold=True)
            close_w = max(page.touch * 2, text_width("Close", page.font["body"]) + 24)
            page.button("close", size[0] - close_w - 12, size[1] - page.touch - 8, close_w,
                        page.touch, "Close",
                        actions=[{"kind": "close_dialog", "dialog": this["name"]}])
            width, height = size
            regions = None
        else:
            parts = frame.parts(this)
            regions = frame.regions(this)
            width, height = panel["width"], panel["height"]
            try:
                grid = list(layout.check_grid(panel, this.get("grid"), parts["navigation"],
                                              parts["commands"]))
            except ValueError as exc:
                problems.append("%s: %s" % (this["name"], exc))
                grid = list(layout.default_grid(panel))
            _draw_frame(page, frame, this, regions, parts)
        widgets["frame"] = [e["name"] for e in page.elements]
        if not dialog:
            placed = []
            for widget in this.get("widgets") or []:
                try:
                    placed.append((widget, layout.tile(panel, widget["at"], grid,
                                                       parts["navigation"], parts["commands"])))
                except ValueError:
                    pass
            components.share_orientation(page, placed)
        for widget in this.get("widgets") or []:
            before = len(page.elements)
            page.widget = widget["id"]
            page.place = "%s, widget %s" % (this["name"], widget["id"])
            page.access = None
            helper.where = {"page": this["name"], "widget": widget["id"]}
            if widget.get("access"):
                notes.append("%s: `access` was not applied. The user groups belong to the "
                             "user management of the project, which this layer does not "
                             "set up. Set the access of the elements %s__* in CODESYS."
                             % (page.place, widget["id"]))
            if face is not None and widget["type"] in ("alarms", "trend"):
                problems.append("%s: %s cannot stand in a faceplate by type. It belongs to "
                                "the plant, not to one instance: put it on a page."
                                % (page.place, "an alarm list" if widget["type"] == "alarms"
                                   else "a trend"))
                continue
            try:
                if dialog:
                    box = _dialog_tile(panel, (width, height), grid, widget["at"], head, foot)
                else:
                    box = layout.tile(panel, widget["at"], grid, parts["navigation"],
                                      parts["commands"])
            except ValueError as exc:
                problems.append("%s: %s" % (page.place, exc))
                continue
            components.COMPILERS[widget["type"]](page, widget, box)
            if this.get("name") == MENU_PAGE and this.get("generated"):
                _menu_marks(page, frame, widget)
            widgets[widget["id"]] = [e["name"] for e in page.elements[before:]]
        helper.where = {}
        extra = [dict(el) for el in this.get("elements") or [] if isinstance(el, dict)]
        problems.extend(page.problems)
        for sentence in page.notes:
            if sentence not in notes:
                notes.append(sentence)
        trends.extend(page.trends)
        images.update(page.images)
        if face is None:
            confirm_texts.extend(page.confirm_texts)
        names: dict[str, int] = {}
        for el in page.elements + extra:
            names[el.get("name")] = names.get(el.get("name"), 0) + 1
        for name, count in sorted((n, c) for n, c in names.items() if c > 1 and n):
            problems.append("%s: the element name %s is used %d times. Give the widgets and "
                            "elements of a page names of their own." % (this["name"], name, count))
        row = {"name": this["name"], "title": this["title"],
               "usage": "dialog" if dialog else "page", "width": width, "height": height,
               "background": palette["panel"] if dialog else palette["background"],
               "level": this.get("level", 2),
               "elements": page.elements + extra, "widgets": widgets,
               "regions": layout.shown(regions, frame.parts(this)) if regions else regions}
        if this.get("generated"):
            row["generated"] = True
        if face is not None:
            row["interface"] = "VAR_IN_OUT\n\t%s : %s;\nEND_VAR" % (face["param"], face["type"])
            row["face"] = {"param": face["param"], "type": face["type"]}
            if page.helper.commands:
                row["confirm"] = _confirm_dialog(
                    panel, palette, page.helper, page.confirm_texts, page.confirm[0],
                    "VAR_IN_OUT\n\t%s : %s;\nEND_VAR\n" % (face["param"], face["type"]))
                row["confirm"]["face"] = dict(row["face"])
                if page.confirm[0].lower() in {n.lower() for n in frame.by_name}:
                    problems.append("%s: the description has a page named %s, which is the "
                                    "name of the confirmation dialog of this faceplate. "
                                    "Rename yours." % (this["name"], page.confirm[0]))
        return row

    for this in plain:
        out_pages.append(compile_page(this))
    if frame.menu is not None:
        if MENU_PAGE in frame.by_name:
            problems.append("The navigation does not hold every page on this panel, so a page "
                            "named %s is made for the rest, and the description has a page of "
                            "that name already. Rename yours." % MENU_PAGE)
        else:
            first = plain[0]
            parts = frame.parts(first)
            grid = layout.check_grid(panel, first.get("grid"), parts["navigation"],
                                     parts["commands"])
            menu = dict(_menu_page(frame, grid), generated=True)
            frame.by_name[MENU_PAGE] = menu
            info[MENU_PAGE] = {"usage": "page"}
            out_pages.append(compile_page(menu))
            frame.note("The navigation of this panel holds %d of the %d pages. The Menu "
                       "button opens a page named %s that lists all of them."
                       % (len(frame.menu["shown"]) + 1, len(frame.in_nav), MENU_PAGE))
    dialogs = []
    for this in pages:
        if this.get("usage") != "dialog":
            continue
        face = info[this["name"]].get("faceplate")
        if face is None:
            dialogs.append(compile_page(this))
        elif face["typed"]:
            row = compile_page(this, face)
            if row.get("confirm"):
                dialogs.append(row.pop("confirm"))
            dialogs.append(row)
        else:
            for instance in face["instances"]:
                def bound(path: str, _param: str = face["param"], _to: str = instance) -> str:
                    import re
                    return re.sub(r"(?<![A-Za-z0-9_.])%s(?![A-Za-z0-9_])" % re.escape(_param),
                                  lambda _m: _to, path)
                copy = dict(_screen.map_variables(this, bound),
                            name=face["dialogs"][instance])
                row = compile_page(copy)
                row["of"] = this["name"]
                row["instance"] = instance
                dialogs.append(row)
    if helper.commands:
        if CONFIRM_DIALOG in frame.by_name:
            problems.append("The description has a page named %s, which is the name of the "
                            "confirmation dialog this layer makes. Rename yours."
                            % CONFIRM_DIALOG)
        dialogs.insert(0, _confirm_dialog(panel, palette, helper, confirm_texts))
    problems = frame.problems + problems
    if problems:
        raise PlanError(problems)

    # Two trend widgets that name one recording share it. Its curves are
    # coloured by their place in the whole, and it keeps the longer time.
    dark = (tokens.luminance(palette["background"]) or 0) < 0.3
    colours = components.SERIES_COLOURS_DARK if dark else components.SERIES_COLOURS
    recordings: dict[str, dict[str, Any]] = {}
    for row in trends:
        have = recordings.setdefault(row["trend"], {"trend": row["trend"], "variables": []})
        known = {v["variable"] for v in have["variables"]}
        for v in row["variables"]:
            if v["variable"] not in known:
                known.add(v["variable"])
                have["variables"].append(dict(v, color=colours[len(have["variables"])
                                                               % len(colours)]))
        if row.get("seconds"):
            have["seconds"] = max(have.get("seconds") or 0, row["seconds"])
    if screen.get("priorities"):
        frame.note("`priorities` is checked (rule C5) and not drawn: the alarm marks keep the "
                   "four colours and shapes of the palette.")
    if frame.alarms and (native or {}).get("table", True):
        frame.note("The alarm list shows the time and the message. It has no column for the "
                   "priority and the state, so every message starts with the number of its "
                   "priority, 1 for the most urgent.")
    return {
        "name": screen.get("name") or "HMI",
        "panel": panel, "palette": palette["name"],
        "start": frame.start,
        "pages": out_pages, "dialogs": dialogs,
        "helper": helper.text() if helper.used else None,
        "alarms": alarm_plan(frame.alarms),
        "trends": list(recordings.values()),
        "images": {"pool": IMAGE_POOL, "pictures": images} if images else None,
        "notes": notes + frame.notes,
        "native": dict({"banner": True, "table": True, "trend": True}, **(native or {})),
    }


def alarm_plan(alarms: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The alarms of the description as arguments for `codesys.alarm.write`:
    one class per priority that is used, and one group."""
    if not alarms:
        return None
    kinds = {"digital": "digital", "upper": "upper_limit", "lower": "lower_limit",
             "change": "change"}
    groups: dict[str, list[dict[str, Any]]] = {}
    used = sorted({a["priority"] for a in alarms})
    # An alarm without an id gets the next number no alarm of its group was given.
    for alarm, ident in zip(alarms, _screen.alarm_ids(alarms)):
        group = alarm.get("group") or ALARM_GROUP
        message = ("%s %s" % (alarm["tag"], alarm["text"])) \
            if alarm.get("tag") and alarm["tag"].lower() not in alarm["text"].lower() \
            else alarm["text"]
        row: dict[str, Any] = {
            "id": ident,
            "type": kinds[alarm.get("kind") or "digital"], "expression": alarm["var"],
            "class": ALARM_CLASSES[alarm["priority"] - 1],
            # The list has no priority column: the number leads the message.
            "message": "%d %s" % (alarm["priority"], message)}
        if row["type"] in ("upper_limit", "lower_limit"):
            row["limit"] = alarm.get("limit")
            row["inclusive"] = True
            if alarm.get("hysteresis") is not None:
                row["hysteresis"] = alarm["hysteresis"]
        if alarm.get("min_pending_time"):
            row["min_pending_time"] = alarm["min_pending_time"]
        groups.setdefault(group, []).append(row)
    return {"classes": [{"name": ALARM_CLASSES[p - 1], "priority": p,
                         "acknowledge": ALARM_ACK[p - 1]} for p in used],
            "groups": [{"group": name, "alarms": rows} for name, rows in groups.items()]}


def element_view(el: dict[str, Any]) -> dict[str, Any]:
    """What the read path of CODESYS gives back for a planned element, in
    the form `compare` uses."""
    out: dict[str, Any] = {"type": el.get("type"), "name": el.get("name")}
    if el.get("points"):
        out["points"] = [[int(p[0]), int(p[1])] for p in el["points"]]
    else:
        for key in ("x", "y", "width", "height"):
            if key in el:
                out[key] = int(el[key])
    for key in ("text", "text_variable", "variable", "alarm_variable", "invisible_variable",
                "toggle_variable", "tap_variable", "move_x_variable", "move_y_variable"):
        if el.get(key) not in (None, ""):
            out[key] = el[key]
    for key in ("fill_color", "frame_color", "color", "alarm_fill_color", "alarm_frame_color"):
        value = el.get(key)
        if isinstance(value, str) and value.startswith("#"):
            out[key] = value.upper()
    font = el.get("font")
    if isinstance(font, dict):
        out["font"] = _font_view(font)
    if el.get("h_align") is not None:
        out["h_align"] = _ALIGN.get(str(el["h_align"]).lower(), el["h_align"])
    # The read path gives the vertical place of a text only where it is not
    # the middle, so an element made before it was read keeps its hash.
    if _V_ALIGN.get(str(el.get("v_align")).lower(), el.get("v_align")) not in (None, 1):
        out["v_align"] = _V_ALIGN.get(str(el["v_align"]).lower(), el["v_align"])
    for key in ("line_width", "radius"):
        if el.get(key) is not None:
            out[key] = float(el[key])
    if el.get("wrap") not in (None, False, "none"):
        out["wrap"] = "wrap" if el["wrap"] is True else str(el["wrap"])
    if el.get("image"):
        out["image"] = str(el["image"]).lower()
    actions = _action_view(el.get("actions"))
    if actions:
        out["actions"] = actions
    return out


BINDINGS = ("text_variable", "variable", "alarm_variable", "invisible_variable",
            "toggle_variable", "tap_variable", "move_x_variable", "move_y_variable",
            "switch_variable", "disable_variable", "rotation_variable")
_ALIGN = {"left": 0, "center": 1, "centre": 1, "centered": 1, "right": 2}
_V_ALIGN = {"top": 0, "middle": 1, "center": 1, "centre": 1, "bottom": 2}
# What the read path of CODESYS does not give, and so the comparison cannot
# see: what an input action does (its code, its variable, its dialog) and
# the settings of a trend, an alarm table and an alarm banner.
NOT_COMPARED = ("what an input action does", "the settings of a trend, an alarm table and "
                "an alarm banner", "the access of user groups")


def _font_view(font: Any) -> Any:
    if not isinstance(font, dict):
        return font
    out: dict[str, Any] = {}
    if font.get("name") is not None:
        out["name"] = str(font["name"]).lower()
    if font.get("size") is not None:
        try:
            out["size"] = float(font["size"])
        except (TypeError, ValueError):
            out["size"] = font["size"]
    out["bold"] = bool(font.get("bold"))
    colour = tokens.hex_of(font.get("color"))
    if colour:
        out["color"] = colour
    return out


def _action_view(actions: Any) -> list[list[str]]:
    """Actions as sorted [event, kind] pairs, from the plan ({kind, event})
    or from the read path ([event, kind])."""
    out = []
    for action in actions if isinstance(actions, list) else []:
        if isinstance(action, dict) and action.get("kind"):
            out.append([str(action.get("event") or "click").lower(), str(action["kind"])])
        elif isinstance(action, (list, tuple)) and len(action) == 2:
            # CODESYS names one action with a space at its end, and the read
            # path makes a _ of it: write_variable_.
            out.append([str(action[0]).lower(), str(action[1]).strip().rstrip("_")])
    return sorted(out)


def _built_value(key: str, got: Any) -> Any:
    """A value of the read path in the form element_view gives."""
    if key == "font":
        return _font_view(got)
    if key == "h_align":
        return _ALIGN.get(str(got).lower(), got)
    if key == "v_align":
        got = _V_ALIGN.get(str(got).lower(), got)
        return None if got in (None, 1) else got
    if key in ("line_width", "radius"):
        try:
            return float(got)
        except (TypeError, ValueError):
            return got
    if key == "image":
        return str(got or "").lower()
    if key == "actions":
        return _action_view(got)
    if key == "wrap":
        return None if got in (None, False, "none") else str(got)
    return got


def compare(planned: list[dict[str, Any]], built: list[dict[str, Any]]) -> list[str]:
    """How the elements read back from CODESYS differ from the plan. Empty
    when they are the same: every element by name, with its type, place,
    text, bindings, colours, font, alignment, line width, radius, wrap,
    picture and the kind of its input actions. A binding, an action, a
    wrap or a picture that the built element has and the plan does not is
    a difference too. NOT_COMPARED says what the read path does not give."""
    out = []
    have: dict[str, dict[str, Any]] = {}
    for row in built:
        name = row.get("name")
        if name in have:
            out.append("%s is there more than once." % name)
        have[name] = row
    wanted = [el.get("name") for el in planned]
    for el in planned:
        name = el.get("name")
        row = have.get(name)
        if row is None:
            out.append("%s is in the plan and was not built." % name)
            continue
        want = element_view(el)
        for key, value in want.items():
            if key == "name":
                continue
            got = row.get(key)
            if key == "type":
                same = str(got or "").lower().replace(" ", "") == str(value).lower()
            elif key == "points":
                same = [[int(p[0]), int(p[1])] for p in got or []] == value
            elif isinstance(value, str) and value.startswith("#"):
                same = str(got or "").upper() == value
            elif key in ("font", "h_align", "v_align", "line_width", "radius", "image",
                         "actions", "wrap"):
                same = _built_value(key, got) == value
            else:
                same = got == value
            if not same:
                out.append("%s: %s is %r and the plan says %r." % (name, key, got, value))
        # What the built element has and the plan does not.
        for key in BINDINGS + ("actions", "wrap", "image", "v_align"):
            if key in want:
                continue
            got = _built_value(key, row.get(key))
            if got is not None if key == "v_align" else got not in (None, "", [], False):
                out.append("%s: %s is %r and the plan has none." % (name, key, row.get(key)))
    extra = [row.get("name") for row in built if row.get("name") not in set(wanted)]
    for name in extra:
        out.append("%s was built and is not in the plan." % name)
    return out


# ---------------------------------------------------------------------------
# Compiler messages, led back to the widget
# ---------------------------------------------------------------------------

def index(made: dict[str, Any]) -> dict[str, Any]:
    """What a compiler message can name, and where it comes from:
    {elements: {name: {page, widget}}, variables: {path: [{page, widget}]}}."""
    from . import check
    elements: dict[str, dict[str, str]] = {}
    uses: dict[str, list[dict[str, str]]] = {}
    for page in made["pages"] + made["dialogs"]:
        owner = {}
        for widget, names in page["widgets"].items():
            for name in names:
                owner[name] = widget
        for el in page["elements"]:
            name = el.get("name")
            where = {"page": page["name"], "widget": owner.get(name) or
                     (str(name).split("__")[0] if "__" in str(name) else "")}
            elements.setdefault(str(name), where)
            for use in check._element_uses([el], page["name"]):
                for path in check._vars_in(use["var"]):
                    rows = uses.setdefault(path.lower(), [])
                    if where not in rows:
                        rows.append(where)
    return {"elements": elements, "variables": uses}


def where_from(made: dict[str, Any], message: dict[str, Any],
               found: dict[str, Any] | None = None) -> list[dict[str, str]]:
    """The pages and widgets a compiler message belongs to, or [] when it
    names nothing this build made. A message about the helper program is
    led back by its line, one about an element by the element's name, and
    one about a variable by the widgets that use it."""
    import re
    from . import check
    found = found or index(made)
    text = " ".join(str(v) for v in message.values() if isinstance(v, (str, int)))
    out: list[dict[str, str]] = []

    def add(row: dict[str, Any]) -> None:
        row = {k: v for k, v in row.items() if k in ("page", "widget", "element") and v}
        if row and row not in out:
            out.append(row)

    helper = made.get("helper")
    m = re.search(r"Line\s+(\d+)[^()]*\((Impl|Decl)", text, re.I)
    if helper and m:
        key = ("i" if m.group(2).lower() == "impl" else "d") + m.group(1)
        part = "implementation" if key[0] == "i" else "declaration"
        rows = helper[part].split("\n")
        line = rows[int(m.group(1)) - 1] if 0 < int(m.group(1)) <= len(rows) else ""
        named = re.search(r"\b%s\b" % re.escape(helper["name"]), text)
        # CODESYS does not always say which object a message is about. A
        # message that names nothing is taken for the helper program only
        # when that line of the program holds a name the message quotes.
        quoted = [q for q in re.findall(r"'([^']+)'", str(message.get("text") or "")) if q]
        if key in helper["lines"] and (named or any(q in line for q in quoted)):
            add(helper["lines"][key])
    if helper and re.search(r"\b%s\b" % re.escape(helper["name"]), text):
        for name, row in helper["variables"].items():
            if re.search(r"\b%s\b" % re.escape(name), text) and row.get("where"):
                add(row["where"])
    for name in re.findall(r"\b[A-Za-z]\w*__\w+\b", text):
        if name in found["elements"]:
            add(dict(found["elements"][name], element=name))
    for page in made["pages"] + made["dialogs"]:
        if re.search(r"\b%s\b" % re.escape(page["name"]), text) and not out:
            add({"page": page["name"]})
    for path in check._vars_in(re.sub(r"['\"]", " ", text)):
        for row in found["variables"].get(path.lower(), []):
            add(row)
    return out

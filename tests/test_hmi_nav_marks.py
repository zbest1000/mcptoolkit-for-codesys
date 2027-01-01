"""The alarm mark of a navigation button never stands on its word.

In the pictures CODESYS drew at 800x480 the mark of "Unit" and of "Menu"
touched the last letter. The mark has the top right corner of its
button; a word that would reach into that corner from the middle of the
button stands low, under the mark, and so do the other words of the
navigation. The same holds for the buttons of the Menu page. Rule T4 of
the design check finds a filled element that lies over a text.
"""
from __future__ import annotations

import copy
import math
import re

import pytest

from mcptoolkit_for_codesys import visu_svg
from mcptoolkit_for_codesys.hmi import (adopt, check, components, plan, templates,
                                        text as hmi_text, tokens)

from .test_hmi_build import clean, codesys_rows, elements_of
from .test_hmi_check import button, els, label, shape

PANELS = tokens.panel_names()
SETS = [[name] for name in templates.NAMES] + ["all"]
MARK = re.compile(r"^(frame__nav_\w+?|menu__b\d+)_a(\d)$")


def word_rect(el):
    """(left, top, right, bottom) of the word of a button, measured here
    and not by the layer: a wrapped word counts as wide as the button."""
    size = el["font"]["size"]
    full = hmi_text.width(el["text"], size)
    lines = 1
    if el.get("wrap"):
        lines = int(math.ceil(full / (el["width"] - 10.0)))
        full = el["width"] - 8.0
    high = lines * size * hmi_text.LINE_HEIGHT
    left = el["x"] + (el["width"] - full) / 2.0
    top = {"top": el["y"], "bottom": el["y"] + el["height"] - high}.get(
        el.get("v_align"), el["y"] + (el["height"] - high) / 2.0)
    return left, top, left + full, top + high


def rect_of(el):
    if el.get("points"):
        xs = [p[0] for p in el["points"]]
        ys = [p[1] for p in el["points"]]
        return min(xs), min(ys), max(xs), max(ys)
    return el["x"], el["y"], el["x"] + el["width"], el["y"] + el["height"]


def meet(a, b):
    return not (a[0] >= b[2] or b[0] >= a[2] or a[1] >= b[3] or b[1] >= a[3])


def inside(a, b):
    return a[0] >= b[0] and a[1] >= b[1] and a[2] <= b[2] and a[3] <= b[3]


def marks_of(made):
    """(page, button, mark) for every corner mark of every page."""
    out = []
    for page in made["pages"]:
        by = {el["name"]: el for el in page["elements"]}
        for el in page["elements"]:
            found = MARK.match(el["name"])
            if found and el["type"] == "Polygon":
                out.append((page, by[found.group(1)], el))
    return out


def faults(made):
    """What is wrong with the corner marks and the buttons under them."""
    wrong = []
    for page, face, mark in marks_of(made):
        where = "%s %s" % (page["name"], mark["name"])
        if not inside(rect_of(mark), rect_of(face)):
            wrong.append("%s leaves its button" % where)
        if meet(rect_of(mark), word_rect(face)):
            wrong.append("%s stands on the word %r" % (where, face["text"]))
        number = next(el for el in page["elements"] if el["name"] == mark["name"] + "_n")
        if number["font"]["size"] < tokens.MIN_TEXT_PX:
            wrong.append("%s has a number under %d px" % (where, tokens.MIN_TEXT_PX))
        if min(face["width"], face["height"]) < tokens.MIN_TOUCH_PX:
            wrong.append("%s: the button is under %d px" % (where, tokens.MIN_TOUCH_PX))
        if face["font"]["size"] < tokens.MIN_TEXT_PX:
            wrong.append("%s: the word is under %d px" % (where, tokens.MIN_TEXT_PX))
        if not inside(word_rect(face), rect_of(face)):
            wrong.append("%s: the word %r leaves its button" % (where, face["text"]))
    return wrong


def alarms_everywhere(description):
    """The description with an alarm of every priority on every page, so
    every navigation button and every Menu button carries a mark."""
    d = copy.deepcopy(description)
    first = d["alarms"][0]
    number = 100
    d["alarms"] = []
    for page in d["pages"]:
        for priority in (1, 2, 3, 4):
            number += 1
            d["alarms"].append(dict(first, id=number, priority=priority, page=page["name"],
                                    text="%s alarm %d" % (first["tag"], number)))
    return d


# ---------------------------------------------------------------------------
# Every panel, every template
# ---------------------------------------------------------------------------

class TestEveryPanelAndTemplate:
    def test_the_table_has_twenty_panels(self):
        assert len(PANELS) == 20 and len(tokens.panels()) == 20

    @pytest.mark.parametrize("panel", PANELS)
    def test_no_mark_stands_on_the_word_of_its_button(self, panel):
        seen = 0
        for names in SETS:
            made = plan.make(templates.describe(names, panel)["description"])
            assert faults(made) == [], (panel, names)
            # The design check agrees: nothing filled lies over a text.
            for page in made["pages"] + made["dialogs"]:
                assert check.cover_pairs(page["elements"]) == [], (panel, names, page["name"])
            seen += len(marks_of(made))
        assert seen > 0                       # the templates do have marks

    @pytest.mark.parametrize("panel", PANELS)
    def test_nor_when_every_button_has_a_mark(self, panel):
        made = plan.make(alarms_everywhere(templates.describe("all", panel)["description"]))
        assert faults(made) == []
        first = made["pages"][0]
        faces = [el for el in first["elements"] if el["type"] == "Button"
                 and el["name"].startswith("frame__nav_")]
        marked = {face["name"] for page, face, _mark in marks_of(made) if page is first}
        # Home, the pages and Menu have one; Up and Back lead to no page of their own.
        assert marked == {f["name"] for f in faces} - {"frame__nav_up", "frame__nav_back"}
        assert clean(made) == []

    def test_both_forms_of_the_navigation_and_the_compact_frame_are_among_them(self):
        kinds = {(row["navigation"], row["height"] < 400) for row in tokens.panels()}
        assert {("rail", False), ("bottom", False), ("bottom", True)} <= kinds


# ---------------------------------------------------------------------------
# Where the word stands
# ---------------------------------------------------------------------------

def nav_buttons(made, page="Overview"):
    return [el for el in elements_of(made, page).values()
            if el["type"] == "Button" and el["name"].startswith("frame__nav_")]


class TestWhereTheWordStands:
    def test_at_800x480_the_marks_of_unit_and_menu_are_clear_of_the_word(self):
        """The case of the picture."""
        made = plan.make(templates.describe("all", "800x480")["description"])
        got = elements_of(made, "Overview")
        for face, mark in (("frame__nav_p_Unit", "frame__nav_p_Unit_a1"),
                           ("frame__nav_menu", "frame__nav_menu_a4")):
            word, corner = word_rect(got[face]), rect_of(got[mark])
            assert got[face]["v_align"] == "bottom"
            assert word[1] - corner[3] >= components.MARK_GAP        # under the mark
            assert not meet(corner, word)

    def test_a_word_in_the_middle_would_have_been_under_the_mark(self):
        made = plan.make(templates.describe("all", "800x480")["description"])
        got = elements_of(made, "Overview")
        before = dict(got["frame__nav_p_Unit"])
        del before["v_align"]
        assert meet(rect_of(got["frame__nav_p_Unit_a2"]), word_rect(before))

    @pytest.mark.parametrize("panel", PANELS)
    def test_the_words_of_one_navigation_stand_on_one_height(self, panel):
        made = plan.make(templates.describe("all", panel)["description"])
        for page in made["pages"]:
            faces = [el for el in page["elements"] if el["type"] == "Button"
                     and el["name"].startswith("frame__nav_") and not el.get("wrap")]
            assert len({el.get("v_align") for el in faces}) <= 1, (panel, page["name"])

    def test_a_wide_button_keeps_its_word_in_the_middle(self):
        made = plan.make(templates.describe("all", "1920x1080")["description"])
        faces = nav_buttons(made)
        assert faces and all("v_align" not in el for el in faces)
        assert faults(made) == []

    def test_without_an_alarm_nothing_moves(self):
        d = templates.describe("all", "800x480")["description"]
        d["alarms"] = []
        made = plan.make(d)
        assert marks_of(made) == []
        assert all("v_align" not in el for el in nav_buttons(made))

    def test_the_mark_is_in_the_top_right_corner_one_pixel_inside(self):
        made = plan.make(alarms_everywhere(templates.describe("all", "800x480")["description"]))
        for _page, face, mark in marks_of(made):
            corner, box = rect_of(mark), rect_of(face)
            assert corner[2] <= box[2] - 1 and corner[1] >= box[1] + 1
            assert box[2] - corner[0] <= components.corner_mark_px(
                components.Page(made["panel"], tokens.palette(None), None)) + 1

    @pytest.mark.parametrize("panel", [p for p in PANELS
                                       if tokens.panel(p)["navigation"] == "bottom"])
    def test_in_a_bottom_bar_the_bar_of_this_page_is_clear_of_word_and_mark(self, panel):
        made = plan.make(alarms_everywhere(templates.describe("all", panel)["description"]))
        for page in made["pages"]:
            by = {el["name"]: el for el in page["elements"]}
            here = by.get("frame__nav_here")
            if here is None:
                continue                       # a page behind the Menu button
            box = rect_of(here)
            faces = [el for el in page["elements"] if el["type"] == "Button"
                     and el["name"].startswith("frame__nav_") and inside(box, rect_of(el))]
            assert len(faces) == 1
            assert not meet(box, word_rect(faces[0])), (panel, page["name"])
            for _page, face, mark in marks_of(made):
                if _page is page and face is faces[0]:
                    assert not meet(box, rect_of(mark)), (panel, page["name"])
            assert here["width"] >= 16

    def test_label_beside_mark_says_where_a_word_has_room(self):
        page = components.Page(tokens.panel("800x480"), tokens.palette(None), None)
        b = components.corner_mark_px(page)
        assert b == 22
        # A short word in a wide button: the middle. In a narrow one: under the mark.
        assert components.label_beside_mark(page, "Unit", 136, 48) == (True, True)
        assert components.label_beside_mark(page, "Unit", 64, 48) == (False, True)
        # Two lines have no room under a mark on a button of the touch size.
        assert components.label_beside_mark(page, "Alarm history", 64, 48) == (False, False)
        # A high button holds the two lines under the mark.
        assert components.label_beside_mark(page, "Alarm history", 64, 64) == (False, True)


class TestAWordThatDoesNotFitBesideItsMark:
    def two_lines(self, alarm):
        d = {"panel": "800x480", "pages": [
            {"name": "Main", "title": "Main", "nav": "Home", "widgets": [
                {"id": "t", "type": "text", "at": [1, 1, 4, 2], "text": "Page"}]},
            {"name": "Dosing", "title": "Dosing", "nav": "Dosing unit", "parent": "Main",
             "widgets": [{"id": "t", "type": "text", "at": [1, 1, 4, 2], "text": "Page"}]}]}
        if alarm:
            d["alarms"] = [{"id": 1, "text": "P-101 fault", "priority": 2, "var": "P.xFault",
                            "page": "Dosing"}]
        return d

    def test_without_a_mark_the_two_lines_are_drawn(self):
        made = plan.make(self.two_lines(False))
        assert elements_of(made, "Main")["frame__nav_p_Dosing"]["wrap"] == "wrap"

    def test_with_a_mark_it_is_a_problem_said_once_with_the_way_out(self):
        with pytest.raises(plan.PlanError) as failed:
            plan.make(self.two_lines(True))
        said = [s for s in failed.value.problems if "alarm mark" in s]
        assert len(said) == 1
        assert said[0].startswith("Dosing: the alarm mark of its navigation button and the "
                                  "word 'Dosing unit' do not both fit")
        assert "`nav` word that fits on one line" in said[0]

    def test_a_word_of_one_line_is_the_way_out(self):
        d = self.two_lines(True)
        d["pages"][1]["nav"] = "Dose"
        made = plan.make(d)
        assert faults(made) == [] and len(marks_of(made)) == 2      # on both pages


# ---------------------------------------------------------------------------
# The bar of the current page on a rail, and the real line count
# ---------------------------------------------------------------------------

WORDS = ("Unit", "Mixer", "Dosing", "Mix tank", "Hot water", "Mix tank A", "Dosing unit",
         "Hot water loop", "Alarm history")
ODD_PANELS = [{"width": 1280, "height": 768}, {"width": 1100, "height": 640}]


def with_word(panel, word, marks):
    d = templates.describe("all", panel)["description"]
    d["pages"][1]["nav"] = word
    return alarms_everywhere(d) if marks else d


class TestAWordAtTheLimitOfItsButton:
    @pytest.mark.parametrize("panel", PANELS + ODD_PANELS)
    @pytest.mark.parametrize("marks", [False, True])
    def test_a_word_the_plan_accepts_passes_the_check(self, panel, marks):
        """Every word is either refused with the way out, or drawn clear of
        the bar of the current page and of its mark."""
        accepted = 0
        for word in WORDS:
            try:
                made = plan.make(with_word(panel, word, marks))
            except plan.PlanError as failed:
                said = [s for s in failed.problems if repr(word) in s]
                assert said and all("`nav` word" in s for s in said), (panel, word)
                continue
            accepted += 1
            # The check measures a wrapped word by its lines, as it breaks.
            assert clean(made) == [], (panel, word)
            for page in made["pages"] + made["dialogs"]:
                assert check.cover_pairs(page["elements"]) == [], (panel, word, page["name"])
                for el in page["elements"]:
                    if el["type"] == "Button" and el["name"].startswith("frame__nav_"):
                        assert inside(hmi_text.box(el), rect_of(el)), (panel, word)
        assert accepted > 0, panel

    @pytest.mark.parametrize("panel,word", [("1280x720", "Mix tank A"),
                                            ("1366x768", "Dosing unit")])
    def test_a_word_that_would_stand_under_the_bar_of_a_rail_is_refused(self, panel, word):
        with pytest.raises(plan.PlanError) as failed:
            plan.make(with_word(panel, word, False))
        said = [s for s in failed.value.problems if repr(word) in s]
        assert len(said) == 1 and "`nav` word of at most about" in said[0]

    def test_the_room_of_a_rail_word_leaves_the_bar_free_on_both_sides(self):
        page = components.Page(tokens.panel("1280x720"), tokens.palette(None), None)
        bar = plan.nav_bar_px(page)
        slot = {"x": 4, "y": 100, "width": 88, "height": 48}
        assert plan._nav_room(slot) == 78
        assert plan._nav_room(slot, bar) == 88 - 2 * (3 + bar + components.MARK_GAP)
        assert plan.nav_word_fits(page, "Mix tank A", slot)            # a bar at the bottom
        assert not plan.nav_word_fits(page, "Mix tank A", slot, bar)   # a rail
        assert plan.nav_word_room(page, slot, bar) < plan.nav_word_room(page, slot)

    def test_the_lines_are_counted_as_they_break_at_the_spaces(self):
        page = components.Page(tokens.panel("480x272"), tokens.palette(None), None)
        # By its length the word would take two lines of a button 60 px
        # wide. It breaks at its spaces into three.
        size = page.font["body"]
        assert math.ceil(hmi_text.width("Hot water loop", size) / 50.0) == 2
        wide, count = components.label_lines(page, "Hot water loop", 60)
        assert count == 3 and wide == pytest.approx(hmi_text.width("water", size))
        assert components.label_lines(page, "Unit", 60) == (hmi_text.width("Unit", size), 1)
        slot = {"x": 0, "y": 0, "width": 60, "height": 48}
        assert not plan.nav_word_fits(page, "Hot water loop", slot)
        assert plan.nav_word_fits(page, "Hot water loop", dict(slot, height=56))

    def test_a_button_does_not_wrap_a_word_into_more_lines_than_it_holds(self):
        page = components.Page(tokens.panel("480x272"), tokens.palette(None), None)
        page.button("b", 0, 0, 60, 48, "Hot water loop")
        assert any("'Hot water loop'" in s for s in page.problems)
        page = components.Page(tokens.panel("480x272"), tokens.palette(None), None)
        face = page.button("b", 0, 0, 60, 56, "Hot water loop")
        assert face["wrap"] == "wrap" and page.problems == []
        left, top, right, bottom = hmi_text.box(face)
        assert top >= 0 and bottom <= 56

    def test_the_problem_says_the_real_number_of_lines(self):
        with pytest.raises(plan.PlanError) as failed:
            plan.make(with_word("480x272", "Hot water loop", True))
        said = [s for s in failed.value.problems if "Menu page button" in s]
        assert said and "two lines" not in " ".join(failed.value.problems)
        found = re.search(r"is (\d+) by \d+ px on this panel and the word takes (\d) lines",
                          said[0])
        page = components.Page(tokens.panel("480x272"), tokens.palette(None), None)
        assert int(found.group(2)) == components.label_lines(
            page, "Hot water loop", int(found.group(1)))[1]


# ---------------------------------------------------------------------------
# The design check: rule T4
# ---------------------------------------------------------------------------

def mark(name, x, y, size=22, **more):
    return dict({"name": name, "type": "Polygon", "fill_color": "#E87722",
                 "frame_color": "#1A1A1A", "alarm_variable": "P.xFault",
                 "alarm_fill_color": "#E87722", "alarm_frame_color": "#1A1A1A",
                 "points": [[x, y], [x + size, y], [x + size // 2, y + size]]}, **more)


def covers(result):
    return [f["message"] for f in result["findings"]
            if f["rule"] == "T4" and "lies over the text" in f["message"]]


class TestTheCheckFindsAMarkOnAWord:
    def test_a_mark_on_the_word_of_its_button_is_found(self):
        # "Menu" at 14 px is 35 px wide: in a button of 64 px it ends 49.5 px in.
        got = els(button("frame__nav_menu", "Menu", x=4, y=64, w=64, h=48),
                  mark("frame__nav_menu_a2", 4 + 64 - 23, 65))
        assert covers(got) == ["frame__nav_menu_a2 lies over the text of frame__nav_menu."]
        finding = [f for f in got["findings"] if f["rule"] == "T4"][0]
        assert finding["severity"] == "warning" and finding["element"] == "frame__nav_menu_a2"
        assert "v_align" in finding["fix"]

    def test_the_same_mark_over_a_word_that_stands_low_is_not(self):
        got = els(button("frame__nav_menu", "Menu", x=4, y=64, w=64, h=48, v_align="bottom"),
                  mark("frame__nav_menu_a2", 4 + 64 - 23, 65))
        assert covers(got) == []

    def test_a_mark_in_the_corner_of_a_wide_button_is_not(self):
        got = els(button("frame__nav_menu", "Menu", x=4, y=64, w=136, h=72),
                  mark("frame__nav_menu_a2", 4 + 136 - 23, 65))
        assert covers(got) == []

    def test_the_layout_of_before_is_found_on_the_planned_page(self):
        made = plan.make(templates.describe("all", "800x480")["description"])
        page = made["pages"][0]
        old = [dict(el) for el in page["elements"]]
        for el in old:
            el.pop("v_align", None)
        result = check.check_elements(old, page["name"], page["width"], page["height"],
                                      page["background"], page.get("level"),
                                      made["panel"]["step"], made["palette"],
                                      regions=page.get("regions"))
        found = covers(result)
        assert "frame__nav_p_Unit_a2 lies over the text of frame__nav_p_Unit." in found
        assert "frame__nav_menu_a4 lies over the text of frame__nav_menu." in found
        assert clean(made) == []

    def test_what_codesys_gives_back_is_checked_the_same(self):
        """The read path gives the alignments as numbers."""
        made = plan.make(templates.describe("all", "800x480")["description"])
        page = made["pages"][0]
        rows = codesys_rows(page["elements"])
        face = next(r for r in rows if r["name"] == "frame__nav_p_Unit")
        assert face["v_align"] == 2
        assert check.cover_pairs(rows) == []
        assert plan.compare(page["elements"], rows) == []
        del face["v_align"]                    # the word back in the middle
        assert {"a": "frame__nav_p_Unit_a2", "b": "frame__nav_p_Unit"} in check.cover_pairs(rows)
        assert "frame__nav_p_Unit: v_align is None and the plan says 2." in \
            plan.compare(page["elements"], rows)

    def test_a_text_moved_by_hand_differs_from_the_plan(self):
        made = plan.make(templates.describe("all", "1920x1080")["description"])
        page = made["pages"][0]
        rows = codesys_rows(page["elements"])
        next(r for r in rows if r["name"] == "frame__nav_home")["v_align"] = 0
        assert plan.compare(page["elements"], rows) == [
            "frame__nav_home: v_align is 0 and the plan has none."]

    def test_a_text_in_front_of_a_fill_is_not_covered(self):
        got = els(shape("card", x=16, y=16, w=200, h=64),
                  label("title", "Level", x=24, y=24, w=100, h=24))
        assert covers(got) == []

    def test_states_drawn_in_one_place_are_not_a_cover(self):
        got = els(label("w__off", "Off", x=16, y=16, w=60, h=24, invisible_variable="P.xRun"),
                  shape("w__on", x=16, y=16, w=40, h=24, invisible_variable="NOT P.xRun"))
        assert covers(got) == []
        # Hidden by the same variable they show together: that is a cover.
        got = els(label("w__off", "Off", x=16, y=16, w=60, h=24, invisible_variable="P.xRun"),
                  shape("w__on", x=16, y=16, w=40, h=24, invisible_variable="P.xRun"))
        assert covers(got) == ["w__on lies over the text of w__off."]

    def test_a_fill_over_the_whole_of_a_text_hides_it(self):
        got = els(label("w__word", "Off", x=16, y=16, w=60, h=24),
                  shape("w__lid", x=16, y=16, w=60, h=24))
        assert covers(got) == ["w__lid lies over the text of w__word."]
        got = els(label("word", "Pressure", x=100, y=100, w=120, h=40),
                  shape("lid", x=80, y=80, w=200, h=100))
        assert covers(got) == ["lid lies over the text of word."]

    def test_a_lid_that_a_variable_hides_is_a_state_of_the_place(self):
        got = els(label("w__word", "Off", x=16, y=16, w=60, h=24),
                  shape("w__lid", x=16, y=16, w=60, h=24, invisible_variable="NOT P.xFault"))
        assert covers(got) == []

    def test_two_conditions_without_a_common_variable_show_together(self):
        # A mark hidden by its selector on a button hidden by a user level.
        face = button("frame__nav_menu", "Menu", x=4, y=64, w=64, h=48,
                      invisible_variable="User.xGuest")
        got = els(face, mark("frame__nav_menu_a2", 4 + 64 - 23, 65,
                             invisible_variable="PRG_HMI.iPage_Menu <> 2"))
        assert covers(got) == ["frame__nav_menu_a2 lies over the text of frame__nav_menu."]

    def test_states_of_one_selector_are_not_a_cover(self):
        got = els(label("w__one", "Stopped", x=16, y=16, w=80, h=24,
                        invisible_variable="PRG_HMI.iState <> 1"),
                  shape("w__two", x=16, y=16, w=40, h=24,
                        invisible_variable="PRG_HMI.iState <> 2"))
        assert covers(got) == []
        got = els(label("w__one", "Stopped", x=16, y=16, w=80, h=24,
                        invisible_variable="P.xRun OR P.xFault"),
                  shape("w__two", x=16, y=16, w=40, h=24, invisible_variable="NOT P.xFault"))
        assert covers(got) == []

    def test_a_pixel_is_not_counted_and_two_are(self):
        # "Level" left aligned at 14 px starts 4 px in and is 31.9 px wide.
        word = label("w__word", "Level", x=100, y=16, w=160, h=24, h_align="left")
        right = hmi_text.box(word)[2]
        near = shape("w__dot", x=math.ceil(right) - 1, y=16, w=10, h=10)
        assert covers(els(word, near)) == []
        on = shape("w__dot", x=math.ceil(right) - 3, y=16, w=10, h=10)
        assert covers(els(word, on)) == ["w__dot lies over the text of w__word."]

    def test_a_see_through_element_covers_nothing(self):
        got = els(button("b", "Start", x=16, y=64, w=96, h=48),
                  dict(shape("b_touch", x=16, y=64, w=40, h=20), fill_color="transparent",
                       frame_color="transparent"))
        assert covers(got) == []


class TestTheFeedbackMarkOfAButton:
    """The same slip in the corner of a command button: found by the rule."""

    @pytest.mark.parametrize("panel", ["720x1280", "1080x1920", "800x480"])
    def test_it_is_clear_of_the_words_of_its_button(self, panel):
        made = plan.make(templates.describe("service", panel)["description"])
        got = elements_of(made, made["pages"][0]["name"])
        dots = [n for n in got if n.endswith("_fb")]
        assert dots
        for name in dots:
            face = got[name[:-3]]
            assert not meet(rect_of(got[name]), hmi_text.box(face)), (panel, name)
            assert inside(rect_of(got[name]), rect_of(face))
            assert min(got[name]["width"], got[name]["height"]) >= 4


# ---------------------------------------------------------------------------
# Where a text is measured
# ---------------------------------------------------------------------------

class TestTextBox:
    FONT = {"name": "Arial", "size": 20, "bold": False}

    def el(self, **more):
        return dict({"type": "Rectangle", "x": 100, "y": 50, "width": 200, "height": 100,
                     "text": "Level", "font": self.FONT}, **more)

    def test_the_middle_when_nothing_is_said(self):
        wide = hmi_text.width("Level", 20)
        left, top, right, bottom = hmi_text.box(self.el())
        assert (left, right) == pytest.approx((100 + (200 - wide) / 2, 100 + (200 + wide) / 2))
        assert (top, bottom) == pytest.approx((50 + (100 - 24) / 2, 50 + (100 + 24) / 2))

    @pytest.mark.parametrize("value,top", [("top", 50), (0, 50), ("bottom", 126), (2, 126),
                                           ("middle", 88), (1, 88)])
    def test_top_and_bottom_by_name_and_by_number(self, value, top):
        assert hmi_text.box(self.el(v_align=value))[1] == pytest.approx(top)

    @pytest.mark.parametrize("value", ["left", 0])
    def test_left(self, value):
        assert hmi_text.box(self.el(h_align=value))[0] == 104

    @pytest.mark.parametrize("value", ["right", 2])
    def test_right(self, value):
        assert hmi_text.box(self.el(h_align=value))[2] == 296

    def test_a_wrapped_text_is_broken_at_its_spaces(self):
        one = hmi_text.box(self.el(text="Reset counters", width=100))
        two = hmi_text.box(self.el(text="Reset counters", width=100, wrap="wrap"))
        assert two[3] - two[1] == pytest.approx(48) and one[3] - one[1] == pytest.approx(24)
        assert two[2] - two[0] == pytest.approx(hmi_text.width("counters", 20))

    def test_nothing_to_measure(self):
        assert hmi_text.box(self.el(text="")) is None
        assert hmi_text.box(self.el(text="%s", text_variable="P.sName")) is None
        assert hmi_text.box({"type": "Polygon", "points": [[0, 0], [4, 4]], "text": "x",
                             "font": self.FONT}) is None
        assert hmi_text.box({"type": "Rectangle", "text": "x", "x": 0, "y": 0, "width": 9,
                             "height": 9}) is None


class TestTheOtherReaders:
    def test_the_picture_draws_a_low_word_low(self):
        middle = visu_svg.render([button("b", "Menu", x=0, y=0, w=64, h=48)])
        low = visu_svg.render([button("b", "Menu", x=0, y=0, w=64, h=48, v_align="bottom")])
        again = visu_svg.render([button("b", "Menu", x=0, y=0, w=64, h=48, v_align=2)])
        at = lambda svg: float(re.search(r'<text x="[\d.]+" y="([\d.]+)"', svg).group(1))
        assert at(middle) == 24 and at(low) > 30 and at(low) == at(again)

    def test_adoption_keeps_where_a_text_stands(self):
        row = {"id": 1, "type": "Rectangle", "name": "Note", "x": 8, "y": 8, "width": 120,
               "height": 48, "text": "Note", "v_align": 2}
        assert adopt._COPIED.count("v_align") == 1 and adopt._V_ALIGN[row["v_align"]] == "bottom"

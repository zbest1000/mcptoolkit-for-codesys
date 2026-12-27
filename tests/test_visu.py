"""Visualizations: the parts that need no CODESYS."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from mcptoolkit_for_codesys import visu_svg
from mcptoolkit_for_codesys.file_access import FileAccess
from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext, annotations_for

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
spec = importlib.util.spec_from_file_location("_codesys_helpers_visu", SCRIPTS / "_codesys_helpers.py")
h = importlib.util.module_from_spec(spec)
spec.loader.exec_module(h)

TYPES = ["Rectangle", "Ellipse", "Button", "Lamp", "Line", "Frame"]


class TestColors:
    @pytest.mark.parametrize("value,expected", [
        ("#FF8000", (255, 255, 128, 0)), ("#80ff8000", (128, 255, 128, 0)),
        ("red", (255, 255, 0, 0)), ("White", (255, 255, 255, 255)),
        ([1, 2, 3], (255, 1, 2, 3)), ([9, 1, 2, 3], (9, 1, 2, 3)),
        ("transparent", (0, 255, 255, 255)),
    ])
    def test_accepted_forms(self, value, expected):
        assert h.parse_color(value) == expected

    @pytest.mark.parametrize("value", ["nope", "#12", "#GGGGGG", [1, 2], [1, 2, 300], 5])
    def test_anything_else_says_what_is_accepted(self, value):
        with pytest.raises(ValueError, match="#RRGGBB"):
            h.parse_color(value)


class TestSpecProblems:
    def test_a_good_element_has_none(self):
        spec = {"type": "button", "name": "Start", "x": 1, "y": 2, "width": 3, "height": 4,
                "text": "Start", "fill_color": "#112233", "h_align": "left",
                "actions": [{"kind": "execute_st", "code": "x := 1;"},
                            {"event": "down", "kind": "change_visualization", "go": "next"}],
                "properties": {"Appearance.Line width": 2}}
        assert h.visu_spec_problems(spec, TYPES, True) == []

    @pytest.mark.parametrize("spec,needle", [
        ({}, "'type' is missing"),
        ({"type": "Blob"}, "unknown type 'Blob'"),
        ({"type": "Lamp", "colour": "red"}, "unknown key 'colour'"),
        ({"type": "Lamp", "fill_color": "nope"}, "is not a colour"),
        ({"type": "Lamp", "h_align": "sideways"}, "h_align"),
        ({"type": "Button", "actions": [{"code": "x"}]}, "needs a 'kind'"),
        ({"type": "Button", "actions": [{"kind": "fly"}]}, "unknown action kind"),
        ({"type": "Button", "actions": [{"kind": "execute_st"}]}, "needs 'code'"),
        ({"type": "Button", "actions": [{"kind": "write_variable"}]}, "needs 'variable'"),
        ({"type": "Button", "actions": [{"kind": "change_visualization"}]}, "needs 'visualization'"),
        ({"type": "Button", "actions": [{"kind": "execute_st", "code": "x", "event": "hover"}]},
         "event"),
        ({"type": "Line", "points": [[1, 2, 3]]}, "pairs"),
        ("Rectangle", "described by an object"),
    ])
    def test_what_is_wrong_is_named(self, spec, needle):
        assert needle in "; ".join(h.visu_spec_problems(spec, TYPES, True))

    def test_a_change_names_its_element_and_needs_no_type(self):
        assert h.visu_spec_problems({"element": 3, "x": 5}, TYPES, False) == []
        assert h.visu_spec_problems({"element": 0, "x": 5}, TYPES, False) == []
        assert "'element' is missing" in h.visu_spec_problems({"x": 5}, TYPES, False)[0]

    def test_every_short_name_has_a_place(self):
        assert all(paths and all(isinstance(p, str) for p in paths)
                   for paths in h.VISU_SHORT.values())
        assert not set(h.VISU_SHORT) & set(h.VISU_SPEC_KEYS)


ELEMENTS = [
    {"id": 0, "type": "Rectangle", "name": "Title", "x": 10, "y": 10, "width": 200, "height": 40,
     "text": "Tank <1>", "fill_color": "#003366", "frame_color": "#000000", "h_align": 0,
     "font": {"name": "Arial", "size": 16.0, "bold": True, "italic": False, "color": "#FFFFFF"}},
    {"id": 1, "type": "Ellipse", "name": "Dot", "x": 300, "y": 10, "width": 40, "height": 40,
     "fill_color": "#8000A000"},
    {"id": 2, "type": "Button", "name": "Start", "x": 10, "y": 60, "width": 100, "height": 30,
     "text": "Start", "tap_variable": "PLC_PRG.xStart"},
    {"id": 3, "type": "Line", "name": "L", "points": [[10, 100], [340, 100]], "line_width": 2},
    {"id": 4, "type": "Lamp", "name": "Run", "x": 300, "y": 60, "width": 30, "height": 30,
     "variable": "PLC_PRG.xRun"},
    {"id": 5, "type": "Frame", "name": "Sub", "x": 10, "y": 110, "width": 330, "height": 100},
    {"id": 6, "type": "RotarySwitch", "name": "Sw", "x": 150, "y": 60, "width": 30, "height": 30},
]


class TestPreview:
    def test_the_picture_is_well_formed_and_holds_every_element(self):
        import xml.etree.ElementTree as ET
        svg = visu_svg.render(ELEMENTS, "App/Visu_Main")
        root = ET.fromstring(svg)
        assert root.attrib["width"] == "360" and root.attrib["height"] == "230"
        groups = [g for g in root if g.tag.endswith("}g")]
        assert len(groups) == len(ELEMENTS)
        assert "Tank &lt;1&gt;" in svg                       # text is escaped
        assert 'fill="#003366"' in svg and 'font-weight="bold"' in svg
        assert 'fill-opacity="0.502"' in svg                  # '#80...' is half transparent
        see_through = visu_svg.render([{"id": 1, "type": "Rectangle", "x": 0, "y": 0, "width": 9,
                                        "height": 9, "fill_color": "transparent",
                                        "frame_color": "transparent"}])
        assert 'fill-opacity="0" stroke="#FFFFFF" stroke-opacity="0"' in see_through
        assert "tap_variable: PLC_PRG.xStart" in svg          # bindings are in the tooltip
        assert "<ellipse" in svg and "<polyline" in svg and "RotarySwitch" in svg

    def test_an_empty_screen_still_draws(self):
        assert visu_svg.render([], "").startswith("<svg")
        assert visu_svg.size_of([]) == (20, 20)

    def test_overlaps_are_found_but_nesting_and_frames_are_not(self):
        els = [
            {"name": "Panel", "type": "Rectangle", "x": 0, "y": 0, "width": 200, "height": 200},
            {"name": "Inside", "type": "Button", "x": 10, "y": 10, "width": 50, "height": 20},
            {"name": "A", "type": "Button", "x": 300, "y": 0, "width": 100, "height": 40},
            {"name": "B", "type": "Button", "x": 380, "y": 20, "width": 100, "height": 40},
            {"name": "F", "type": "Frame", "x": 350, "y": 0, "width": 100, "height": 100},
            {"name": "Touching", "type": "Button", "x": 480, "y": 20, "width": 10, "height": 10},
        ]
        assert visu_svg.overlaps(els) == [{"a": "A", "b": "B"}]


class _Result:
    status = "ok"
    error = None

    def __init__(self, data):
        self.data = data


class _Ipc:
    def __init__(self):
        self.calls = []

    async def call(self, op, args, timeout_s=None):
        self.calls.append((op, args))
        return _Result({"visu": "App/Visu_Main", "count": len(ELEMENTS), "elements": ELEMENTS})


class TestPreviewTool:
    async def test_it_returns_the_picture_or_writes_it(self, tmp_path):
        ipc = _Ipc()
        ctx = ToolContext(ipc=ipc, install=None, manager=None)
        tool = REGISTRY.get("codesys.visu.preview")
        out = json.loads(await tool.handler(ctx, {"visu": "Visu_Main"}))["data"]
        assert out["svg"].startswith("<svg") and out["elements"] == 7 and out["overlaps"] == []
        assert ipc.calls[0] == ("visu.elements", {"visu": "Visu_Main", "detail": True})
        target = tmp_path / "sub" / "main.svg"
        out = json.loads(await tool.handler(ctx, {"visu": "Visu_Main", "path": str(target)}))["data"]
        assert "svg" not in out and target.read_text(encoding="utf-8").startswith("<svg")
        out = json.loads(await tool.handler(ctx, {"visu": "Visu_Main", "path": str(tmp_path / "x.txt")}))
        assert out["error_kind"] == "ValidationError"

    def test_the_folder_whitelist_covers_the_written_file(self, tmp_path):
        access = FileAccess([str(tmp_path)])
        assert access.check("codesys.visu.preview", {"visu": "V", "path": str(tmp_path / "a.svg")}) is None
        outside = str(tmp_path.parent / "elsewhere" / "a.svg")
        assert "outside" in access.check("codesys.visu.preview", {"visu": "V", "path": outside})
        assert access.check("codesys.visu.preview", {"visu": "V"}) is None

    def test_annotations(self):
        for name in ("codesys.visu.info", "codesys.visu.list", "codesys.visu.elements",
                     "codesys.visu.element_properties"):
            assert annotations_for(name).readOnlyHint is True
        assert annotations_for("codesys.visu.remove_elements").destructiveHint is True
        assert annotations_for("codesys.visu.create").readOnlyHint is False

    def test_the_whitelist_covers_the_screenshot_too(self, tmp_path):
        access = FileAccess([str(tmp_path)])
        outside = str(tmp_path.parent / "elsewhere" / "a.png")
        assert "outside" in access.check("codesys.visu.screenshot", {"visu": "V", "path": outside})


class TestDesignNotes:
    @staticmethod
    def _notes(*elements):
        return [n["note"] for n in visu_svg.design_notes(list(elements))]

    def test_a_screen_after_the_guide_has_none(self):
        assert self._notes(
            {"name": "Label", "type": "Rectangle", "x": 20, "y": 80, "width": 120, "height": 24,
             "text": "Temperature", "fill_color": "transparent", "frame_color": "transparent",
             "font": {"size": 12, "color": "#4D4D4D"}},
            {"name": "Temp", "type": "Rectangle", "x": 150, "y": 80, "width": 100, "height": 24,
             "text": "%2.1f C", "text_variable": "PLC_PRG.rTemp", "fill_color": "#E6E6E6",
             "alarm_variable": "PLC_PRG.xHigh", "font": {"size": 14, "color": "#1A1A1A"}},
            {"name": "Start", "type": "Button", "x": 20, "y": 400, "width": 140, "height": 48,
             "text": "Start pump", "color": "#F2F2F2", "tap_variable": "PLC_PRG.xStart",
             "font": {"size": 14, "color": "#1A1A1A"}},
        ) == []

    @pytest.mark.parametrize("element,needle", [
        ({"name": "B", "type": "Button", "x": 0, "y": 0, "width": 30, "height": 20},
         "too small for a finger"),
        ({"name": "T", "type": "Rectangle", "x": 0, "y": 0, "width": 90, "height": 20,
          "text": "x", "font": {"size": 8}}, "8 pt"),
        ({"name": "T", "type": "Rectangle", "x": 0, "y": 0, "width": 90, "height": 20,
          "text": "x", "fill_color": "#D9D9D9", "font": {"size": 12, "color": "#BFBFBF"}},
         "contrast"),
        ({"name": "T", "type": "Rectangle", "x": 0, "y": 0, "width": 90, "height": 20,
          "fill_color": "#FF0000"}, "filled red without an alarm"),
        ({"name": "B", "type": "Button", "x": 0, "y": 0, "width": 90, "height": 48, "text": "Go",
          "color": "#505050", "font": {"size": 14, "color": "#000000"}}, "against the button"),
        ({"name": "T", "type": "Ellipse", "x": 0, "y": 0, "width": 90, "height": 20,
          "fill_color": "#00C000"}, "filled green"),
        ({"name": "T", "type": "Rectangle", "x": 0, "y": 0, "width": 90, "height": 20,
          "text": "Level %d"}, "no text_variable"),
        ({"name": "T", "type": "Rectangle", "x": 0, "y": 0, "width": 90, "height": 20,
          "text": "Level", "text_variable": "PLC_PRG.i"}, "no placeholder"),
        ({"name": "GenElemInst_4", "type": "Lamp", "x": 0, "y": 0, "width": 50, "height": 50,
          "variable": "PLC_PRG.x"}, "has no name"),
    ])
    def test_each_departure_is_named(self, element, needle):
        assert needle in " ".join(self._notes(element))

    def test_an_alarm_colour_with_its_alarm_is_fine(self):
        assert self._notes({"name": "T", "type": "Rectangle", "x": 0, "y": 0, "width": 90,
                            "height": 20, "fill_color": "#D32F2F",
                            "alarm_variable": "PLC_PRG.xAlarm"}) == []

    def test_edges_that_almost_line_up(self):
        notes = self._notes(
            {"name": "A", "type": "Rectangle", "x": 20, "y": 10, "width": 50, "height": 20},
            {"name": "B", "type": "Rectangle", "x": 22, "y": 60, "width": 50, "height": 20},
            {"name": "C", "type": "Rectangle", "x": 20, "y": 110, "width": 50, "height": 20})
        assert notes == ["left edges of this and C differ by 2 px. Align them."]

    def test_too_many_colours(self):
        els = [{"name": "E%d" % i, "type": "Rectangle", "x": i * 100, "y": 0, "width": 50,
                "height": 20, "fill_color": "#%02X%02X%02X" % (200 - i * 10, 200, 200)}
               for i in range(8)]
        assert "8 fill colours" in " ".join(self._notes(*els))

    def test_contrast_ratio(self):
        assert visu_svg.contrast("#000000", "#FFFFFF") == 21.0
        assert visu_svg.contrast("#FFFFFF", "#FFFFFF") == 1.0
        assert visu_svg.contrast("nope", "#FFFFFF") is None


class TestDesignGuide:
    def test_the_guide_is_a_resource_and_the_skill_carries_the_same_text(self):
        from mcptoolkit_for_codesys import resources
        guide = resources.text("codesys://guide/hmi-design")
        for needle in ("ISA-101", "#D9D9D9", "48 by 48", "visu.preview", "alarm_variable"):
            assert needle in guide
        skill = (SCRIPTS.parent / "skills" / "hmi-scada-design" / "SKILL.md").read_text(
            encoding="utf-8")
        assert skill.startswith("---\nname: hmi-scada-design\ndescription: ")
        assert skill.split("---\n", 2)[2].strip() == guide.strip()

    def test_the_examples_in_the_guide_are_valid_elements(self):
        import re
        from mcptoolkit_for_codesys import resources
        guide = resources.text("codesys://guide/hmi-design")
        blocks = re.findall(r"```json\n(.*?)```", guide, re.S)
        assert len(blocks) == 2
        elements = []
        for block in blocks:
            data = json.loads(block)
            elements += data if isinstance(data, list) else [data]
        types = ["Rectangle", "Button"]
        for element in elements:
            assert h.visu_spec_problems(element, types, True) == []

"""The HMI symbol set, the custom SVG check and the contact sheet."""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from mcptoolkit_for_codesys.file_access import FILE_ARGS, WRITES, FileAccess
from mcptoolkit_for_codesys.hmi import sheet, svgcheck, symbols, text, tokens
from mcptoolkit_for_codesys.tools import REGISTRY, ToolContext, _READ_ONLY

NAMES = symbols.names()
SVG = "{http://www.w3.org/2000/svg}"

# The first set the specification names.
NAMED = [
    "pump_centrifugal", "pump_positive_displacement", "fan", "compressor", "motor", "agitator",
    "conveyor_belt", "conveyor_screw", "rotary_feeder",
    "valve", "valve_three_way", "valve_control", "valve_ball", "valve_butterfly", "valve_check",
    "valve_relief", "valve_solenoid", "valve_hand",
    "actuator_pneumatic", "actuator_electric", "actuator_manual",
    "tank_vertical", "tank_horizontal", "tank_open", "silo", "reactor_jacketed",
    "pressure_vessel", "column",
    "heat_exchanger_shell_tube", "heat_exchanger_plate", "heater_electric", "cooler", "burner",
    "filter", "strainer", "cyclone", "centrifuge",
    "pipe", "signal_line", "electrical_line", "flow_arrow", "tee", "off_page_connector",
    "line_break",
    "instrument_field", "instrument_panel", "instrument_shared",
    "cylinder", "gripper", "sensor_proximity", "light_barrier", "stack_light",
    "breaker", "contactor", "drive_vfd", "transformer",
]


class TestTheSet:
    def test_every_named_symbol_is_there(self):
        assert NAMES == NAMED
        assert len(NAMES) >= 48

    @pytest.mark.parametrize("name", NAMES)
    def test_a_symbol_is_complete_data(self, name):
        s = symbols.get(name)
        assert s["kind"] in symbols.KINDS and s["group"] in symbols.GROUPS
        assert s["title"] and s["prims"] and s["ports"]
        for prim in s["prims"]:
            body = symbols._body(prim)
            assert body[0] in ("line", "polyline", "polygon", "rect", "circle", "arc", "path")
            if body[0] in ("polygon", "path"):
                assert body[2] in symbols.FILLS
            if body[0] == "rect":
                assert body[5] in symbols.FILLS
            if body[0] == "circle":
                assert body[4] in symbols.FILLS
        for port, (x, y, direction) in s["ports"].items():
            assert re.match(r"^[a-z][a-z0-9_]*$", port)
            assert direction in symbols.DIRECTIONS

    @pytest.mark.parametrize("name", NAMES)
    def test_it_stays_inside_the_box_of_100_units(self, name):
        left, top, right, bottom = symbols.bounds(symbols.get(name))
        assert left >= 2 and top >= 2 and right <= 98 and bottom <= 98
        assert right - left >= 20 or bottom - top >= 20

    @pytest.mark.parametrize("name", NAMES)
    @pytest.mark.parametrize("rotation", [0, 1, 2, 3])
    def test_every_port_lies_on_the_outline(self, name, rotation):
        s = symbols.rotated(symbols.get(name), rotation)
        for port, (x, y, _direction) in s["ports"].items():
            assert symbols.distance_to_outline(s, x, y) <= 0.5, (name, port)

    @pytest.mark.parametrize("name", NAMES)
    def test_a_port_points_away_from_the_symbol(self, name):
        s = symbols.get(name)
        left, top, right, bottom = symbols.bounds(s)
        cx, cy = (left + right) / 2.0, (top + bottom) / 2.0
        for port, (x, y, direction) in s["ports"].items():
            if (name, port) == ("agitator", "mount"):
                continue            # where the drive sits on the vessel, shaft downwards
            away = {"left": x <= cx, "right": x >= cx, "up": y <= cy, "down": y >= cy}[direction]
            assert away, (name, port)

    def test_an_unknown_symbol_names_the_near_ones(self):
        with pytest.raises(KeyError) as err:
            symbols.get("pump_centrifugel")
        assert "Did you mean pump_centrifugal" in err.value.args[0]
        assert "tank_vertical" in err.value.args[0]

    def test_kinds_and_state_words(self):
        assert symbols.state_words(symbols.get("pump_centrifugal")) == ("Stop", "Run")
        assert symbols.state_words(symbols.get("valve")) == ("Closed", "Open")
        assert symbols.state_words(symbols.get("breaker")) == ("Open", "Closed")
        assert symbols.state_words(symbols.get("sensor_proximity")) == ("Off", "On")
        for name in ("tank_vertical", "filter", "instrument_field", "pipe", "valve_check"):
            assert symbols.state_words(symbols.get(name)) is None

    def test_the_catalogue(self):
        rows = symbols.catalogue()
        assert [r["name"] for r in rows] == NAMES
        pump = rows[0]
        assert pump["ports"] == {"in": {"x": 22, "y": 50, "dir": "left"},
                                 "out": {"x": 78, "y": 50, "dir": "right"}}
        assert pump["states"] == ["Stop", "Run"] and pump["native"] is True
        assert json.dumps(rows)

    def test_ports_of_a_placed_and_turned_symbol(self):
        assert symbols.ports("valve", 100, 200, 50) == {
            "in": {"x": 110.0, "y": 225.0, "dir": "left"},
            "out": {"x": 140.0, "y": 225.0, "dir": "right"}}
        assert symbols.ports("valve", 100, 200, 50, rotation=1) == {
            "in": {"x": 125.0, "y": 210.0, "dir": "up"},
            "out": {"x": 125.0, "y": 240.0, "dir": "down"}}
        assert symbols.rotated(symbols.get("valve"), 4) is symbols.get("valve")


def _colours(svg):
    return set(re.findall(r"#[0-9A-Fa-f]{6}", svg))


class TestSvg:
    @pytest.mark.parametrize("name", NAMES)
    @pytest.mark.parametrize("state", ["off", "on"])
    def test_every_symbol_is_valid_svg_in_the_palette(self, name, state):
        svg = symbols.to_svg(name, 96, state, tag="P-101", show_state=True, alarm=1, rotation=1)
        root = ET.fromstring(svg)
        assert root.tag == SVG + "svg"
        assert int(root.attrib["width"]) >= 96 and int(root.attrib["height"]) >= 96
        pal = tokens.palette()
        allowed = {pal[k] for k in ("line", "equip_on", "equip_off", "background", "text",
                                    "label", "alarm_outline")}
        allowed |= {pal["alarms"][0]["color"], pal["alarms"][0]["on_color"]}
        assert _colours(svg) <= allowed
        assert "P-101" in svg or symbols.get(name)["kind"] == "instrument"

    @pytest.mark.parametrize("name", NAMES)
    def test_no_colour_shows_a_state(self, name):
        for state in ("off", "on"):
            for colour in _colours(symbols.to_svg(name, 96, state, show_state=True)):
                assert tokens.signal_colour(colour) is None

    @pytest.mark.parametrize("name", [n for n in NAMES if symbols.state_words(symbols.get(n))])
    def test_the_two_states_differ_without_colour(self, name):
        off, on = symbols.to_svg(name, 96, "off"), symbols.to_svg(name, 96, "on")
        assert off != on
        words = symbols.state_words(symbols.get(name))
        assert ">%s<" % words[0] in symbols.to_svg(name, 96, "off", show_state=True)
        assert ">%s<" % words[1] in symbols.to_svg(name, 96, "on", show_state=True)
        assert ">%s Man<" % words[1] in symbols.to_svg(name, 96, "on", show_state=True,
                                                       manual=True)

    @pytest.mark.parametrize("size", [48, 96, 200])
    def test_the_outline_is_2_px_at_every_size(self, size):
        root = ET.fromstring(symbols.to_svg("pump_centrifugal", size))
        group = root.find(SVG + "g")
        factor = float(re.search(r"scale\(([\d.]+)\)", group.attrib["transform"]).group(1))
        for shape in group:
            assert abs(float(shape.attrib["stroke-width"]) * factor - 2.0) < 0.03
        thin = ET.fromstring(symbols.to_svg("signal_line", size)).find(SVG + "g")[0]
        assert abs(float(thin.attrib["stroke-width"]) * factor - 1.0) < 0.03
        assert "stroke-dasharray" in thin.attrib

    def test_text_is_never_under_14_px(self):
        svg = symbols.to_svg("pump_centrifugal", 48, tag="P-101", show_state=True)
        assert {int(s) for s in re.findall(r'font-size="(\d+)"', svg)} == {14}

    @pytest.mark.parametrize("priority,shape_points", [(1, 4), (2, 3), (3, 3), (4, 4)])
    def test_the_alarm_badge_has_colour_shape_and_number(self, priority, shape_points):
        pal = tokens.palette()
        svg = symbols.badge_svg(priority, 0, 0, 24, pal)
        root = ET.fromstring(svg)
        polygon = root.find("polygon")
        assert polygon.attrib["fill"] == pal["alarms"][priority - 1]["color"]
        assert len(polygon.attrib["points"].split()) == shape_points
        assert root.find("text").text == str(priority)
        assert "Alarm priority %d" % priority in root.find("title").text
        shapes = {symbols.badge_svg(p, 0, 0, 24, pal).split('points="')[1].split('"')[0]
                  for p in (1, 2, 3, 4)}
        assert len(shapes) == 4

    def test_an_instrument_carries_its_tag_in_the_bubble(self):
        assert symbols.split_tag("TIC-204") == ("TIC", "204")
        assert symbols.split_tag("PT101A") == ("PT", "101A")
        svg = symbols.to_svg("instrument_panel", 96, None, tag="TIC-204")
        assert ">TIC<" in svg and ">204<" in svg
        assert ET.fromstring(svg).attrib["height"] == "96"

    def test_text_is_escaped(self):
        svg = symbols.to_svg("valve", 96, tag="<V&1>")
        assert "&lt;V&amp;1&gt;" in svg
        ET.fromstring(svg)

    @pytest.mark.parametrize("kwargs,needle", [
        ({"state": "running"}, "state is"), ({"alarm": 5}, "priority from 1 to 4"),
        ({"size": 10}, "from 24 to 2048"),
    ])
    def test_a_wrong_argument_is_refused(self, kwargs, needle):
        with pytest.raises(ValueError, match=needle):
            symbols.to_svg("valve", **{"size": 96, **kwargs})

    def test_a_dark_palette_draws_light_lines(self):
        svg = symbols.to_svg("valve", 96, "on", "isa101_dark")
        assert tokens.PALETTES["isa101_dark"]["line"] in svg
        assert tokens.PALETTES["isa101_dark"]["equip_on"] in svg


class TestNativeElements:
    def test_which_symbols_can_be_native(self):
        native = [n for n in NAMES if symbols.native(n)]
        assert len(native) >= 30
        for name in ("pump_centrifugal", "valve", "silo", "motor", "tee", "gripper"):
            assert name in native
        for name in ("tank_vertical", "valve_control", "filter", "signal_line", "breaker"):
            assert name not in native

    @pytest.mark.parametrize("name", [n for n in NAMES if symbols.native(n)])
    def test_the_elements_are_named_and_inside_the_box(self, name):
        els = symbols.to_elements(name, 200, 100, 64, "P101", state_variable="PLC_PRG.xRun")
        assert [e["name"] for e in els] == ["P101__%d" % (i + 1) for i in range(len(els))]
        for el in els:
            assert el["type"] in ("Line", "Polyline", "Polygon", "Rectangle", "Ellipse")
            assert el["line_width"] == 2
            pts = el.get("points") or [[el["x"], el["y"]],
                                       [el["x"] + el["width"], el["y"] + el["height"]]]
            for x, y in pts:
                assert 200 <= x <= 264 and 100 <= y <= 164
                assert isinstance(x, int) and isinstance(y, int)
            for key in ("fill_color", "frame_color", "color", "alarm_fill_color"):
                if key in el and el[key] != "transparent":
                    assert tokens.signal_colour(el[key]) is None

    def test_the_state_fill_follows_the_variable(self):
        els = symbols.to_elements("pump_centrifugal", 0, 0, 100, "P", state_variable="GVL.xRun")
        body = els[0]
        assert body["type"] == "Ellipse" and body["fill_color"] == "#BFBFBF"
        assert body["alarm_variable"] == "GVL.xRun" and body["alarm_fill_color"] == "#FFFFFF"
        assert (body["x"], body["y"], body["width"], body["height"]) == (22, 22, 56, 56)
        assert els[1] == {"name": "P__2", "line_width": 2, "type": "Line",
                          "points": [[50, 22], [78, 50]], "color": "#5A5A5A"}
        assert "alarm_variable" not in symbols.to_elements("pump_centrifugal", 0, 0, 100, "P")[0]

    def test_a_symbol_with_a_curve_says_how_to_show_it(self):
        with pytest.raises(ValueError, match="image pool"):
            symbols.to_elements("tank_vertical", 0, 0, 64, "T")


GOOD = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        '<g transform="translate(1 2) rotate(90)">'
        '<circle cx="50" cy="50" r="30" fill="var(--state)" stroke="currentColor" '
        'stroke-width="2"/>'
        '<path d="M10 10 L20 20 A5 5 0 0 1 30 30 Z" fill="none" stroke="#5A5A5A"/>'
        '<polygon points="1,2 3,4 5,6" fill="#bbb" stroke="var(--line)" '
        'stroke-dasharray="4 2" stroke-linejoin="round"/>'
        '</g></svg>')


def _svg(body, root='xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"'):
    return "<svg %s>%s</svg>" % (root, body)


RECT = '<rect x="1" y="1" width="5" height="5"/>'

REFUSED = [
    ("script", _svg("<script>alert(1)</script>" + RECT), "runs no script"),
    ("event attribute", _svg('<rect onclick="alert(1)" width="5" height="5"/>'),
     "event handler"),
    ("onload on the root", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9" '
                           'onload="x()">' + RECT + "</svg>", "event handler"),
    ("external href", _svg('<a href="http://example.invalid/">' + RECT + "</a>"),
     "has no links"),
    ("xlink href", '<svg xmlns="http://www.w3.org/2000/svg" '
                   'xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 100 100">'
                   '<rect xlink:href="http://example.invalid/a.svg" width="5" height="5"/></svg>',
     "another namespace"),
    ("use", _svg('<use href="#a"/>' + RECT), "refers to nothing"),
    ("image", _svg('<image href="file:///etc/passwd" width="5" height="5"/>'), "no other picture"),
    ("url in fill", _svg('<rect width="5" height="5" fill="url(http://example.invalid/x)"/>'),
     "is not allowed"),
    ("url to an id", _svg('<rect width="5" height="5" fill="url(#g)"/>'), "is not allowed"),
    ("style attribute", _svg('<rect width="5" height="5" style="fill:red"/>'),
     "style on <rect>"),
    ("style element", _svg("<style>rect{fill:red}</style>" + RECT), "no style sheet"),
    ("entity", '<!DOCTYPE svg [<!ENTITY a "aaaa">]>' + _svg(RECT), "DOCTYPE"),
    ("billion laughs", '<!DOCTYPE s [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;">'
                       '<!ENTITY c "&b;&b;&b;&b;&b;&b;">]>' + _svg("&c;" + RECT), "DOCTYPE"),
    ("external entity", '<!DOCTYPE s [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
     + _svg("&x;" + RECT), "DOCTYPE"),
    ("external DTD", '<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" '
                     '"http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">' + _svg(RECT), "DOCTYPE"),
    ("undefined entity", _svg("&nope;" + RECT), "not well-formed"),
    ("CDATA", _svg("<![CDATA[<script>x</script>]]>" + RECT), "CDATA"),
    ("comment", _svg("<!-- hidden -->" + RECT), "comment"),
    ("processing instruction", _svg('<?xml-stylesheet href="a.css"?>' + RECT),
     "processing instruction"),
    ("oversized", _svg(RECT * 2000), "at most 30000"),
    ("too many elements", _svg('<g/>' * 450 + RECT), "more than 400 elements"),
    ("too deep", _svg("<g>" * 14 + RECT + "</g>" * 14), "nested more than 12"),
    ("foreignObject", _svg("<foreignObject><p>x</p></foreignObject>" + RECT), "no HTML"),
    ("text", _svg("<text>P-101</text>" + RECT), "has no text"),
    ("loose text", _svg("hello" + RECT), "has text"),
    ("gradient", _svg('<linearGradient id="g"/>' + RECT), "no gradient"),
    ("filter", _svg('<filter id="f"/>' + RECT), "no filter"),
    ("animation", _svg('<rect width="5" height="5"><animate attributeName="x"/></rect>'),
     "does not move"),
    ("colour", _svg('<rect width="5" height="5" fill="#FF0000"/>'), "Colour belongs to alarms"),
    ("named colour", _svg('<rect width="5" height="5" fill="red"/>'), "is not allowed"),
    ("javascript in a value", _svg('<rect width="5" height="5" stroke="javascript:x"/>'),
     "is not allowed"),
    ("expression in a path", _svg('<path d="M0 0 expression(alert(1))"/>'), "not path data"),
    ("unit on a length", _svg('<rect width="5px" height="5"/>'), "not a plain number"),
    ("class", _svg('<rect class="spin" width="5" height="5"/>'), "class on <rect>"),
    ("no namespace", "<svg viewBox=\"0 0 100 100\">" + RECT + "</svg>", "has no namespace"),
    ("other namespace", _svg('<x:rect xmlns:x="urn:x" width="5" height="5"/>'),
     "not an SVG element"),
    ("no viewBox", _svg(RECT, 'xmlns="http://www.w3.org/2000/svg"'), "needs viewBox"),
    ("shifted viewBox", _svg(RECT, 'xmlns="http://www.w3.org/2000/svg" viewBox="5 5 100 100"'),
     "start at 0 0"),
    ("root is not svg", '<g xmlns="http://www.w3.org/2000/svg">' + RECT + "</g>",
     "has to be <svg>"),
    ("nested svg", _svg(_svg(RECT)), "inside the <svg>"),
    ("unclosed", '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9"><rect>',
     "not well-formed"),
    ("two roots", _svg(RECT) + _svg(RECT), "not well-formed"),
    ("nothing drawn", _svg("<g/>"), "draws nothing"),
    ("empty", "   ", "is empty"),
    ("not text", 5, "given as text"),
    ("a NUL", _svg(RECT) + "\x00", "NUL"),
    ("transform with a call", _svg('<g transform="translate(1) url(x)">' + RECT + "</g>"),
     "transform="),
    ("id with markup", _svg('<rect id="a b" width="5" height="5"/>'), "not a plain name"),
]


class TestCustomSvg:
    def test_a_plain_symbol_is_accepted(self):
        assert svgcheck.check_svg(GOOD) == []
        read = svgcheck.read_svg(GOOD)
        assert read["ok"] and read["view_box"] == [100.0, 100.0] and read["elements"] == 5

    def test_an_xml_declaration_is_fine(self):
        assert svgcheck.check_svg('<?xml version="1.0" encoding="UTF-8"?>\n' + GOOD) == []

    @pytest.mark.parametrize("label,text,needle", REFUSED, ids=[r[0] for r in REFUSED])
    def test_the_refusal_corpus(self, label, text, needle):
        problems = svgcheck.check_svg(text)
        assert problems, label
        assert needle in " ".join(problems), problems
        with pytest.raises(svgcheck.SvgRefused) as err:
            svgcheck.custom_symbol("my_symbol", text)
        assert "nothing of it is used" in str(err.value)
        assert err.value.problems

    def test_every_problem_is_reported_not_only_the_first(self):
        text = _svg('<rect onclick="x()" width="5" height="5" fill="red" style="a"/><use/>')
        assert len(svgcheck.check_svg(text)) == 4

    def test_a_refused_file_is_never_cleaned(self):
        text = _svg("<script>x</script>" + RECT)
        read = svgcheck.read_svg(text)
        assert read["ok"] is False and read["nodes"] == []

    def test_an_entity_is_never_expanded(self):
        text = '<!DOCTYPE s [<!ENTITY a "' + "a" * 1000 + '">]>' + _svg("&a;" * 20 + RECT)
        read = svgcheck.read_svg(text)
        assert len(read["problems"]) == 1 and "reading stopped" in read["problems"][0]

    def test_a_custom_symbol_with_ports(self):
        record = svgcheck.custom_symbol("my_pump", GOOD, {"in": {"x": 20, "y": 50, "dir": "left"}},
                                        "driven")
        assert record["name"] == "my_pump" and record["kind"] == "driven"
        assert record["ports"] == {"in": {"x": 20, "y": 50, "dir": "left"}}
        assert record["svg"] == GOOD                      # the text is kept as given

    @pytest.mark.parametrize("name,ports,kind,needle", [
        ("My Pump", None, "passive", "is not allowed"),
        ("valve", None, "passive", "built-in set"),
        ("my_pump", {"in": {"x": 120, "y": 50, "dir": "left"}}, "passive", "outside the viewBox"),
        ("my_pump", {"in": {"x": 20, "y": 50, "dir": "west"}}, "passive", "needs x, y"),
        ("my_pump", {"in": {"x": "20", "y": 50, "dir": "left"}}, "passive", "needs x, y"),
        ("my_pump", {"a b": {"x": 2, "y": 5, "dir": "left"}}, "passive", "not a plain name"),
        ("my_pump", ["in"], "passive", "ports is an object"),
        ("my_pump", None, "spinning", "is not one of"),
    ])
    def test_a_wrong_name_port_or_kind_is_refused(self, name, ports, kind, needle):
        with pytest.raises(svgcheck.SvgRefused, match=needle):
            svgcheck.custom_symbol(name, GOOD, ports, kind)

    def test_the_picture_is_written_by_us_in_the_palette(self):
        record = svgcheck.custom_symbol("my_pump", GOOD)
        off = svgcheck.render(record, 64, "off")
        on = svgcheck.render(record, 64, "on", "isa101_dark")
        root = ET.fromstring(off)
        assert root.attrib["width"] == "64" and root.attrib["viewBox"] == "0 0 100 100"
        assert 'fill="#BFBFBF"' in off and 'stroke="#5A5A5A"' in off and "var(" not in off
        assert "currentColor" not in off
        assert 'fill="#808080"' in on and 'stroke="#E6E6E6"' in on
        assert _colours(off) <= {"#BFBFBF", "#5A5A5A"}


class TestSheet:
    def test_the_sheet_is_valid_svg_with_every_symbol(self):
        svg = sheet.contact_sheet_svg()
        root = ET.fromstring(svg)
        width, height = sheet.sheet_size()
        assert (int(root.attrib["width"]), int(root.attrib["height"])) == (width, height)
        texts = [t.text for t in root.iter(SVG + "text")]
        for name in NAMES:
            assert name in texts and symbols.get(name)["title"] in texts
        for word in ("Run", "Stop", "Open", "Closed", "1 Critical", "4 Low"):
            assert word in texts
        for colour in _colours(svg) - {a["color"] for a in tokens.palette()["alarms"]}:
            assert tokens.signal_colour(colour) is None

    def test_every_title_fits_its_cell(self):
        for name in NAMES:
            assert text.width(symbols.get(name)["title"], 14) <= sheet.CELL_W - 8, name
            assert text.width(name, 14) <= sheet.CELL_W - 8, name

    def test_a_sheet_of_some_symbols_in_another_palette(self):
        svg = sheet.contact_sheet_svg("isa101_dark", ["valve", "pump_centrifugal"])
        assert "2 symbols" in svg and "ISA-101 dark" in svg and "tank_vertical" not in svg
        assert sheet.sheet_size(2)[1] < sheet.sheet_size()[1]
        with pytest.raises(KeyError):
            sheet.contact_sheet_svg(None, ["nope"])

    def test_without_a_browser_there_is_no_png_and_the_reason_is_given(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sheet, "find_browser", lambda: None)
        target = tmp_path / "sheet.png"
        with pytest.raises(RuntimeError, match="none was found"):
            sheet.render_png("<svg/>", str(target), 10, 10)
        assert not target.exists()

    def test_the_browser_is_started_headless_on_our_own_file(self, tmp_path, monkeypatch):
        seen = {}

        def run(command, **kwargs):
            seen["command"] = command
            shot = [c for c in command if c.startswith("--screenshot=")][0].split("=", 1)[1]
            page = Path(shot).with_name("sheet.html")
            seen["page"] = page.read_text(encoding="utf-8")
            Path(shot).write_bytes(b"\x89PNG fake")

            class Done:
                returncode = 0
            return Done()

        monkeypatch.setattr(sheet, "find_browser", lambda: "browser")
        monkeypatch.setattr(sheet.subprocess, "run", run)
        target = tmp_path / "out" / "sheet.png"
        out = sheet.render_png("<svg>mine</svg>", str(target), 300, 200)
        assert target.read_bytes() == b"\x89PNG fake" and out["width"] == 300
        command = seen["command"]
        assert command[0] == "browser" and "--headless=new" in command
        assert "--window-size=300,200" in command and command[-1].startswith("file:")
        assert "<svg>mine</svg>" in seen["page"]
        assert not list(tmp_path.glob("out/*.part"))

    def test_a_browser_that_writes_nothing_leaves_nothing(self, tmp_path, monkeypatch):
        class Done:
            returncode = 3
        monkeypatch.setattr(sheet, "find_browser", lambda: "browser")
        monkeypatch.setattr(sheet.subprocess, "run", lambda command, **kwargs: Done())
        target = tmp_path / "sheet.png"
        with pytest.raises(RuntimeError, match="wrote no picture"):
            sheet.render_png("<svg/>", str(target), 10, 10)
        assert not target.exists()

    def test_the_named_browser_wins(self, tmp_path, monkeypatch):
        program = tmp_path / "mybrowser"
        program.write_text("x")
        monkeypatch.setenv(sheet.BROWSER_ENV, str(program))
        assert sheet.find_browser() == str(program)
        monkeypatch.setenv(sheet.BROWSER_ENV, str(tmp_path / "missing"))
        assert sheet.find_browser() is None


class TestTextWidth:
    def test_arial_matches_what_codesys_draws(self):
        # Measured on CODESYS V3.5 SP22: ten H at size 40 are 283 px of ink.
        assert 280 <= text.width("H" * 10, 40) <= 292
        assert text.width("iii", 10) < text.width("WWW", 10)
        assert text.width("Run", 14, bold=True) > text.width("Run", 14)
        assert text.width("\u6c34\u6cf5", 20) == 40

    def test_placeholders_and_samples(self):
        assert [p["kind"] for p in text.placeholders("%2.1f bar %d %% %s")] == ["f", "d", "s"]
        assert text.placeholders("100 %%") == []
        assert text.sample("%5.1f bar") == "8888.8 bar"
        assert text.sample("Level %d %%") == "Level 88888 %"
        assert text.sample("Name %s") is None


def _run(args):
    import asyncio
    tool = REGISTRY.get("codesys.hmi.symbols")
    ctx = ToolContext(ipc=None, install=None, manager=None)
    return json.loads(asyncio.run(tool.handler(ctx, args)))


class TestSymbolsTool:
    def test_it_needs_no_codesys_and_writes_only_with_a_path(self):
        tool = REGISTRY.get("codesys.hmi.symbols")
        assert tool.needs_watcher is False and tool.needs_install is False
        assert "codesys.hmi.symbols" not in _READ_ONLY       # with `path` it writes a file
        assert FILE_ARGS["codesys.hmi.symbols"] == ("path",)
        assert "codesys.hmi.symbols" in WRITES

    def test_the_folder_whitelist_covers_the_written_file(self, tmp_path):
        access = FileAccess([str(tmp_path)])
        outside = str(tmp_path.parent / "elsewhere" / "a.svg")
        assert "outside" in access.check("codesys.hmi.symbols", {"action": "sheet", "path": outside})
        assert access.check("codesys.hmi.symbols", {"action": "list"}) is None

    def test_list_and_group(self):
        out = _run({})["data"]
        assert out["count"] == len(NAMES) and out["symbols"][0]["ports"] == ["in", "out"]
        valves = _run({"action": "list", "group": "valves"})["data"]
        assert valves["count"] == 12 and all(s["group"] == "valves" for s in valves["symbols"])

    def test_ports(self):
        out = _run({"action": "ports", "symbol": "valve", "x": 100, "y": 200, "size": 50})["data"]
        assert out["ports"]["in"] == {"x": 110.0, "y": 225.0, "dir": "left"}
        assert out["states"] == ["Closed", "Open"] and out["native"] is True

    def test_svg_and_elements(self, tmp_path):
        out = _run({"action": "svg", "symbol": "tank_vertical", "tag": "T-100"})["data"]
        assert out["svg"].startswith("<svg") and "T-100" in out["svg"]
        target = tmp_path / "pool" / "tank.svg"
        out = _run({"action": "svg", "symbol": "tank_vertical", "path": str(target)})["data"]
        assert "svg" not in out and target.read_text(encoding="utf-8").startswith("<svg")
        els = _run({"action": "elements", "symbol": "valve", "x": 8, "y": 8, "size": 48,
                    "name": "V1", "state_variable": "GVL.xOpen"})["data"]
        assert [e["name"] for e in els["elements"]] == ["V1__1", "V1__2"]
        assert els["elements"][0]["alarm_variable"] == "GVL.xOpen"

    def test_the_sheet_as_text_svg_and_png(self, tmp_path, monkeypatch):
        out = _run({"action": "sheet"})["data"]
        assert out["svg"].startswith("<svg") and out["symbols"] == len(NAMES)
        target = tmp_path / "sheet.svg"
        out = _run({"action": "sheet", "path": str(target)})["data"]
        assert Path(out["written"]) == target and target.read_text(encoding="utf-8").startswith("<svg")
        monkeypatch.setattr(sheet, "find_browser", lambda: None)
        png = tmp_path / "sheet2.png"
        out = _run({"action": "sheet", "path": str(png)})["data"]
        assert out["png"] is None and "none was found" in out["note"]
        assert not png.exists() and (tmp_path / "sheet2.svg").exists()

    def test_check_svg(self):
        assert _run({"action": "check_svg", "svg": GOOD})["data"]["accepted"] is True
        out = _run({"action": "check_svg", "svg": _svg("<script>x</script>" + RECT)})["data"]
        assert out["accepted"] is False and "runs no script" in out["problems"][0]
        assert "used in no part" in out["note"]
        out = _run({"action": "check_svg", "svg": GOOD, "name": "my_pump",
                    "ports": {"in": {"x": 2, "y": 5, "dir": "left"}}})["data"]
        assert out["accepted"] and out["svg"].startswith("<svg") and out["ports"]["in"]["x"] == 2
        out = _run({"action": "check_svg", "svg": GOOD, "name": "valve"})["data"]
        assert out["accepted"] is False and "built-in set" in out["problems"][0]

    @pytest.mark.parametrize("args,needle", [
        ({"action": "ports"}, "needs `symbol`"),
        ({"action": "ports", "symbol": "pumpp"}, "There is no symbol"),
        ({"action": "list", "group": "valves", "path": "a.svg"}, "goes with the actions"),
        ({"action": "sheet", "path": "a.txt"}, ".svg or .png"),
        ({"action": "svg", "symbol": "valve", "path": "a.png"}, "written as .svg"),
        ({"action": "elements", "symbol": "tank_vertical"}, "image pool"),
        ({"action": "check_svg"}, "needs `svg`"),
        ({"action": "sheet", "symbols": ["nope"]}, "There is no symbol"),
        ({"action": "svg", "symbol": "valve", "palette": {"brand": {"accent": "#FF0000"}}},
         "alarm colour"),
    ])
    def test_a_wrong_call_says_what_to_do(self, args, needle):
        out = _run(args)
        assert out["status"] == "error" and needle in out["error"]

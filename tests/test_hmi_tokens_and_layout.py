"""HMI design tokens and layout: palettes, scaling, the panel table, tiles."""
from __future__ import annotations

import pytest

from mcptoolkit_for_codesys.hmi import layout, tokens

PALETTES = sorted(tokens.PALETTES)
PAIRS = [(name, row["front"], row["back"]) for name in PALETTES
         for row in tokens.palette_pairs(tokens.PALETTES[name])]
PANELS = tokens.panel_names()


class TestColour:
    def test_contrast_is_the_wcag_ratio(self):
        assert tokens.contrast("#000000", "#FFFFFF") == 21.0
        assert tokens.contrast("#FFFFFF", "#FFFFFF") == 1.0
        assert tokens.contrast("nope", "#FFFFFF") is None

    @pytest.mark.parametrize("value,expected", [
        ("#FF8000", (255, 128, 0, 255)), ("#80FF8000", (255, 128, 0, 128)),
        ("red", (255, 0, 0, 255)), ([1, 2, 3], (1, 2, 3, 255)), ([9, 1, 2, 3], (1, 2, 3, 9)),
        ("transparent", (255, 255, 255, 0)), ("#12", None), ([1, 2, 300], None), (5, None),
    ])
    def test_every_form_the_visualization_tools_take(self, value, expected):
        assert tokens.rgba(value) == expected

    @pytest.mark.parametrize("colour,family", [
        ("#D32F2F", "red"), ("#F57C00", "orange"), ("#FBC02D", "yellow"),
        ("#7B1FA2", "magenta"), ("#00C000", "green"), ("#2F6DB5", None),
        ("#BFBFBF", None), ("#1A1A1A", None), ("#80D32F2F", "red"), ("#10D32F2F", None),
    ])
    def test_signal_colours(self, colour, family):
        assert tokens.signal_colour(colour) == family

    def test_grey_keeps_the_brightness(self):
        for colour in ("#D32F2F", "#2F6DB5", "#FBC02D", "#000000", "#FFFFFF", "#808080"):
            grey = tokens.grey(colour)
            assert grey[1:3] == grey[3:5] == grey[5:7]
            assert abs(tokens.luminance(grey) - tokens.luminance(colour)) < 0.01


class TestPalettes:
    @pytest.mark.parametrize("name,front,back", PAIRS,
                             ids=["%s:%s on %s" % p for p in PAIRS])
    def test_every_pair_has_its_contrast(self, name, front, back):
        row = next(r for r in tokens.palette_pairs(tokens.PALETTES[name])
                   if r["front"] == front and r["back"] == back)
        assert row["contrast"] >= row["needs"], row

    def test_text_pairs_need_4_5_and_graphic_pairs_3(self):
        rows = tokens.palette_pairs(tokens.PALETTES["isa101"])
        assert {r["needs"] for r in rows if r["kind"] == "text"} == {4.5}
        assert {r["needs"] for r in rows if r["kind"] == "graphic"} == {3.0}
        assert {r["needs"] for r in tokens.palette_pairs(tokens.PALETTES["isa101_contrast"])
                if r["kind"] == "text" and not r["front"].startswith("alarm")} == {7.0}

    @pytest.mark.parametrize("name", PALETTES)
    def test_a_palette_has_no_problem(self, name):
        assert tokens.palette_problems(tokens.PALETTES[name]) == []

    @pytest.mark.parametrize("name", PALETTES)
    def test_alarm_colours_and_shapes_are_unique_and_read_as_alarms(self, name):
        alarms = tokens.PALETTES[name]["alarms"]
        assert [a["priority"] for a in alarms] == [1, 2, 3, 4]
        assert len({a["color"] for a in alarms}) == 4
        assert len({a["shape"] for a in alarms}) == 4
        assert [tokens.signal_colour(a["color"]) for a in alarms] == \
            ["red", "orange", "yellow", "magenta"]
        for alarm in alarms:
            assert tokens.contrast(alarm["on_color"], alarm["color"]) >= 4.5

    @pytest.mark.parametrize("name", PALETTES)
    def test_no_other_role_reads_as_an_alarm_or_as_green(self, name):
        pal = tokens.PALETTES[name]
        for role in tokens._ROLES:
            assert tokens.signal_colour(pal[role]) is None, role

    @pytest.mark.parametrize("name", PALETTES)
    def test_running_and_stopped_differ_without_colour(self, name):
        pal = tokens.PALETTES[name]
        assert tokens.contrast(pal["equip_on"], pal["equip_off"]) >= tokens.GREY_DISTINCT
        assert tokens.grey(pal["equip_on"]) == pal["equip_on"]
        assert tokens.grey(pal["equip_off"]) == pal["equip_off"]

    def test_the_default_palette_is_the_one_of_the_guide(self):
        pal = tokens.palette()
        assert (pal["background"], pal["panel"], pal["line"], pal["equip_off"], pal["equip_on"],
                pal["text"], pal["label"], pal["button"], pal["selection"]) == (
            "#D9D9D9", "#E6E6E6", "#5A5A5A", "#BFBFBF", "#FFFFFF", "#1A1A1A", "#4D4D4D",
            "#F2F2F2", "#2F6DB5")
        assert [(a["color"], a["shape"]) for a in pal["alarms"]] == [
            ("#D32F2F", "square"), ("#F57C00", "triangle"),
            ("#FBC02D", "inverted_triangle"), ("#7B1FA2", "diamond")]

    def test_a_broken_palette_is_caught(self):
        bad = dict(tokens.PALETTES["isa101"], label="#C0C0C0", selection="#00C000")
        found = " ".join(tokens.palette_problems(bad))
        assert "label on background" in found and "strong green" in found
        same = [dict(a) for a in tokens.PALETTES["isa101"]["alarms"]]
        same[1]["color"], same[2]["shape"] = same[0]["color"], same[0]["shape"]
        found = " ".join(tokens.alarm_problems(same))
        assert "share the colour" in found and "share the shape" in found


class TestBrand:
    @pytest.mark.parametrize("accent", ["#006E93", "#005A9C", "#1F7A7A", "#404040"])
    def test_a_good_accent_is_taken(self, accent):
        pal = tokens.brand_palette(accent)
        assert pal["selection"] == accent and pal["name"] == "brand"
        assert tokens.contrast(pal["selection_text"], accent) >= 4.5
        assert tokens.palette_problems(pal) == []
        assert pal["alarms"] == tokens.PALETTES["isa101"]["alarms"]
        assert tokens.PALETTES["isa101"]["selection"] == "#2F6DB5"     # the base is untouched

    @pytest.mark.parametrize("accent,why", [
        ("#C00000", "reads as red"), ("#E06000", "reads as orange"),
        ("#D0B000", "reads as yellow"), ("#8040C0", "reads as magenta"),
        ("#00A651", "strong green"), ("#A03030", "degrees of hue"),
        ("#CCCCCC", "contrast"), ("nope", "not a colour"), ("#808080", "Neither white nor black"),
    ])
    def test_an_accent_near_an_alarm_colour_is_refused_with_the_reason(self, accent, why):
        with pytest.raises(tokens.PaletteError) as err:
            tokens.brand_palette(accent)
        assert why in str(err.value) and "Pick a blue" in str(err.value)
        assert err.value.problems and err.value.fix

    def test_the_accent_is_judged_on_its_own_base(self):
        assert tokens.accent_problems("#006E93", "isa101") == []
        assert "contrast" in " ".join(tokens.accent_problems("#006E93", "isa101_dark"))
        assert tokens.brand_palette("#5BC0DE", "isa101_dark")["selection_text"] == "#1A1A1A"

    def test_palette_by_description(self):
        assert tokens.palette("isa101_dark")["name"] == "isa101_dark"
        assert tokens.palette({"brand": {"accent": "#006E93"}})["accent"] == "#006E93"
        with pytest.raises(tokens.PaletteError, match="no palette 'neon'"):
            tokens.palette("neon")
        with pytest.raises(tokens.PaletteError, match="not understood"):
            tokens.palette(5)


class TestScale:
    @pytest.mark.parametrize("size,k", [
        ((1280, 720), 1.0), ((800, 480), 0.75), ((480, 272), 0.75), ((1024, 768), 0.8),
        ((1920, 1080), 1.5), ((1366, 768), 1.0667), ((3840, 2160), 2.0), ((720, 1280), 1.0),
        ((1600, 900), 1.25),
    ])
    def test_the_factor_is_continuous_and_clamped(self, size, k):
        assert round(tokens.scale(*size), 4) == k

    @pytest.mark.parametrize("name", PANELS)
    def test_no_text_under_10_pt_and_no_target_under_48_px(self, name):
        k = tokens.panel(name)["k"]
        assert min(tokens.type_scale(k).values()) >= tokens.MIN_TEXT_PX == 14
        spacing = tokens.spacing(k)
        assert spacing["touch"] >= 48 and spacing["touch_gap"] >= 8
        assert spacing["tab_bar"] >= 48 and spacing["command_bar"] >= 48
        assert spacing["outline"] == 2 or k > 1

    def test_sizes_grow_with_the_panel(self):
        assert tokens.font_size("title", 1.0) == 24 and tokens.font_size("title", 1.5) == 36
        assert tokens.font_size("label", 0.75) == 14
        assert tokens.space("touch", 0.75) == 48 and tokens.space("touch", 1.5) == 72
        with pytest.raises(ValueError, match="no text role"):
            tokens.font_size("huge", 1)
        with pytest.raises(ValueError, match="no spacing"):
            tokens.space("huge", 1)


class TestPanels:
    def test_the_table_has_every_size_in_both_forms(self):
        assert len(PANELS) == 20 and len(set(PANELS)) == 20
        for size in ("480x272", "800x480", "800x600", "1024x600", "1024x768", "1280x720",
                     "1280x800", "1366x768", "1920x1080", "1920x1200", "480x800", "1080x1920"):
            assert size in PANELS

    @pytest.mark.parametrize("name,navigation", [
        ("1280x720", "rail"), ("800x480", "rail"), ("480x272", "bottom"),
        ("480x800", "bottom"), ("1080x1920", "bottom"), ("768x1024", "bottom"),
    ])
    def test_a_portrait_or_narrow_panel_has_a_bottom_bar(self, name, navigation):
        assert tokens.panel(name)["navigation"] == navigation
        assert layout.regions(name)["navigation_kind"] == navigation

    def test_any_size_is_a_panel(self):
        row = tokens.panel({"width": 1600, "height": 900})
        assert row["k"] == 1.25 and row["in_table"] is False and row["navigation"] == "rail"
        assert tokens.panel("1280x720")["in_table"] is True

    @pytest.mark.parametrize("spec,needle", [
        ("big", "WIDTHxHEIGHT"), ("100x100", "outside"), ({"width": 800}, "name such as"),
        ({"width": 800.5, "height": 480}, "whole numbers"), ("9000x480", "outside"),
        ({"width": True, "height": 480}, "whole numbers"),
    ])
    def test_a_wrong_panel_says_what_is_accepted(self, spec, needle):
        with pytest.raises(ValueError, match=needle):
            tokens.panel(spec)


def _overlap(a, b):
    return (a["x"] < b["x"] + b["width"] and b["x"] < a["x"] + a["width"]
            and a["y"] < b["y"] + b["height"] and b["y"] < a["y"] + a["height"])


class TestLayout:
    @pytest.mark.parametrize("name", PANELS)
    def test_the_frame_regions_tile_the_canvas(self, name):
        panel = tokens.panel(name)
        r = layout.regions(name)
        parts = [r[k] for k in ("top_bar", "banner", "navigation", "command_bar", "content")]
        assert all(parts)
        area = sum(p["width"] * p["height"] for p in parts)
        assert area == panel["width"] * panel["height"]
        for i, a in enumerate(parts):
            assert a["x"] >= 0 and a["y"] >= 0 and a["width"] > 0 and a["height"] > 0
            assert a["x"] + a["width"] <= panel["width"]
            assert a["y"] + a["height"] <= panel["height"]
            for b in parts[i + 1:]:
                assert not _overlap(a, b)
        assert r["banner"]["height"] >= 48 and r["top_bar"]["height"] >= 48
        assert r["command_bar"]["height"] >= 48 and min(
            r["navigation"]["width"], r["navigation"]["height"]) >= 48

    @pytest.mark.parametrize("name", PANELS)
    def test_every_tile_is_48_px_or_more_on_the_grid_and_inside_the_content(self, name):
        panel = tokens.panel(name)
        cols, rows = layout.default_grid(name)
        content = layout.regions(name)["content"]
        assert cols >= 1 and rows >= 1
        tiles = [layout.tile(name, [c, r, 1, 1]) for r in range(1, rows + 1)
                 for c in range(1, cols + 1)]
        for t in tiles:
            assert t["width"] >= 48 and t["height"] >= 48, t
            assert t["x"] % panel["step"] == 0 and t["y"] % panel["step"] == 0
            assert t["width"] % panel["step"] == 0 and t["height"] % panel["step"] == 0
            assert t["x"] >= content["x"] and t["y"] >= content["y"]
            assert t["x"] + t["width"] <= content["x"] + content["width"]
            assert t["y"] + t["height"] <= content["y"] + content["height"]
        for i, a in enumerate(tiles):
            for b in tiles[i + 1:]:
                assert not _overlap(a, b)
        whole = layout.tile(name, [1, 1, cols, rows])
        assert whole["x"] == tiles[0]["x"] and whole["y"] == tiles[0]["y"]
        assert whole["x"] + whole["width"] == tiles[-1]["x"] + tiles[-1]["width"]
        assert whole["y"] + whole["height"] == tiles[-1]["y"] + tiles[-1]["height"]

    @pytest.mark.parametrize("name", PANELS)
    def test_the_finest_grid_still_has_cells_of_48_px(self, name):
        cols, rows = layout.largest_grid(name)
        for at in ([1, 1, 1, 1], [cols, rows, 1, 1]):
            t = layout.tile(name, at, [cols, rows])
            assert t["width"] >= 48 and t["height"] >= 48
        with pytest.raises(ValueError, match="cells under 48 px"):
            layout.tile(name, [1, 1, 1, 1], [cols + 1, rows])
        with pytest.raises(ValueError, match="The finest grid that fits is %d by %d" % (cols, rows)):
            layout.check_grid(name, [cols, rows + 1])

    def test_the_default_grid_is_12_by_8_where_it_fits(self):
        assert layout.default_grid("1280x720") == (12, 8)
        assert layout.default_grid("1920x1080") == (12, 8)
        assert layout.default_grid("800x480")[0] >= 8
        cols, rows = layout.default_grid("480x800")
        assert cols <= 6 and rows >= 8

    def test_the_tile_of_the_reference_panel(self):
        assert layout.regions("1280x720")["content"] == {"x": 96, "y": 104, "width": 1184,
                                                         "height": 544}
        assert layout.tile("1280x720", [1, 1, 1, 1]) == {"x": 112, "y": 120, "width": 88,
                                                         "height": 56}
        assert layout.tile("1280x720", [1, 1, 2, 2])["width"] == 2 * 88 + 8

    def test_a_page_without_navigation_or_commands_gets_the_room(self):
        full = layout.regions("1280x720")
        alone = layout.regions("1280x720", navigation=False, commands=False)
        assert alone["navigation"] is None and alone["command_bar"] is None
        assert alone["content"]["x"] == 0 and alone["content"]["width"] == 1280
        assert alone["content"]["height"] > full["content"]["height"]

    def test_a_low_panel_puts_the_banner_beside_the_title(self):
        r = layout.regions("480x272")
        assert r["compact"] is True
        assert r["banner"]["y"] == 0 and r["banner"]["x"] == r["top_bar"]["width"]
        assert layout.regions("800x480")["compact"] is False

    @pytest.mark.parametrize("at,needle", [
        ([0, 1, 1, 1], "leaves the grid"), ([12, 1, 2, 1], "leaves the grid"),
        ([1, 8, 1, 2], "leaves the grid"), ([1, 1, 1], "four whole numbers"),
        ([1, 1, 1.5, 1], "four whole numbers"), ("a", "four whole numbers"),
    ])
    def test_a_tile_outside_the_grid_is_refused(self, at, needle):
        with pytest.raises(ValueError, match=needle):
            layout.tile("1280x720", at)

    def test_a_wrong_grid_is_refused(self):
        for grid in ([0, 4], [12], "12x8", [12, 8.5], [True, 2]):
            with pytest.raises(ValueError, match="two whole numbers"):
                layout.check_grid("1280x720", grid)

    def test_the_panel_table_is_complete(self):
        table = layout.panel_table()
        assert [row["panel"]["name"] for row in table] == PANELS
        for row in table:
            assert set(row) == {"panel", "grid", "regions", "cell", "type", "spacing"}
            assert row["panel"]["banner_lines"] in (1, 2)

"""The process diagram: where the items stand, the way every pipe takes,
where the labels go, and what is refused. The router fixtures give a
layout and the exact way expected for it."""
from __future__ import annotations

import random

import pytest

from mcptoolkit_for_codesys.hmi import check, examples, plan, process, screen, symbols, tokens


def item(key, symbol, x, y, size=12, **more):
    return dict({"id": key, "symbol": symbol, "x": x, "y": y, "size": size}, **more)


def widget(items, pipes=(), **more):
    return dict({"id": "p", "type": "process", "at": [1, 1, 6, 4], "items": items,
                 "pipes": list(pipes)}, **more)


def ways(items, pipes, **more):
    made = process.plan(widget(items, pipes, **more))
    return [[(round(x, 2), round(y, 2)) for x, y in row["path"]] for row in made["pipes"]], made


PUMP, VALVE = item("P1", "pump_centrifugal", 20, 50), item("V1", "valve", 80, 50)

# name -> (items, pipes, the way of each pipe, what each pipe runs through)
ROUTES = {
    "two ports that face each other: one straight line": (
        [PUMP, VALVE], [{"from": "P1.out", "to": "V1.in"}],
        [[(23.36, 50.0), (76.4, 50.0)]], [[]]),
    "a port to the side and a port on top: one bend": (
        [item("P1", "pump_centrifugal", 20, 30), item("T1", "tank_vertical", 70, 60, 30)],
        [{"from": "P1.out", "to": "T1.top"}],
        [[(23.36, 30.0), (70.0, 30.0), (70.0, 49.22)]], [[]]),
    "equipment in the way: around it, the short side": (
        [PUMP, item("F1", "filter", 50, 50), VALVE], [{"from": "P1.out", "to": "V1.in"}],
        [[(23.36, 50.0), (45.88, 50.0), (45.88, 53.88), (54.12, 53.88), (54.12, 50.0),
          (76.4, 50.0)]], [[]]),
    "a text in the way: around it": (
        [PUMP, item("L", "label", 50, 50, text="Outlet line"), VALVE],
        [{"from": "P1.out", "to": "V1.in"}],
        [[(23.36, 50.0), (35.8, 50.0), (35.8, 53.0), (75.4, 53.0), (75.4, 50.0),
          (76.4, 50.0)]], [[]]),
    "from the edge and to the edge": (
        [item("P1", "pump_centrifugal", 50, 50)],
        [{"from": [0, 50], "to": "P1.in"}, {"from": "P1.out", "to": [100, 20]}],
        [[(0.0, 50.0), (46.64, 50.0)], [(53.36, 50.0), (100.0, 50.0), (100.0, 20.0)]],
        [[], []]),
    "through a via point, and on from it without running back": (
        [PUMP, VALVE], [{"from": "P1.out", "to": "V1.in", "via": [[50, 20]]}],
        [[(23.36, 50.0), (50.0, 50.0), (50.0, 20.0), (75.4, 20.0), (75.4, 50.0),
          (76.4, 50.0)]], [[]]),
    "two pipes into one vessel keep apart": (
        [item("P1", "pump_centrifugal", 20, 40), item("P2", "pump_centrifugal", 20, 60),
         item("T1", "tank_vertical", 80, 50, 30)],
        [{"from": "P1.out", "to": "T1.left_high"}, {"from": "P2.out", "to": "T1.left"}],
        [[(23.36, 40.0), (48.0, 40.0), (48.0, 45.2), (72.8, 45.2)],
         [(23.36, 60.0), (48.0, 60.0), (48.0, 54.8), (72.8, 54.8)]], [[], []]),
    "a port that faces away: around the item and in from behind": (
        [item("P1", "pump_centrifugal", 30, 50), item("V1", "valve", 70, 50, rotation=2)],
        [{"from": "P1.out", "to": "V1.in"}],
        [[(33.36, 50.0), (54.0, 50.0), (54.0, 53.16), (74.6, 53.16), (74.6, 50.0),
          (73.6, 50.0)]], [[]]),
    "a wall with no gap: straight through, and it says through what": (
        [item("P1", "pump_centrifugal", 10, 50), item("V1", "valve", 90, 50)]
        + [item("W%d" % i, "tank_horizontal", 50, 6 + i * 11, 16, rotation=1) for i in range(9)],
        [{"from": "P1.out", "to": "V1.in"}],
        [[(13.36, 50.0), (86.4, 50.0)]], [["W4"]]),
    # Its ends are drawn to the ports, so the pipe meets them.
    "a path that is given is kept, and what it runs through is named": (
        [PUMP, item("F1", "filter", 50, 50), VALVE],
        [{"from": "P1.out", "to": "V1.in", "path": [[23, 50], [77, 50]]}],
        [[(23.36, 50.0), (76.4, 50.0)]], [["F1"]]),
}


class TestRouter:
    @pytest.mark.parametrize("name", sorted(ROUTES))
    def test_the_way_of_every_pipe(self, name):
        items, pipes, expected, through = ROUTES[name]
        got, made = ways(items, pipes)
        assert got == expected
        assert [row["crossed"] for row in made["pipes"]] == through
        assert [row["bends"] for row in made["pipes"]] == [len(p) - 2 for p in expected]

    @pytest.mark.parametrize("name", sorted(ROUTES))
    def test_every_segment_is_level_or_upright(self, name):
        items, pipes, _expected, _through = ROUTES[name]
        for path in ways(items, pipes)[0]:
            for (ax, ay), (bx, by) in zip(path, path[1:]):
                assert ax == bx or ay == by, path
                assert (ax, ay) != (bx, by), path

    def test_the_same_diagram_gives_the_same_ways(self):
        w = examples.diagram()
        first = [row["path"] for row in process.plan(w)["pipes"]]
        assert [row["path"] for row in process.plan(w)["pipes"]] == first

    def test_few_bends_before_a_short_way(self):
        # Straight down and across is one bend. The way that stays nearer
        # the line between the ports would need two.
        got, _made = ways([item("P1", "pump_centrifugal", 20, 20),
                           item("T1", "tank_vertical", 70, 70, 30)],
                          [{"from": "P1.out", "to": "T1.top"}])
        assert len(got[0]) == 3

    def test_no_pipe_runs_through_equipment_when_there_is_a_free_way(self):
        """Random layouts: whenever the router says a pipe runs through
        nothing, no segment of it touches an item it does not end at."""
        rng = random.Random(4)
        kinds = ["pump_centrifugal", "valve", "filter", "tank_vertical", "motor"]
        ran = 0
        for _round in range(60):
            spots = [(x, y) for x in (14, 38, 62, 86) for y in (16, 50, 84)]
            rng.shuffle(spots)
            items = [item("I%d" % i, rng.choice(kinds), x, y, rng.choice([10, 12, 14]))
                     for i, (x, y) in enumerate(spots[:rng.randint(3, 7)])]
            pipes = []
            for _n in range(rng.randint(1, 4)):
                a, b = rng.sample(items, 2)
                pa = sorted(process.plan(widget([a]))["items"][a["id"]]["ports"])
                pb = sorted(process.plan(widget([b]))["items"][b["id"]]["ports"])
                pipes.append({"from": "%s.%s" % (a["id"], rng.choice(pa)),
                              "to": "%s.%s" % (b["id"], rng.choice(pb))})
            made = process.plan(widget(items, pipes))
            for row in made["pipes"]:
                if row["crossed"]:
                    continue
                ran += 1
                for key, placed in made["items"].items():
                    if key in row["owners"]:
                        continue
                    x0, y0, x1, y1 = placed["bounds"]
                    for a, b in zip(row["path"], row["path"][1:]):
                        assert not process._hits(a, b, (x0, y0, x1, y1)), (items, pipes, key)
        assert ran > 80

    def test_an_end_that_is_not_there_is_named_with_what_is(self):
        made = process.plan(widget([PUMP], [{"from": "P1.out", "to": "V9.in"},
                                            {"from": "P1.nose", "to": [100, 50]}]))
        assert [row["problem"] for row in made["pipes"]] == [
            "Pipe 1 ends at V9.in is not there. The items are: P1.",
            "Pipe 2 ends at P1.nose is not there. P1 has the ports: in, out."]

    def test_a_tap_leaves_the_instrument_where_it_needs_the_fewest_bends(self):
        made = process.plan(examples.diagram())
        tap = [row for row in made["pipes"] if row["pipe"].get("tap")]
        assert [(row["pipe"]["from"], row["bends"], row["signal"]) for row in tap] == [
            ("LT100", 1, True), ("FT101", 0, True)]
        assert [row["ends"][0]["port"] for row in tap] == ["process", "process"]


class TestCheck:
    def result(self, items, pipes, **more):
        return check.check_screen({"panel": "1280x800", "pages": [{
            "name": "Main", "title": "Main", "level": 2,
            "widgets": [widget(items, pipes, **more)]}]})

    def rules(self, result, rule):
        return [f["message"] for f in result["findings"] if f["rule"] == rule]

    def test_a_pipe_that_finds_its_way_is_not_reported(self):
        got = self.result([PUMP, item("F1", "filter", 50, 50), VALVE],
                          [{"from": [0, 50], "to": "P1.in"}, {"from": "P1.out", "to": "V1.in"},
                           {"from": "V1.out", "to": [100, 50]},
                           {"from": [50, 0], "to": "F1.in"}, {"from": "F1.out", "to": [50, 100]}])
        assert self.rules(got, "P6") == []

    def test_a_given_path_through_equipment_is_reported_with_the_way_out(self):
        got = self.result([PUMP, item("F1", "filter", 50, 50), VALVE],
                          [{"from": "P1.out", "to": "V1.in", "path": [[23, 50], [77, 50]]}])
        assert self.rules(got, "P6") == [
            "Pipe 1 runs through F1, which it is not connected to."]
        fix = [f["fix"] for f in got["findings"] if f["rule"] == "P6"]
        assert fix == ["Remove `path` and the pipe finds its own way."]

    def test_no_free_way_is_said_so(self):
        items, pipes, _e, _t = ROUTES["a wall with no gap: straight through, and it says "
                                      "through what"]
        got = self.result(items, pipes)
        assert self.rules(got, "P6") == ["Pipe 1 runs through W4, which it is not connected "
                                         "to: there is no free way around it."]

    def test_an_unknown_port_is_an_error(self):
        got = self.result([PUMP], [{"from": "P1.nose", "to": [100, 50]}])
        assert self.rules(got, "N5") == [
            "Pipe 1 ends at P1.nose is not there. P1 has the ports: in, out."]

    def test_a_tap_is_no_feed_and_no_loose_end(self):
        got = self.result(
            [item("T1", "tank_vertical", 30, 50, 30),
             item("LT1", "instrument_field", 70, 30, 10, tag="LT-1", tap="T1.right_high"),
             item("FT1", "instrument_field", 70, 80, 10, tag="FT-1", tap=[70, 62])],
            [{"from": [0, 40], "to": "T1.left_high"}, {"from": "T1.right", "to": [100, 62]}])
        assert self.rules(got, "P5") == [] and self.rules(got, "P7") == []

    def test_the_example_passes_on_every_panel_it_fits(self):
        for panel in tokens.panel_names():
            if panel in ("480x272", "272x480"):
                continue
            got = check.check_screen(examples.station(panel)["description"])
            assert [f for f in got["findings"] if f["severity"] in ("error", "warning")] == [], \
                panel


class TestDescription:
    def problems(self, items, pipes=(), **more):
        return screen.problems({"panel": "1280x800", "pages": [{
            "name": "Main", "title": "Main", "widgets": [widget(items, pipes, **more)]}]})

    def test_an_item_outside_the_diagram_is_named(self):
        assert self.problems([item("P1", "pump_centrifugal", 150, 50)]) == [
            "pages[0] (Main).widgets[0].items[0] (P1): (150, 50) is outside the diagram, "
            "which is 100 by 100 units. Move it, or give the widget `span`."]
        assert self.problems([item("P1", "pump_centrifugal", 150, 50)], span=[200, 100]) == []

    def test_two_items_of_one_id_are_named(self):
        assert self.problems([PUMP, dict(VALVE, id="P1")]) == [
            "pages[0] (Main).widgets[0].items[1]: the id P1 is also used by items[0]."]

    def test_the_new_keys_are_taken(self):
        assert self.problems(
            [item("T1", "tank_vertical", 30, 50, 30, label="left",
                  level={"var": "G.rLevel", "min": 0, "max": 100}),
             item("LT1", "instrument_field", 70, 30, tag="LT-1", tap="T1.right_high")],
            [{"from": [0, 40], "to": "T1.left_high", "arrow": False}], grid=4) == []


def planned(items, pipes=(), panel="1280x800", **more):
    made = plan.make({"panel": panel, "pages": [{
        "name": "Main", "title": "Main", "level": 2, "grid": [6, 4],
        "widgets": [widget(items, pipes, **more)]}]})
    return {el["name"]: el for el in made["pages"][0]["elements"]}, made


def box_of(el):
    if el.get("points"):
        xs = [p[0] for p in el["points"]]
        ys = [p[1] for p in el["points"]]
        return min(xs), min(ys), max(xs), max(ys)
    return el["x"], el["y"], el["x"] + el["width"], el["y"] + el["height"]


def meet(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def drawn(el):
    """The box of what an element draws. A picture has room around the
    symbol: the symbol itself is smaller than the picture."""
    if el["type"] != "Image":
        return box_of(el)
    name = el["image"].split(".")[1].rsplit("_", 3)[0]
    x0, y0, x1, y1 = symbols.bounds(symbols.get(name))
    f = el["width"] / 100.0
    return el["x"] + x0 * f, el["y"] + y0 * f, el["x"] + x1 * f, el["y"] + y1 * f


class TestDrawing:
    @pytest.fixture(scope="class")
    def station(self):
        made = plan.make(examples.station("1280x800")["description"])
        page = [p for p in made["pages"] if p["name"] == "Process"][0]
        return {el["name"]: el for el in page["elements"]}, made, page

    def test_every_element_is_named_after_the_widget_and_the_item(self, station):
        els, _made, page = station
        mine = [n for n in els if n.startswith("pfd__")]
        assert page["widgets"]["pfd"] == mine
        for key in ("IN", "V101", "T100", "LT100", "P101", "P102", "J1", "J2", "FT101", "V102",
                    "OUT"):
            assert [n for n in mine if n.startswith("pfd__%s_" % key)], key

    def test_a_pipe_is_a_line_or_a_polyline_of_the_pipe_width(self, station):
        els, _made, _page = station
        assert els["pfd__pipe1"]["type"] == "Line" and len(els["pfd__pipe1"]["points"]) == 2
        assert els["pfd__pipe2"]["type"] == "Polyline"
        assert els["pfd__pipe2"]["line_width"] == process.PIPE_WIDTH
        # CODESYS draws a polyline with its frame colour.
        assert els["pfd__pipe2"]["frame_color"] == els["pfd__pipe1"]["color"]
        for name, el in els.items():
            if name.startswith("pfd__pipe") and name[9:].isdigit():
                for (ax, ay), (bx, by) in zip(el["points"], el["points"][1:]):
                    assert ax == bx or ay == by, name

    def test_the_tap_of_an_instrument_is_thin_and_solid_and_has_no_arrow(self, station):
        # ISA-5.1: the line from an instrument to the process is thin and
        # solid. Dashes are for signals (test_hmi_review_fixes.py).
        els, _made, _page = station
        for name in ("pfd__pipe10", "pfd__pipe11"):
            assert els[name]["line_width"] == process.SIGNAL_WIDTH
            assert "properties" not in els[name]
            assert name + "_arrow" not in els

    def test_an_arrow_where_a_pipe_reaches_equipment_and_none_at_a_junction(self, station):
        els, _made, _page = station
        heads = sorted(n for n in els if n.endswith("_arrow"))
        # Pipes 3, 6 and 7 end at a tee, and pipe 9 at a connector, which
        # is an arrow itself.
        assert heads == ["pfd__pipe1_arrow", "pfd__pipe2_arrow", "pfd__pipe4_arrow",
                         "pfd__pipe5_arrow", "pfd__pipe8_arrow"]
        # A long run has one more in the middle of its longest part.
        assert sorted(n for n in els if n.endswith("_mid")) == ["pfd__pipe2_mid",
                                                                "pfd__pipe5_mid"]
        # The head of the first pipe stands at its end and points along it.
        tip = els["pfd__pipe1_arrow"]["points"][0]
        assert tip == els["pfd__pipe1"]["points"][-1]

    def test_flow_shows_the_arrow_only_while_it_flows(self, station):
        els, _made, _page = station
        assert els["pfd__pipe8_arrow"]["invisible_variable"] == "NOT PRG_Station.xFlowing"
        assert "invisible_variable" not in els["pfd__pipe1_arrow"]
        assert "move_x_variable" not in els["pfd__pipe8_arrow"]        # nothing moves

    def test_a_label_never_lies_on_a_pipe_on_equipment_or_on_another_label(self):
        for panel in ("800x480", "480x800", "1024x600", "1280x800", "1920x1080"):
            made = plan.make(examples.station(panel)["description"])
            page = [p for p in made["pages"] if p["name"] == "Process"][0]
            els = [el for el in page["elements"] if el["name"].startswith("pfd__")]
            texts = [el for el in els if el.get("text") and el["name"].rsplit("_", 1)[-1] in (
                "tag", "name", "on", "off", "man", "value")]
            assert len(texts) > 15
            pipes = [el for el in els if el["name"][9:].isdigit()
                     and el["name"].startswith("pfd__pipe")]
            bodies = [el for el in els if "_s" in el["name"] and el["name"].rsplit("_s", 1)[-1]
                      .isdigit() or el["name"].endswith(("_img_off", "_img_on"))]
            for label in texts:
                box = box_of(label)
                for pipe in pipes:
                    for a, b in zip(pipe["points"], pipe["points"][1:]):
                        assert not process._hits(tuple(a), tuple(b), box), \
                            (panel, label["name"], pipe["name"])
                for body in bodies:
                    if body["name"].split("__")[1].split("_")[0] in ("J1", "J2"):
                        continue
                    assert not meet(box, drawn(body)), (panel, label["name"], body["name"])
                for other in texts:
                    # The words of one item share a line: on and off, one shows.
                    if other["name"].rsplit("_", 1)[0] == label["name"].rsplit("_", 1)[0]:
                        continue
                    assert not meet(box, box_of(other)), (panel, label["name"], other["name"])

    def test_a_label_takes_the_side_that_is_asked_for_when_it_is_free(self):
        els, _made = planned([item("T1", "tank_vertical", 50, 50, 30, tag="T-1", label="left")])
        tag, body = box_of(els["p__T1_tag"]), drawn(els["p__T1_img_off"])
        assert tag[2] <= body[0]                                   # left of the vessel
        els, _made = planned([item("T1", "tank_vertical", 50, 50, 30, tag="T-1")])
        assert box_of(els["p__T1_tag"])[1] >= drawn(els["p__T1_img_off"])[3]     # below it

    def test_a_label_with_no_free_place_is_refused_in_words(self):
        with pytest.raises(plan.PlanError) as err:
            planned([item("A%d" % i, "valve", 10 + (i % 8) * 11, 10 + (i // 8) * 11, 10,
                          tag="VALVE-%d" % i) for i in range(64)])
        assert any("has no free place beside it" in p and "Move the item" in p
                   for p in err.value.problems)

    def test_an_item_too_small_to_read_is_refused_in_words(self):
        with pytest.raises(plan.PlanError) as err:
            planned([item("P1", "pump_centrifugal", 50, 50, 2)])
        assert err.value.problems == [
            "Main, widget p: the item P1 would be 12 px wide, and a symbol needs 24. Give it "
            "a larger `size` or give the diagram more cells."]

    def test_the_level_of_a_tank_is_a_pointer_on_a_bar_with_its_limits(self, station):
        els, made, _page = station
        track, band = els["pfd__T100_lv_track"], els["pfd__T100_lv_band"]
        assert track["type"] == "Rectangle" and band["fill_color"] == "#FFFFFF"
        # The band of normal operation lies inside the bar: 20 to 80 of 0 to 100.
        assert band["y"] - track["y"] == pytest.approx(track["height"] * 0.2, abs=1)
        assert band["height"] == pytest.approx(track["height"] * 0.6, abs=1)
        for tick, share in (("pfd__T100_lv_hihi", 0.1), ("pfd__T100_lv_lolo", 0.9)):
            assert els[tick]["points"][0][1] - track["y"] == pytest.approx(
                track["height"] * share, abs=1)
        pointer = els["pfd__T100_lv_ptr"]
        assert pointer["points"][0][1] == track["y"] + track["height"]     # at the bottom
        name = pointer["move_y_variable"]
        assert name.startswith("PRG_HMI.")
        line = [ln for ln in made["helper"]["implementation"].split("\n")
                if ln.startswith(name.split(".")[1] + " :=")][0]
        assert "PRG_Station.rLevel" in line and "* %d.0)" % track["height"] in line
        assert line.startswith(name.split(".")[1] + " := -")               # up is minus
        # The bar stands inside the vessel.
        assert meet(box_of(track), box_of(els["pfd__T100_img_off"]))
        assert els["pfd__T100_value"]["text_variable"] == "PRG_Station.rLevel"

    def test_a_level_on_something_that_is_no_vessel_is_refused(self):
        with pytest.raises(plan.PlanError) as err:
            planned([item("P1", "pump_centrifugal", 50, 50, 20,
                          level={"var": "G.r", "min": 0, "max": 100})])
        assert "level" in err.value.problems[0] and "P1" in err.value.problems[0]

    def test_an_instrument_carries_its_letters_and_its_tap(self, station):
        els, _made, _page = station
        assert els["pfd__LT100_t1"]["text"] == "LT" and els["pfd__LT100_t2"]["text"] == "100"
        assert "pfd__LT100_tag" not in els                    # not said twice
        bubble = box_of(els["pfd__LT100_s1"])
        assert meet(box_of(els["pfd__LT100_t1"]), bubble)
        # The tap starts at the bubble and ends at the tank.
        tap = els["pfd__pipe10"]["points"]
        assert bubble[0] <= tap[0][0] <= bubble[2] and tap[0][1] == bubble[3]
        assert meet((tap[-1][0] - 1, tap[-1][1] - 1, tap[-1][0] + 1, tap[-1][1] + 1),
                    box_of(els["pfd__T100_img_off"]))

    def test_state_is_a_shape_and_a_word_and_the_alarm_mark_has_its_number(self, station):
        els, _made, _page = station
        assert els["pfd__P101_s1"]["alarm_variable"] == "PRG_Station.fbP101.xRun"
        assert (els["pfd__P101_on"]["text"], els["pfd__P101_off"]["text"]) == ("Run", "Stop")
        assert els["pfd__P101_on"]["invisible_variable"] == "NOT PRG_Station.fbP101.xRun"
        assert els["pfd__P101_man"]["invisible_variable"] == "NOT PRG_Station.fbP101.xManual"
        assert els["pfd__P101_fault"]["invisible_variable"] == "NOT PRG_Station.fbP101.xFault"
        assert els["pfd__P101_fault_n"]["text"] == "2"
        for pipe in (els["pfd__pipe4"], els["pfd__pipe6"]):
            for a, b in zip(pipe["points"], pipe["points"][1:]):
                assert not process._hits(tuple(a), tuple(b), box_of(els["pfd__P101_fault"]))

    def test_touching_an_item_opens_its_page_at_finger_size(self, station):
        els, _made, _page = station
        touch = els["pfd__P101_open"]
        assert touch["width"] >= 48 and touch["height"] >= 48
        assert touch["actions"] == [{"kind": "open_dialog", "dialog": "Pump",
                                     "parameters": {"inst": "PRG_Station.fbP101"}}]
        assert els["pfd__P102_open"]["actions"][0]["parameters"] == {
            "inst": "PRG_Station.fbP102"}

    def test_the_planned_page_passes_the_design_check(self, station):
        _els, made, page = station
        got = check.check_elements(
            page["elements"], page["name"], page["width"], page["height"], page["background"],
            page.get("level"), made["panel"]["step"], made["palette"], banner=True,
            regions=page.get("regions"))
        assert [f for f in got["findings"] if f["severity"] in ("error", "warning")] == []

    def test_everything_stays_inside_the_card(self):
        for panel in ("800x480", "480x800", "1280x800"):
            made = plan.make(examples.station(panel)["description"])
            page = [p for p in made["pages"] if p["name"] == "Process"][0]
            els = {el["name"]: el for el in page["elements"]}
            card = box_of(els["pfd__card"])
            for name, el in els.items():
                if name.startswith("pfd__") and name != "pfd__card":
                    box = box_of(el)
                    assert card[0] <= box[0] and box[2] <= card[2] and card[1] <= box[1] \
                        and box[3] <= card[3], (panel, name)


class TestExample:
    def test_the_example_fits_every_panel_from_800_by_480(self):
        for panel in tokens.panel_names():
            got = examples.station(panel)
            assert screen.problems(got["description"]) == []
            if panel in ("480x272", "272x480"):
                with pytest.raises(plan.PlanError):
                    plan.make(got["description"])
                continue
            made = plan.make(got["description"])
            assert [p["name"] for p in made["dialogs"]][-1] == "Pump", panel
            has = "current" in [p for p in made["dialogs"] if p["name"] == "Pump"][0]["widgets"]
            assert has == (not got["left_out"]), panel

    def test_the_code_declares_what_the_description_reads(self):
        got = examples.station("1280x800")
        text = got["code"]["function_block"]["declaration"] + got["code"]["program"]["declaration"]
        uses = []
        for page in got["description"]["pages"]:
            screen.map_variables(page, lambda path: uses.append(path) or path)
        assert len(uses) > 25
        for path in uses:
            assert "\t%s :" % path.split(".")[-1] in text, path
        assert got["code"]["program"]["declaration"].startswith("PROGRAM PRG_Station\n")

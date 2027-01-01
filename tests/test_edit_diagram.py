"""Changing one part of a ladder, function block or continuous chart.

The edit works on the export of CODESYS (tests/fixtures/diagrams holds real
ones of SP19, SP20 and SP22). What is checked over all of them: whatever one
operation does, every network and element it does not name comes back with
the same elements, attributes, texts and wires. The comparison is written
here and does not use the code it checks.
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace
from xml.sax.saxutils import escape

import pytest

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from handlers import graph_h  # noqa: E402

from mcptoolkit_for_codesys import diagram_edit, plcopen  # noqa: E402
from mcptoolkit_for_codesys.diagram_edit import NotCarried, edit  # noqa: E402
from mcptoolkit_for_codesys.plcopen import DiagramError  # noqa: E402
from mcptoolkit_for_codesys.schemas import Result  # noqa: E402
from mcptoolkit_for_codesys.tools import REGISTRY  # noqa: E402
from mcptoolkit_for_codesys.tools.graph import _interfaces  # noqa: E402

from .test_safe_diagram_import import Obj, names, world, write  # noqa: E402, F401

FIXTURES = Path(__file__).resolve().parent / "fixtures"
RANGE = 10000000000


def export(name: str) -> str:
    return (FIXTURES / "diagrams" / (name + ".xml")).read_text(encoding="utf-8")


def native(name: str) -> str:
    return (FIXTURES / "native" / (name + ".xml")).read_text(encoding="utf-8")


def _files(*words):
    return sorted(p.stem for p in (FIXTURES / "diagrams").glob("*.xml")
                  if any(re.match(r"sp\d\d_%s" % w, p.stem) for w in words))


NETWORKS = _files("fbd", "ladder")
CHARTS = _files("cfc")


# ---------------------------------------------------------------------------
# The comparison
# ---------------------------------------------------------------------------
def local(el):
    return el.tag.rsplit("}", 1)[-1]


def body(xml: str):
    root = ET.fromstring(xml.encode("utf-8"))
    return next(el for el in root.iter() if local(el) in ("LD", "FBD", "CFC"))


def dump(el, ids, skip=()):
    """An element with everything in it, its ids replaced by `ids`."""
    attrs = []
    for key, value in sorted(el.attrib.items()):
        if key in skip or (key == "formalParameter" and value == "none"):
            continue
        attrs.append((key, ids(value) if key in ("localId", "refLocalId") else value))
    return (local(el), tuple(attrs), (el.text or "").strip(), tuple(dump(c, ids, skip) for c in el))


def is_title(el):
    return local(el) == "vendorElement" and "networktitle" in "".join(el.itertext())


def groups(xml: str):
    """The elements of each network, in the order of the file."""
    content = body(xml)
    if local(content) == "FBD":
        rows = [el for el in content if not _is_attributes(el)]
        count = max(int(el.get("localId")) // RANGE for el in rows)
        return [[el for el in rows if int(el.get("localId")) // RANGE == n + 1]
                for n in range(count)]
    out, head = [], False
    for el in content:
        if local(el) in ("leftPowerRail", "rightPowerRail"):
            continue
        if local(el) in ("comment", "label") or is_title(el):
            if not head:
                out.append([])
            head = not is_title(el)
        out[-1].append(el)
    return out


def _is_attributes(el):
    return local(el) == "vendorElement" and "implementationattributes" in "".join(
        el.itertext()).replace(" ", "").lower()


def meaning(xml: str):
    """One value per network. Two networks with the same value have the
    same elements in the same order, with the same wires between them."""
    out = []
    for group in groups(xml):
        place = {el.get("localId"): i for i, el in enumerate(group)}
        out.append([dump(el, lambda v: place.get(v, "rail")) for el in group])
    return out


def heads_apart(network):
    """(comment, title, the rest) of a value of `meaning`."""
    comment = [e for e in network if e[0] == "comment"]
    title = [e for e in network if "networktitle" in repr(e)]
    return comment, title, [e[0] for e in network if e not in comment + title]


def chart_meaning(xml: str):
    """What stands where in a chart and what it is wired to. Elements are
    told by their place, so new ids do not count."""
    content = body(xml)
    by = {el.get("localId"): el for el in content}

    def name(ref):
        el = by[ref]
        if local(el) == "connector":
            inner = next(c for c in el.iter() if local(c) == "connection")
            return name(inner.get("refLocalId")) + (inner.get("formalParameter"),)
        pos = next(c for c in el if local(c) == "position")
        return (local(el), pos.get("x"), pos.get("y"), page(el))

    def page(el):
        return next((by[c.get("pageId")].findtext(".//{*}name") or c.get("pageId")
                     for c in el.iter() if local(c) == "pageInfo" and c.get("pageId") in by), "")
    out = {}
    for el in content:
        if local(el) != "connector":
            out[name(el.get("localId"))] = dump(
                el, lambda v: name(v) if v in by else v, skip=("localId", "executionOrderId"))
    order = [name(el.get("localId")) for el in sorted(
        (e for e in content if e.get("executionOrderId")),
        key=lambda e: int(e.get("executionOrderId")))]
    return out, order


def rung(lang, var="xNew"):
    return {"logic": "xA", "coils": [var]} if lang == "LD" else \
        {"assign": var, "expr": {"block": "AND", "inputs": ["xA", "xB"]}}


def language(xml):
    return local(body(xml))


# ---------------------------------------------------------------------------
# Every network that is not named stays
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("name", NETWORKS)
class TestOtherNetworksStay:
    def test_nothing_changes_when_a_network_stays_where_it_is(self, name):
        xml = export(name)
        out = edit(xml, [{"op": "move_network", "network": 1, "at": 1}])
        assert meaning(out.xml) == meaning(xml)
        assert plcopen.diagram_same(xml, out.xml) == []

    def test_title_and_comment_of_each(self, name):
        xml = export(name)
        before = meaning(xml)
        for n in range(len(before)):
            out = edit(xml, [{"op": "set_title", "network": n + 1, "title": "T <&> \u00e4"},
                             {"op": "set_comment", "network": n + 1, "comment": "a\nb"}])
            after = meaning(out.xml)
            assert after[:n] + after[n + 1:] == before[:n] + before[n + 1:]
            assert heads_apart(after[n])[2] == heads_apart(before[n])[2]
            assert "T <&> \u00e4" in repr(after[n]) and "a\\nb" in repr(after[n])

    def test_delete_each(self, name):
        xml = export(name)
        before = meaning(xml)
        for n in range(len(before)):
            if len(before) == 1:
                with pytest.raises(DiagramError, match="only"):
                    edit(xml, [{"op": "delete_network", "network": 1}])
                continue
            try:
                out = edit(xml, [{"op": "delete_network", "network": n + 1}])
            except DiagramError as exc:       # a jump would lose its label
                assert "no %s has that label" % ("rung" if language(xml) == "LD" else "network") \
                    in str(exc)
                continue
            assert meaning(out.xml) == before[:n] + before[n + 1:]

    def test_add_at_each_place(self, name):
        xml = export(name)
        before, lang = meaning(xml), language(xml)
        for n in range(len(before) + 1):
            out = edit(xml, [{"op": "add_network", "at": n + 1, "content": rung(lang)}])
            after = meaning(out.xml)
            assert after[:n] + after[n + 1:] == before
            assert "xNew" in repr(after[n])

    def test_replace_each(self, name):
        xml = export(name)
        before, lang = meaning(xml), language(xml)
        for n in range(len(before)):
            try:
                out = edit(xml, [{"op": "replace_network", "network": n + 1, "content": rung(lang)}])
            except DiagramError as exc:
                assert "has that label" in str(exc)
                continue
            after = meaning(out.xml)
            assert after[:n] + after[n + 1:] == before[:n] + before[n + 1:]
            assert "xNew" in repr(after[n])

    def test_move_each_to_the_ends(self, name):
        xml = export(name)
        before = meaning(xml)
        for n in range(len(before)):
            for to in (0, len(before) - 1):
                out = edit(xml, [{"op": "move_network", "network": n + 1, "at": to + 1}])
                want = before[:n] + before[n + 1:]
                want.insert(to, before[n])
                assert meaning(out.xml) == want

    def test_bind_each_value(self, name):
        """Each variable that is read gets another name. In the whole
        diagram only that one element differs."""
        xml = export(name)
        before = meaning(xml)
        for n, group in enumerate(groups(xml)):
            for i, el in enumerate(group):
                if local(el) != "inVariable":
                    continue
                out = edit(xml, [{"op": "bind", "element": el.get("localId"), "to": "xOther"}])
                after = meaning(out.xml)
                assert after[:n] + after[n + 1:] == before[:n] + before[n + 1:]
                assert [k for k in range(len(group)) if after[n][k] != before[n][k]] == [i]
                assert "xOther" in repr(after[n][i])

    def test_the_interface_stays(self, name):
        xml = export(name)
        out = edit(xml, [{"op": "set_title", "network": 1, "title": "x"}])

        def interface(text):
            root = ET.fromstring(text.encode("utf-8"))
            return [dump(el, str) for el in root.iter() if local(el) == "interface"][:1]
        assert interface(out.xml) == interface(xml)
        assert out.declaration is None


@pytest.mark.parametrize("name", CHARTS)
class TestOtherElementsStay:
    def test_add_an_element(self, name):
        xml = export(name)
        before, order = chart_meaning(xml)
        out = edit(xml, [{"op": "add", "chart": {"blocks": [{"id": "n1", "type": "AND"}], "wires": [
            {"from": "xA", "to": "n1.In1"}, {"from": "xB", "to": "n1.In2"},
            {"from": "n1", "to": "xNew"}]}}])
        after, order_after = chart_meaning(out.xml)
        assert {k: after[k] for k in before} == before
        assert len(after) == len(before) + 4
        assert order_after[:len(order)] == order and len(order_after) == len(order) + 2

    def test_add_first_in_the_run_order(self, name):
        xml = export(name)
        before, order = chart_meaning(xml)
        out = edit(xml, [{"op": "add", "order": 1, "chart": {
            "outputs": [{"id": "o", "expression": "xNew"}], "wires": [{"from": "xA", "to": "o"}]}}])
        after, order_after = chart_meaning(out.xml)
        assert {k: after[k] for k in before} == before
        assert order_after[1:] == order

    def test_change_and_remove_each_value(self, name):
        xml = export(name)
        before, order = chart_meaning(xml)
        for el in body(xml):
            if local(el) != "inVariable":
                continue
            ref = el.get("localId")
            pos = next(c for c in el if local(c) == "position")
            out = edit(xml, [{"op": "bind", "element": ref, "to": "xOther"}])
            after, order_after = chart_meaning(out.xml)
            assert set(after) == set(before) and order_after == order
            changed = [k for k in before if after[k] != before[k]]
            # The variable, and what it feeds: a wire names where it is from.
            assert [k for k in changed if k[1:3] == (pos.get("x"), pos.get("y"))]
            for k in changed:
                assert "xOther" in repr(after[k])
            try:
                out = edit(xml, [{"op": "remove", "element": ref}])
            except DiagramError as exc:
                # What read it would be left open where that is not possible.
                assert "would be left without the wire" in str(exc) \
                    or ("in-out pin" in str(exc) and "has no variable" in str(exc))
                continue
            after, order_after = chart_meaning(out.xml)
            assert order_after == order
            gone = set(before) - set(after)
            assert [k[:3] for k in gone] == [("inVariable", pos.get("x"), pos.get("y"))]
            for k in after:
                assert after[k] == before[k] or repr(next(iter(gone)))[1:-1] in repr(before[k])


# ---------------------------------------------------------------------------
# Numbers of elements
# ---------------------------------------------------------------------------
class TestLocalIds:
    def test_fbd_ids_say_the_network(self):
        """Network n has the ids n * 10^10 + k, k from 0 without a gap. The
        attributes of the diagram come first and count in network 1."""
        xml = export("sp22_fbd_full")
        out = edit(xml, [{"op": "add_network", "at": 1, "content": rung("FBD")},
                         {"op": "delete_network", "network": 4}])
        content = list(body(out.xml))
        ids = [int(el.get("localId")) for el in content]
        assert ids == sorted(ids) and ids[0] == RANGE
        for n in range(1, max(ids) // RANGE + 1):
            mine = [i - n * RANGE for i in ids if i // RANGE == n]
            assert mine == list(range(len(mine)))
        for el in content:
            for c in el.iter():
                if c.get("refLocalId"):
                    # A wire stays in its network, and goes to what is there.
                    assert int(c.get("refLocalId")) in ids
                    assert int(c.get("refLocalId")) // RANGE == int(el.get("localId")) // RANGE

    def test_an_empty_network_is_a_gap_and_stays_one(self):
        xml = export("sp22_fbd")
        gap = xml
        for n in range(9, 1, -1):       # room for an empty network 2
            gap = re.sub(r'(ocalId=")%d(\d{10}")' % n, r"\g<1>%d\2" % (n + 1), gap)
        before = meaning(gap)
        assert before[1] == [] and before[0] == meaning(xml)[0]
        out = edit(gap, [{"op": "set_title", "network": 1, "title": "x"}])
        assert meaning(out.xml)[1:] == before[1:]

    def test_an_empty_network_at_the_end_is_refused(self):
        """It is not in the export. Only the native export shows it."""
        xml = export("sp22_fbd")
        count = len(meaning(xml))
        view = {"networks": [[]] * (count + 1), "items": None, "rest": []}
        with pytest.raises(DiagramError, match="Network %d is empty and would be the last" % (count + 1)):
            edit(xml, [{"op": "set_title", "network": 1, "title": "x"}], native=view)
        out = edit(xml, [{"op": "delete_network", "network": count + 1}], native=view)
        assert meaning(out.xml) == meaning(xml)

    def test_ladder_ids_count_through(self):
        xml = export("sp22_ladder_full")
        out = edit(xml, [{"op": "move_network", "network": 3, "at": 1}])
        content = list(body(out.xml))
        ids = [int(el.get("localId")) for el in content]
        assert local(content[0]) == "leftPowerRail" and ids[0] == 0
        assert local(content[-1]) == "rightPowerRail" and ids[-1] >= plcopen.RIGHT_RAIL
        assert ids[1:-1] == list(range(1, len(ids) - 1))
        for el in content[:-1]:
            for c in el.iter():
                if c.get("refLocalId"):
                    assert int(c.get("refLocalId")) in ids

    def test_a_wire_out_of_its_network_is_refused(self):
        xml = export("sp22_fbd")
        ref = re.findall(r'refLocalId="(1\d{10}|2\d{10})"', xml)[0]
        broken = xml.replace('refLocalId="%s"' % ref, 'refLocalId="5%s"' % ref[1:], 1)
        with pytest.raises(DiagramError, match="wire to an element outside it"):
            edit(broken, [{"op": "set_title", "network": 1, "title": "x"}])

    def test_read_diagram_gives_the_same_numbers(self):
        for name in NETWORKS:
            xml = export(name)
            parsed = plcopen.parse(xml)["networks"]
            assert [n["number"] for n in parsed] == list(range(1, len(meaning(xml)) + 1))


# ---------------------------------------------------------------------------
# The file
# ---------------------------------------------------------------------------
class TestTheFile:
    def test_a_ladder_of_sp19_is_written_so_that_sp19_takes_it(self):
        """SP19 and SP20 refuse the namespace and one attribute of their own
        ladder export. Only the left rail keeps the attribute: SP22 needs
        it there."""
        for name in ("sp19_ladder_full", "sp20_ladder_full", "sp22_ladder_full"):
            out = edit(export(name), [{"op": "set_title", "network": 1, "title": "x"}]).xml
            assert "tc6_0201" not in out
            with_it = [el for el in body(out) if 'formalParameter="none"' in ET.tostring(
                el, encoding="unicode")]
            assert [local(el) for el in with_it] == ["leftPowerRail"]

    def test_tags_have_no_prefix(self):
        out = edit(export("sp22_cfc"), [{"op": "add", "chart": {"comments": [{"text": "x"}]}}]).xml
        assert "<pou name=" in out and "ns0:" not in out
        assert graph_h.sent_kind(out) == graph_h.sent_kind(export("sp22_cfc"))

    def test_objects_under_the_program_are_left_out(self):
        xml = export("sp22_review_ladder_with_method")
        assert "<Method" in xml or "/method" in xml
        out = edit(xml, [{"op": "set_title", "network": 1, "title": "x"}]).xml
        assert "plcopenxml/method" not in out

    def test_the_fingerprint_is_of_the_diagram(self):
        xml = export("sp22_fbd")
        mark = diagram_edit.fingerprint(xml)
        assert mark and mark == diagram_edit.fingerprint(
            re.sub(r'(creationDateTime|modificationDateTime)="[^"]*"', r'\1="2001-01-01T00:00:00"', xml))
        out = edit(xml, [{"op": "set_title", "network": 1, "title": "other"}]).xml
        assert diagram_edit.fingerprint(out) != mark
        assert diagram_edit.fingerprint(plcopen.fbd("P", [rung("FBD")])) not in (None, mark)

    @pytest.mark.parametrize("name", ["sp22_sfc_branches", "sp19_sfc_native"])
    def test_sfc_is_refused_and_says_what_to_use(self, name):
        with pytest.raises(DiagramError, match="write_sfc"):
            edit(export(name), [{"op": "set_title", "network": 1, "title": "x"}])


# ---------------------------------------------------------------------------
# One pin
# ---------------------------------------------------------------------------
LAD = plcopen.ladder("P", [
    {"title": "One", "logic": {"and": ["xA", {"block": "TON", "instance": "t1", "inputs": {"PT": "T#2S"},
                                              "outputs": {"ET": "tEt"}}]}, "coils": ["xQ"]},
    {"logic": {"and": ["xA", {"block": "ADD", "inputs": {"In1": "n", "In2": "1"},
                              "outputs": {"Out1": "n"}}]}, "coils": ["xD"]}])
FBD = plcopen.fbd("P", [
    {"title": "One", "assign": "xQ", "expr": {"block": "TON", "instance": "t1", "inputs": {
        "IN": {"block": "AND", "inputs": ["xA", "xB"]}, "PT": "T#2S"}, "outputs": {"ET": "tEt"}}},
    {"assign": "n", "expr": {"block": "ADD", "inputs": ["n", "1", "2"]}}])
CFC = plcopen.cfc("P", {"blocks": [{"id": "and1", "type": "AND"},
                                   {"id": "t", "type": "TON", "instance": "t1"}],
                        "wires": [{"from": "xA", "to": "and1.In1"}, {"from": "xB", "to": "and1.In2"},
                                  {"from": "and1", "to": "t.IN"}, {"from": "T#2S", "to": "t.PT"},
                                  {"from": "t.Q", "to": "xQ"}]})


def form(xml):
    got = plcopen.parse(xml)
    assert got["editable"], got
    return got.get("rungs") or got.get("fbd_networks") or got.get("chart")


def one(xml, **op):
    return form(edit(xml, [op]).xml)


def wires(chart):
    names_of = {i["id"]: i.get("expression") or i.get("instance") or i.get("type")
                for key in ("blocks", "inputs", "outputs") for i in chart.get(key) or []}
    out = set()
    for w in chart["wires"]:
        ends = []
        for end in (w["from"], w["to"]):
            head, _, pin = end.partition(".")
            ends.append(names_of[head] + ("." + pin if pin else ""))
        out.add((ends[0], ends[1], bool(w.get("negate"))))
    return out


class TestBind:
    def test_an_input_in_each_language(self):
        assert one(LAD, op="bind", block="t1", pin="PT", to="T#5S")[0]["logic"]["and"][1][
            "inputs"] == {"PT": "T#5S"}
        assert one(FBD, op="bind", block="T1", pin="pt", to="T#5S")[0]["expr"]["inputs"]["PT"] == "T#5S"
        assert ("T#5S", "t1.PT", False) in wires(one(CFC, op="bind", block="t1", pin="PT", to="T#5S"))

    @pytest.mark.parametrize("to", ["NOT xZ", {"not": "xZ"}])
    def test_a_negated_input(self, to):
        assert one(FBD, op="bind", block="t1", pin="PT", to=to)[0]["expr"]["inputs"]["PT"] == "NOT xZ"
        assert ("xZ", "t1.PT", True) in wires(one(CFC, op="bind", block="t1", pin="PT", to=to))

    def test_and_the_negation_goes_again(self):
        ops = [{"op": "bind", "block": "t1", "pin": "PT", "to": "NOT xZ"},
               {"op": "bind", "block": "t1", "pin": "PT", "to": "xY"}]
        assert form(edit(FBD, ops).xml)[0]["expr"]["inputs"]["PT"] == "xY"
        assert ("xY", "t1.PT", False) in wires(form(edit(CFC, ops).xml))

    def test_an_output(self):
        assert one(LAD, op="bind", block="t1", pin="ET", to="tB")[0]["logic"]["and"][1][
            "outputs"] == {"ET": "tB"}
        assert one(FBD, op="bind", block="t1", pin="ET", to="tB")[0]["expr"]["outputs"] == {"ET": "tB"}
        assert ("t1.ET", "tB", False) in wires(one(CFC, op="bind", block="t1", pin="ET", to="tB"))

    def test_nothing_leaves_the_pin_open(self):
        ops = [{"op": "bind", "block": "t1", "pin": p, "to": None} for p in ("PT", "ET")]
        for xml in (LAD, FBD):
            expr = form(edit(xml, ops).xml)[0]
            expr = expr["logic"]["and"][1] if "logic" in expr else expr["expr"]
            assert "PT" not in (expr.get("inputs") or {}) and not expr.get("outputs")
        chart = form(edit(CFC, ops).xml)
        assert not [w for w in wires(chart) if "PT" in w[1]]
        assert "T#2S" not in [i["expression"] for i in chart["inputs"]]

    def test_a_pin_that_is_not_shown_comes_back_in_its_place(self):
        xml = plcopen.fbd("P", [{"expr": {"block": "CTU", "instance": "c", "inputs": {
            "CU": "xA", "PV": "5"}, "outputs": {"CV": "n"}}}])
        out = one(xml, op="bind", block="c", pin="RESET", to="xR")
        assert list(out[0]["expr"]["inputs"]) == ["CU", "RESET", "PV"]

    def test_a_contact_a_coil_and_an_output_by_id(self):
        ids = {}
        for net in plcopen.parse(LAD)["networks"]:
            for el in net["elements"]:
                ids.setdefault(el["kind"], el["id"])
        assert one(LAD, op="bind", element=ids["contact"], to="NOT xZ")[0]["logic"]["and"][0] == "NOT xZ"
        assert one(LAD, op="bind", element=ids["coil"], to="xZ")[0]["coils"] == ["xZ"]
        with pytest.raises(DiagramError, match="is written"):
            edit(LAD, [{"op": "bind", "element": ids["coil"], "to": "NOT xZ"}])

    @pytest.mark.parametrize("xml, op, words", [
        (FBD, {"block": "t1", "pin": "IN", "to": "x"}, "use replace_network"),
        (LAD, {"block": "t1", "pin": "IN", "to": "x"}, "use replace_network"),
        (LAD, {"block": "t1", "pin": "Q", "to": "x"}, "use replace_network"),
        (FBD, {"block": "t1", "pin": "PTT", "to": "x"}, "has no pin 'PTT'"),
        (CFC, {"block": "t1", "pin": "PTT", "to": "x"}, "has no input 'PTT'"),
        (FBD, {"block": "t2", "pin": "PT", "to": "x"}, "no box with the instance t2"),
        (FBD, {"block": "t1", "pin": "PT"}, "needs 'to'"),
        (FBD, {"block": "t1", "pin": "ET", "to": "5"}, "is an output"),
        (FBD, {"block": "t1", "pin": "ET", "to": "NOT x"}, "is an output"),
        (FBD, {"block": "t1", "pin": "PT", "to": {"block": "AND"}}, "is a variable, a value"),
        (FBD, {"element": "77", "to": "x"}, "no element with the id 77"),
        (FBD, {"block": "t1", "pin": "PT", "to": "x", "network": 1}, "has no network"),
    ])
    def test_refused_with_the_place(self, xml, op, words):
        with pytest.raises(DiagramError) as err:
            edit(xml, [dict(op, op="bind")])
        assert words in str(err.value) and "operations[0] (bind)" in str(err.value)

    def test_an_operator_keeps_the_inputs_it_needs(self):
        box = [el["id"] for el in plcopen.parse(FBD)["networks"][1]["elements"]
               if el["kind"] == "block"][0]
        out = one(FBD, op="bind", block=box, pin="In3", to=None)
        assert out[1]["expr"]["inputs"] == ["n", "1"]
        with pytest.raises(DiagramError, match="needs a value"):
            edit(FBD, [{"op": "bind", "block": box, "pin": "In1", "to": None}])


# ---------------------------------------------------------------------------
# Blocks, charts
# ---------------------------------------------------------------------------
FACE = _interfaces({"FbMotor": {"declaration": "FUNCTION_BLOCK FbMotor\nVAR_INPUT\n xOn : BOOL;\n nV : INT;\n"
                                               "END_VAR\nVAR_OUTPUT\n xRuns : BOOL;\n nNow : INT;\nEND_VAR"}})
DECL = "PROGRAM P\nVAR\n\t// VAR END_VAR in a comment\n\txA : BOOL; (* keep *)\n\tt1 : TON;\nEND_VAR\n// behind\n"


class TestAddBlock:
    OP = {"op": "add_block", "type": "FbMotor", "instance": "fbM", "inputs": {"xOn": "xA", "nV": "3"},
          "outputs": {"xRuns": "xR", "nNow": "n"}}

    def test_fbd_gets_a_network_and_the_instance(self):
        out = edit(FBD, [dict(self.OP, title="Motor")], declaration=DECL, interfaces=FACE)
        net = form(out.xml)[2]
        assert net["title"] == "Motor" and net["expr"]["instance"] == "fbM"
        assert net["expr"]["inputs"] == {"xOn": "xA", "nV": "3"}
        assert net["expr"]["outputs"] == {"xRuns": "xR", "nNow": "n"}
        # One line more, and every other character as it was.
        assert out.declaration == DECL.replace("t1 : TON;\n", "t1 : TON;\n\tfbM : FbMotor;\n")
        assert "Declare fbM : FbMotor." in out.plan

    def test_ladder_needs_the_pins_of_the_rung(self):
        with pytest.raises(DiagramError, match="'input' and 'output'"):
            edit(LAD, [self.OP], declaration=DECL, interfaces=FACE)
        out = edit(LAD, [dict(self.OP, input="xOn", output="xRuns", at=1)], declaration=DECL,
                   interfaces=FACE)
        first = form(out.xml)[0]
        assert first["coils"] == ["xR"] and first["logic"]["and"][0] == "xA"
        assert first["logic"]["and"][1]["outputs"] == {"nNow": "n"}

    def test_cfc(self):
        out = edit(CFC, [self.OP], declaration=DECL, interfaces=FACE)
        got = wires(form(out.xml))
        assert {("xA", "fbM.xOn", False), ("3", "fbM.nV", False), ("fbM.xRuns", "xR", False),
                ("fbM.nNow", "n", False)} <= got

    def test_a_later_operation_names_the_new_box(self):
        for xml in (FBD, CFC):
            out = edit(xml, [self.OP, {"op": "bind", "block": "fbM", "pin": "nV", "to": "9"}],
                       declaration=DECL, interfaces=FACE)
            assert "9" in json.dumps(form(out.xml))

    def test_declared_already(self):
        have = DECL.replace("t1 : TON;", "t1 : TON; fbM, fb2 : FbMotor;")
        out = edit(FBD, [self.OP], declaration=have, interfaces=FACE)
        assert out.declaration is None and "declared already" in out.notes[0]
        with pytest.raises(DiagramError, match="declared already, as TON"):
            edit(FBD, [dict(self.OP, instance="T1")], declaration=DECL, interfaces=FACE)
        assert edit(FBD, [dict(self.OP, declare=False)], declaration=DECL,
                    interfaces=FACE).declaration is None

    @pytest.mark.parametrize("change, words", [
        ({"instance": "a__b"}, "two _ in a row"), ({"instance": "a b"}, "the name of a variable"),
        ({"type": "AND"}, "function block"), ({"inputs": {"nope": "1"}}, "has no input 'nope'"),
    ])
    def test_refused(self, change, words):
        with pytest.raises(DiagramError, match=words):
            edit(FBD, [dict(self.OP, **change)], declaration=DECL, interfaces=FACE)

    def test_where_the_line_goes(self):
        add = diagram_edit.declare
        assert add("PROGRAM P\n", "a", "TON") == "PROGRAM P\nVAR\n\ta : TON;\nEND_VAR\n"
        assert add("PROGRAM P\r\nVAR\r\nEND_VAR", "a", "TON") == \
            "PROGRAM P\r\nVAR\r\n\ta : TON;\r\nEND_VAR"
        text = "PROGRAM P\nVAR CONSTANT\n\tc : INT := 1;\nEND_VAR\nVAR_INPUT\n\ti : INT;\nEND_VAR\n"
        assert add(text, "a", "TON") == text + "VAR\n\ta : TON;\nEND_VAR\n"
        assert add("PROGRAM P\nVAR x : INT; END_VAR\n", "a", "TON") == \
            "PROGRAM P\nVAR x : INT; \n\ta : TON;\nEND_VAR\n"


class TestChart:
    def test_connect_replaces_the_wire(self):
        out = edit(CFC, [{"op": "connect", "from": "t1.Q", "to": "and1.In2", "negate": True}])
        got = wires(form(out.xml))
        assert ("t1.Q", "AND.In2", True) in got and not [w for w in got if w[0] == "xB"]
        assert "'remove' takes it out" in " ".join(out.notes)
        assert "cycle before" in " ".join(out.notes)

    def test_remove_takes_the_wires(self):
        with pytest.raises(DiagramError, match=r"xQ \(id \d+\) would be left without the wire"):
            edit(CFC, [{"op": "remove", "element": "t1"}])
        out = edit(CFC, [{"op": "remove", "element": "t1"}, {"op": "remove", "element": "out_xQ"}])
        chart = form(out.xml)
        assert [b["type"] for b in chart["blocks"]] == ["AND"] and not chart.get("outputs")
        assert len(chart["wires"]) == 2

    def test_add_on_top_of_something_is_refused(self):
        there = form(CFC)["blocks"][0]
        with pytest.raises(DiagramError, match="is there already"):
            edit(CFC, [{"op": "add", "chart": {"comments": [
                {"text": "x", "x": there["x"], "y": there["y"]}]}}])

    def test_a_wire_across_pages_is_refused(self):
        xml = plcopen.cfc("P", {"pages": [{"name": "A"}, {"name": "B"}], "blocks": [
            {"id": "a", "type": "TON", "instance": "t1", "page": 1},
            {"id": "b", "type": "TON", "instance": "t2", "page": 2}]})
        with pytest.raises(DiagramError, match="A wire stays on its page"):
            edit(xml, [{"op": "connect", "from": "t1.Q", "to": "t2.IN"}])

    def test_operations_of_the_other_kind_of_diagram(self):
        with pytest.raises(DiagramError, match="has no networks"):
            edit(CFC, [{"op": "delete_network", "network": 1}])
        with pytest.raises(DiagramError, match="is for a continuous"):
            edit(FBD, [{"op": "remove", "element": "1"}])


class TestOrderOfOperations:
    def test_numbers_count_as_the_diagram_stands(self):
        xml = export("sp22_fbd")
        before = meaning(xml)
        out = edit(xml, [{"op": "delete_network", "network": 1}, {"op": "delete_network", "network": 1}])
        assert meaning(out.xml) == before[2:]
        assert [(a, b) for a, b, _ in out.kept] == [(n + 3, n + 1) for n in range(len(before) - 2)]

    def test_ids_stay_those_of_the_read(self):
        xml = export("sp22_fbd")
        last = [el for el in groups(xml)[-1] if local(el) == "inVariable"][-1]
        out = edit(xml, [{"op": "delete_network", "network": 1},
                         {"op": "bind", "element": last.get("localId"), "to": "xLast"}])
        assert "xLast" in repr(meaning(out.xml)[-1])

    def test_one_bad_operation_stops_all_and_is_named(self):
        with pytest.raises(DiagramError, match=r"operations\[1\] \(delete_network\).*from 1 to 2, not 9"):
            edit(FBD, [{"op": "set_title", "network": 1, "title": "x"},
                       {"op": "delete_network", "network": 9}])
        with pytest.raises(DiagramError, match="'op' is one of"):
            edit(FBD, [{"op": "explode"}])

    def test_a_jump_keeps_its_label(self):
        xml = plcopen.fbd("P", [{"expr": "xA", "jump": "Far"}, dict(rung("FBD"), label="Far")])
        with pytest.raises(DiagramError, match="jump to Far"):
            edit(xml, [{"op": "delete_network", "network": 2}])


# ---------------------------------------------------------------------------
# What only the native export shows
# ---------------------------------------------------------------------------
TITLE = [{"op": "set_title", "network": 1, "title": "x"}]


class TestNative:
    def test_as_codesys_writes_it(self):
        for name, count in (("sp22_fbd", 6), ("sp22_ladder", 4)):
            view = diagram_edit.native_view(native(name))
            assert len(view["networks"]) == count == len(meaning(export(name)))
            assert edit(export(name), TITLE, native=view).count == count
        assert len(diagram_edit.native_view(native("sp22_cfc"))["items"]) > 10

    @pytest.mark.parametrize("name, old, new, words", [
        ("sp22_fbd", 'Name="OutCommented" Type="bool">False', 'Name="OutCommented" Type="bool">True',
         "commented out"),
        ("sp22_fbd", 'Name="ILActive" Type="bool">False', 'Name="ILActive" Type="bool">True',
         "instruction list"),
        ("sp22_fbd", 'Name="NetworkListComment" Type="string">',
         'Name="NetworkListComment" Type="string">whole note', "comment of its own"),
        ("sp22_fbd", 'Type="string">Fbd<', 'Type="string">Ld<', "shown as LD"),
        ("sp22_ladder", '"Expression": "xStart"', '"Expression": "xStart", "Comment": "why"',
         "comment at a variable"),
    ])
    def test_what_would_be_lost_is_refused(self, name, old, new, words):
        text = native(name)
        assert old in text
        with pytest.raises(NotCarried, match=words):
            edit(export(name), TITLE, native=diagram_edit.native_view(text.replace(old, new, 1)))

    def test_a_network_that_goes_may_hold_it(self):
        text = native("sp22_fbd").replace('Name="OutCommented" Type="bool">False',
                                          'Name="OutCommented" Type="bool">True', 1)
        view = diagram_edit.native_view(text)
        assert edit(export("sp22_fbd"), [{"op": "delete_network", "network": 1}], native=view)

    def test_a_commented_out_rung_has_its_number(self):
        """SP22 leaves it out of the export, so the export has a rung less."""
        text = native("sp22_ladder")
        view = diagram_edit.native_view(text)
        view["networks"].insert(1, ["/OutCommented=True"])
        with pytest.raises(NotCarried, match="Rung 2 is commented out"):
            edit(export("sp22_ladder"), TITLE, native=view)
        out = edit(export("sp22_ladder"), [{"op": "delete_network", "network": 2}], native=view)
        assert meaning(out.xml) == meaning(export("sp22_ladder"))

    @pytest.mark.parametrize("name", ["sp22_fbd", "sp22_ladder"])
    def test_a_difference_in_another_network_is_found(self, name):
        before = diagram_edit.native_view(native(name))
        done = edit(export(name), TITLE, native=before)
        assert diagram_edit.native_differences(before, before, done) == []
        after = diagram_edit.native_view(native(name))
        after["networks"][1].append("/Something/New=1")
        after["rest"].append("/Properties/ExcludeFromBuild=True")
        found = " ".join(diagram_edit.native_differences(before, after, done))
        assert "2, which no operation names" in found and "ExcludeFromBuild" in found
        after = diagram_edit.native_view(native(name))
        after["networks"].pop()
        assert "and has" in diagram_edit.native_differences(before, after, done)[0]

    def test_a_difference_in_a_chart_is_found(self):
        before = diagram_edit.native_view(native("sp22_cfc"))
        done = edit(export("sp22_cfc"), [{"op": "add", "chart": {"comments": [{"text": "x"}]}}])
        assert diagram_edit.native_differences(before, before, done) == []
        after = diagram_edit.native_view(native("sp22_cfc"))
        gone = after["items"].pop(0)
        found = diagram_edit.native_differences(before, after, done)
        assert len(found) == 1 and "x %d, y %d" % gone[1][0] in found[0]


# ---------------------------------------------------------------------------
# The tool, against the watcher over stand-in objects
# ---------------------------------------------------------------------------
def native_of(xml):
    """A native export with the fields the check reads, made from a diagram."""
    rows = []
    for group in groups(xml):
        title = [el for el in group if is_title(el)]
        rest = [el for el in group if local(el) != "comment" and el not in title]
        place = {el.get("localId"): i for i, el in enumerate(rest)}
        text = ET.Element("Single", Name="Body")
        text.text = repr([dump(el, lambda v: place.get(v, "rail")) for el in rest
                          if local(el) != "inVariable"])
        values = "".join('<Single Name="Operand">%s</Single>' % escape("".join(el.itertext()).strip())
                         for el in rest if local(el) == "inVariable")
        rows.append('<Single>%s%s<Single Name="Title">%s</Single></Single>' % (
            ET.tostring(text, encoding="unicode"), values, "x" if title else ""))
    return ('<E><Single Name="MetaObject"><Single Name="Properties"/></Single><Single Name="Object">'
            '<Single Name="Implementation"><List2 Name="NetworkList">%s</List2></Single></Single></E>'
            % "".join(rows))


class Codesys:
    """The commands the tool sends, over the handlers of graph_h.py."""

    def __init__(self, world, name="P", decl=DECL, xml=FBD, changed=None, native_changed=None):
        make, state = world
        self.old = Obj(name, decl=decl, xml=xml.replace('name="P"', 'name="%s"' % name),
                       children=[Obj("Meth", decl="METHOD Meth\n", impl="")])
        changed = changed or (lambda text: text)
        self.parent = make(self.importer, old=self.old)
        self.changed, self.calls, self.between = changed, [], None
        proj = graph_h.h.resolve_project({})

        def export_native(objs, path, *a):
            assert not Path(path).exists()       # CODESYS would ask and hang
            text = native_of(objs[0].xml)
            if native_changed and objs[0] is not self.old:
                text = native_changed(text)
            Path(path).write_text(text, encoding="utf-8")
        proj.export_native = export_native

    def importer(self, parent, reporter, xml):
        name = re.search(r'<pou name="([^"]+)"', xml).group(1)
        new = parent.add(Obj(name, decl="PROGRAM %s\nVAR\nEND_VAR\n" % name, xml=self.changed(xml)))
        reporter.added(new)

    async def call(self, op, args=None, timeout_s=None):
        self.calls.append((op, dict(args or {})))
        try:
            data = {"pou.read_diagram": graph_h.op_read_diagram,
                    "pou.interface": lambda a: {"types": {}, "unknown": a["types"]},
                    "pou.write_diagram": graph_h.op_write_diagram,
                    "pou.finish_diagram": graph_h.op_finish_diagram}[op](dict(args or {}))
        except RuntimeError as exc:
            return Result(id="1", status="error", error="Traceback\nRuntimeError: %s" % exc,
                          error_kind=getattr(exc, "kind", None))
        if op == "pou.read_diagram" and self.between:
            self.between()
        return Result(id="1", status="ok", data=data)

    def run(self, **args):
        return json.loads(asyncio.run(REGISTRY.get("codesys.pou.edit_diagram").handler(
            SimpleNamespace(ipc=self), args)))


@pytest.fixture
def codesys(world, monkeypatch, tmp_path):
    monkeypatch.setattr(graph_h, "_held_file", lambda: str(tmp_path / "held.json"))
    graph_h.HELD.clear()

    def build(**kw):
        made = Codesys(world, **kw)
        from handlers import review_h

        def find(proj, path, prefer_textual=True):
            return made.parent if path in ("Application", "App") else next(
                c for c in made.parent.get_children() if c.get_name() == path.split("/")[-1])
        monkeypatch.setattr(graph_h.h, "find_object", find)
        monkeypatch.setattr(graph_h.h, "tree_path", lambda o: (
            "App" if o is made.parent else "App/" + o.get_name()))
        monkeypatch.setattr(review_h, "describe", lambda proj, path, obj, parent_kind=None: {
            "digest": str(hash((obj.xml, obj.textual_declaration.text)))})
        return made
    yield build
    graph_h.HELD.clear()


class TestTheTool:
    def test_an_edit_keeps_the_rest(self, codesys):
        made = codesys()
        out = made.run(target="P", operations=[
            {"op": "bind", "block": "t1", "pin": "PT", "to": "T#9S"}])
        assert out["status"] == "ok", out
        data = out["data"]
        assert data["same_as_sent"] is True and data["done"] == ["Network 1: bind t1.PT to T#9S."]
        new = made.parent.get_children()[-1]
        assert names(made.parent) == ["P"] and new is not made.old
        assert names(new) == ["Meth"]
        # The declaration is the old text, comments and all.
        assert new.textual_declaration.text == DECL
        assert meaning(new.xml)[1] == meaning(made.old.xml)[1]

    def test_dry_run_writes_nothing(self, codesys):
        made = codesys()
        out = made.run(target="P", dry_run=True, operations=[
            {"op": "add_block", "type": "TOF", "instance": "t7", "inputs": {"IN": "xA"}}])["data"]
        assert out["plan"] == ["Add network 3 with TOF t7.", "Declare t7 : TOF."]
        assert "\tt7 : TOF;\n" in out["declaration"] and out["dry_run"] is True
        assert [op for op, _ in made.calls] == ["pou.read_diagram"] and made.parent.imports == 0

    def test_the_fingerprint_of_read_diagram(self, codesys):
        made = codesys()
        ctx = SimpleNamespace(ipc=made)
        read = json.loads(asyncio.run(REGISTRY.get("codesys.pou.read_diagram").handler(
            ctx, {"target": "P"})))["data"]
        ops = [{"op": "set_title", "network": 2, "title": "x"}]
        first = made.run(target="P", operations=ops, fingerprint=read["fingerprint"])
        assert first["status"] == "ok", first
        # Now it is another diagram.
        again = made.run(target="P", operations=ops, fingerprint=read["fingerprint"])
        assert again["error_kind"] == "DiagramChanged" and made.parent.imports == 1

    def test_a_change_between_the_read_and_the_write(self, codesys):
        made = codesys()
        made.between = lambda: made.old.textual_declaration.replace(DECL + "// person")
        out = made.run(target="P", operations=TITLE)
        assert out["error_kind"] == "DiagramChanged" and "Nothing was written" in out["error"]
        assert made.parent.get_children() == [made.old] and made.parent.imports == 0

    def test_another_network_kept_otherwise_is_taken_back(self, codesys):
        made = codesys(native_changed=lambda text: text.replace("ADD", "SUB"))
        out = made.run(target="P", operations=TITLE)
        assert out["error_kind"] == "DiagramNotKept" and out["taken_back"] is True
        assert "Network 2, which no operation names" in out["error"]
        assert "keep_if_different" not in out["error"]
        assert made.parent.get_children() == [made.old] and made.old.get_name() == "P"
        assert names(made.old) == ["Meth"]

    def test_an_export_that_differs_is_taken_back(self, codesys):
        made = codesys(changed=lambda text: text.replace("T#2S", "T#3S"))
        out = made.run(target="P", operations=TITLE)
        assert out["error_kind"] == "DiagramNotKept"
        assert made.parent.get_children() == [made.old]

    def test_a_watcher_of_before(self, codesys):
        made = codesys()
        call = made.call

        async def older(op, args=None, timeout_s=None):
            got = await call(op, args)
            for key in ("native", "digest"):
                got.data.pop(key, None)
            return got
        made.call = older
        assert made.run(target="P", operations=TITLE)["error_kind"] == "WatcherTooOld"

    def test_bad_input_is_one_sentence_about_nothing_written(self, codesys):
        out = codesys().run(target="P", operations=[{"op": "delete_network", "network": 7}])
        assert out["error_kind"] == "ValidationError"
        assert out["error"].count("Nothing was written.") == 1

    def test_it_is_a_tool_that_changes(self):
        """A pause holds it and the review records it: it is not listed as
        read-only."""
        spec = REGISTRY.get("codesys.pou.edit_diagram")
        assert spec.to_mcp_tool().annotations.readOnlyHint is False


class TestTheNameOfWhatIsSetAside:
    """IEC names have no two underscores in a row, and CODESYS refuses a
    rename to one."""

    @pytest.mark.parametrize("name, parked", [("Lad", "Lad_mcp_old"), ("Lad_", "Lad_mcp_old"),
                                              ("a_b", "a_b_mcp_old")])
    def test_the_name(self, name, parked):
        assert graph_h.parked_name(name) == parked and "__" not in graph_h.parked_name(name)

    def test_a_program_that_ends_in_an_underscore(self, codesys, monkeypatch):
        made = codesys(name="Lad_")
        rename = Obj.rename

        def strict(obj, new):
            if "__" in new:
                raise IOError("The name '%s' is not valid for this object" % new)
            rename(obj, new)
        monkeypatch.setattr(Obj, "rename", strict)
        out = made.run(target="Lad_", operations=TITLE)
        assert out["status"] == "ok", out
        assert names(made.parent) == ["Lad_"]


# ---------------------------------------------------------------------------
# What a review found
# ---------------------------------------------------------------------------
AND_TON = plcopen.cfc("P", {
    "blocks": [{"id": "t", "type": "TON", "instance": "t1"}, {"id": "a", "type": "AND"}],
    "wires": [{"from": "xA", "to": "t.IN"}, {"from": "T#1S", "to": "t.PT"},
              {"from": "t.Q", "to": "a.In1"}, {"from": "xB", "to": "a.In2"},
              {"from": "a", "to": "xQ"}]})
IO_TYPE = {"FbX": {"kind": "function_block", "inputs": ["xIn"], "in_outs": ["io"], "outputs": ["q"]}}


def chart_of(made):
    parsed = plcopen.parse(made.xml if hasattr(made, "xml") else made)
    assert parsed.get("chart"), parsed.get("not_represented")
    return parsed["chart"]


def texts(chart):
    """{(from, to)}, with the variables by their text."""
    said = dict((i["id"], i["expression"]) for key in ("inputs", "outputs") for i in chart.get(key) or [])
    said.update((b["id"], b.get("instance") or b["type"]) for b in chart["blocks"])

    def end(text):
        name, dot, pin = text.partition(".")
        return said[name] + dot + pin
    return set((end(w["from"]), end(w["to"])) for w in chart["wires"])


class TestNamesInAChart:
    @pytest.mark.parametrize("value", ["box", "box.Q", "box.xReady", "new_1", "t1.Q", "in_xA"])
    def test_a_variable_on_a_new_block_is_always_the_variable(self, value):
        made = edit(AND_TON, [{"op": "add_block", "type": "TON", "instance": "t9",
                               "inputs": {"IN": value, "PT": "NOT " + value},
                               "outputs": {"ET": "box.PT", "Q": "box.Q"}, "declare": False}])
        wires = texts(chart_of(made))
        assert {(value, "t9.IN"), (value, "t9.PT"), ("t9.ET", "box.PT"), ("t9", "box.Q")} <= wires \
            or {(value, "t9.IN"), (value, "t9.PT"), ("t9.ET", "box.PT"), ("t9.Q", "box.Q")} <= wires
        assert texts(chart_of(AND_TON)) <= wires

    def test_a_block_called_box_is_not_in_the_way(self):
        chart = plcopen.cfc("P", {"blocks": [{"id": "t", "type": "TON", "instance": "box"}],
                                  "wires": [{"from": "xA", "to": "t.IN"}]})
        made = edit(chart, [
            {"op": "add_block", "type": "TON", "instance": "t9", "inputs": {"IN": "xA"}},
            {"op": "add_block", "type": "TON", "instance": "t10", "inputs": {"IN": "xA"}}], declaration="")
        assert sorted(b["instance"] for b in chart_of(made)["blocks"]) == ["box", "t10", "t9"]

    @pytest.mark.parametrize("chart", [
        {"inputs": [{"id": "in_xA", "expression": "xZ"}], "blocks": [{"id": "n", "type": "NOT"}],
         "wires": [{"from": "in_xA", "to": "n.In1"}]},
        {"comments": [{"id": "and1", "text": "x"}]}])
    def test_a_name_that_is_there_is_refused_for_every_kind(self, chart):
        with pytest.raises(DiagramError, match="already has an element called"):
            edit(AND_TON, [{"op": "add", "chart": chart}])


class TestNothingIsLeftHanging:
    @pytest.mark.parametrize("name, element, words", [
        ("sp22_cfc_jump", "label_Past", "jump to Past"), ("sp22_cfc_pages", "src_Run", "reads Run")])
    def test_what_others_lead_to(self, name, element, words):
        with pytest.raises(DiagramError, match=words):
            edit(export(name), [{"op": "remove", "element": element}])

    def test_both_together_may_go(self):
        edit(export("sp22_cfc_jump"), [{"op": "remove", "element": "label_Past"},
                                       {"op": "remove", "element": "jump_Past"}])

    def test_a_pin_that_lost_its_wire_has_no_negation(self):
        made = edit(export("sp22_cfc_pages"), [{"op": "remove", "element": "in_xBlocked"}])
        block = [el for el in body(made.xml) if el.get("typeName") == "AND"][0]
        assert [v.get("negated") for v in block.iter() if v.get("formalParameter") == "In2"] in (
            [None], ["false"])

    def test_an_output_that_feeds_a_box_is_not_called_open(self):
        with pytest.raises(DiagramError, match=r"goes on to AND \(id \d+\)"):
            edit(AND_TON, [{"op": "bind", "block": "t1", "pin": "Q", "to": None}])


class TestInOutPins:
    @pytest.mark.parametrize("to", ["NOT xB", "5", None])
    def test_only_a_variable_goes_on_one(self, to):
        fbd = plcopen.fbd("P", [{"assign": "x", "expr": {
            "block": "FbX", "instance": "f", "inputs": {"io": "a"}, "output": "q"}}])
        with pytest.raises(DiagramError, match="in-out pin"):
            edit(fbd, [{"op": "bind", "block": "f", "pin": "io", "to": to}], interfaces=IO_TYPE)
        with pytest.raises(DiagramError, match="in-out pin"):
            edit(export("sp22_cfc_pages"), [{"op": "bind", "block": "fbTotal", "pin": "nTotal", "to": to}])
        if to is not None:
            for lang in (fbd, AND_TON):
                with pytest.raises(DiagramError, match="in-out pin"):
                    edit(lang, [{"op": "add_block", "type": "FbX", "instance": "f2", "inputs": {"io": to},
                                 "outputs": {"q": "y"}}], interfaces=IO_TYPE)

    def test_another_variable_does(self):
        edit(export("sp22_cfc_pages"), [{"op": "bind", "block": "fbTotal", "pin": "nTotal", "to": "nNew"}])

    def test_connect_does_not_negate_one_or_put_a_value_on_it(self):
        for op in ({"from": "in_nTotal", "negate": True}, {"from": "in_5"}):
            with pytest.raises(DiagramError, match="in-out pin"):
                edit(export("sp22_cfc_pages"), [dict(op, op="connect", to="fbTotal.nTotal")])

    def test_its_variable_is_not_made_a_value(self):
        for to in ("5", "NOT nNew"):
            with pytest.raises(DiagramError, match="in-out pin"):
                edit(export("sp22_cfc_pages"), [{"op": "bind", "element": "in_nTotal", "to": to}])

    def test_its_variable_is_not_removed_from_under_it(self):
        with pytest.raises(DiagramError, match="in-out pin nTotal of fbTotal"):
            edit(export("sp22_cfc_pages"), [{"op": "remove", "element": "in_nTotal"}])


class TestAnOperatorWithEN:
    """CODESYS counts EN as the first input: ADD with EN has In2 and In3."""
    XML = "sp22_fbd_en_operator"

    def bind(self, pin, to="nNew"):
        xml = export(self.XML)
        block = [el for el in body(xml) if local(el) == "block"][0].get("localId")
        return edit(xml, [{"op": "bind", "block": block, "pin": pin, "to": to}])

    def test_the_next_input_is_the_next_number(self):
        made = self.bind("In4")
        block = [el for el in body(made.xml) if local(el) == "block"][0]
        assert [v.get("formalParameter") for v in block.iter() if v.get("formalParameter")][:4] == [
            "EN", "In2", "In3", "In4"]

    def test_there_is_no_first_one(self):
        with pytest.raises(DiagramError, match="no pin 'In1'"):
            self.bind("In1")

    def test_its_result(self):
        made = self.bind("Out2", "nSum")
        block = [el for el in body(made.xml) if local(el) == "block"][0]
        assert "nSum" in "".join(block.itertext())


class TestTitles:
    def test_a_title_may_be_any_word(self):
        made = edit(FBD, [{"op": "set_title", "network": 2, "title": "networktitle"}])
        group = groups(made.xml)[1]
        title = [el for el in group if is_title(el)]
        assert len(title) == 1 and "networktitle" in "".join(
            c.text or "" for c in title[0].iter() if local(c) == "xhtml")


class TestWhatABindDoesNotSay:
    def test_another_field_of_the_bound_network_is_found(self):
        before = diagram_edit.native_view(native("sp22_fbd"))
        done = edit(export("sp22_fbd"), [{"op": "bind", "block": "t1", "pin": "PT", "to": "T#9S"}],
                    native=before)
        number = [k for k in done.kept if k[2]][0][1] - 1

        def after(change):
            view = diagram_edit.native_view(native("sp22_fbd"))
            view["networks"][number] = [change(r) for r in view["networks"][number]]
            return diagram_edit.native_differences(before, view, done)
        assert after(lambda r: r.replace("T#50MS", "T#9S")) == []
        found = after(lambda r: r.replace("STSnippet=", "STSnippet=a := 1;"))
        assert len(found) == 1 and "STSnippet" in found[0] and "than the operations name" in found[0]
        assert "CallType" in after(lambda r: r.replace("CallType=FunctionBlock", "CallType=Other"))[0]

    def test_another_field_of_a_bound_box_in_a_chart_is_found(self):
        xml = export("sp22_cfc")
        box = [b for b in chart_of(xml)["blocks"] if b.get("instance")][0]
        place = (box["x"], box["y"])
        pin = [w["to"].split(".")[1] for w in chart_of(xml)["wires"]
               if w["to"].startswith(box["id"] + ".") and w["from"].startswith("in_")][0]
        before = diagram_edit.native_view(native("sp22_cfc"))
        done = edit(xml, [{"op": "bind", "block": box["id"], "pin": pin, "to": "NOT xNew"}],
                    native=before)
        assert place in done.places and place not in done.removed

        def after(old, new):
            view = diagram_edit.native_view(native("sp22_cfc"))
            view["items"] = [(t.replace(old, new) if p == [place] else t, p) for t, p in view["items"]]
            return diagram_edit.native_differences(before, view, done)
        assert after("Negated=False", "Negated=True") == []
        found = after("IsExtensiblePin=False", "IsExtensiblePin=True")
        assert len(found) == 1 and "IsExtensiblePin" in found[0]

    def test_the_tool_takes_it_back(self, codesys):
        made = codesys(native_changed=lambda text: text.replace("TON", "TOF", 1))
        out = made.run(target="P", operations=[{"op": "bind", "block": "t1", "pin": "PT", "to": "T#9S"}])
        assert out["error_kind"] == "DiagramNotKept" and "than the operations name" in out["error"]
        assert made.parent.get_children() == [made.old]


def test_words_of_the_program_are_not_taken_for_a_refusal(codesys):
    decl = DECL + "// the limit was changed after it was read from the panel\n"
    made = codesys(decl=decl)
    out = made.run(target="P", operations=TITLE)
    assert out["status"] == "ok", out
    assert made.parent.get_children() != [made.old]

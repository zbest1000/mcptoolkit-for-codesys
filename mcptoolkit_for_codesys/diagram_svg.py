"""Diagrams drawn as SVG, from the form the read tools return.

    render(xml)  ->  {"language", "svg", "notes"}

Ladder and function block diagrams are drawn from `rungs` and
`fbd_networks`, a sequential chart from `sequence`, a continuous chart
from `chart` with the places and pages its elements have in CODESYS. That
is the form plcopen.parse gives and the write tools take, so what is drawn
is what a write would send. The wires of a continuous chart are led
around the boxes: wires of one output share their way and part at a dot,
wires of different outputs only cross.

This is a reading aid, not CODESYS's own rendering. A diagram the read
form cannot hold is drawn from its element list instead, and `notes` says
so and why: nothing is left out without a word.

Every text goes through escape(). The picture has no script, no style
sheet and no link, so it can be shown as an image.
"""
from __future__ import annotations

import heapq
import json
from html import escape
from typing import Any, Callable

from . import plcopen

INK = "#1f2328"
DIM = "#57606a"
PAPER = "#ffffff"
SHADE = "#f3f4f6"
BLUE = "#0550ae"
MONO = "Consolas, Menlo, DejaVu Sans Mono, monospace"
SANS = "Segoe UI, Arial, Helvetica, sans-serif"
CHAR = 7.3          # width of one character of the monospace font at 12 px


def tw(text: Any) -> int:
    return int(len(str(text)) * CHAR) + 2


def cut(text: Any, most: int = 48) -> str:
    """One line of at most `most` characters."""
    if not isinstance(text, str):
        text = json.dumps(text, ensure_ascii=False, default=str)
    lines = [ln.strip() for ln in text.replace("\r\n", "\n").split("\n") if ln.strip()]
    one = lines[0] if lines else ""
    if len(lines) > 1:
        one += " ..."
    return one if len(one) <= most else one[:most - 3] + "..."


class Canvas:
    """The parts of one picture. It grows to hold what is drawn."""

    def __init__(self, font: str = MONO, size: int = 12):
        self.parts: list[str] = []
        self.w = 0.0
        self.h = 0.0
        self.font = font
        self.size = size

    def _grow(self, x: float, y: float) -> None:
        self.w, self.h = max(self.w, x), max(self.h, y)

    def line(self, x1: float, y1: float, x2: float, y2: float, width: float = 1.5,
             color: str = INK, dash: str = "") -> None:
        self._grow(max(x1, x2), max(y1, y2))
        self.parts.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" '
                          'stroke-width="%s"%s/>' % (x1, y1, x2, y2, color, width,
                                                     ' stroke-dasharray="%s"' % dash if dash else ""))

    def path(self, points: list[tuple[float, float]], width: float = 1.5, color: str = INK,
             fill: str = "none", close: bool = False, dash: str = "") -> None:
        for x, y in points:
            self._grow(x, y)
        d = "M" + " L".join("%.1f %.1f" % p for p in points) + (" Z" if close else "")
        self.parts.append('<path d="%s" fill="%s" stroke="%s" stroke-width="%s"%s/>'
                          % (d, fill, color, width,
                             ' stroke-dasharray="%s"' % dash if dash else ""))

    def curve(self, d: str, width: float = 1.5) -> None:
        self.parts.append('<path d="%s" fill="none" stroke="%s" stroke-width="%s"/>'
                          % (d, INK, width))

    def rect(self, x: float, y: float, w: float, h: float, fill: str = PAPER,
             stroke: str = INK, width: float = 1.5, rx: float = 0) -> None:
        self._grow(x + w, y + h)
        self.parts.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="%s" '
                          'fill="%s" stroke="%s" stroke-width="%s"/>'
                          % (x, y, w, h, rx, fill, stroke, width))

    def circle(self, cx: float, cy: float, r: float, fill: str = PAPER) -> None:
        self._grow(cx + r, cy + r)
        self.parts.append('<circle cx="%.1f" cy="%.1f" r="%s" fill="%s" stroke="%s" '
                          'stroke-width="%s"/>' % (cx, cy, r, fill, INK,
                                                   "1.5" if fill != INK else "0"))

    def text(self, x: float, y: float, text: Any, anchor: str = "start", color: str = INK,
             bold: bool = False, size: int | None = None) -> None:
        text = str(text)
        size = size or self.size
        wide = len(text) * CHAR * size / 12.0
        self._grow(x + (wide if anchor == "start" else wide / 2 if anchor == "middle" else 0),
                   y + 4)
        self.parts.append('<text x="%.1f" y="%.1f" text-anchor="%s" fill="%s" font-size="%d"%s>'
                          '%s</text>' % (x, y, anchor, color, size,
                                         ' font-weight="bold"' if bold else "", escape(text)))

    def done(self, label: str) -> str:
        w, h = int(self.w) + 16, int(self.h) + 16
        return ('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
                'viewBox="0 0 %d %d" role="img" aria-label="%s" font-family="%s" '
                'font-size="%d"><rect x="0" y="0" width="%d" height="%d" fill="%s"/>%s</svg>'
                % (w, h, w, h, escape(label, quote=True), escape(self.font, quote=True),
                   self.size, w, h, PAPER, "".join(self.parts)))


class Box:
    """Something that has a size and can be drawn at a place."""

    def __init__(self, w: float, h: float, draw: Callable[[Canvas, float, float], None],
                 out: float = 0.0):
        self.w, self.h, self.draw, self.out = w, h, draw, out


def _header(c: Canvas, y: float, word: str, n: int, net: dict[str, Any]) -> float:
    """The line above a rung or network: its number, title, comment, label."""
    c.text(12, y + 14, "%s %d" % (word, n), color=DIM, bold=True)
    x = 12 + tw("%s %d" % (word, n)) + 10
    if isinstance(net.get("title"), str) and net["title"]:
        c.text(x, y + 14, cut(net["title"], 80), bold=True)
    y += 20
    if isinstance(net.get("comment"), str) and net["comment"]:
        for line in net["comment"].replace("\r\n", "\n").split("\n")[:4]:
            c.text(12, y + 13, cut(line, 110), color=DIM)
            y += 16
    if net.get("label"):
        c.text(12, y + 13, "%s:" % net["label"], color=BLUE, bold=True)
        y += 16
    return y + 4


def _not(value: str) -> tuple[bool, str]:
    text = value.strip()
    if text[:4].upper() == "NOT " and " " not in text[4:].strip():
        return True, text[4:].strip()
    return False, text


# --- ladder ------------------------------------------------------------------

RAIL = 30           # the wire of a rung runs this far under the top of a row
ROW = 46


def _ld_contact(name: str, negated: bool, edge: str | None) -> Box:
    w = max(56, tw(name) + 14)

    def draw(c: Canvas, x: float, y: float) -> None:
        ly, cx = y + RAIL, x + w / 2
        c.text(cx, y + 14, name, anchor="middle")
        c.line(x, ly, cx - 7, ly)
        c.line(cx + 7, ly, x + w, ly)
        c.line(cx - 7, ly - 9, cx - 7, ly + 9)
        c.line(cx + 7, ly - 9, cx + 7, ly + 9)
        if negated:
            c.line(cx - 5, ly + 7, cx + 5, ly - 7)
        if edge:
            c.text(cx, ly + 4, "P" if edge == "rising" else "N", anchor="middle", size=10)
    return Box(w, ROW, draw)


def _ld_wire(w: float = 24) -> Box:
    return Box(w, ROW, lambda c, x, y: c.line(x, y + RAIL, x + w, y + RAIL))


def _ld_unknown(node: Any) -> Box:
    text = cut(node, 40)
    w = tw(text) + 20

    def draw(c: Canvas, x: float, y: float) -> None:
        c.rect(x + 2, y + RAIL - 11, w - 4, 22, fill=SHADE)
        c.text(x + w / 2, y + RAIL + 4, text, anchor="middle")
    return Box(w, ROW, draw)


def _ld_block(node: dict[str, Any]) -> Box:
    kind, inst = str(node.get("block")), node.get("instance")
    ins = node.get("inputs") if isinstance(node.get("inputs"), dict) else {}
    outs = node.get("outputs") if isinstance(node.get("outputs"), dict) else {}
    rows = max(len(ins), len(outs)) + 1
    left = max([tw(cut(v, 30)) for v in ins.values()] or [0]) + (14 if ins else 8)
    right = max([tw(cut(v, 30)) for v in outs.values()] or [0]) + (14 if outs else 8)
    inner = max(tw(kind) + 12, max([tw(k) for k in ins] or [0]) + max([tw(k) for k in outs] or [0]) + 24)
    w = left + inner + right
    h = 16 + 14 + rows * 18 + 6

    def draw(c: Canvas, x: float, y: float) -> None:
        ly, bx = y + RAIL, x + left
        if inst:
            c.text(bx + inner / 2, y + 12, inst, anchor="middle", color=BLUE)
        c.rect(bx, y + 16, inner, h - 18, fill=SHADE)
        c.text(bx + inner / 2, ly + 4, kind, anchor="middle", bold=True)
        c.line(x, ly, bx, ly)
        c.line(bx + inner, ly, x + w, ly)
        for i, (pin, value) in enumerate(ins.items()):
            py = ly + 18 * (i + 1)
            c.text(bx + 4, py + 4, pin, size=11)
            c.line(bx - 8, py, bx, py)
            c.text(bx - 11, py + 4, cut(value, 30), anchor="end")
        for i, (pin, value) in enumerate(outs.items()):
            py = ly + 18 * (i + 1)
            c.text(bx + inner - 4, py + 4, pin, anchor="end", size=11)
            c.line(bx + inner, py, bx + inner + 8, py)
            c.text(bx + inner + 11, py + 4, cut(value, 30))
    return Box(w, max(ROW, h), draw)


def _ld(node: Any) -> Box:
    if node is None:
        return _ld_wire()
    if isinstance(node, str):
        negated, name = _not(node)
        return _ld_contact(name, negated, None)
    if not isinstance(node, dict):
        return _ld_unknown(node)
    if "contact" in node:
        negated, name = _not(str(node["contact"]))
        return _ld_contact(name, negated or bool(node.get("negated")), node.get("edge"))
    if "block" in node:
        return _ld_block(node)
    if isinstance(node.get("and"), list):
        parts = [_ld(n) for n in node["and"]] or [_ld_wire()]

        def draw_and(c: Canvas, x: float, y: float) -> None:
            for part in parts:
                part.draw(c, x, y)
                x += part.w
        return Box(sum(p.w for p in parts), max(p.h for p in parts), draw_and)
    if isinstance(node.get("or"), list):
        parts = [_ld(n) for n in node["or"]] or [_ld_wire()]
        inner = max(p.w for p in parts)

        def draw_or(c: Canvas, x: float, y: float) -> None:
            top = y
            for part in parts:
                part.draw(c, x + 12, y)
                c.line(x + 12 + part.w, y + RAIL, x + 12 + inner, y + RAIL)
                last = y
                y += part.h
            c.line(x, top + RAIL, x + 12, top + RAIL)
            c.line(x + 12 + inner, top + RAIL, x + 24 + inner, top + RAIL)
            c.line(x + 12, top + RAIL, x + 12, last + RAIL)
            c.line(x + 12 + inner, top + RAIL, x + 12 + inner, last + RAIL)
        return Box(inner + 24, sum(p.h for p in parts), draw_or)
    return _ld_unknown(node)


def _ld_ends(rung: dict[str, Any]) -> list[tuple[str, str, str]]:
    """What a rung ends in: (symbol, name, letter)."""
    ends = []
    for coil in rung.get("coils") or []:
        if isinstance(coil, str):
            ends.append(("coil", coil, ""))
        elif isinstance(coil, dict):
            letter = {"set": "S", "reset": "R", "negated": "/"}.get(str(coil.get("kind")), "")
            ends.append(("coil", str(coil.get("coil")), letter))
        else:
            ends.append(("coil", cut(coil, 30), "?"))
    if rung.get("jump"):
        ends.append(("jump", str(rung["jump"]), ""))
    if rung.get("return"):
        ends.append(("return", "RETURN", ""))
    return ends


def ladder(rungs: list[Any]) -> str:
    c = Canvas()
    rows = []
    for rung in rungs:
        rung = rung if isinstance(rung, dict) else {"logic": rung}
        logic = _ld(rung.get("logic")) if rung.get("logic") is not None else _ld_wire(60)
        ends = _ld_ends(rung)
        rows.append((rung, logic, ends, max([tw(e[1]) for e in ends] or [0]) + 30))
    left = 24
    right = left + max([logic.w + 30 + wide for _r, logic, _e, wide in rows] or [200])
    y = 8.0
    for n, (rung, logic, ends, _wide) in enumerate(rows, 1):
        y = _header(c, y, "Rung", n, rung)
        logic.draw(c, left, y)
        high = max(logic.h, ROW * max(1, len(ends)))
        c.line(left, y + 6, left, y + high - 2, width=3)
        c.line(right, y + 6, right, y + high - 2, width=3)
        start = left + logic.w
        if not ends:
            c.line(start, y + RAIL, right, y + RAIL)
        for i, (symbol, name, letter) in enumerate(ends):
            ly = y + RAIL + ROW * i
            if i:
                c.line(start + 12, y + RAIL, start + 12, ly)
            if symbol == "coil":
                cx = right - 30
                c.line(start + (12 if i else 0), ly, cx - 9, ly)
                c.line(cx + 9, ly, right, ly)
                c.curve("M%.1f %.1f Q%.1f %.1f %.1f %.1f" % (cx - 5, ly - 9, cx - 13, ly, cx - 5, ly + 9))
                c.curve("M%.1f %.1f Q%.1f %.1f %.1f %.1f" % (cx + 5, ly - 9, cx + 13, ly, cx + 5, ly + 9))
                if letter:
                    c.text(cx, ly + 4, letter, anchor="middle", size=10)
                c.text(cx, ly - 14, name, anchor="middle")
            else:
                end = right - tw(name) - 26
                c.line(start + (12 if i else 0), ly, end, ly)
                c.path([(end, ly - 6), (end + 10, ly), (end, ly + 6)], fill=INK, close=True)
                c.text(end + 16, ly + 4, name, color=BLUE, bold=True)
        y += high + 14
    if not rows:
        c.text(12, 24, "The diagram has no rungs.", color=DIM)
    return c.done("Ladder diagram")


# --- function block diagram --------------------------------------------------

def _fbd_text(text: str) -> Box:
    w = tw(text) + 10
    return Box(w, 22, lambda c, x, y: c.text(x + w - 6, y + 15, text, anchor="end"), out=11)


def _fbd(node: Any, used: bool = True) -> Box:
    """`used` is False for the last block of a network whose result goes
    nowhere: no wire is drawn from it."""
    if isinstance(node, str):
        return _fbd_text(node)
    if not isinstance(node, dict):
        return _fbd_text(cut(node, 40))
    if "not" in node:
        inner = _fbd(node["not"])

        def draw_not(c: Canvas, x: float, y: float) -> None:
            inner.draw(c, x, y)
            c.circle(x + inner.w + 5, y + inner.out, 4)
        return Box(inner.w + 10, inner.h, draw_not, out=inner.out)
    if "edge" in node:
        inner = _fbd(node.get("of"))
        letter = "P" if node.get("edge") == "rising" else "N"

        def draw_edge(c: Canvas, x: float, y: float) -> None:
            inner.draw(c, x, y)
            c.rect(x + inner.w, y + inner.out - 8, 16, 16, fill=SHADE)
            c.text(x + inner.w + 8, y + inner.out + 4, letter, anchor="middle", size=10)
        return Box(inner.w + 16, inner.h, draw_edge, out=inner.out)
    if "block" not in node:
        return _fbd_text(cut(node, 40))
    kind, inst = str(node["block"]), node.get("instance")
    given = node.get("inputs")
    if isinstance(given, dict):
        ins = [(str(k), _fbd(v)) for k, v in given.items()]
    elif isinstance(given, list):
        ins = [("", _fbd(v)) for v in given]
    else:
        ins = []
    more = node.get("outputs") if isinstance(node.get("outputs"), dict) else {}
    out_pins = [str(node.get("output") or "")]
    out_pins += [str(k) for k in more]
    out_pins += [str(p) for p in node.get("pins") or [] if str(p) not in out_pins]
    rows = max(len(ins), len(out_pins), 1)
    inner = max(tw(kind) + 12,
                max([tw(k) for k, _b in ins] or [0]) + max(tw(p) for p in out_pins) + 22)
    feed = max([b.w for _k, b in ins] or [0])
    lane = 10 + 6 * len(ins)
    tail = max([tw(cut(v, 30)) for v in more.values()] or [0]) + (16 if more else 0)
    top = 16 if inst else 2
    box_h = 20 + rows * 18
    stack = sum(b.h for _k, b in ins) + 4 * max(0, len(ins) - 1)
    h = max(stack, top + box_h + 2)
    w = feed + lane + inner + tail

    def draw(c: Canvas, x: float, y: float) -> None:
        bx = x + feed + lane
        if inst:
            c.text(bx + inner / 2, y + 12, inst, anchor="middle", color=BLUE)
        c.rect(bx, y + top, inner, box_h, fill=SHADE)
        c.text(bx + inner / 2, y + top + 14, kind, anchor="middle", bold=True)
        at = y
        for i, (pin, child) in enumerate(ins):
            py = y + top + 29 + 18 * i
            child.draw(c, x + feed - child.w, at)
            turn = x + feed + 6 + 6 * (i if at + child.out >= py else len(ins) - 1 - i)
            c.path([(x + feed, at + child.out), (turn, at + child.out), (turn, py), (bx, py)])
            if pin:
                c.text(bx + 4, py + 4, pin, size=11)
            at += child.h + 4
        if tail and used:
            # The result leaves past the names of the other outputs.
            c.line(bx + inner, y + top + 29, x + w, y + top + 29)
        for i, pin in enumerate(out_pins):
            py = y + top + 29 + 18 * i
            if pin:
                c.text(bx + inner - 4, py + 4, pin, anchor="end", size=11)
            if i and pin in more:
                c.line(bx + inner, py, bx + inner + 10, py)
                c.text(bx + inner + 13, py + 4, cut(more[pin], 30))
    return Box(w, h, draw, out=top + 29)


def fbd(networks: list[Any]) -> str:
    c = Canvas()
    y = 8.0
    for n, net in enumerate(networks, 1):
        net = net if isinstance(net, dict) else {"expr": net}
        y = _header(c, y, "Network", n, net)
        ends = bool(net.get("assign") or net.get("jump") or net.get("return"))
        expr = _fbd(net["expr"], ends) if net.get("expr") is not None else _fbd_text("")
        # A block that ends in its own extra outputs has them drawn already.
        x = 24.0
        expr.draw(c, x, y)
        ox, oy = x + expr.w, y + expr.out
        targets = net.get("assign")
        targets = [targets] if isinstance(targets, str) else list(targets or [])
        store = {"set": "S", "reset": "R"}.get(str(net.get("store")), "")
        high = expr.h
        for i, target in enumerate(targets):
            ty = oy + 22 * i
            c.path([(ox, oy), (ox + 14, oy), (ox + 14, ty), (ox + 30, ty)])
            tx = ox + 30
            if store:
                c.rect(tx, ty - 8, 16, 16, fill=SHADE)
                c.text(tx + 8, ty + 4, store, anchor="middle", size=10)
                tx += 16
            c.rect(tx, ty - 10, tw(str(target)) + 12, 20)
            c.text(tx + 6, ty + 4, str(target))
            high = max(high, expr.out + 22 * i + 12)
        row = len(targets)
        for word in ([str(net["jump"])] if net.get("jump") else []) + (
                ["RETURN"] if net.get("return") else []):
            ty = oy + 22 * row
            c.path([(ox, oy), (ox + 14, oy), (ox + 14, ty), (ox + 30, ty)])
            c.path([(ox + 30, ty - 6), (ox + 40, ty), (ox + 30, ty + 6)], fill=INK, close=True)
            c.text(ox + 46, ty + 4, word, color=BLUE, bold=True)
            high = max(high, expr.out + 22 * row + 12)
            row += 1
        y += high + 16
    if not networks:
        c.text(12, 24, "The diagram has no networks.", color=DIM)
    return c.done("Function block diagram")


# --- sequential function chart -----------------------------------------------

AXIS = 70           # the line of a sequence runs this far right of its left edge
STEP_W, STEP_H = 120, 34


def _sfc_rows(item: dict[str, Any]) -> list[tuple[str, str, str]]:
    """What stands beside a step: (qualifier, name, the rest)."""
    rows = []
    for key in ("entry", "exit"):
        value = item.get(key)
        if value is None:
            continue
        if isinstance(value, dict):
            rows.append((key, str(value.get("name") or ""), cut(value.get("code") or "", 44)))
        else:
            rows.append((key, "", cut(value, 44)))
    for action in item.get("actions") or []:
        if not isinstance(action, dict):
            rows.append(("?", cut(action, 30), ""))
            continue
        rest = cut(action.get("code") or "", 44)
        if action.get("time"):
            rest = "%s  %s" % (action["time"], rest)
        rows.append((str(action.get("qualifier") or "N"), str(action.get("name") or ""), rest))
    for key in ("min", "max"):
        if item.get(key):
            rows.append((key, "", str(item[key])))
    return rows


def _sfc_step(item: dict[str, Any], initial: bool) -> Box:
    name, rows = str(item.get("step")), _sfc_rows(item)
    q = max([tw(r[0]) for r in rows] or [0]) + 10
    nm = max([tw(r[1]) for r in rows] or [0]) + 10
    rest = max([tw(r[2]) for r in rows] or [0]) + 10
    step_w = max(STEP_W, tw(name) + 20)
    table = q + nm + rest
    high = max(STEP_H, 18 * len(rows))
    w = AXIS + step_w / 2 + (18 + table if rows else 0)

    def draw(c: Canvas, x: float, y: float) -> None:
        ax = x + AXIS
        c.rect(ax - step_w / 2, y, step_w, STEP_H, fill=SHADE)
        if initial:
            c.rect(ax - step_w / 2 + 3, y + 3, step_w - 6, STEP_H - 6, fill="none", width=1)
        c.text(ax, y + STEP_H / 2 + 4, name, anchor="middle", bold=True)
        c.line(ax, y + STEP_H, ax, y + high + 12)
        if rows:
            tx = ax + step_w / 2 + 18
            c.line(ax + step_w / 2, y + 9, tx, y + 9)
            for i, (qualifier, action, text) in enumerate(rows):
                ry = y + 18 * i
                c.rect(tx, ry, q, 18)
                c.rect(tx + q, ry, nm, 18)
                c.rect(tx + q + nm, ry, rest, 18)
                c.text(tx + 5, ry + 13, qualifier, color=BLUE)
                c.text(tx + q + 5, ry + 13, action)
                c.text(tx + q + nm + 5, ry + 13, text, color=DIM)
    return Box(w, high + 12, draw)


def _sfc_transition(item: dict[str, Any]) -> Box:
    text = cut(item.get("transition"), 60)

    def draw(c: Canvas, x: float, y: float) -> None:
        ax = x + AXIS
        c.line(ax, y, ax, y + 30)
        c.line(ax - 16, y + 15, ax + 16, y + 15, width=3)
        c.text(ax + 24, y + 19, text)
    return Box(AXIS + 24 + tw(text), 30, draw)


def _sfc_jump(item: dict[str, Any]) -> Box:
    name = str(item.get("jump"))

    def draw(c: Canvas, x: float, y: float) -> None:
        ax = x + AXIS
        c.line(ax, y, ax, y + 12)
        c.path([(ax - 6, y + 12), (ax + 6, y + 12), (ax, y + 22)], fill=INK, close=True)
        c.text(ax + 14, y + 20, name, color=BLUE, bold=True)
    return Box(AXIS + 14 + tw(name), 30, draw)


def _ends_in_jump(sequence: list[Any]) -> bool:
    return bool(sequence) and isinstance(sequence[-1], dict) and "jump" in sequence[-1]


def _sfc_branch(item: dict[str, Any], initial: set) -> Box:
    double = "parallel" in item
    paths = item.get("parallel") if double else item.get("alternative")
    paths = [p if isinstance(p, list) else [p] for p in paths or []]
    boxes = [_sfc_seq(p, initial) for p in paths] or [_sfc_seq([], initial)]
    joins = [not _ends_in_jump(p) for p in paths] or [True]
    gap = 28
    inner = max(b.h for b in boxes)
    w = sum(b.w for b in boxes) + gap * (len(boxes) - 1)

    def bar(c: Canvas, x1: float, x2: float, y: float) -> None:
        if double:
            c.line(x1 - 10, y - 2, x2 + 10, y - 2)
            c.line(x1 - 10, y + 2, x2 + 10, y + 2)
        else:
            c.line(x1, y, x2, y)

    def draw(c: Canvas, x: float, y: float) -> None:
        axes, at = [], x
        for box in boxes:
            axes.append(at + AXIS)
            at += box.w + gap
        c.line(axes[0], y, axes[0], y + 8)
        bar(c, axes[0], axes[-1], y + 8)
        for box, ax, joined in zip(boxes, axes, joins):
            c.line(ax, y + 8, ax, y + 14)
            box.draw(c, ax - AXIS, y + 14)
            if joined:
                c.line(ax, y + 14 + box.h, ax, y + 14 + inner + 6)
        closing = [ax for ax, joined in zip(axes, joins) if joined]
        if closing:
            bar(c, min(closing[0], axes[0]), closing[-1], y + 14 + inner + 6)
            c.line(axes[0], y + 14 + inner + 6, axes[0], y + inner + 28)
    return Box(w, inner + 28, draw)


def _sfc_seq(sequence: list[Any], initial: set) -> Box:
    boxes = []
    for item in sequence:
        if not isinstance(item, dict):
            boxes.append(_sfc_transition({"transition": cut(item, 40)}))
        elif "step" in item:
            boxes.append(_sfc_step(item, id(item) in initial))
        elif "transition" in item:
            boxes.append(_sfc_transition(item))
        elif "jump" in item:
            boxes.append(_sfc_jump(item))
        elif "parallel" in item or "alternative" in item:
            boxes.append(_sfc_branch(item, initial))
        else:
            boxes.append(_sfc_transition({"transition": cut(item, 40)}))

    def draw(c: Canvas, x: float, y: float) -> None:
        for box in boxes:
            box.draw(c, x, y)
            y += box.h
    return Box(max([b.w for b in boxes] or [AXIS]), sum(b.h for b in boxes), draw)


def _sfc_steps(sequence: list[Any]) -> list[dict[str, Any]]:
    out = []
    for item in sequence:
        if isinstance(item, dict) and "step" in item:
            out.append(item)
        elif isinstance(item, dict):
            for path in item.get("parallel") or item.get("alternative") or []:
                out.extend(_sfc_steps(path if isinstance(path, list) else [path]))
    return out


def sfc(sequence: list[Any]) -> str:
    c = Canvas()
    steps = _sfc_steps(sequence)
    marked = [s for s in steps if s.get("initial")] or steps[:1]
    box = _sfc_seq(sequence, set(id(s) for s in marked))
    box.draw(c, 12, 12)
    if not sequence:
        c.text(12, 24, "The chart has no steps.", color=DIM)
    return c.done("Sequential function chart")


# --- continuous function chart -----------------------------------------------

UNIT = 16           # pixels in a grid unit, as in the editor at 100 %


def _cfc_ends(chart: dict[str, Any]) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """The pins the wires name at each element: (into, out of)."""
    into: dict[str, list[str]] = {}
    outof: dict[str, list[str]] = {}
    for wire in chart.get("wires") or []:
        if not isinstance(wire, dict):
            continue
        for key, table in (("to", into), ("from", outof)):
            ident, _dot, pin = str(wire.get(key) or "").partition(".")
            pins = table.setdefault(ident, [])
            if pin not in pins:
                pins.append(pin)
    return into, outof


def _names(value: Any) -> list[str]:
    if isinstance(value, dict):
        return [str(k) for k in value]
    return [str(v) for v in value] if isinstance(value, list) else []


ROUTE_BUDGET = 600000       # steps of the search for all wires of one chart
ROUTE_ONE = 25000           # and for one wire, so one that is shut in cannot use them up
_TURNS = ((1, 0), (0, 1), (-1, 0), (0, -1))


def _route(sources: list[tuple[int, int]], goal: tuple[int, int], net: str, blocked: set,
           beside: set, edges: dict, cells: dict, kept: dict,
           bounds: tuple[int, int, int, int], budget: list[int],
           fresh: bool) -> list[tuple[int, int]] | None:
    """The cheapest way on the grid from one of `sources` to `goal`, which
    is entered from the left. None when there is none within the budget.

    A step costs 1 and a corner 3 more. A box is never entered. Running
    along the wire of another output is never done either, and crossing
    one costs 4. `fresh` is the first wire of an output: it leaves its pin
    to the right. `kept` are the cells before the pins, each for the wires
    of its own pin: another wire only crosses them, up or down.
    """
    x_lo, y_lo, x_hi, y_hi = bounds
    best: dict[tuple, float] = {}
    came: dict[tuple, tuple | None] = {}
    heap: list[tuple] = []
    for at in sources:
        state = (at[0], at[1], 0 if fresh else -1)
        best[state] = 0.0
        came[state] = None
        heapq.heappush(heap, (abs(at[0] - goal[0]) + abs(at[1] - goal[1]), 0.0, state))
    mine = ROUTE_ONE
    while heap:
        _f, cost, state = heapq.heappop(heap)
        if cost > best.get(state, 1e18):
            continue
        x, y, d = state
        if (x, y) == goal and d in (0, -1):
            way = []
            at: tuple | None = state
            while at is not None:
                way.append((at[0], at[1]))
                at = came[at]
            return way[::-1]
        budget[0] -= 1
        mine -= 1
        if budget[0] <= 0 or mine <= 0:
            return None
        others_here = bool(cells.get((x, y), set()) - {net}) or (
            (x, y) in kept and net not in kept[(x, y)])
        for nd, (dx, dy) in enumerate(_TURNS):
            if d >= 0 and (nd - d) % 4 == 2:
                continue
            nx, ny = x + dx, y + dy
            if not (x_lo <= nx <= x_hi and y_lo <= ny <= y_hi) or (nx, ny) in blocked:
                continue
            if dx and (nx, ny) in kept and net not in kept[(nx, ny)]:
                continue
            owner = edges.get((min((x, y), (nx, ny)), max((x, y), (nx, ny))))
            if owner is not None and owner != net:
                continue
            step = 1.0
            if d != nd:
                # A corner, or the place a wire parts from its own. Not in
                # a cell another output runs through: that would read as
                # a connection.
                if others_here:
                    continue
                step += 3.0 if d >= 0 else 1.0
            if dy and ((x, y) in beside or (nx, ny) in beside):
                step += 40.0
            if cells.get((nx, ny), set()) - {net}:
                step += 4.0
            if (nx, ny) == goal and nd != 0:
                continue
            new = (nx, ny, nd)
            total = cost + step
            if total < best.get(new, 1e18):
                best[new] = total
                came[new] = state
                heapq.heappush(heap, (total + abs(nx - goal[0]) + abs(ny - goal[1]), total, new))
    return None


def cfc(chart: dict[str, Any], notes: list[str] | None = None) -> str:
    c = Canvas(font=SANS, size=11)
    into, outof = _cfc_ends(chart)
    pages = [p for p in chart.get("pages") or [] if isinstance(p, dict)]
    nodes: dict[str, dict[str, Any]] = {}
    auto = [0]

    def add(kind: str, item: Any) -> None:
        if not isinstance(item, dict):
            return
        ident = str(item.get("id") or "%s%d" % (kind, len(nodes)))
        node = {"kind": kind, "item": item, "id": ident, "ins": [], "outs": [], "first": 0}
        if kind == "block":
            ins = _names(item.get("inputs")) or [p for p in into.get(ident, []) if p]
            for pin in into.get(ident, []):
                if pin and pin not in ins and pin not in _names(item.get("in_outs")) \
                        and pin != "EN":
                    ins.append(pin)
            if item.get("en"):
                ins = ["EN"] + [p for p in ins if p != "EN"]
            ins += [p for p in _names(item.get("in_outs")) if p not in ins]
            outs = _names(item.get("outputs"))
            for pin in outof.get(ident, []):
                if pin not in outs and pin not in ("", "ENO"):
                    outs.append(pin)
            if "" in outof.get(ident, []) or not outs:
                outs = [""] + outs
            if item.get("en"):
                outs = ["ENO"] + outs
            node.update(ins=ins, outs=outs, first=2 if item.get("instance") else 1)
            widest = max([plcopen._px(p) for p in ins] or [0]) + max([plcopen._px(p) for p in outs] or [0])
            inner = max(plcopen._px(str(item.get("type") or "")),
                        plcopen._px(str(item.get("instance") or "")), widest + 16)
            node["w"] = max(4, plcopen._units(inner + 24))
            node["h"] = node["first"] + max(len(ins), len(outs), 1)
            node["text"] = str(item.get("type") or "")
        elif kind == "comment":
            lines = str(item.get("text") or "").split("\n")
            node["w"] = max(6, plcopen._units(max(plcopen._px(ln) for ln in lines)) + 2)
            node["h"] = len(lines) + 1
            node["text"] = str(item.get("text") or "")
        else:
            text = {"return": "RETURN", "label": "%s:" % item.get("label"),
                    "jump": str(item.get("label") or ""),
                    "mark": str(item.get("name") or "")}.get(kind, str(item.get("expression") or ""))
            node["w"], node["h"], node["text"] = plcopen._units(plcopen._px(text) + 37), 1, text
        if not isinstance(item.get("x"), int) or not isinstance(item.get("y"), int):
            # No place given: one under the other, so nothing is hidden.
            node["x"], node["y"] = 2, auto[0]
            auto[0] += node["h"] + 1
        else:
            node["x"], node["y"] = item["x"], item["y"]
        page = item.get("page") if isinstance(item.get("page"), int) else 1
        node["page"] = min(max(page, 1), max(len(pages), 1))
        nodes[ident] = node

    for key, kind in (("blocks", "block"), ("inputs", "input"), ("outputs", "output"),
                      ("marks", "mark"), ("jumps", "jump"), ("labels", "label"),
                      ("returns", "return"), ("comments", "comment")):
        for item in chart.get(key) or []:
            add(kind, item)

    # Where each page starts on the sheet.
    tops, y = [], 8.0
    for n, page in enumerate(pages or [None], 1):
        mine = [v for v in nodes.values() if v["page"] == n]
        wide = max([v["x"] + v["w"] for v in mine] or [10]) + 2
        high = max([v["y"] + v["h"] for v in mine] or [4]) + 2
        if page is not None:
            title = "Page %d" % n + (": %s" % page["name"] if page.get("name") else "")
            c.text(12, y + 14, title, color=DIM, bold=True, size=12)
            y += 22
            wide = max(wide, int(page.get("width") or 0))
            margin = int(page.get("margin") or 0)
            c.rect(12, y, wide * UNIT, high * UNIT, fill=PAPER, stroke="#d0d7de", width=1)
            if margin and wide > 2 * margin:
                c.line(12 + margin * UNIT, y, 12 + margin * UNIT, y + high * UNIT,
                       width=1, color="#d0d7de", dash="4 4")
                c.line(12 + (wide - margin) * UNIT, y, 12 + (wide - margin) * UNIT,
                       y + high * UNIT, width=1, color="#d0d7de", dash="4 4")
        tops.append(y)
        y += high * UNIT + 18

    def place(node: dict[str, Any]) -> tuple[float, float]:
        return 12 + node["x"] * UNIT, tops[node["page"] - 1] + node["y"] * UNIT

    def pin_at(ident: str, pin: str, side: str) -> tuple[float, float] | None:
        node = nodes.get(ident)
        if node is None:
            return None
        x, y = place(node)
        row = 0
        if node["kind"] == "block":
            names = node["outs"] if side == "out" else node["ins"]
            row = node["first"] + (names.index(pin) if pin in names else 0)
        return (x + node["w"] * UNIT if side == "out" else x), y + row * UNIT + UNIT / 2

    # The wires, each led around the boxes on a grid of half units. Wires
    # of one output share their way and part at a dot. Wires of different
    # outputs never run along each other: where they meet they cross, with
    # no dot.
    HALF = UNIT // 2
    wanted = []
    for wire in chart.get("wires") or []:
        if not isinstance(wire, dict):
            continue
        a, _d, apin = str(wire.get("from") or "").partition(".")
        b, _d, bpin = str(wire.get("to") or "").partition(".")
        start, end = pin_at(a, apin, "out"), pin_at(b, bpin, "in")
        if start is None or end is None:
            continue
        wanted.append((wire, a, apin, b, start, end))
    by_page: dict[int, list[tuple]] = {}
    plain = []
    for one in wanted:
        _wire, a, _apin, b, _start, _end = one
        if nodes[a]["page"] == nodes[b]["page"]:
            by_page.setdefault(nodes[a]["page"], []).append(one)
        else:
            plain.append(one)
    budget = [ROUTE_BUDGET]
    for page_no, wires_here in sorted(by_page.items()):
        mine = [v for v in nodes.values() if v["page"] == page_no]
        top = tops[page_no - 1]
        # Cells a wire may not enter: every box with its border.
        blocked: set[tuple[int, int]] = set()
        beside: set[tuple[int, int]] = set()
        for v in mine:
            x0, y0 = 2 * v["x"], 2 * v["y"]
            x1, y1 = x0 + 2 * v["w"], y0 + 2 * v["h"]
            for gx in range(x0, x1 + 1):
                for gy in range(y0, y1 + 1):
                    blocked.add((gx, gy))
            for gy in range(y0, y1 + 1):
                # Beside a box a wire runs level, into or out of a pin.
                beside.add((x0 - 1, gy))
                beside.add((x1 + 1, gy))
        beside -= blocked
        low = min([0] + [2 * v["x"] - 2 for v in mine]), min([0] + [2 * v["y"] - 2 for v in mine])
        high_x = max([2 * (v["x"] + v["w"]) for v in mine] or [20]) + 4
        high_y = max([2 * (v["y"] + v["h"]) for v in mine] or [8]) + 4
        if pages:
            high_x = max(high_x, 2 * int(pages[page_no - 1].get("width") or 0))
        bounds = (low[0], low[1], high_x, high_y)

        def cell(point: tuple[float, float], top: float = top) -> tuple[int, int]:
            return int(round((point[0] - 12) / HALF)), int(round((point[1] - top) / HALF))

        def spot(at: tuple[int, int], top: float = top) -> tuple[float, float]:
            return 12 + at[0] * HALF, top + at[1] * HALF

        # The two cells before a pin are kept for the wire of that pin.
        # Another wire may cross them up or down, and do nothing else there.
        kept: dict[tuple[int, int], set] = {}
        for _wire, a, apin, _b, start, end in wires_here:
            s, e = cell(start), cell(end)
            for at in ((s[0] + 1, s[1]), (s[0] + 2, s[1]), (e[0] - 1, e[1]), (e[0] - 2, e[1])):
                kept.setdefault(at, set()).add("%s.%s" % (a, apin))
        edges: dict[tuple, str] = {}          # a piece of wire between two cells -> its output
        cells: dict[tuple[int, int], set] = {}  # a cell -> the outputs with a wire in it
        trees: dict[str, set] = {}             # an output -> the cells of its wires
        links: dict[str, set] = {}             # an output -> its pieces of wire
        # Short wires first: they take the straight ways.
        wires_here.sort(key=lambda o: abs(o[4][0] - o[5][0]) + abs(o[4][1] - o[5][1]))
        for one in wires_here:
            wire, a, apin, _b, start, end = one
            net = "%s.%s" % (a, apin)
            s, e = cell(start), cell(end)
            first, last = (s[0] + 1, s[1]), (e[0] - 1, e[1])
            way = None
            if first not in blocked and last not in blocked:
                way = _route(sorted(trees[net] - blocked) if net in trees else [first], last,
                             net, blocked, beside, edges, cells, kept, bounds, budget,
                             fresh=net not in trees)
            if way is None:
                plain.append(one)
                continue
            full = ([s] if net not in trees else []) + way + [e]
            for p, q in zip(full, full[1:]):
                edges[(min(p, q), max(p, q))] = net
                links.setdefault(net, set()).add((min(p, q), max(p, q)))
            for p in full:
                cells.setdefault(p, set()).add(net)
                trees.setdefault(net, set()).add(p)
            # Corners only: one path with as few points as it needs.
            points = [full[0]]
            for p, q, r in zip(full, full[1:], full[2:]):
                if (q[0] - p[0], q[1] - p[1]) != (r[0] - q[0], r[1] - q[1]):
                    points.append(q)
            points.append(full[-1])
            c.path([spot(p) for p in points], width=1.2)
            if wire.get("negate"):
                c.circle(end[0] - 4, end[1], 3.5)
        for net, pieces in links.items():
            ends: dict[tuple[int, int], int] = {}
            for p, q in pieces:
                ends[p] = ends.get(p, 0) + 1
                ends[q] = ends.get(q, 0) + 1
            for at, count in ends.items():
                if count >= 3:
                    x, y = spot(at)
                    c.circle(x, y, 2.5, fill=INK)
    for wire, _a, _apin, _b, start, end in plain:
        # No free way was found, or the ends are on two pages: a straight
        # dashed line, and the notes say so.
        c.path([start, end], width=1.2, dash="5 3")
        if wire.get("negate"):
            c.circle(end[0] - 4, end[1], 3.5)
    if plain and notes is not None:
        notes.append("%d of the %d wires %s drawn as a straight dashed line, because no free way "
                     "around the boxes was found for %s. It may run over a box."
                     % (len(plain), len(wanted), "is" if len(plain) == 1 else "are",
                        "it" if len(plain) == 1 else "them"))

    for node in nodes.values():
        item, kind = node["item"], node["kind"]
        x, y = place(node)
        w, h = node["w"] * UNIT, node["h"] * UNIT
        if kind == "block":
            c.rect(x, y + 1, w, h - 2, fill=SHADE, width=1.2)
            if item.get("instance"):
                c.text(x + w / 2, y + 12, item["instance"], anchor="middle", color=BLUE)
            c.text(x + w / 2, y + (node["first"] - 1) * UNIT + 12, node["text"],
                   anchor="middle", bold=True)
            for i, pin in enumerate(node["ins"]):
                c.text(x + 4, y + (node["first"] + i) * UNIT + 12, pin, size=10)
            for i, pin in enumerate(node["outs"]):
                c.text(x + w - 4, y + (node["first"] + i) * UNIT + 12, pin, anchor="end", size=10)
        elif kind == "comment":
            c.rect(x, y + 1, w, h - 2, fill="#fff8c5", stroke="#d4a72c", width=1)
            for i, line in enumerate(node["text"].split("\n")):
                c.text(x + 6, y + 13 + i * UNIT, line, color=DIM)
        else:
            fill = {"input": PAPER, "output": PAPER, "mark": "#ddf4ff"}.get(kind, "#fbefff")
            c.rect(x, y + 1, w, h - 2, fill=fill, width=1.2, rx=3 if kind == "mark" else 0)
            text = node["text"]
            if kind == "jump":
                text = "jump %s" % text
            c.text(x + w / 2, y + 12, text, anchor="middle",
                   color=BLUE if kind in ("jump", "label", "return", "mark") else INK)
            if item.get("negate"):
                c.circle(x + w + 4, y + UNIT / 2, 3.5)
            if item.get("store") in ("set", "reset"):
                # Above the wire that comes in, not on it.
                c.text(x - 3, y + 5, "S" if item["store"] == "set" else "R", anchor="end",
                       bold=True, size=10)
        if isinstance(item.get("order"), int):
            c.text(x + w - 2, y - 1, str(item["order"]), anchor="end", color=DIM, size=9)
    if not nodes:
        c.text(12, 24, "The chart is empty.", color=DIM)
    return c.done("Continuous function chart")


# --- a diagram the read form cannot hold -------------------------------------

def _label(el: dict[str, Any]) -> tuple[str, str]:
    kind = str(el.get("kind") or "element")
    for key in ("variable", "expression", "name", "label", "text", "type", "condition"):
        if el.get(key):
            text = str(el[key])
            if key == "type" and el.get("instance"):
                text = "%s: %s" % (el["instance"], text)
            return kind, cut(text, 36)
    return kind, ""


def elements(networks: list[Any]) -> str:
    """Every element of every network as a box, wired as the export says,
    each placed right of what feeds it."""
    c = Canvas()
    y = 8.0
    for n, net in enumerate(networks, 1):
        net = net if isinstance(net, dict) else {}
        y = _header(c, y, "Network", n, net)
        items = [e for e in net.get("elements") or [] if isinstance(e, dict)]
        by_id = dict((e.get("id"), e) for e in items)
        feeds: dict[Any, list[Any]] = {}
        for e in items:
            wired = list(e.get("from") or [])
            if isinstance(e.get("inputs"), dict):
                for ends in e["inputs"].values():
                    wired.extend(ends if isinstance(ends, list) else [])
            feeds[e.get("id")] = [w.get("id") for w in wired
                                  if isinstance(w, dict) and w.get("id") in by_id]
        depth: dict[Any, int] = {}

        def level(ident: Any, seen: tuple = ()) -> int:
            if ident in depth:
                return depth[ident]
            if ident in seen:
                return 0
            depth[ident] = 1 + max([level(f, seen + (ident,)) for f in feeds.get(ident, [])
                                    if f != ident] or [-1])
            return depth[ident]

        columns: dict[int, list[dict[str, Any]]] = {}
        for e in items:
            columns.setdefault(level(e.get("id")), []).append(e)
        at: dict[Any, tuple[float, float, float]] = {}
        x, lowest = 24.0, y
        for col in sorted(columns):
            wide = max(max(tw(_label(e)[0]), tw(_label(e)[1])) for e in columns[col]) + 16
            row = y
            for e in columns[col]:
                at[e.get("id")] = (x, row, wide)
                row += 46
            lowest = max(lowest, row)
            x += wide + 36
        for e in items:
            ex, ey, _w = at[e.get("id")]
            for f in feeds.get(e.get("id"), []):
                fx, fy, fw = at[f]
                c.path([(fx + fw, fy + 19), (ex - 12, fy + 19), (ex - 12, ey + 19), (ex, ey + 19)],
                       width=1.2, color=DIM)
        for e in items:
            ex, ey, wide = at[e.get("id")]
            kind, text = _label(e)
            c.rect(ex, ey, wide, 38, fill=SHADE)
            c.text(ex + wide / 2, ey + 15, kind, anchor="middle", color=DIM, size=11)
            c.text(ex + wide / 2, ey + 31, text, anchor="middle")
        y = lowest + 10
    if not networks:
        c.text(12, 24, "The export lists no elements.", color=DIM)
    return c.done("Diagram, drawn from its element list")


# --- the way in --------------------------------------------------------------

_NAMES = {"LD": "Ladder diagram", "FBD": "Function block diagram",
          "SFC": "Sequential function chart", "CFC": "Continuous function chart"}


def render_form(form: dict[str, Any]) -> dict[str, Any]:
    """A picture of what plcopen.parse returned."""
    language = form.get("language")
    notes: list[str] = []
    try:
        if language == "LD" and isinstance(form.get("rungs"), list):
            svg = ladder(form["rungs"])
        elif language == "FBD" and isinstance(form.get("fbd_networks"), list):
            svg = fbd(form["fbd_networks"])
        elif language == "SFC" and isinstance(form.get("sequence"), list):
            svg = sfc(form["sequence"])
        elif language == "CFC" and isinstance(form.get("chart"), dict):
            svg = cfc(form["chart"], notes)
        else:
            svg = None
    except Exception as exc:  # noqa: BLE001 -- a picture that failed is said, with the list below
        svg = None
        notes.append("Drawing the %s failed (%s: %s)."
                     % (_NAMES.get(str(language), "diagram"), type(exc).__name__, exc))
    if svg is None:
        notes.extend(str(n) for n in form.get("not_represented") or [])
        notes.append("This is drawn from the list of elements in the export, each right of "
                     "what feeds it, not as CODESYS lays it out.")
        svg = elements(form.get("networks") or [])
    if form.get("flags"):
        notes.append("Chart flags: %s." % ", ".join(str(f) for f in form["flags"]))
    return {"language": language, "name": _NAMES.get(str(language), str(language)),
            "svg": svg, "notes": notes}


def render(xml: str) -> dict[str, Any]:
    """A picture of an exported program in LD, FBD, SFC or CFC.

    Raises plcopen.DiagramError when the export cannot be read at all.
    """
    return render_form(plcopen.parse(xml))

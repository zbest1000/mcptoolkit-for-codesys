"""The process diagram: equipment on a grid, pipes that find their own way.

A `process` widget holds `items` (symbols of the set, texts and values) and
`pipes` (from a port to a port). This module places the items, routes every
pipe and finds a free place for every label:

- An item stands with its centre at (x, y) in the units of the diagram
  (`span`, 100 by 100 unless said otherwise) and is snapped to the grid, so
  that the ports of items in one row lie on one line.
- A pipe leaves a port in the port's direction and runs at right angles. It
  does not cross equipment or a text it is not connected to when a free way
  exists, and of the free ways it takes the one with the fewest bends, then
  the shortest. When there is no free way it crosses, and says what.
- A process pipe carries an arrow head where it reaches equipment. A
  signal line is thin and dashed and carries none.
- The tag, the state word and the value of an item stand beside it where
  no pipe, no other item and no other label is. When no such place is left
  the diagram is refused with a sentence: a label never covers a pipe.
- A vessel with `level` shows the level as a moving pointer on a bar with
  the normal band, the ISA-101 moving analog indicator.

`plan()` works in the units of the diagram and needs no panel: the design
check uses it. `compile()` draws the widget into its card as named native
elements, `<widget>__<item>_<part>` and `<widget>__pipe<n>`.

Routing pipes at right angles around the equipment, from port to port,
follows the idea of johannesPettersson80/codesys-mcp-toolkit (MIT
licence). The router, the label placement and the level bar are ours.
"""
from __future__ import annotations

import bisect
import heapq
import math
from typing import Any, Callable

from . import symbols, text as _text
from .screen import PROCESS_EXTRA

SPAN = (100.0, 100.0)
GRID = 2.0
SIZE = 12.0
MIN_SYMBOL_PX = 24
PIPE_WIDTH = 3
SIGNAL_WIDTH = 1
DASHED = 1                          # "Appearance.Line style" in the editor's list

# Where the level bar of a vessel stands inside the symbol's box of 100:
# (left, top, right, bottom) of the track.
LEVEL_BOX = {
    "tank_vertical": (44, 26, 56, 74),
    "tank_horizontal": (44, 34, 56, 62),
    "tank_open": (44, 26, 56, 78),
    "silo": (44, 16, 56, 56),
    "reactor_jacketed": (44, 28, 56, 72),
    "pressure_vessel": (44, 24, 56, 76),
    "column": (45, 14, 55, 86),
}

_DIRS = ((1, 0), (0, 1), (-1, 0), (0, -1))          # right, down, left, up
_DIR_OF = {"right": 0, "down": 1, "left": 2, "up": 3}


def element_id(item_id: str) -> str:
    """The id of an item as part of an element name."""
    return str(item_id).replace("-", "_")


# ---------------------------------------------------------------------------
# The space of a diagram
# ---------------------------------------------------------------------------

class Space:
    """Maps the units of a diagram to where it is drawn. Without a box the
    units stay as they are; with one they become whole pixels, the same
    number of pixels per unit across and down, the diagram in the middle
    of the box."""

    def __init__(self, widget: dict[str, Any], box: dict[str, int] | None = None):
        span = widget.get("span") or SPAN
        self.span = (float(span[0]), float(span[1]))
        self.grid = float(widget.get("grid") or GRID)
        self.pixels = box is not None
        if box is None:
            self.f, self.ox, self.oy = 1.0, 0.0, 0.0
            self.area = (0.0, 0.0, self.span[0], self.span[1])
        else:
            self.f = min(box["width"] / self.span[0], box["height"] / self.span[1])
            self.ox = box["x"] + (box["width"] - self.span[0] * self.f) / 2.0
            self.oy = box["y"] + (box["height"] - self.span[1] * self.f) / 2.0
            self.area = (box["x"], box["y"], box["x"] + box["width"], box["y"] + box["height"])

    def snap(self, value: float) -> float:
        return math.floor(float(value) / self.grid + 0.5) * self.grid

    def _at(self, value: float, origin: float) -> float:
        got = origin + float(value) * self.f
        return int(math.floor(got + 0.5)) if self.pixels else round(got, 3)

    def x(self, value: float) -> float:
        return self._at(value, self.ox)

    def y(self, value: float) -> float:
        return self._at(value, self.oy)

    def length(self, value: float) -> float:
        got = float(value) * self.f
        return int(math.floor(got + 0.5)) if self.pixels else got

    def lines(self) -> tuple[list[float], list[float]]:
        """The lines of the grid, across and down."""
        nx = int(math.floor(self.span[0] / self.grid + 1e-9))
        ny = int(math.floor(self.span[1] / self.grid + 1e-9))
        return ([self.x(i * self.grid) for i in range(nx + 1)],
                [self.y(i * self.grid) for i in range(ny + 1)])


# ---------------------------------------------------------------------------
# Items
# ---------------------------------------------------------------------------

def _text_size_units(item: dict[str, Any]) -> tuple[float, float]:
    size = float(item.get("size") or SIZE)
    words = str(item.get("text") or item.get("tag") or "0000")
    height = size / 3.0
    return len(words) * height * 0.6, height


def place(widget: dict[str, Any], space: Space,
          measure: Callable[[dict[str, Any]], tuple[float, float]] | None = None
          ) -> tuple[dict[str, dict[str, Any]], list[str]]:
    """Where every item stands: {id: {item, symbol, cx, cy, size, left,
    top, box, bounds, ports, obstacle}} and the sentences about what does
    not fit. `box` is the square of the symbol, `bounds` what it draws."""
    placed: dict[str, dict[str, Any]] = {}
    problems: list[str] = []
    for item in widget["items"]:
        key = item["id"]
        cx, cy = space.x(space.snap(item["x"])), space.y(space.snap(item["y"]))
        name = item["symbol"]
        if name in PROCESS_EXTRA or name not in symbols.SYMBOLS:
            if measure is not None:
                w, h = measure(item)
            else:
                w, h = _text_size_units(item)
            x0, y0 = cx - w / 2.0, cy - h / 2.0
            if space.pixels:
                x0, y0 = int(x0), int(y0)
            box = (x0, y0, x0 + w, y0 + h)
            placed[key] = {"item": item, "symbol": None, "cx": cx, "cy": cy, "size": h,
                           "left": x0, "top": y0, "box": box, "bounds": box, "ports": {},
                           "obstacle": name in PROCESS_EXTRA, "kind": "text", "group": "text"}
            continue
        symbol = symbols.SYMBOLS[name]
        turns = int(item.get("rotation") or 0)
        size = space.length(item.get("size") or SIZE)
        if space.pixels:
            size -= size % 2
            # A junction is a few lines and reads at half the size.
            least = MIN_SYMBOL_PX // 2 if symbols.SYMBOLS[name]["group"] == "lines" \
                else MIN_SYMBOL_PX
            if size < least:
                problems.append("the item %s would be %d px wide, and a symbol needs %d. Give "
                                "it a larger `size` or give the diagram more cells."
                                % (key, size, least))
                size = least
        left, top = cx - size / 2.0, cy - size / 2.0
        if space.pixels:
            left, top = int(left), int(top)
        ports = symbols.ports(name, left, top, size, turns)
        if space.pixels:
            for port in ports.values():
                port["x"] = int(math.floor(port["x"] + 0.5))
                port["y"] = int(math.floor(port["y"] + 0.5))
        b = symbols.bounds(symbols.rotated(symbol, turns))
        f = size / symbols.BOX
        bounds = [left + b[0] * f, top + b[1] * f, left + b[2] * f, top + b[3] * f]
        if space.pixels:
            bounds = [int(math.floor(bounds[0])), int(math.floor(bounds[1])),
                      int(math.ceil(bounds[2])), int(math.ceil(bounds[3]))]
        for port in ports.values():                    # a port is never outside the bounds
            bounds[0], bounds[1] = min(bounds[0], port["x"]), min(bounds[1], port["y"])
            bounds[2], bounds[3] = max(bounds[2], port["x"]), max(bounds[3], port["y"])
        placed[key] = {"item": item, "symbol": name, "cx": cx, "cy": cy, "size": size,
                       "left": left, "top": top, "box": (left, top, left + size, top + size),
                       "bounds": tuple(bounds), "ports": ports,
                       "obstacle": symbol["group"] != "lines", "kind": symbol["kind"],
                       "group": symbol["group"], "turns": turns}
    return placed, problems


# ---------------------------------------------------------------------------
# The router
# ---------------------------------------------------------------------------

def _hits(a: tuple[float, float], b: tuple[float, float],
          rect: tuple[float, float, float, float]) -> bool:
    """Whether the segment a-b runs through the inside of the rectangle."""
    x0, y0, x1, y1 = rect
    if x1 <= x0 or y1 <= y0:
        return False
    dx, dy = b[0] - a[0], b[1] - a[1]
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, a[0] - x0), (dx, x1 - a[0]), (-dy, a[1] - y0), (dy, y1 - a[1])):
        if p == 0:
            if q <= 0:
                return False
            continue
        r = q / float(p)
        if p < 0:
            t0 = max(t0, r)
        else:
            t1 = min(t1, r)
        if t0 >= t1:
            return False
    return True


class Router:
    """Finds ways at right angles on the lines `xs` and `ys` around the
    rectangles `rects` [(x0, y0, x1, y1, key)]. A way may run along the
    edge of a rectangle and not through it. Ways found earlier are kept
    apart from: lying on top of one costs much, crossing one costs a
    little more than a bend."""

    def __init__(self, xs: list[float], ys: list[float],
                 rects: list[tuple[float, float, float, float, Any]], bend: float):
        self.xs = sorted(set(xs))
        self.ys = sorted(set(ys))
        self.ix = {x: i for i, x in enumerate(self.xs)}
        self.iy = {y: i for i, y in enumerate(self.ys)}
        self.rects = rects
        self.bend = float(bend)
        self.cross = 1.5 * self.bend
        self.through = 60.0 * self.bend
        self.h_block: dict[tuple[int, int], list[int]] = {}
        self.v_block: dict[tuple[int, int], list[int]] = {}
        for n, (x0, y0, x1, y1, _key) in enumerate(rects):
            i0, i1 = bisect.bisect_right(self.xs, x0), bisect.bisect_left(self.xs, x1)
            j0, j1 = bisect.bisect_right(self.ys, y0), bisect.bisect_left(self.ys, y1)
            # Lines strictly inside the rectangle: [i0, i1) and [j0, j1).
            ia, ib = bisect.bisect_left(self.xs, x0), bisect.bisect_right(self.xs, x1) - 1
            ja, jb = bisect.bisect_left(self.ys, y0), bisect.bisect_right(self.ys, y1) - 1
            for j in range(j0, j1):
                for i in range(max(0, ia), min(len(self.xs) - 1, ib)):
                    self.h_block.setdefault((i, j), []).append(n)
            for i in range(i0, i1):
                for j in range(max(0, ja), min(len(self.ys) - 1, jb)):
                    self.v_block.setdefault((i, j), []).append(n)
        self.h_used: dict[tuple[int, int], int] = {}
        self.v_used: dict[tuple[int, int], int] = {}

    def inside(self, point: tuple[float, float]) -> set[int]:
        """The rectangles `point` lies strictly inside of."""
        return {n for n, (x0, y0, x1, y1, _k) in enumerate(self.rects)
                if x0 < point[0] < x1 and y0 < point[1] < y1}

    def find(self, a: tuple[float, float], b: tuple[float, float], da: int | None,
             db: int | None, ignore: set[int] | None = None,
             through: bool = False) -> tuple[list[tuple[float, float]], set[int]] | None:
        """The way from `a`, leaving in direction `da`, to `b`, arriving
        against direction `db` (the direction that points out of `b`).
        None for a direction leaves it open. `ignore` are rectangles this
        way may run through, `through` lets it run through any at a high
        price. Returns (corner points from a to b, rectangles run
        through) or None when there is no way."""
        xs, ys = self.xs, self.ys
        ia, ja, ib, jb = self.ix[a[0]], self.iy[a[1]], self.ix[b[0]], self.iy[b[1]]
        ignore = ignore or set()
        mid = ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
        want = None if db is None else (db + 2) % 4
        best: dict[tuple[int, int, int], float] = {}
        parent: dict[tuple[int, int, int], tuple[int, int, int] | None] = {}
        heap: list[tuple[float, float, int, tuple[int, int, int]]] = []
        count = 0
        for d in ([da] if da is not None else [0, 1, 2, 3]):
            state = (ia, ja, d)
            best[state] = 0.0
            parent[state] = None
            heapq.heappush(heap, (abs(b[0] - a[0]) + abs(b[1] - a[1]), 0.0, count, state))
            count += 1
        end = (-1, -1, -1)
        while heap:
            _f, g, _n, state = heapq.heappop(heap)
            if state == end:
                break
            if g > best.get(state, 1e18):
                continue
            i, j, d = state
            if (i, j) == (ib, jb):
                if want is not None and d == db and (ia, ja) != (ib, jb):
                    continue                           # it would turn back on itself
                extra = self.bend if want is not None and d != want else 0.0
                if g + extra < best.get(end, 1e18):
                    best[end] = g + extra
                    parent[end] = state
                    heapq.heappush(heap, (g + extra, g + extra, count, end))
                    count += 1
                continue
            for nd in range(4):
                if nd == (d + 2) % 4:
                    continue
                ni, nj = i + _DIRS[nd][0], j + _DIRS[nd][1]
                if not (0 <= ni < len(xs) and 0 <= nj < len(ys)):
                    continue
                if nd in (0, 2):
                    key = (min(i, ni), j)
                    blocked = [r for r in self.h_block.get(key, ()) if r not in ignore]
                    on_top = self.h_used.get(key, 0)
                    crossing = self.v_used.get((ni, nj - 1), 0) + self.v_used.get((ni, nj), 0)
                    step = abs(xs[ni] - xs[i])
                else:
                    key = (i, min(j, nj))
                    blocked = [r for r in self.v_block.get(key, ()) if r not in ignore]
                    on_top = self.v_used.get(key, 0)
                    crossing = self.h_used.get((ni - 1, nj), 0) + self.h_used.get((ni, nj), 0)
                    step = abs(ys[nj] - ys[j])
                if blocked and not through:
                    continue
                cost = g + step
                if blocked:
                    cost += self.through + 10.0 * step
                if on_top:
                    cost += 2.0 * self.bend + 20.0 * step
                elif crossing and (ni, nj) != (ib, jb):
                    cost += self.cross
                if nd != d:
                    cost += self.bend + 1e-4 * (abs(xs[i] - mid[0]) + abs(ys[j] - mid[1]))
                new = (ni, nj, nd)
                if cost < best.get(new, 1e18) - 1e-12:
                    best[new] = cost
                    parent[new] = state
                    heapq.heappush(heap, (cost + abs(b[0] - xs[ni]) + abs(b[1] - ys[nj]),
                                          cost, count, new))
                    count += 1
        if end not in best:
            return None
        nodes = []
        state = parent[end]
        while state is not None:
            nodes.append((state[0], state[1]))
            state = parent[state]
        nodes.reverse()
        crossed: set[int] = set()
        for (i, j), (ni, nj) in zip(nodes, nodes[1:]):
            table, key = (self.h_block, (min(i, ni), j)) if j == nj else \
                (self.v_block, (i, min(j, nj)))
            crossed.update(r for r in table.get(key, ()) if r not in ignore)
        return [(xs[i], ys[j]) for i, j in nodes], crossed

    def occupy(self, path: list[tuple[float, float]]) -> None:
        """Remember a way, so that later ones keep apart from it."""
        for p, q in zip(path, path[1:]):
            if p[0] in self.ix and q[0] in self.ix and p[1] in self.iy and q[1] in self.iy:
                i0, i1 = sorted((self.ix[p[0]], self.ix[q[0]]))
                j0, j1 = sorted((self.iy[p[1]], self.iy[q[1]]))
                if j0 == j1:
                    for i in range(i0, i1):
                        self.h_used[(i, j0)] = self.h_used.get((i, j0), 0) + 1
                elif i0 == i1:
                    for j in range(j0, j1):
                        self.v_used[(i0, j)] = self.v_used.get((i0, j), 0) + 1


def tidy(path: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """The path without points that repeat or lie on a straight run."""
    out: list[tuple[float, float]] = []
    for point in path:
        if out and out[-1] == point:
            continue
        if len(out) >= 2:
            a, b = out[-2], out[-1]
            if (a[0] == b[0] == point[0] and (b[1] - a[1]) * (point[1] - b[1]) > 0) or \
                    (a[1] == b[1] == point[1] and (b[0] - a[0]) * (point[0] - b[0]) > 0):
                out[-1] = point
                continue
        out.append(point)
    return out


def _stub(port: dict[str, Any], bounds: tuple[float, float, float, float],
          clear: float) -> tuple[float, float]:
    """Where a pipe is clear of the item it leaves: straight out of the
    port, `clear` beyond what the item draws."""
    d = port["dir"]
    if d == "right":
        return (max(port["x"], bounds[2]) + clear, port["y"])
    if d == "left":
        return (min(port["x"], bounds[0]) - clear, port["y"])
    if d == "down":
        return (port["x"], max(port["y"], bounds[3]) + clear)
    return (port["x"], min(port["y"], bounds[1]) - clear)


def route(pipes: list[dict[str, Any]], rects: list[tuple[float, float, float, float, Any]],
          lines: tuple[list[float], list[float]], clear: float, bend: float | None = None,
          area: tuple[float, float, float, float] | None = None) -> list[dict[str, Any]]:
    """Route `pipes` around `rects`. A pipe is {a, b, via?}: each end is
    {x, y, dir, bounds} for a port (dir is right, down, left or up; bounds
    is what the item draws) or {x, y} for a free point. `rects` are the
    obstacles as drawn [(x0, y0, x1, y1, key)]: they are kept `clear`
    away from. `lines` are the grid lines the ways run on, besides the
    lines through the ports. Returns for each pipe {path, bends, crossed}:
    `crossed` names the obstacles a pipe had no free way around."""
    xs, ys = list(lines[0]), list(lines[1])
    grown = [(x0 - clear, y0 - clear, x1 + clear, y1 + clear, key)
             for x0, y0, x1, y1, key in rects]
    for x0, y0, x1, y1, _key in grown:
        xs.extend((x0, x1))
        ys.extend((y0, y1))
    legs = []
    for pipe in pipes:
        points = [pipe["a"]] + [{"x": p[0], "y": p[1]} for p in pipe.get("via") or []] \
            + [pipe["b"]]
        for point in points:
            xs.append(point["x"])
            ys.append(point["y"])
            if point.get("dir"):
                sx, sy = _stub(point, point["bounds"], clear)
                xs.append(sx)
                ys.append(sy)
        legs.append(points)
    if area is not None:
        xs = [x for x in xs if area[0] <= x <= area[2]]
        ys = [y for y in ys if area[1] <= y <= area[3]]
    step = 1.0
    if len(lines[0]) > 1:
        step = abs(lines[0][1] - lines[0][0]) or 1.0
    router = Router(xs, ys, grown, bend if bend is not None else 6.0 * step)
    out = []
    for points in legs:
        whole: list[tuple[float, float]] = []
        crossed: set[int] = set()
        for a, b in zip(points, points[1:]):
            if whole and len(whole) > 1 and not a.get("dir"):
                # A pipe goes on from a `via` point the way it came, or
                # turns: it does not run back over itself.
                (px, py), (qx, qy) = whole[-2], whole[-1]
                heading = 0 if qx > px else 2 if qx < px else 1 if qy > py else 3
                a = dict(a, heading=heading)
            got = _leg(router, a, b, rects, clear)
            crossed.update(got[1])
            router.occupy(tidy(got[0]))
            whole.extend(got[0])
        path = tidy(whole)
        out.append({"path": path, "bends": max(0, len(path) - 2),
                    "crossed": [router.rects[n][4] for n in sorted(crossed)]})
    return out


def _clamp(point: tuple[float, float], router: Router) -> tuple[float, float]:
    """The nearest crossing of two lines, for a point that fell outside."""
    x = min(router.xs, key=lambda v: abs(v - point[0]))
    y = min(router.ys, key=lambda v: abs(v - point[1]))
    return (x, y)


def _leg(router: Router, a: dict[str, Any], b: dict[str, Any],
         rects: list[tuple[float, float, float, float, Any]],
         clear: float) -> tuple[list[tuple[float, float]], set[int]]:
    pa, pb = (a["x"], a["y"]), (b["x"], b["y"])
    da = _DIR_OF.get(a.get("dir"))
    db = _DIR_OF.get(b.get("dir"))
    if da is None and a.get("heading") is not None:
        found = router.find(_clamp(pa, router), _stub(b, b["bounds"], clear)
                            if db is not None else _clamp(pb, router),
                            a["heading"], db,
                            router.inside(pa) | (router.inside(_stub(b, b["bounds"], clear))
                                                 if db is not None else set()))
        if found is not None:
            return [pa] + found[0] + [pb], found[1]
    # Two ports that face each other on one line: the straight pipe, when
    # nothing stands between them.
    if da is not None and db is not None and db == (da + 2) % 4:
        ahead = (pb[0] - pa[0]) * _DIRS[da][0] + (pb[1] - pa[1]) * _DIRS[da][1]
        aside = abs((pb[0] - pa[0]) * _DIRS[da][1]) + abs((pb[1] - pa[1]) * _DIRS[da][0])
        if ahead > 0 and aside == 0:
            own = (a.get("bounds"), b.get("bounds"))
            between = [r for r in rects if tuple(r[:4]) not in own
                       and _hits(pa, pb, (r[0] - clear, r[1] - clear, r[2] + clear,
                                          r[3] + clear))]
            if not between:
                return [pa, pb], set()
    sa = _stub(a, a["bounds"], clear) if da is not None else pa
    sb = _stub(b, b["bounds"], clear) if db is not None else pb
    if sa[0] not in router.ix or sa[1] not in router.iy:
        sa = _clamp(sa, router)
    if sb[0] not in router.ix or sb[1] not in router.iy:
        sb = _clamp(sb, router)
    ignore = router.inside(sa) | router.inside(sb)
    found = router.find(sa, sb, da, db, ignore)
    if found is None:
        found = router.find(sa, sb, da, db, ignore, through=True)
    if found is None:                                   # no lines at all: a straight pipe
        return [pa, sa, sb, pb], set()
    nodes, crossed = found
    return [pa] + nodes + [pb], crossed


# ---------------------------------------------------------------------------
# The plan of a diagram
# ---------------------------------------------------------------------------

def _end(placed: dict[str, dict[str, Any]], end: Any, space: Space) -> dict[str, Any] | str:
    """A pipe end: a port of an item as {x, y, dir, bounds, owner, port},
    a free point as {x, y}, or a sentence when it is not there."""
    if isinstance(end, str):
        owner, port = end.split(".", 1)
        item = placed.get(owner)
        if item is None:
            return "%s is not there. The items are: %s." % (end, ", ".join(placed))
        if port not in item["ports"]:
            return "%s is not there. %s has the ports: %s." % (
                end, owner, ", ".join(item["ports"]) or "none")
        got = item["ports"][port]
        return {"x": got["x"], "y": got["y"], "dir": got["dir"], "bounds": item["bounds"],
                "owner": owner, "port": port}
    return {"x": space.x(end[0]), "y": space.y(end[1])}


def _nearest_port(item: dict[str, Any], target: dict[str, Any]) -> str | None:
    """The port of `item` a line to `target` leaves from: the one that
    needs the fewest bends, and among those the nearest."""
    best = None
    tx, ty = target["x"], target["y"]
    into = _DIR_OF.get(target.get("dir"))
    for name, port in item["ports"].items():
        d = _DIR_OF.get(port.get("dir"))
        far = abs(port["x"] - tx) + abs(port["y"] - ty)
        bends = 2
        if d is not None:
            ahead = (tx - port["x"]) * _DIRS[d][0] + (ty - port["y"]) * _DIRS[d][1]
            side = (tx - port["x"]) * _DIRS[d][1] + (ty - port["y"]) * _DIRS[d][0]
            if ahead > 0 and abs(side) < 1e-6:
                bends = 0 if into is None or (into + 2) % 4 == d else 2
            elif ahead > 0:
                # One turn, and then the line arrives moving sideways.
                last = (1 if side > 0 else 3) if d in (0, 2) else (0 if side > 0 else 2)
                bends = 1 if into is None or (into + 2) % 4 == last else 3
            else:
                bends = 3
        if best is None or (bends, far) < best[0]:
            best = ((bends, far), name)
    return best[1] if best else None


def pipe_list(widget: dict[str, Any]) -> list[dict[str, Any]]:
    """The pipes of a widget: those of `pipes`, then one signal line for
    every item with a `tap`."""
    rows = [dict(pipe) for pipe in widget.get("pipes") or []]
    for item in widget["items"]:
        if item.get("tap") is not None:
            rows.append({"from": item["id"], "to": item["tap"], "signal": True, "tap": True})
    return rows


def plan(widget: dict[str, Any], box: dict[str, int] | None = None,
         measure: Callable[[dict[str, Any]], tuple[float, float]] | None = None) -> dict[str, Any]:
    """Where everything of a diagram is: {space, items, pipes, problems}.
    Each pipe is {n, pipe, path, bends, crossed, owners, signal} or
    {n, pipe, problem} when an end is not there. Without `box` the answer
    is in the units of the diagram."""
    space = Space(widget, box)
    placed, problems = place(widget, space, measure)
    clear = space.length(space.grid / 2.0) if space.pixels else space.grid / 2.0
    if space.pixels:
        clear = max(4, int(clear))
    rects = [tuple(item["bounds"]) + (key,) for key, item in placed.items() if item["obstacle"]]
    todo, rows = [], []
    for n, pipe in enumerate(pipe_list(widget)):
        row: dict[str, Any] = {"n": n + 1, "pipe": pipe, "signal": bool(pipe.get("signal"))}
        rows.append(row)
        ends = []
        if pipe.get("tap"):
            b = _end(placed, pipe["to"], space)
            item = placed[pipe["from"]]
            if isinstance(b, str):
                row["problem"] = "The tap of %s leads to %s" % (pipe["from"], b)
                continue
            port = _nearest_port(item, b)
            if port is None:
                row["problem"] = ("%s has a `tap` and no port to lead it from. A tap belongs "
                                  "to an instrument." % pipe["from"])
                continue
            ends = [_end(placed, "%s.%s" % (pipe["from"], port), space), b]
        else:
            for side in ("from", "to"):
                ends.append(_end(placed, pipe[side], space))
        bad = [e for e in ends if isinstance(e, str)]
        if bad:
            row["problem"] = "Pipe %d ends at %s" % (n + 1, bad[0])
            continue
        row["ends"] = ends
        row["owners"] = [e.get("owner") for e in ends]
        if pipe.get("path"):
            path = [(space.x(p[0]), space.y(p[1])) for p in pipe["path"]]
            step = space.length(space.grid) or 1
            off = [side for side, end, point in (("from", ends[0], path[0]),
                                                 ("to", ends[1], path[-1]))
                   if abs(end["x"] - point[0]) > step or abs(end["y"] - point[1]) > step]
            if off:
                row["problem"] = (
                    "Pipe %d has a `path` that does not %s. A path runs from the port in "
                    "`from` to the port in `to`: correct its %s point, or leave `path` out"
                    % (n + 1, " and ".join("start at %s" % pipe["from"] if s == "from"
                                           else "end at %s" % pipe["to"] for s in off),
                       " and ".join("first" if s == "from" else "last" for s in off)))
                continue
            # The ends reach their ports, along the way the pipe runs there:
            # the path stays across or up and down.
            for at, near, end in ((0, 1, ends[0]), (-1, -2, ends[1])):
                if len(path) > 1 and path[at][1] == path[near][1]:
                    path[at] = (end["x"], path[at][1])
                else:
                    path[at] = (path[at][0], end["y"])
            row["path"] = path
            row["bends"] = max(0, len(tidy(path)) - 2)
            row["given"] = True
            margin = 0.4 * space.f
            row["crossed"] = [
                key for key, item in placed.items()
                if item["obstacle"] and key not in row["owners"]
                and any(_hits(a, b, (item["bounds"][0] + margin, item["bounds"][1] + margin,
                                     item["bounds"][2] - margin, item["bounds"][3] - margin))
                        for a, b in zip(path, path[1:]))]
            continue
        via = [(space.x(p[0]), space.y(p[1])) for p in pipe.get("via") or []]
        todo.append((row, {"a": ends[0], "b": ends[1], "via": via}))
    if todo:
        step = space.length(space.grid) or 1
        found = route([pipe for _row, pipe in todo], rects, space.lines(), clear,
                      6.0 * step, space.area)
        for (row, _pipe), got in zip(todo, found):
            row.update(got)
            # What a pipe ends at is not in its way.
            row["crossed"] = [key for key in got["crossed"] if key not in row["owners"]]
    return {"space": space, "items": placed, "pipes": rows, "problems": problems,
            "clear": clear}


# ---------------------------------------------------------------------------
# Free places for labels
# ---------------------------------------------------------------------------

def _overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


class Places:
    """What is taken on a diagram: rectangles and pipe segments."""

    def __init__(self, area: tuple[float, float, float, float]):
        self.area = area
        self.taken: list[tuple[float, float, float, float]] = []
        self.segments: list[tuple[tuple[float, float], tuple[float, float], float]] = []

    def take(self, rect: tuple[float, float, float, float]) -> None:
        self.taken.append(rect)

    def pipe(self, path: list[tuple[float, float]], width: float) -> None:
        for a, b in zip(path, path[1:]):
            self.segments.append((a, b, width / 2.0 + 2.0))

    def free(self, rect: tuple[float, float, float, float],
             own: tuple[float, float, float, float] | None = None) -> bool:
        x0, y0, x1, y1 = rect
        if x0 < self.area[0] or y0 < self.area[1] or x1 > self.area[2] or y1 > self.area[3]:
            return False
        for other in self.taken:
            if other != own and _overlap(rect, other):
                return False
        for a, b, half in self.segments:
            if _hits(a, b, (x0 - half, y0 - half, x1 + half, y1 + half)):
                return False
        return True

    def beside(self, bounds: tuple[float, float, float, float], w: int, h: int, pad: int,
               prefer: str | None = None) -> tuple[int, int] | None:
        """The top left corner of a free place of w by h beside `bounds`:
        below, above, right or left of it, then at a corner, then a
        little further away. None when every place is taken."""
        b0, b1, b2, b3 = bounds
        cx, cy = (b0 + b2) / 2.0, (b1 + b3) / 2.0
        for far in (pad, 3 * pad, 6 * pad):
            spots = {
                "below": (cx - w / 2.0, b3 + far), "above": (cx - w / 2.0, b1 - far - h),
                "right": (b2 + far, cy - h / 2.0), "left": (b0 - far - w, cy - h / 2.0)}
            order = ["below", "above", "right", "left"]
            if prefer in order:
                order.remove(prefer)
                order.insert(0, prefer)
            tries = [spots[name] for name in order] + [
                (b2 + far, b3 + far), (b0 - far - w, b3 + far),
                (b2 + far, b1 - far - h), (b0 - far - w, b1 - far - h)]
            for x, y in tries:
                x, y = int(math.floor(x)), int(math.floor(y))
                if self.free((x, y, x + w, y + h)):
                    return x, y
        return None

    def corner(self, bounds: tuple[float, float, float, float], size: int) -> tuple[int, int] | None:
        """A free place for a mark of `size` at a corner of `bounds`."""
        b0, b1, b2, b3 = bounds
        half = size // 2
        for x, y in ((b2 - half, b1 - half), (b0 - half, b1 - half), (b2 - half, b3 - half),
                     (b0 - half, b3 - half), (b2 + 2, b1 - size - 2), (b0 - size - 2, b1 - size - 2)):
            x, y = int(x), int(y)
            if self.free((x, y, x + size, y + size), tuple(bounds)):
                return x, y
        return None


# ---------------------------------------------------------------------------
# Drawing
# ---------------------------------------------------------------------------

def _symbol(page: Any, part: str, name: str, x: int, y: int, size: int, on: str | None,
            turns: int) -> None:
    from . import components
    if symbols.native(name):
        made = symbols.to_elements(name, x, y, size, "s", page.pal, state_variable=on,
                                   rotation=turns)
        for i, el in enumerate(made):
            el["name"] = page.name("%s_s%d" % (part, i + 1))
            if name == "tee":
                # A junction is part of the pipes: their width, and a dot
                # that is wider than they are.
                if el["type"] == "Line":
                    el["line_width"] = PIPE_WIDTH
                elif el["type"] == "Ellipse":
                    dot = 2 * PIPE_WIDTH + 1
                    cx, cy = el["x"] + el["width"] / 2.0, el["y"] + el["height"] / 2.0
                    el.update(x=int(round(cx - dot / 2.0)), y=int(round(cy - dot / 2.0)),
                              width=dot, height=dot)
            page.add(el)
        return
    stateful = symbols.state_words(symbols.get(name)) is not None and on
    for state in (("off", "on") if stateful else ("off",)):
        svg = symbols.to_svg(name, size, state if stateful else "off", page.pal, rotation=turns)
        image = components.image_id(name, size, state, svg)
        page.images[image] = svg
        el = {"type": "Image", "name": page.name("%s_img_%s" % (part, state)), "x": x, "y": y,
              "width": size, "height": size,
              "image": "%s.%s" % (components.IMAGE_POOL, image)}
        if stateful:
            el["invisible_variable"] = on if state == "off" else components._not(on)
        page.add(el)


def _arrow(tip: tuple[float, float], back: tuple[float, float], length: int,
           half: int) -> list[tuple[float, float]]:
    """The head of an arrow whose tip is at `tip`, coming from `back`."""
    dx, dy = tip[0] - back[0], tip[1] - back[1]
    size = math.hypot(dx, dy) or 1.0
    ux, uy = dx / size, dy / size
    bx, by = tip[0] - ux * length, tip[1] - uy * length
    return [tip, (bx - uy * half, by + ux * half), (bx + uy * half, by - ux * half)]


def _level(page: Any, part: str, item: dict[str, Any], ref: Any) -> None:
    """The level of a vessel: a bar with the normal band and a pointer
    that moves with the value."""
    from . import components
    info = ref if isinstance(ref, dict) else {"var": ref}
    name = item["symbol"]
    if name not in LEVEL_BOX:
        page.problem("the item %s is a %s, and `level` belongs to a vessel: %s."
                     % (item["item"]["id"], name, ", ".join(sorted(LEVEL_BOX))))
        return
    if item.get("turns"):
        page.problem("the item %s is turned and has a `level`. A vessel with a level bar "
                     "stands upright: remove `rotation`." % item["item"]["id"])
        return
    if "min" not in info or "max" not in info or float(info["max"]) <= float(info["min"]):
        page.problem("the `level` of %s needs `min` and `max`, with max above min: "
                     "{\"var\": ..., \"min\": 0, \"max\": 100}." % item["item"]["id"])
        return
    low, high = float(info["min"]), float(info["max"])
    f = item["size"] / symbols.BOX
    bx0, by0, bx1, by1 = LEVEL_BOX[name]
    x, y = int(item["left"] + bx0 * f), int(item["top"] + by0 * f)
    width = max(6, int((bx1 - bx0) * f))
    length = int((by1 - by0) * f)
    length -= length % 2
    if length < 24:
        page.problem("the vessel %s is %d px high inside, and a level bar needs 24. Give "
                     "it a larger `size`." % (item["item"]["id"], length))
        return
    pal = page.pal

    def along(number: float) -> int:
        return int(max(0.0, min(1.0, (float(number) - low) / (high - low))) * length)

    page.rect(part + "_lv_track", x, y, width, length, pal["track"], pal["line"])
    lo, hi = info.get("lo", low), info.get("hi", high)
    if ("lo" in info or "hi" in info) and along(hi) - along(lo) >= 2:
        page.rect(part + "_lv_band", x, y + length - along(hi), width, along(hi) - along(lo),
                  pal["equip_on"], pal["line"])
    for key in ("lolo", "hihi"):
        if key in info:
            ty = y + length - along(info[key])
            page.line(part + "_lv_" + key, x - 2, ty, x + width + 2, ty, pal["line"], 2)
    mark = max(8, int(10 * page.k))
    mark -= mark % 2
    move = page.helper.offset(info["var"], low, high, length, negative=True)
    tip = (x + width + 1, y + length)
    page.polygon(part + "_lv_ptr", [tip, (tip[0] + mark, tip[1] - mark // 2),
                                    (tip[0] + mark, tip[1] + mark // 2)],
                 pal["pointer"], pal["pointer"], move_y_variable=move)
    del components


def compile(page: Any, widget: dict[str, Any], box: dict[str, int]) -> None:
    """Draw a process diagram into its card."""
    from . import components
    from .components import _not, line_height, text_width
    body = components._card(page, widget, box)
    pal = page.pal
    label_px, body_px = page.font["label"], page.font["body"]
    lh = line_height(label_px)

    seen: dict[str, str] = {}
    for item in widget["items"]:
        key = element_id(item["id"])
        if key in seen:
            page.problem("the items %s and %s give the same element names. Rename one."
                         % (seen[key], item["id"]))
        seen[key] = item["id"]
        if key.startswith("pipe") and key[4:].isdigit():
            page.problem("the item %s has the name of a pipe: pipe1, pipe2 and so on name "
                         "the pipes of a diagram. Rename it." % item["id"])

    shown: dict[str, tuple[str, str]] = {}

    def measure(item: dict[str, Any]) -> tuple[float, float]:
        if item["symbol"] == "value" and item.get("value") is not None:
            words, bound, _info = page.number(item["value"])
            shown[item["id"]] = (words, bound)
            return text_width(_text.sample(words) or "0", body_px, True), line_height(body_px)
        words = str(item.get("text") or item.get("tag") or "")
        return text_width(words, label_px), lh

    made = plan(widget, body, measure)
    space, placed = made["space"], made["items"]
    for sentence in made["problems"]:
        page.problem(sentence)
    places = Places(space.area)
    for key, item in placed.items():
        b = item["bounds"]
        if b[0] < space.area[0] or b[1] < space.area[1] or b[2] > space.area[2] \
                or b[3] > space.area[3]:
            page.problem("the item %s reaches outside the diagram. Move it inwards: the "
                         "diagram is %g by %g units." % (key, space.span[0], space.span[1]))
        places.take(tuple(b))

    # ---- pipes, under everything else ------------------------------------
    head = max(8, int(2.2 * space.f))
    head -= head % 2
    arrows = []
    for row in made["pipes"]:
        n = row["n"]
        if row.get("problem"):
            page.problem(row["problem"])
            continue
        if row["crossed"]:
            # A text across a pipe is never drawn. Equipment in the way is
            # the design check's to report (P6): the pipe is drawn.
            texts = [key for key in row["crossed"] if placed[key]["kind"] == "text"]
            if texts:
                page.problem("pipe %d has no free way around the text %s. Move the text."
                             % (n, ", ".join(texts)))
        path = [(int(p[0]), int(p[1])) for p in row["path"]]
        signal = row["signal"]
        width = SIGNAL_WIDTH if signal else PIPE_WIDTH
        places.pipe(path, width)
        el: dict[str, Any] = {"name": page.name("pipe%d" % n), "line_width": width}
        if len(path) == 2:
            el.update(type="Line", points=[list(p) for p in path], color=pal["line"])
        else:
            el.update(type="Polyline", points=[list(p) for p in path], frame_color=pal["line"],
                      fill_color=pal["line"])
        if signal and not row["pipe"].get("tap"):
            el["properties"] = {"Appearance.Line style": DASHED}
        page.add(el)
        pipe = row["pipe"]
        if pipe.get("animate"):
            note = ("%s: `animate` is not drawn. Nothing moves on an ISA-101 screen: the "
                    "arrow shows the direction, and with `flow` it shows while there is "
                    "flow." % page.place)
            if note not in page.notes:
                page.notes.append(note)
        # An arrow head where the pipe reaches equipment or leaves the
        # diagram. None at a junction: the pipe goes on there.
        into = placed.get(row["owners"][1] or "")
        if not signal and len(path) >= 2 and pipe.get(
                "arrow", into is None or into["group"] != "lines"):
            arrows.append((n, path, pipe.get("flow")))

    # ---- symbols, texts and level bars --------------------------------------
    for key, item in placed.items():
        part = element_id(key)
        spec = item["item"]
        if item["symbol"] is None:
            x0, y0, x1, y1 = [int(v) for v in item["box"]]
            if spec["symbol"] == "value":
                if key not in shown:
                    page.problem("the item %s is a `value` and has none. Give it `value`."
                                 % key)
                    continue
                words, bound = shown[key]
                page.words(part + "_text", x0, y0, x1 - x0, y1 - y0, words, "body", bold=True,
                           align="center", text_variable=bound)
            else:
                words = str(spec.get("text") or spec.get("tag") or "")
                if not words:
                    page.problem("the item %s is a `label` and has no `text`." % key)
                    continue
                page.words(part + "_text", x0, y0, x1 - x0, y1 - y0, words, "label",
                           pal["label"], align="center")
            continue
        _symbol(page, part, item["symbol"], int(item["left"]), int(item["top"]),
                int(item["size"]), spec.get("on"), int(item.get("turns") or 0))
        if spec.get("level") is not None:
            _level(page, part, item, spec["level"])

    # ---- arrow heads, over the symbols they point at ------------------------
    for n, path, flow in arrows:
        more = {"invisible_variable": _not(flow)} if flow else {}
        page.polygon("pipe%d_arrow" % n, _arrow(path[-1], path[-2], head, head // 2),
                     pal["line"], pal["line"], **more)
        # One more on a long run, in the middle of its longest part.
        runs = sorted(((abs(b[0] - a[0]) + abs(b[1] - a[1]), i)
                       for i, (a, b) in enumerate(zip(path, path[1:]))), reverse=True)
        longest, at = runs[0]
        if len(path) > 2 and at != len(path) - 2 and longest >= 8 * head:
            a, b = path[at], path[at + 1]
            mid = ((a[0] + b[0]) // 2, (a[1] + b[1]) // 2)
            ux = (b[0] > a[0]) - (b[0] < a[0])
            uy = (b[1] > a[1]) - (b[1] < a[1])
            tip = (mid[0] + ux * head // 2, mid[1] + uy * head // 2)
            page.polygon("pipe%d_mid" % n, _arrow(tip, a, head, head // 2), pal["line"],
                         pal["line"], **more)

    # ---- instrument letters, inside the bubble -----------------------------
    inside: set[str] = set()
    for key, item in placed.items():
        spec = item["item"]
        if item["kind"] != "instrument" or not spec.get("tag"):
            continue
        letters, number = symbols.split_tag(spec["tag"])
        part = element_id(key)
        small = page.font["small"]
        sh = line_height(small)
        cx, cy = int(item["cx"]), int(item["cy"])
        w = int(item["size"] * 0.6)
        fits = letters and w >= text_width(letters, small, True)
        if fits and number and w >= text_width(number, small) \
                and item["size"] * 0.56 >= 2 * sh:
            page.words(part + "_t1", cx - w // 2, cy - sh, w, sh, letters, "small",
                       align="center", bold=True)
            page.words(part + "_t2", cx - w // 2, cy, w, sh, number, "small", align="center")
            inside.add(key)
        elif fits and item["size"] * 0.56 >= sh:
            page.words(part + "_t1", cx - w // 2, cy - sh // 2, w, sh, letters, "small",
                       align="center", bold=True)

    # ---- alarm marks, at a corner of the equipment. They go first: a
    # mark has four places, a label has many.
    for key, item in placed.items():
        spec = item["item"]
        if item["symbol"] is None:
            continue
        part = element_id(key)
        if spec.get("fault"):
            b = page.badge_px
            spot = places.corner(item["bounds"], b)
            if spot is None:
                page.problem("the alarm mark of %s has no free place at its corners. Move "
                             "the item away from the pipes and labels around it." % key)
            else:
                places.take((spot[0], spot[1], spot[0] + b, spot[1] + b))
                page.badge(part + "_fault", spot[0], spot[1], b,
                           components.fault_priority(page, spec["fault"], spec.get("priority"),
                                                     "the item %s" % key),
                           spec["fault"], _not(spec["fault"]))

    # ---- labels, where nothing else is ----------------------------------------
    pad = max(2, int(0.6 * space.f))
    for key, item in placed.items():
        spec = item["item"]
        if item["symbol"] is None:
            continue
        part = element_id(key)
        lines: list[tuple[str, str, dict[str, Any]]] = []
        if spec.get("tag") and key not in inside:
            lines.append(("tag", spec["tag"], {"bold": True}))
        if spec.get("text"):
            lines.append(("name", spec["text"], {"colour": pal["label"]}))
        words = symbols.state_words(symbols.get(item["symbol"]))
        state = bool(spec.get("on") and words)
        number = spec.get("value") if spec.get("value") is not None else spec.get("level")
        widths = [text_width(text, label_px, bool(more.get("bold"))) for _p, text, more in lines]
        if state:
            state_w = max(text_width(words[0], label_px), text_width(words[1], label_px))
            if spec.get("manual"):
                state_w += text_width(symbols.MANUAL_WORD, label_px, True)
            widths.append(state_w)
        elif spec.get("manual"):
            widths.append(text_width(symbols.MANUAL_WORD, label_px, True))
        if number is not None:
            n_words, n_bound, _info = page.number(number)
            widths.append(text_width(_text.sample(n_words) or "0", label_px, True))
        count = len(lines) + (1 if state or spec.get("manual") else 0) \
            + (1 if number is not None else 0)
        if count:
            w, h = max(widths), count * lh
            w += w % 2
            spot = places.beside(item["bounds"], w, h, pad, spec.get("label"))
            if spot is None:
                page.problem("the label of %s (%d by %d px) has no free place beside it: "
                             "every place lies across a pipe, on other equipment, on "
                             "another label or outside the diagram. Move the item, shorten "
                             "its texts or give the diagram more cells." % (key, w, h))
            else:
                x, y = spot
                places.take((x, y, x + w, y + h))
                for name, text, more in lines:
                    page.words("%s_%s" % (part, name), x, y, w, lh, text, "label",
                               more.get("colour"), align="center",
                               bold=bool(more.get("bold")))
                    y += lh
                if state or spec.get("manual"):
                    sw = w
                    if spec.get("manual"):
                        mw = text_width(symbols.MANUAL_WORD, label_px, True)
                        sw = w - mw
                        page.words(part + "_man", x + sw, y, mw, lh, symbols.MANUAL_WORD,
                                   "label", align="center", bold=True,
                                   invisible_variable=_not(spec["manual"]))
                    if state:
                        page.words(part + "_on", x, y, sw, lh, words[1], "label",
                                   align="center", invisible_variable=_not(spec["on"]))
                        page.words(part + "_off", x, y, sw, lh, words[0], "label",
                                   align="center", invisible_variable=spec["on"])
                    y += lh
                if number is not None:
                    page.words(part + "_value", x, y, w, lh, n_words, "label", align="center",
                               bold=True, text_variable=n_bound)

    # ---- pipe texts -------------------------------------------------------------
    for row in made["pipes"]:
        text = (row.get("pipe") or {}).get("label")
        if not text or row.get("problem"):
            continue
        path = row["path"]
        runs = sorted(((abs(b[0] - a[0]) + abs(b[1] - a[1]), -i)
                       for i, (a, b) in enumerate(zip(path, path[1:]))), reverse=True)
        a, b = path[-runs[0][1]], path[-runs[0][1] + 1]
        w, h = text_width(text, label_px), lh
        w += w % 2
        thin = (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
        mid = ((a[0] + b[0]) // 2, (a[1] + b[1]) // 2)
        spot = places.beside((mid[0] - 1, mid[1] - 1, mid[0] + 1, mid[1] + 1), w, h, pad + 2,
                             "above" if thin[1] == thin[3] else "right")
        if spot is None:
            page.problem("the text %r of pipe %d has no free place beside the pipe. Shorten "
                         "it or give the diagram more cells." % (text, row["n"]))
            continue
        places.take((spot[0], spot[1], spot[0] + w, spot[1] + h))
        page.words("pipe%d_text" % row["n"], spot[0], spot[1], w, h, text, "label",
                   pal["label"], align="center")

    # ---- what a touch opens, on top ---------------------------------------------
    for key, item in placed.items():
        spec = item["item"]
        if not spec.get("page"):
            continue
        part = element_id(key)
        b = item["bounds"]
        w, h = max(page.touch, int(b[2] - b[0])), max(page.touch, int(b[3] - b[1]))
        x, y = int((b[0] + b[2]) / 2 - w / 2), int((b[1] + b[3]) / 2 - h / 2)
        x = max(int(space.area[0]), min(x, int(space.area[2]) - w))
        y = max(int(space.area[1]), min(y, int(space.area[3]) - h))
        action = components.open_action(page, spec["page"], spec.get("instance"),
                                        "the item %s" % key)
        if action is not None:
            page.rect(part + "_open", x, y, w, h, actions=[action])

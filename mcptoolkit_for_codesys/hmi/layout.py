"""Where things go on a panel: the frame regions and the grid of tiles.

Every page of one HMI has the same frame: a title bar on top, the alarm
banner under it, the pages along the left (a rail) or along the bottom (a
tab bar, on a portrait or a narrow panel), and the commands in a bar at the
bottom of the content. What is left is the content area, divided into a
grid. A widget takes a rectangle of cells, `at = [column, row, columns,
rows]`, counted from 1.

Everything sits on the panel's grid step (8 px, 4 px on a panel under 480
on its short side), no cell is under 48 px in either direction, and all
numbers are whole pixels.
"""
from __future__ import annotations

from typing import Any

from . import tokens

MAX_COLUMNS, MAX_ROWS = 24, 16
# Under this height the alarm banner shares the top row with the title.
COMPACT_BELOW = 400
_DEFAULT_COLUMNS, _DEFAULT_ROWS = 12, 8


def _panel(spec: Any) -> dict[str, Any]:
    return spec if isinstance(spec, dict) and "k" in spec else tokens.panel(spec)


def _up(value: int, step: int) -> int:
    return ((int(value) + step - 1) // step) * step


def _down(value: int, step: int) -> int:
    return (int(value) // step) * step


def _box(x: int, y: int, width: int, height: int) -> dict[str, int]:
    return {"x": x, "y": y, "width": width, "height": height}


def shown(frame: dict[str, Any] | None, parts: dict[str, bool]) -> dict[str, Any] | None:
    """The regions of a frame that a page really has: a page that turns
    its title or its banner off has nothing there to keep clear of."""
    if frame is None:
        return None
    out = dict(frame)
    if not parts.get("title", True):
        out["top_bar"] = None
    if not parts.get("banner", True):
        out["banner"] = None
    return out


def regions(panel: Any, navigation: bool = True, commands: bool = True) -> dict[str, Any]:
    """The frame of a page on `panel`: canvas, top_bar, banner, navigation,
    command_bar and content, each {x, y, width, height}. `navigation` is
    False for an HMI of one page, `commands` False for a page without a
    command bar: the content then takes the room. A region that is not
    there is None."""
    p = _panel(panel)
    k, step, width, height = p["k"], p["step"], p["width"], p["height"]
    top = _up(tokens.space("top_bar", k), step)
    banner = _up(max(tokens.MIN_TOUCH_PX, p["banner_lines"] * tokens.space("banner_line", k)), step)
    compact = height < COMPACT_BELOW
    out: dict[str, Any] = {
        "canvas": _box(0, 0, width, height),
        "top_bar": _box(0, 0, width, top),
        "banner": _box(0, top, width, banner),
        "navigation": None, "command_bar": None,
        "navigation_kind": p["navigation"] if navigation else None,
        "compact": compact,
    }
    left, bottom = 0, height
    y = top + banner
    if compact:
        # A panel this low has no room for a line of its own for the
        # banner: the title keeps the left of the top row and the banner
        # takes the rest of it.
        split = _down(int(width * 0.4), step)
        top = max(top, _up(tokens.MIN_TOUCH_PX, step))
        out["top_bar"] = _box(0, 0, split, top)
        out["banner"] = _box(split, 0, width - split, top)
        y = top
    if navigation and p["navigation"] == "rail":
        rail = _up(tokens.space("rail", k), step)
        out["navigation"] = _box(0, y, rail, height - y)
        left = rail
    elif navigation:
        bar = _up(tokens.space("tab_bar", k), step)
        out["navigation"] = _box(0, height - bar, width, bar)
        bottom = height - bar
    if commands:
        bar = _up(tokens.space("command_bar", k), step)
        out["command_bar"] = _box(left, bottom - bar, width - left, bar)
        bottom -= bar
    out["content"] = _box(left, y, width - left, bottom - y)
    return out


def _spacing(p: dict[str, Any]) -> tuple[int, int]:
    step = p["step"]
    pad = max(step, _down(tokens.space("pad", p["k"]), step))
    gap = max(step, _down(tokens.space("gap", p["k"]), step))
    if p["height"] < COMPACT_BELOW:
        pad = min(pad, 2 * step)
    return pad, gap


def _most(length: int, gap: int, step: int, cell: int) -> int:
    """How many cells of at least `cell` px fit into `length`."""
    return max(0, (length + gap) // (cell + gap + step))


def largest_grid(panel: Any, navigation: bool = True, commands: bool = True) -> tuple[int, int]:
    """The finest grid whose cells are still 48 px or more both ways."""
    p = _panel(panel)
    content = regions(p, navigation, commands)["content"]
    pad, gap = _spacing(p)
    cols = _most(content["width"] - 2 * pad, gap, p["step"], tokens.MIN_TOUCH_PX)
    rows = _most(content["height"] - 2 * pad, gap, p["step"], tokens.MIN_TOUCH_PX)
    return min(MAX_COLUMNS, cols), min(MAX_ROWS, rows)


def default_grid(panel: Any) -> tuple[int, int]:
    """(columns, rows) for a panel: 12 by 8 where it fits, fewer on a small
    or a portrait panel. It is worked out for the full frame, with the
    navigation and the command bar, so every page of an HMI has one grid."""
    p = _panel(panel)
    content = regions(p)["content"]
    pad, gap = _spacing(p)
    k = p["k"]
    cols = _most(content["width"] - 2 * pad, gap, p["step"],
                 max(tokens.MIN_TOUCH_PX, int(72 * k)))
    rows = _most(content["height"] - 2 * pad, gap, p["step"],
                 max(tokens.MIN_TOUCH_PX, int(40 * k)))
    if cols < 1 or rows < 1:
        raise ValueError("The panel %s leaves no room for content inside the frame."
                         % p["name"])
    cols, rows = min(_DEFAULT_COLUMNS, cols), min(_DEFAULT_ROWS if not p["portrait"] else 12, rows)
    # An even number of columns divides into halves.
    if cols > 2 and cols % 2:
        cols -= 1
    return cols, rows


def check_grid(panel: Any, grid: Any, navigation: bool = True, commands: bool = True) -> tuple[int, int]:
    """`grid` as (columns, rows), or the default. Raises ValueError for a
    grid whose cells would be under 48 px, and says the finest one that fits."""
    p = _panel(panel)
    if grid is None:
        return default_grid(p)
    if (not isinstance(grid, (list, tuple)) or len(grid) != 2
            or any(isinstance(n, bool) or not isinstance(n, int) or n < 1 for n in grid)):
        raise ValueError("A grid is [columns, rows], two whole numbers from 1, got %r." % (grid,))
    cols, rows = grid
    most_c, most_r = largest_grid(p, navigation, commands)
    if cols > most_c or rows > most_r:
        raise ValueError(
            "A grid of %d by %d on the panel %s gives cells under 48 px, too small for a "
            "finger. The finest grid that fits is %d by %d."
            % (cols, rows, p["name"], most_c, most_r))
    return cols, rows


def _edges(origin: int, length: int, count: int, gap: int, step: int) -> list[int]:
    pitch = (length + gap) / float(count)
    return [origin + _down(int(i * pitch + 1e-6), step) for i in range(count + 1)]


def tile(panel: Any, at: Any, grid: Any = None, navigation: bool = True,
         commands: bool = True) -> dict[str, int]:
    """The rectangle of a widget at `at = [column, row, columns, rows]`,
    counted from 1. Raises ValueError when it leaves the grid."""
    p = _panel(panel)
    cols, rows = check_grid(p, grid, navigation, commands)
    if (not isinstance(at, (list, tuple)) or len(at) != 4
            or any(isinstance(n, bool) or not isinstance(n, int) for n in at)):
        raise ValueError("`at` is [column, row, columns, rows], four whole numbers, got %r."
                         % (at,))
    c, r, w, h = at
    if c < 1 or r < 1 or w < 1 or h < 1 or c + w - 1 > cols or r + h - 1 > rows:
        raise ValueError("`at` %r leaves the grid of %d columns by %d rows. Columns and "
                         "rows count from 1." % (list(at), cols, rows))
    content = regions(p, navigation, commands)["content"]
    pad, gap = _spacing(p)
    xs = _edges(content["x"] + pad, content["width"] - 2 * pad, cols, gap, p["step"])
    ys = _edges(content["y"] + pad, content["height"] - 2 * pad, rows, gap, p["step"])
    return _box(xs[c - 1], ys[r - 1], xs[c - 1 + w] - gap - xs[c - 1],
                ys[r - 1 + h] - gap - ys[r - 1])


def cells(at: Any) -> set[tuple[int, int]]:
    c, r, w, h = at
    return {(col, row) for col in range(c, c + w) for row in range(r, r + h)}


def describe(panel: Any) -> dict[str, Any]:
    """One row of the panel table with everything worked out: the panel,
    its default grid, the frame regions, the type sizes and the spacings."""
    p = _panel(panel)
    cols, rows = default_grid(p)
    return {"panel": p, "grid": [cols, rows], "regions": regions(p),
            "cell": tile(p, [1, 1, 1, 1]), "type": tokens.type_scale(p["k"]),
            "spacing": tokens.spacing(p["k"])}


def panel_table() -> list[dict[str, Any]]:
    return [describe(name) for name in tokens.panel_names()]

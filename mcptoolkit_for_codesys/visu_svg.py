"""A picture of a visualization, drawn from its element list.

This is a sketch for checking a layout, not CODESYS's own rendering:
positions, sizes, colours, texts and fonts are those of the elements, while
switches, lamps and images are drawn as simple placeholders.
"""
from __future__ import annotations

from html import escape
from typing import Any

_ANCHOR = {0: "start", 1: "middle", 2: "end"}


def _color(value: Any, default: str) -> tuple[str, float]:
    """An SVG colour and its opacity from '#RRGGBB' or '#AARRGGBB'."""
    if isinstance(value, str) and value.startswith("#") and len(value) == 9:
        return "#" + value[3:], round(int(value[1:3], 16) / 255.0, 3)
    if isinstance(value, str) and value.startswith("#") and len(value) == 7:
        return value, 1.0
    if value == "transparent":
        return "#FFFFFF", 0.0
    return default, 1.0


def _box(el: dict[str, Any]) -> tuple[float, float, float, float]:
    points = el.get("points")
    if points:
        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)
    return (float(el.get("x") or 0), float(el.get("y") or 0),
            float(el.get("width") or 0), float(el.get("height") or 0))


def size_of(elements: list[dict[str, Any]]) -> tuple[int, int]:
    right = bottom = 0.0
    for el in elements:
        x, y, w, h = _box(el)
        right, bottom = max(right, x + w), max(bottom, y + h)
    return int(right) + 20, int(bottom) + 20


def _label(el: dict[str, Any], x: float, y: float, w: float, h: float, fallback: str = "") -> str:
    text = el.get("text") or fallback
    if not text:
        return ""
    font = el.get("font") or {}
    size = float(font.get("size") or 12)
    fill, _ = _color(font.get("color"), "#000000")
    align = el.get("h_align") if isinstance(el.get("h_align"), int) else 1
    tx = {0: x + 4, 1: x + w / 2, 2: x + w - 4}.get(align, x + w / 2)
    # A text at the top or the bottom of its box is drawn there.
    line = size * 1.2
    ty = {0: y + line / 2, "top": y + line / 2, 2: y + h - line / 2,
          "bottom": y + h - line / 2}.get(el.get("v_align"), y + h / 2)
    weight = ' font-weight="bold"' if font.get("bold") else ""
    style = ' font-style="italic"' if font.get("italic") else ""
    return ('<text x="%g" y="%g" font-family="%s" font-size="%g" fill="%s" '
            'text-anchor="%s" dominant-baseline="central"%s%s>%s</text>' % (
                tx, ty, escape(str(font.get("name") or "Arial"), quote=True), size,
                fill, _ANCHOR.get(align, "middle"), weight, style, escape(str(text))))


def _title(el: dict[str, Any]) -> str:
    parts = ["%s %s" % (el.get("type"), el.get("name") or el.get("id"))]
    for key in ("text_variable", "variable", "alarm_variable", "invisible_variable",
                "toggle_variable", "tap_variable", "switch_variable"):
        if el.get(key):
            parts.append("%s: %s" % (key, el[key]))
    return "<title>%s</title>" % escape(" | ".join(parts))


def render(elements: list[dict[str, Any]], name: str = "") -> str:
    """The elements as one SVG document, in drawing order."""
    width, height = size_of(elements)
    out = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" '
           'viewBox="0 0 %d %d">' % (width, height, width, height),
           '<rect width="100%" height="100%" fill="#F0F0F0"/>']
    if name:
        out.append("<desc>%s</desc>" % escape(name))
    for el in elements:
        kind = str(el.get("type") or "")
        x, y, w, h = _box(el)
        stroke_w = el.get("line_width") or 1
        fill, fill_o = _color(el.get("fill_color"), "#FFFFFF")
        stroke, stroke_o = _color(el.get("frame_color") or el.get("color"), "#000000")
        shape = 'fill="%s" fill-opacity="%g" stroke="%s" stroke-opacity="%g" stroke-width="%g"' % (
            fill, fill_o, stroke, stroke_o, stroke_w)
        out.append("<g>" + _title(el))
        if kind in ("Rectangle", "RoundedRectangle"):
            radius = ' rx="8"' if kind == "RoundedRectangle" else ""
            out.append('<rect x="%g" y="%g" width="%g" height="%g"%s %s/>' % (x, y, w, h, radius, shape))
            out.append(_label(el, x, y, w, h))
        elif kind == "Ellipse":
            out.append('<ellipse cx="%g" cy="%g" rx="%g" ry="%g" %s/>' % (
                x + w / 2, y + h / 2, w / 2, h / 2, shape))
            out.append(_label(el, x, y, w, h))
        elif kind == "Button":
            face, _ = _color(el.get("color"), "#D0D0D0")
            out.append('<rect x="%g" y="%g" width="%g" height="%g" rx="3" fill="%s" '
                       'stroke="#404040" stroke-width="1"/>' % (x, y, w, h, face))
            out.append(_label(el, x, y, w, h))
        elif kind in ("Line", "Polyline", "BezierCurve", "Polygon"):
            points = " ".join("%g,%g" % (p[0], p[1]) for p in el.get("points") or [])
            line, _ = _color(el.get("color") or el.get("frame_color"), "#000000")
            if kind == "Polygon":
                out.append('<polygon points="%s" %s/>' % (points, shape))
            else:
                out.append('<polyline points="%s" fill="none" stroke="%s" stroke-width="%g"/>'
                           % (points, line, stroke_w))
            out.append(_label(el, x, y, w, h))
        elif kind == "Pie":
            out.append('<ellipse cx="%g" cy="%g" rx="%g" ry="%g" %s stroke-dasharray="4 2"/>' % (
                x + w / 2, y + h / 2, w / 2, h / 2, shape))
            out.append(_label(el, x, y, w, h))
        elif kind.startswith("Lamp"):
            out.append('<ellipse cx="%g" cy="%g" rx="%g" ry="%g" fill="#7CCB7C" stroke="#404040"/>'
                       % (x + w / 2, y + h / 2, w / 2, h / 2))
        elif kind == "Frame":
            out.append('<rect x="%g" y="%g" width="%g" height="%g" fill="none" stroke="#808080" '
                       'stroke-dasharray="6 3"/>' % (x, y, w, h))
            out.append(_label({"font": {"size": 11, "color": "#606060"}}, x, y, w, h,
                              "Frame " + str(el.get("name") or "")))
        else:
            out.append('<rect x="%g" y="%g" width="%g" height="%g" fill="#E0E0E0" stroke="#808080"/>'
                       % (x, y, w, h))
            out.append(_label({"font": {"size": 10, "color": "#404040"}}, x, y, w, h, kind))
        out.append("</g>")
    out.append("</svg>")
    return "\n".join(part for part in out if part)


def overlaps(elements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pairs of elements whose boxes overlap without one containing the
    other: usually a layout slip. Frames, lines and zero-size boxes are
    left out. This is rule T4 of the design check (hmi/check.py)."""
    from .hmi import check
    return check.overlap_pairs(elements)


# ---------------------------------------------------------------------------
# Design checks, after the guide codesys://guide/hmi-design
# ---------------------------------------------------------------------------

def contrast(a: str, b: str) -> float | None:
    """Contrast ratio of two colours, 1 to 21, as WCAG defines it."""
    from .hmi import tokens
    if not all(isinstance(c, str) and c.startswith("#") and len(c) in (7, 9) for c in (a, b)):
        return None
    return tokens.contrast(a, b)


def design_notes(elements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What on this screen departs from the HMI design guide. Advice, not
    errors: each note names the element and says what to do.

    The checks themselves live in the design check now (hmi/check.py), with
    rule ids, severities and many more rules: `codesys.hmi.check` runs all
    of them. This gives the notes this function has always given, each
    with the id of its rule."""
    from .hmi import check
    return check.legacy_notes(elements)

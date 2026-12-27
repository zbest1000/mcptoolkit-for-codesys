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
    weight = ' font-weight="bold"' if font.get("bold") else ""
    style = ' font-style="italic"' if font.get("italic") else ""
    return ('<text x="%g" y="%g" font-family="%s" font-size="%g" fill="%s" '
            'text-anchor="%s" dominant-baseline="central"%s%s>%s</text>' % (
                tx, y + h / 2, escape(str(font.get("name") or "Arial"), quote=True), size,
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
    left out."""
    boxes = []
    for el in elements:
        if str(el.get("type")) in ("Frame", "Line", "Polyline", "BezierCurve"):
            continue
        x, y, w, h = _box(el)
        if w > 0 and h > 0:
            boxes.append((el, x, y, x + w, y + h))
    found = []
    for i, (a, ax1, ay1, ax2, ay2) in enumerate(boxes):
        for b, bx1, by1, bx2, by2 in boxes[i + 1:]:
            if ax1 >= bx2 or bx1 >= ax2 or ay1 >= by2 or by1 >= ay2:
                continue
            a_in_b = ax1 >= bx1 and ay1 >= by1 and ax2 <= bx2 and ay2 <= by2
            b_in_a = bx1 >= ax1 and by1 >= ay1 and bx2 <= ax2 and by2 <= ay2
            if a_in_b or b_in_a:
                continue
            found.append({"a": a.get("name") or a.get("id"), "b": b.get("name") or b.get("id")})
    return found


# ---------------------------------------------------------------------------
# Design checks, after the guide codesys://guide/hmi-design
# ---------------------------------------------------------------------------

def _rgb(value: Any) -> tuple[int, int, int, int] | None:
    if not (isinstance(value, str) and value.startswith("#") and len(value) in (7, 9)):
        return None
    digits = value[1:]
    alpha = 255
    if len(digits) == 8:
        alpha, digits = int(digits[:2], 16), digits[2:]
    return int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16), alpha


def _luminance(rgb: tuple[int, int, int, int]) -> float:
    def channel(c: int) -> float:
        v = c / 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * channel(rgb[0]) + 0.7152 * channel(rgb[1]) + 0.0722 * channel(rgb[2])


def contrast(a: str, b: str) -> float | None:
    """Contrast ratio of two colours, 1 to 21, as WCAG defines it."""
    ra, rb = _rgb(a), _rgb(b)
    if ra is None or rb is None:
        return None
    la, lb = _luminance(ra), _luminance(rb)
    return round((max(la, lb) + 0.05) / (min(la, lb) + 0.05), 2)


def _signal_colour(value: Any) -> str | None:
    """'red', 'orange', 'yellow' or 'green' when the colour is a strong one
    of those: the colours an operator reads as a state or an alarm."""
    rgb = _rgb(value)
    if rgb is None or rgb[3] < 128:
        return None
    r, g, b = rgb[0] / 255.0, rgb[1] / 255.0, rgb[2] / 255.0
    high, low = max(r, g, b), min(r, g, b)
    if high < 0.5 or high - low < 0.45:
        return None
    if high == r:
        hue = (60 * ((g - b) / (high - low))) % 360
    elif high == g:
        hue = 60 * ((b - r) / (high - low)) + 120
    else:
        hue = 60 * ((r - g) / (high - low)) + 240
    if hue < 15 or hue >= 345:
        return "red"
    if hue < 45:
        return "orange"
    if hue < 70:
        return "yellow"
    if 90 <= hue < 160:
        return "green"
    return None


def design_notes(elements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What on this screen departs from the HMI design guide. Advice, not
    errors: each note names the element and says what to do."""
    notes: list[dict[str, Any]] = []

    def note(el: dict[str, Any] | None, text: str) -> None:
        row: dict[str, Any] = {"note": text}
        if el is not None:
            row["element"] = el.get("name") or el.get("id")
        notes.append(row)

    fills = set()
    for el in elements:
        kind = str(el.get("type") or "")
        x, y, w, h = _box(el)
        operated = kind == "Button" or el.get("tap_variable") or el.get("toggle_variable") \
            or kind.endswith("Switch")
        if operated and w and h and (w < 40 or h < 40):
            note(el, "is %gx%g: too small for a finger. Make it 48x48 or more." % (w, h))
        font = el.get("font") or {}
        text = el.get("text")
        if text and font.get("size") and float(font["size"]) < 10:
            note(el, "text is %g pt. Use 10 or more; 11 to 12 for labels, 14 to 16 for values."
                 % float(font["size"]))
        fill = el.get("fill_color")
        fill_rgb = _rgb(fill)
        if text and kind in ("Rectangle", "RoundedRectangle", "Ellipse") and fill_rgb \
                and fill_rgb[3] >= 128 and font.get("color"):
            ratio = contrast(fill, font["color"])
            if ratio is not None and ratio < 4.5:
                note(el, "text contrast is %g to 1 against its fill. It needs 4.5 to 1." % ratio)
        if text and kind == "Button" and el.get("color"):
            ratio = contrast(el["color"], font.get("color") or "#000000")
            if ratio is not None and ratio < 4.5:
                note(el, "text contrast is %g to 1 against the button. It needs 4.5 to 1. "
                         "The CODESYS default button is dark grey: set `color`, for "
                         "example #F2F2F2." % ratio)
        signal = _signal_colour(fill)
        if signal and not el.get("alarm_variable"):
            if signal == "green":
                note(el, "is filled green. Do not colour by state: show running by "
                         "brightness and a word, and keep colour for alarms.")
            else:
                note(el, "is filled %s without an alarm. Keep red, orange and yellow "
                         "for alarms (alarm_fill_color with alarm_variable)." % signal)
        if fill_rgb and fill_rgb[3] >= 128:
            fills.add(fill.upper()[-6:])
        if isinstance(text, str) and "%" in text.replace("%%", "") and not el.get("text_variable"):
            note(el, "text has a placeholder (%s) but no text_variable." % text)
        if el.get("text_variable") and isinstance(text, str) and "%" not in text.replace("%%", ""):
            note(el, "has a text_variable but its text has no placeholder such as %d or %2.1f.")
        bound = any(el.get(k) for k in ("text_variable", "variable", "alarm_variable",
                                        "tap_variable", "toggle_variable"))
        if (bound or operated) and str(el.get("name") or "").startswith("GenElemInst_"):
            note(el, "is bound or operated but has no name. Give it one.")
    if len(fills) > 6:
        note(None, "The screen uses %d fill colours. Keep to about six, alarm colours included."
             % len(fills))

    # Edges that almost line up.
    for axis, label in ((0, "left edges"), (1, "top edges")):
        edges = sorted(((_box(el)[axis], i, el) for i, el in enumerate(elements)
                        if not el.get("points")), key=lambda row: row[:2])
        for (a, _i, el_a), (b, _j, el_b) in zip(edges, edges[1:]):
            if 0 < b - a <= 3:
                note(el_b, "%s of this and %s differ by %g px. Align them."
                     % (label, el_a.get("name") or el_a.get("id"), b - a))
    return notes

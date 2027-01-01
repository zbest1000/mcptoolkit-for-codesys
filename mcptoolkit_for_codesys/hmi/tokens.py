"""Design tokens: colours, type, spacing, panel scaling and the panels.

The default palette is the one of the guide `codesys://guide/hmi-design`:
grey is normal and saturated colour is kept for alarms (ISA-101). Every
palette names the pairs of colours it puts on top of each other, and
`palette_problems` checks each pair, so a palette cannot lose its contrast
without a test failing.

Sizes are pixels. CODESYS font sizes are pixels too (measured on V3.5 SP22:
Arial at size 40 draws 40 px tall), so 10 pt is 14 px at 96 dpi.
"""
from __future__ import annotations

import math
from typing import Any

# ---------------------------------------------------------------------------
# Colour arithmetic
# ---------------------------------------------------------------------------

# The colour names the visualization tools take (scripts/_codesys_helpers.py).
COLOR_NAMES = {
    "black": (0, 0, 0), "white": (255, 255, 255), "red": (255, 0, 0),
    "green": (0, 160, 0), "blue": (0, 0, 255), "yellow": (255, 255, 0),
    "orange": (255, 140, 0), "gray": (128, 128, 128), "grey": (128, 128, 128),
    "lightgray": (211, 211, 211), "lightgrey": (211, 211, 211),
    "darkgray": (64, 64, 64), "darkgrey": (64, 64, 64),
    "cyan": (0, 255, 255), "magenta": (255, 0, 255),
}

_HEX = "0123456789abcdefABCDEF"


def rgba(value: Any) -> tuple[int, int, int, int] | None:
    """(red, green, blue, alpha) of a colour in any form the visualization
    tools take or give back: '#RRGGBB', '#AARRGGBB', a name, 'transparent',
    [r, g, b] or [a, r, g, b]. None when it is not a colour."""
    if isinstance(value, str):
        text = value.strip()
        if text.lower() == "transparent":
            return (255, 255, 255, 0)
        if text.lower() in COLOR_NAMES:
            return COLOR_NAMES[text.lower()] + (255,)
        if text.startswith("#") and len(text) in (7, 9) and all(c in _HEX for c in text[1:]):
            digits = text[1:]
            alpha = 255
            if len(digits) == 8:
                alpha, digits = int(digits[:2], 16), digits[2:]
            return int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16), alpha
        return None
    if isinstance(value, (list, tuple)) and len(value) in (3, 4):
        try:
            parts = [int(v) for v in value]
        except (TypeError, ValueError):
            return None
        if any(p < 0 or p > 255 for p in parts):
            return None
        if len(parts) == 3:
            return parts[0], parts[1], parts[2], 255
        return parts[1], parts[2], parts[3], parts[0]
    return None


def hex_of(value: Any) -> str | None:
    """'#RRGGBB' in capitals, or None when `value` is not a colour."""
    c = rgba(value)
    return None if c is None else "#%02X%02X%02X" % c[:3]


def opaque(value: Any) -> bool:
    c = rgba(value)
    return c is not None and c[3] >= 128


def luminance(value: Any) -> float | None:
    """Relative luminance, 0 to 1, as WCAG defines it."""
    c = rgba(value)
    if c is None:
        return None

    def channel(part: int) -> float:
        v = part / 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * channel(c[0]) + 0.7152 * channel(c[1]) + 0.0722 * channel(c[2])


def contrast(a: Any, b: Any) -> float | None:
    """Contrast ratio of two colours, 1 to 21, as WCAG defines it."""
    la, lb = luminance(a), luminance(b)
    if la is None or lb is None:
        return None
    return round((max(la, lb) + 0.05) / (min(la, lb) + 0.05), 2)


def hue(value: Any) -> tuple[float, float, float] | None:
    """(hue in degrees, chroma 0 to 1, brightest channel 0 to 1)."""
    c = rgba(value)
    if c is None:
        return None
    r, g, b = c[0] / 255.0, c[1] / 255.0, c[2] / 255.0
    high, low = max(r, g, b), min(r, g, b)
    chroma = high - low
    if chroma == 0:
        return 0.0, 0.0, high
    if high == r:
        angle = (60 * ((g - b) / chroma)) % 360
    elif high == g:
        angle = 60 * ((b - r) / chroma) + 120
    else:
        angle = 60 * ((r - g) / chroma) + 240
    return angle % 360, chroma, high


def hue_distance(a: Any, b: Any) -> float | None:
    ha, hb = hue(a), hue(b)
    if ha is None or hb is None:
        return None
    d = abs(ha[0] - hb[0]) % 360
    return min(d, 360 - d)


def signal_colour(value: Any) -> str | None:
    """'red', 'orange', 'yellow', 'magenta' or 'green' when the colour is
    one an operator reads as an alarm or as a state. None for greys, blues
    and pale or dark colours."""
    c = rgba(value)
    if c is None or c[3] < 128:
        return None
    angle, chroma, high = hue(value)  # type: ignore[misc]
    # Green has a floor of its own: the greens people use for "running"
    # (#4CAF50, #2E7D32, #66BB6A, #90EE90, #006400) are darker or paler
    # than the alarm colours, and an operator still reads them as green.
    if 90 <= angle < 160 and chroma >= 0.25 and high >= 0.3:
        return "green"
    if high < 0.5 or chroma < 0.45:
        return None
    if angle < 15 or angle >= 345:
        return "red"
    if angle < 38:
        return "orange"
    if angle < 70:
        return "yellow"
    if 90 <= angle < 160:
        return "green"
    if 270 <= angle < 345:
        return "magenta"
    return None


ALARM_FAMILIES = ("red", "orange", "yellow", "magenta")


def grey(value: Any) -> str | None:
    """The grey a colour becomes on a greyscale screen or print, '#RRGGBB'.
    It keeps the luminance, so the contrast of two greys is the contrast a
    person without colour vision has between the two colours."""
    lum = luminance(value)
    if lum is None:
        return None
    v = lum * 12.92 if lum <= 0.0031308 else 1.055 * (lum ** (1 / 2.4)) - 0.055
    part = max(0, min(255, int(v * 255 + 0.5)))
    return "#%02X%02X%02X" % (part, part, part)


# Two states whose greys are closer than this look the same without colour.
GREY_DISTINCT = 1.3

# ---------------------------------------------------------------------------
# Palettes
# ---------------------------------------------------------------------------

TEXT_CONTRAST = 4.5
GRAPHIC_CONTRAST = 3.0

# Alarm shapes, one per priority, so that a priority is never told by
# colour alone. The symbol module draws them.
ALARM_SHAPES = ("square", "triangle", "inverted_triangle", "diamond")
ALARM_NAMES = ("Critical", "High", "Medium", "Low")
ALARM_MEANS = ("Act now", "Act soon", "Act this shift", "Tell maintenance")


def _alarms(colours: tuple[str, str, str, str], on: tuple[str, str, str, str]) -> list[dict[str, Any]]:
    return [{"priority": i + 1, "name": ALARM_NAMES[i], "means": ALARM_MEANS[i],
             "color": colours[i], "on_color": on[i], "shape": ALARM_SHAPES[i]}
            for i in range(4)]


_ROLES = (
    "background", "panel", "line", "equip_off", "equip_on", "text", "label",
    "button", "button_text", "button_outline", "entry", "entry_text",
    "entry_outline", "selection", "selection_text", "alarm_outline",
    "track", "pointer",
)

# What lies on what. Text pairs need 4.5 to 1, graphic pairs 3 to 1.
TEXT_PAIRS = (
    ("text", "background"), ("text", "panel"), ("label", "background"),
    ("label", "panel"), ("button_text", "button"), ("entry_text", "entry"),
    ("selection_text", "selection"), ("text", "equip_off"), ("text", "track"),
)
GRAPHIC_PAIRS = (
    ("line", "background"), ("line", "panel"), ("line", "equip_off"),
    ("line", "equip_on"), ("button_outline", "background"),
    ("button_outline", "panel"), ("entry_outline", "entry"),
    ("entry_outline", "panel"), ("selection", "background"),
    ("selection", "panel"), ("alarm_outline", "background"),
    ("alarm_outline", "panel"), ("pointer", "track"), ("pointer", "panel"),
)

PALETTES: dict[str, dict[str, Any]] = {
    "isa101": {
        "name": "isa101", "title": "ISA-101 light", "min_text_contrast": 4.5,
        "background": "#D9D9D9", "panel": "#E6E6E6", "line": "#5A5A5A",
        "equip_off": "#BFBFBF", "equip_on": "#FFFFFF",
        "text": "#1A1A1A", "label": "#4D4D4D",
        "button": "#F2F2F2", "button_text": "#1A1A1A", "button_outline": "#5A5A5A",
        "entry": "#FFFFFF", "entry_text": "#1A1A1A", "entry_outline": "#1A1A1A",
        "selection": "#2F6DB5", "selection_text": "#FFFFFF",
        "alarm_outline": "#1A1A1A", "track": "#BFBFBF", "pointer": "#1A1A1A",
        "alarms": _alarms(("#D32F2F", "#F57C00", "#FBC02D", "#7B1FA2"),
                          ("#FFFFFF", "#1A1A1A", "#1A1A1A", "#FFFFFF")),
    },
    "isa101_dark": {
        "name": "isa101_dark", "title": "ISA-101 dark", "min_text_contrast": 4.5,
        "background": "#262626", "panel": "#333333", "line": "#E6E6E6",
        "equip_off": "#404040", "equip_on": "#808080",
        "text": "#F2F2F2", "label": "#BFBFBF",
        "button": "#4D4D4D", "button_text": "#F2F2F2", "button_outline": "#A6A6A6",
        "entry": "#1A1A1A", "entry_text": "#F2F2F2", "entry_outline": "#F2F2F2",
        "selection": "#5B9BE0", "selection_text": "#1A1A1A",
        "alarm_outline": "#F2F2F2", "track": "#404040", "pointer": "#F2F2F2",
        "alarms": _alarms(("#FF5252", "#FF9100", "#FFD600", "#D05CE3"),
                          ("#1A1A1A", "#1A1A1A", "#1A1A1A", "#1A1A1A")),
    },
    "isa101_contrast": {
        "name": "isa101_contrast", "title": "ISA-101 high contrast",
        "min_text_contrast": 7.0,
        "background": "#000000", "panel": "#1A1A1A", "line": "#FFFFFF",
        "equip_off": "#1A1A1A", "equip_on": "#808080",
        "text": "#FFFFFF", "label": "#E6E6E6",
        "button": "#000000", "button_text": "#FFFFFF", "button_outline": "#FFFFFF",
        "entry": "#FFFFFF", "entry_text": "#000000", "entry_outline": "#FFFFFF",
        "selection": "#66B2FF", "selection_text": "#000000",
        "alarm_outline": "#FFFFFF", "track": "#333333", "pointer": "#FFFFFF",
        "alarms": _alarms(("#FF4D4D", "#FF9E1F", "#FFE600", "#E070FF"),
                          ("#000000", "#000000", "#000000", "#000000")),
    },
}
DEFAULT_PALETTE = "isa101"

# In the high contrast palette the entry field is white on a dark panel, so
# its outline is told from the field by the panel, not by the outline.
_PAIR_EXCEPT = {("isa101_contrast", "entry_outline", "entry")}


def palette_pairs(palette: dict[str, Any]) -> list[dict[str, Any]]:
    """Every pair of colours the palette puts on top of each other, with the
    contrast it has and the contrast it needs."""
    rows = []
    need_text = float(palette.get("min_text_contrast") or TEXT_CONTRAST)
    for front, back in TEXT_PAIRS:
        rows.append({"front": front, "back": back, "kind": "text", "needs": need_text,
                     "contrast": contrast(palette[front], palette[back])})
    for front, back in GRAPHIC_PAIRS:
        if (palette.get("base") or palette["name"], front, back) in _PAIR_EXCEPT:
            continue
        rows.append({"front": front, "back": back, "kind": "graphic",
                     "needs": GRAPHIC_CONTRAST,
                     "contrast": contrast(palette[front], palette[back])})
    for alarm in palette["alarms"]:
        label = "alarm %d" % alarm["priority"]
        rows.append({"front": label + " text", "back": label, "kind": "text",
                     "needs": TEXT_CONTRAST,
                     "contrast": contrast(alarm["on_color"], alarm["color"])})
    return rows


def palette_problems(palette: dict[str, Any]) -> list[str]:
    """What is wrong with a palette, as sentences. Empty for a good one."""
    out = []
    for role in _ROLES:
        if hex_of(palette.get(role)) is None:
            out.append("%s is not a colour: %r." % (role, palette.get(role)))
    if out:
        return out
    for row in palette_pairs(palette):
        if row["contrast"] is None or row["contrast"] < row["needs"]:
            out.append("%s on %s has a contrast of %s to 1. It needs %g to 1."
                       % (row["front"], row["back"], row["contrast"], row["needs"]))
    states = contrast(palette["equip_on"], palette["equip_off"])
    if states is None or states < GREY_DISTINCT:
        out.append("equip_on and equip_off have a contrast of %s to 1. Running and "
                   "stopped are told by brightness and need %g to 1." % (states, GREY_DISTINCT))
    out.extend(alarm_problems(palette["alarms"]))
    families = {signal_colour(a["color"]) for a in palette["alarms"]}
    for role in _ROLES:
        family = signal_colour(palette[role])
        if family in families:
            out.append("%s (%s) reads as the %s alarm colour. Alarm colours are used "
                       "for alarms only." % (role, palette[role], family))
        elif family == "green":
            out.append("%s (%s) is a strong green. Green reads as a state; show a "
                       "state by brightness and a word." % (role, palette[role]))
    return out


def alarm_problems(alarms: list[dict[str, Any]]) -> list[str]:
    """Rule C5: every priority has its own colour and its own shape, and
    each colour is a strong alarm colour of its own family."""
    out = []
    seen_colour: dict[str, int] = {}
    seen_family: dict[str, int] = {}
    seen_shape: dict[str, int] = {}
    for alarm in alarms:
        number = alarm.get("priority")
        colour = hex_of(alarm.get("color"))
        shape = str(alarm.get("shape") or "")
        if colour is None:
            out.append("Alarm priority %s has no colour." % number)
            continue
        if not shape:
            out.append("Alarm priority %s has no shape. Colour alone does not tell "
                       "a priority." % number)
        family = signal_colour(colour)
        if colour in seen_colour:
            out.append("Alarm priorities %s and %s share the colour %s."
                       % (seen_colour[colour], number, colour))
        elif family is None or family == "green":
            out.append("Alarm priority %s uses %s, which does not read as an alarm "
                       "colour. Use a strong red, orange, yellow or magenta."
                       % (number, colour))
        elif family in seen_family:
            out.append("Alarm priorities %s and %s are both %s (%s). Give each "
                       "priority a colour of its own family."
                       % (seen_family[family], number, family, colour))
        seen_colour.setdefault(colour, number)
        if family:
            seen_family.setdefault(family, number)
        if shape and shape in seen_shape:
            out.append("Alarm priorities %s and %s share the shape %s."
                       % (seen_shape[shape], number, shape))
        if shape:
            seen_shape.setdefault(shape, number)
    return out


class PaletteError(ValueError):
    """A palette that is refused. `problems` says why, `fix` what to do."""

    def __init__(self, problems: list[str], fix: str):
        ValueError.__init__(self, " ".join(problems) + " " + fix)
        self.problems = problems
        self.fix = fix


# An accent this close in hue to an alarm colour could be taken for it.
ACCENT_HUE_DISTANCE = 30.0


def accent_problems(accent: Any, base: str = DEFAULT_PALETTE) -> list[str]:
    """Why a brand accent is refused on the palette `base`. Empty when it
    can be used."""
    if base not in PALETTES:
        return ["There is no palette %r. There are: %s." % (base, ", ".join(sorted(PALETTES)))]
    colour = hex_of(accent)
    if colour is None or not opaque(accent):
        return ["The accent %r is not a colour. Give it as '#RRGGBB'." % (accent,)]
    palette = PALETTES[base]
    out = []
    family = signal_colour(colour)
    if family == "green":
        out.append("The accent %s is a strong green. An operator reads green as "
                   "'running', and this layer never shows a state by colour." % colour)
    elif family is not None:
        out.append("The accent %s reads as %s, an alarm colour." % (colour, family))
    angle, chroma, _high = hue(colour)  # type: ignore[misc]
    if chroma >= 0.2 and family is None:
        for alarm in palette["alarms"]:
            distance = hue_distance(colour, alarm["color"])
            if distance is not None and distance < ACCENT_HUE_DISTANCE:
                out.append("The accent %s is %d degrees of hue from the colour of alarm "
                           "priority %d (%s). It needs %d or more."
                           % (colour, int(distance), alarm["priority"], alarm["color"],
                              int(ACCENT_HUE_DISTANCE)))
                break
    for back in ("background", "panel"):
        ratio = contrast(colour, palette[back])
        if ratio is not None and ratio < GRAPHIC_CONTRAST:
            out.append("The accent %s has a contrast of %s to 1 against the %s (%s). "
                       "It needs %g to 1." % (colour, ratio, back, palette[back],
                                              GRAPHIC_CONTRAST))
    best = max(contrast(colour, "#FFFFFF") or 0, contrast(colour, "#1A1A1A") or 0)
    if best < TEXT_CONTRAST:
        out.append("Neither white nor black text reaches 4.5 to 1 on the accent %s." % colour)
    return out


ACCENT_FIX = ("Pick a blue, a teal or a muted tone of the brand colour that is dark "
              "enough on a light palette and light enough on a dark one, or use the "
              "plain isa101 palette.")


def brand_palette(accent: Any, base: str = DEFAULT_PALETTE) -> dict[str, Any]:
    """The palette `base` with the brand's accent on selection and the
    primary button. Raises PaletteError when the accent could be taken for
    an alarm colour or for a state, or is too weak to see."""
    problems = accent_problems(accent, base)
    if problems:
        raise PaletteError(problems, ACCENT_FIX)
    colour = hex_of(accent)
    palette = dict(PALETTES[base])
    palette["alarms"] = [dict(a) for a in palette["alarms"]]
    palette.update({"name": "brand", "base": base, "title": "Brand on " + PALETTES[base]["title"],
                    "accent": colour, "selection": colour})
    white, black = contrast(colour, "#FFFFFF") or 0, contrast(colour, "#1A1A1A") or 0
    palette["selection_text"] = "#FFFFFF" if white >= black else "#1A1A1A"
    return palette


def palette(spec: Any = None) -> dict[str, Any]:
    """The palette a screen description names: a name, or
    {"brand": {"accent": "#RRGGBB", "base": "isa101"}}. Raises PaletteError."""
    if spec is None:
        return PALETTES[DEFAULT_PALETTE]
    if isinstance(spec, str):
        if spec not in PALETTES:
            raise PaletteError(["There is no palette %r." % spec],
                               "Use one of: %s, or {\"brand\": {\"accent\": \"#RRGGBB\"}}."
                               % ", ".join(sorted(PALETTES)))
        return PALETTES[spec]
    if isinstance(spec, dict) and isinstance(spec.get("brand"), dict):
        brand = spec["brand"]
        return brand_palette(brand.get("accent"), brand.get("base") or DEFAULT_PALETTE)
    raise PaletteError(["The palette %r is not understood." % (spec,)],
                       "Use a palette name or {\"brand\": {\"accent\": \"#RRGGBB\"}}.")


def alarm(palette_: dict[str, Any], priority: int) -> dict[str, Any]:
    for row in palette_["alarms"]:
        if row["priority"] == priority:
            return row
    raise ValueError("Alarm priorities are 1 to 4, got %r." % (priority,))


# ---------------------------------------------------------------------------
# Scale, type and spacing
# ---------------------------------------------------------------------------

REFERENCE = (1280, 720)
SCALE_MIN, SCALE_MAX = 0.75, 2.0
PX_PER_PT = 96.0 / 72.0
MIN_TEXT_PT = 10
MIN_TEXT_PX = int(math.ceil(MIN_TEXT_PT * PX_PER_PT))     # 14
MIN_TOUCH_PX = 48
HARD_MIN_TOUCH_PX = 40
MIN_TOUCH_GAP_PX = 8
FONT = "Arial"

# Sizes at the reference panel, 1280 x 720.
TYPE_SCALE = {"title": 24, "heading": 18, "value_large": 34, "value": 20,
              "body": 16, "label": 14, "small": 14}
SPACING = {"top_bar": 56, "banner_line": 32, "rail": 96, "tab_bar": 64,
           "command_bar": 72, "pad": 16, "gap": 12, "inset": 12, "touch": 48,
           "touch_gap": 8, "radius": 0, "outline": 2, "badge": 24}
_FLOORS = {"touch": MIN_TOUCH_PX, "top_bar": MIN_TOUCH_PX, "banner_line": MIN_TEXT_PX + 10,
           "touch_gap": MIN_TOUCH_GAP_PX,
           "tab_bar": MIN_TOUCH_PX + 8, "command_bar": MIN_TOUCH_PX + 16, "outline": 2,
           "rail": MIN_TOUCH_PX + 16, "badge": 16, "pad": 4, "gap": 4, "inset": 4}


def scale(width: float, height: float) -> float:
    """The panel factor: 1 at 1280 x 720, continuous, never under 0.75 or
    over 2. A portrait panel is measured turned on its side."""
    long_side, short_side = max(width, height), min(width, height)
    k = min(long_side / float(REFERENCE[0]), short_side / float(REFERENCE[1]))
    return max(SCALE_MIN, min(SCALE_MAX, k))


def _round(value: float) -> int:
    return int(value + 0.5)


def font_size(role: str, k: float) -> int:
    """Font size in pixels for a role at panel factor `k`. Never under
    10 pt (14 px)."""
    if role not in TYPE_SCALE:
        raise ValueError("There is no text role %r. There are: %s."
                         % (role, ", ".join(sorted(TYPE_SCALE))))
    return max(MIN_TEXT_PX, _round(TYPE_SCALE[role] * k))


def space(role: str, k: float) -> int:
    """A spacing in pixels at panel factor `k`. A touch target is never
    under 48 px, and a bar that holds one is never thinner than it."""
    if role not in SPACING:
        raise ValueError("There is no spacing %r. There are: %s."
                         % (role, ", ".join(sorted(SPACING))))
    return max(_FLOORS.get(role, 0), _round(SPACING[role] * k))


def type_scale(k: float) -> dict[str, int]:
    return {role: font_size(role, k) for role in TYPE_SCALE}


def spacing(k: float) -> dict[str, int]:
    return {role: space(role, k) for role in SPACING}


# ---------------------------------------------------------------------------
# Panels
# ---------------------------------------------------------------------------

PANEL_SIZES = ((480, 272), (800, 480), (800, 600), (1024, 600), (1024, 768),
               (1280, 720), (1280, 800), (1366, 768), (1920, 1080), (1920, 1200))
PANEL_MIN, PANEL_MAX = (320, 240), (8192, 8192)


def panel(spec: Any) -> dict[str, Any]:
    """The row of the panel table for a name such as '800x480' or
    '480x800', or for {"width": w, "height": h}: size, factor, grid step,
    where the navigation sits and how many lines the alarm banner has.
    Raises ValueError for a size no panel has."""
    if isinstance(spec, str):
        parts = spec.lower().replace(" ", "").split("x")
        if len(parts) != 2 or not all(p.isdigit() for p in parts):
            raise ValueError("A panel is named WIDTHxHEIGHT, such as 800x480, got %r. "
                             "The table has: %s." % (spec, ", ".join(panel_names())))
        width, height = int(parts[0]), int(parts[1])
    elif isinstance(spec, dict) and "width" in spec and "height" in spec:
        width, height = spec["width"], spec["height"]
        if isinstance(width, bool) or isinstance(height, bool) \
                or not isinstance(width, int) or not isinstance(height, int):
            raise ValueError("Panel width and height are whole numbers of pixels.")
    else:
        raise ValueError("A panel is a name such as '800x480' or "
                         "{\"width\": 800, \"height\": 480}, got %r." % (spec,))
    if max(width, height) < PANEL_MIN[0] or min(width, height) < PANEL_MIN[1] \
            or max(width, height) > PANEL_MAX[0]:
        raise ValueError("A panel of %dx%d is outside what this layer lays out "
                         "(from 320x240 to 8192 on a side)." % (width, height))
    k = scale(width, height)
    portrait = height > width
    return {
        "name": "%dx%d" % (width, height), "width": width, "height": height,
        "k": round(k, 4), "portrait": portrait,
        "in_table": (max(width, height), min(width, height)) in PANEL_SIZES,
        # A portrait panel and a narrow one have no room for a rail beside
        # the content: the pages are a tab bar along the bottom.
        "navigation": "bottom" if portrait or width < 800 else "rail",
        "banner_lines": 2 if height >= 900 else 1,
        "step": 4 if min(width, height) < 480 else 8,
    }


def panel_names() -> list[str]:
    names = ["%dx%d" % size for size in PANEL_SIZES]
    return names + ["%dx%d" % (h, w) for w, h in PANEL_SIZES]


def panels() -> list[dict[str, Any]]:
    """The panel table: every size, landscape and portrait."""
    return [panel(name) for name in panel_names()]

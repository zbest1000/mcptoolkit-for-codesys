"""How wide a text is drawn, without a font file.

The table holds the advance widths of Arial in thousandths of the font
size, which are the published metrics of the font. A CODESYS font size is
in pixels (measured on V3.5 SP22: ten capital H at size 40 are 283 px
wide; this table gives 289 with the side bearings). A character the table
does not have counts as a digit, and a CJK character as one full size.
"""
from __future__ import annotations

import re
from typing import Any

_ARIAL = {
    " ": 278, "!": 278, '"': 355, "#": 556, "$": 556, "%": 889, "&": 667, "'": 191,
    "(": 333, ")": 333, "*": 389, "+": 584, ",": 278, "-": 333, ".": 278, "/": 278,
    ":": 278, ";": 278, "<": 584, "=": 584, ">": 584, "?": 556, "@": 1015,
    "A": 667, "B": 667, "C": 722, "D": 722, "E": 667, "F": 611, "G": 778, "H": 722,
    "I": 278, "J": 500, "K": 667, "L": 556, "M": 833, "N": 722, "O": 778, "P": 667,
    "Q": 778, "R": 722, "S": 667, "T": 611, "U": 722, "V": 667, "W": 944, "X": 667,
    "Y": 667, "Z": 611, "[": 278, "\\": 278, "]": 278, "^": 469, "_": 556, "`": 333,
    "a": 556, "b": 556, "c": 500, "d": 556, "e": 556, "f": 278, "g": 556, "h": 556,
    "i": 222, "j": 222, "k": 500, "l": 222, "m": 833, "n": 556, "o": 556, "p": 556,
    "q": 556, "r": 333, "s": 500, "t": 278, "u": 556, "v": 500, "w": 722, "x": 500,
    "y": 500, "z": 500, "{": 334, "|": 260, "}": 334, "~": 584, "\u00b0": 400,
    "\u00b5": 576, "\u00b2": 333, "\u00b3": 333,
}
_DIGIT = 556
_BOLD = 1.08
LINE_HEIGHT = 1.2


def _wide(ch: str) -> bool:
    code = ord(ch)
    return (0x2E80 <= code <= 0x9FFF or 0xAC00 <= code <= 0xD7AF
            or 0xF900 <= code <= 0xFAFF or 0xFF00 <= code <= 0xFFEF)


def width(text: str, size: float, bold: bool = False) -> float:
    """Width in pixels of one line of `text` in Arial at `size` pixels."""
    total = 0
    for ch in text:
        if ch.isdigit():
            total += _DIGIT
        elif _wide(ch):
            total += 1000
        else:
            total += _ARIAL.get(ch, _DIGIT)
    return total * float(size) / 1000.0 * (_BOLD if bold else 1.0)


# %d, %5.1f, %s and the like, as a visualization text shows a variable.
# The flag is never a space and the letter is one a visualization knows, so
# the percent sign of '50% Last' or '100 % erreicht' is not taken for one.
PLACEHOLDER = re.compile(r"%(?!%)(?!t\[)([-+0#]*)(\d+)?(?:\.(\d+))?(?:l|ll|h)?([diuxXofeEgGscb])")
# %t[HH:mm:ss] shows the time of the visualization: it takes no variable.
SYSTEM_TIME = re.compile(r"%t\[([^\]]*)\]")


def placeholders(text: str) -> list[dict]:
    """The placeholders of a visualization text: {raw, width, decimals, kind}."""
    out = []
    for m in PLACEHOLDER.finditer(SYSTEM_TIME.sub("", text.replace("%%", "\u0000\u0000"))):
        out.append({"raw": m.group(0), "width": int(m.group(2)) if m.group(2) else None,
                    "decimals": int(m.group(3)) if m.group(3) else None,
                    "kind": m.group(4)})
    return out


def _clock(text: str) -> str:
    return SYSTEM_TIME.sub(lambda m: re.sub(r"[A-Za-z]", "8", m.group(1)), text)


def shown(text: str, bound: bool) -> str | None:
    """The text as it is drawn, for measuring. With a text variable
    (`bound`) the placeholders are filled as `sample` does. Without one
    the text is shown as written: only the clock is replaced."""
    if bound:
        return sample(text)
    return _clock(text)


_ALIGNS = {"left": 0, "center": 1, "centre": 1, "centered": 1, "right": 2,
           "top": 0, "middle": 1, "bottom": 2}


def _align(value: Any) -> int:
    if isinstance(value, int) and not isinstance(value, bool):
        return value if value in (0, 1, 2) else 1
    return _ALIGNS.get(str(value).lower(), 1) if value is not None else 1


def _wrapped(line: str, size: float, bold: bool, room: float) -> list[str]:
    """`line` broken at its spaces into lines of at most `room` pixels. A
    word wider than the room keeps a line of its own."""
    out: list[str] = []
    for word in line.split(" "):
        if out and width(out[-1] + " " + word, size, bold) <= room:
            out[-1] += " " + word
        else:
            out.append(word)
    return out or [line]


def lines(label: str, size: float, bold: bool, w: float) -> list[str]:
    """The lines a wrapped text takes in an element `w` wide, broken at
    its spaces the way `box` breaks it. One line when it fits."""
    return _wrapped(str(label), size, bold, max(1.0, float(w) - 8))


def box(el: dict[str, Any]) -> tuple[float, float, float, float] | None:
    """(left, top, right, bottom) of the text of an element as it is
    drawn: as wide as the text is measured and one line high for each
    line, placed by `h_align` and `v_align` (the middle when not given).
    A wrapped text is broken at its spaces as the element has room. None
    for an element without a text, without a font size or without a box,
    and for a text whose length nobody knows."""
    words = el.get("text")
    size = (el.get("font") or {}).get("size")
    if not words or not size or el.get("points"):
        return None
    x, y = float(el.get("x") or 0), float(el.get("y") or 0)
    w, h = float(el.get("width") or 0), float(el.get("height") or 0)
    drawn = shown(str(words), bool(el.get("text_variable")))
    if w <= 0 or h <= 0 or drawn is None:
        return None
    bold = bool((el.get("font") or {}).get("bold"))
    lines = drawn.split("\n")
    room = max(1.0, w - 8)
    if el.get("wrap") in (True, "wrap"):
        lines = [part for line in lines for part in _wrapped(line, size, bold, room)]
    wide = min(max(width(line, size, bold) for line in lines), w)
    count = len(lines)
    high = min(count * float(size) * LINE_HEIGHT, h)
    across, down = _align(el.get("h_align")), _align(el.get("v_align"))
    left = {0: x + min(4.0, w - wide), 2: x + w - wide - min(4.0, w - wide)}.get(
        across, x + (w - wide) / 2.0)
    top = {0: y, 2: y + h - high}.get(down, y + (h - high) / 2.0)
    return left, top, left + wide, top + high


def sample(text: str) -> str | None:
    """`text` with each number placeholder replaced by digits as wide as the
    value is likely to be. None when a placeholder shows a string, whose
    length nobody knows."""
    def fill(m: "re.Match[str]") -> str:
        kind = m.group(4).lower()
        if kind == "s":
            raise LookupError
        decimals = int(m.group(3)) if m.group(3) else (6 if kind in "feg" and m.group(3) is None
                                                       and kind == "f" else 0)
        digits = 4 if kind in "feg" else 5
        body = "8" * digits + ("." + "8" * decimals if decimals else "")
        want = int(m.group(2)) if m.group(2) else 0
        return body.rjust(want, "8")
    text = _clock(text)
    try:
        return PLACEHOLDER.sub(fill, text.replace("%%", "\u0000")).replace("\u0000", "%")
    except LookupError:
        return None

"""The contact sheet: every symbol of the set on one page.

The sheet is SVG, made here without any other program. `render_png` turns
it into a PNG when a Chromium-based browser (Edge, Chrome, Chromium) is on
the machine. It is started headless on a file this module wrote, so the
picture holds our own page and nothing else. Without a browser the SVG is
the answer and the caller is told why there is no PNG.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from html import escape
from pathlib import Path
from typing import Any

from . import symbols, tokens

COLUMNS = 8
CELL_W, CELL_H = 208, 164
HEADER, FOOTER = 64, 76
SYMBOL = 80


def _symbol(name: str, x: float, y: float, size: int, state: str | None,
            palette: dict[str, Any], dots: bool) -> list[str]:
    symbol = symbols.get(name)
    unit = symbols.BOX / float(size)
    out = ['<g transform="translate(%g %g) scale(%g)" stroke-linejoin="round" '
           'stroke-linecap="round">' % (x, y, 1.0 / unit)]
    out.extend(symbols._svg_prims(symbol, palette, state, unit))
    out.append("</g>")
    if dots:
        for px, py, _direction in symbol["ports"].values():
            out.append('<circle cx="%g" cy="%g" r="2.5" fill="%s"/>'
                       % (x + px / unit, y + py / unit, palette["selection"]))
    return out


def contact_sheet_svg(palette: Any = None, names: list[str] | None = None,
                      ports: bool = True) -> str:
    """All symbols (or `names`) as one SVG page. A symbol with two states is
    drawn twice: stopped or closed on the left, running or open on the
    right. The dots are the ports."""
    pal = palette if isinstance(palette, dict) else tokens.palette(palette)
    chosen = [symbols.get(n)["name"] for n in names] if names else symbols.names()
    rows = (len(chosen) + COLUMNS - 1) // COLUMNS
    width, height = COLUMNS * CELL_W, HEADER + rows * CELL_H + FOOTER
    font = tokens.FONT
    out = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">'
           % (width, height, width, height),
           "<title>Symbol set</title>",
           '<rect width="%d" height="%d" fill="%s"/>' % (width, height, pal["background"]),
           '<text x="16" y="26" font-family="%s" font-size="20" font-weight="bold" fill="%s">'
           'Symbol set: %d symbols, palette %s</text>'
           % (font, pal["text"], len(chosen), escape(pal["title"])),
           '<text x="16" y="48" font-family="%s" font-size="14" fill="%s">'
           'Left: stopped, closed or off. Right: running, open or on. '
           'A state is told by brightness and a word, never by green or red.%s</text>'
           % (font, pal["label"], " Dots are ports." if ports else "")]
    for i, name in enumerate(chosen):
        symbol = symbols.get(name)
        cx = (i % COLUMNS) * CELL_W
        cy = HEADER + (i // COLUMNS) * CELL_H
        out.append('<rect x="%d" y="%d" width="%d" height="%d" fill="%s" stroke="%s" '
                   'stroke-width="1"/>' % (cx + 4, cy + 4, CELL_W - 8, CELL_H - 8,
                                           pal["panel"], pal["equip_off"]))
        words = symbols.state_words(symbol)
        top = cy + 12
        if words:
            out.extend(_symbol(name, cx + 14, top, SYMBOL, "off", pal, ports))
            out.extend(_symbol(name, cx + CELL_W - 14 - SYMBOL, top, SYMBOL, "on", pal, False))
            for word, x in ((words[0], cx + 14 + SYMBOL / 2.0),
                            (words[1], cx + CELL_W - 14 - SYMBOL / 2.0)):
                out.append('<text x="%g" y="%d" font-family="%s" font-size="14" fill="%s" '
                           'text-anchor="middle">%s</text>'
                           % (x, top + SYMBOL + 16, font, pal["label"], word))
        else:
            out.extend(_symbol(name, cx + (CELL_W - SYMBOL) / 2.0, top, SYMBOL, "off", pal, ports))
        out.append('<text x="%g" y="%d" font-family="%s" font-size="14" '
                   'fill="%s" text-anchor="middle">%s</text>'
                   % (cx + CELL_W / 2.0, cy + CELL_H - 34, font, pal["text"],
                      escape(symbol["title"])))
        out.append('<text x="%g" y="%d" font-family="%s" font-size="14" fill="%s" '
                   'text-anchor="middle">%s</text>'
                   % (cx + CELL_W / 2.0, cy + CELL_H - 16, font, pal["label"], escape(name)))
    base = HEADER + rows * CELL_H + 14
    out.append('<text x="16" y="%d" font-family="%s" font-size="14" fill="%s">'
               'Alarm badges, one colour and one shape for each priority:</text>'
               % (base + 26, font, pal["text"]))
    x = 400
    for alarm in pal["alarms"]:
        out.append(symbols.badge_svg(alarm["priority"], x, base + 4, 36, pal))
        out.append('<text x="%d" y="%d" font-family="%s" font-size="14" fill="%s">%d %s</text>'
                   % (x + 44, base + 26, font, pal["text"], alarm["priority"], alarm["name"]))
        x += 150
    out.append('<text x="%d" y="%d" font-family="%s" font-size="14" fill="%s">'
               'Drawn for this project. No third-party symbol is used.</text>'
               % (x + 20, base + 26, font, pal["label"]))
    out.append("</svg>")
    return "\n".join(out)


def sheet_size(count: int | None = None) -> tuple[int, int]:
    count = len(symbols.SYMBOLS) if count is None else count
    rows = (count + COLUMNS - 1) // COLUMNS
    return COLUMNS * CELL_W, HEADER + rows * CELL_H + FOOTER


_BROWSERS = ("msedge", "chrome", "chromium", "chromium-browser", "google-chrome",
             "google-chrome-stable", "microsoft-edge")
BROWSER_ENV = "MCPTOOLKIT_BROWSER"


def find_browser() -> str | None:
    """A Chromium-based browser to draw a PNG with, or None. The variable
    MCPTOOLKIT_BROWSER names one outright."""
    named = os.environ.get(BROWSER_ENV)
    if named:
        return named if os.path.isfile(named) else None
    for name in _BROWSERS:
        found = shutil.which(name)
        if found:
            return found
    for root in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
        base = os.environ.get(root)
        if not base:
            continue
        for tail in (("Microsoft", "Edge", "Application", "msedge.exe"),
                     ("Google", "Chrome", "Application", "chrome.exe")):
            path = os.path.join(base, *tail)
            if os.path.isfile(path):
                return path
    return None


NO_BROWSER = ("No PNG: it is drawn with Edge, Chrome or Chromium, and none was found on "
              "this machine. The SVG holds the same picture and opens in any browser. "
              "Set MCPTOOLKIT_BROWSER to the browser's program to get a PNG.")


def render_png(svg: str, path: str, width: int, height: int, timeout: float = 60.0) -> dict[str, Any]:
    """Draw `svg` into a PNG at `path` with a headless browser. Raises
    RuntimeError with the reason when there is no browser or it fails;
    nothing is left at `path` then."""
    browser = find_browser()
    if browser is None:
        raise RuntimeError(NO_BROWSER)
    target = os.path.abspath(path)
    with tempfile.TemporaryDirectory(prefix="mcptoolkit_sheet_") as tmp:
        page = Path(tmp) / "sheet.html"
        page.write_text('<!DOCTYPE html><html><head><meta charset="utf-8">'
                        "<style>html,body{margin:0;padding:0;overflow:hidden}"
                        "svg{display:block}</style></head><body>%s</body></html>" % svg,
                        encoding="utf-8")
        shot = Path(tmp) / "sheet.png"
        command = [browser, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                   "--no-first-run", "--no-default-browser-check", "--disable-extensions",
                   "--force-device-scale-factor=1",
                   "--user-data-dir=" + str(Path(tmp) / "profile"),
                   "--window-size=%d,%d" % (width, height),
                   "--screenshot=" + str(shot), page.as_uri()]
        try:
            done = subprocess.run(command, capture_output=True, timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError("No PNG: the browser %s did not finish (%s). The SVG holds "
                               "the same picture." % (browser, exc))
        if not shot.is_file() or shot.stat().st_size == 0:
            raise RuntimeError("No PNG: the browser %s wrote no picture (exit code %s). "
                               "The SVG holds the same picture." % (browser, done.returncode))
        os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
        shutil.copyfile(str(shot), target + ".part")
        os.replace(target + ".part", target)
    return {"written": target, "width": width, "height": height, "drawn_by": browser}

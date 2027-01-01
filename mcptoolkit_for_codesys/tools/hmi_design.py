"""The HMI design tools: the symbol set and the design check.

Both work from the host alone. `codesys.hmi.check` asks CODESYS only when
it is given a visualization of the project to read.
"""
from __future__ import annotations

import os
from typing import Any

from . import REGISTRY, ToolContext, ToolSpec, error_envelope, format_result
from .. import visu_svg
from ..hmi import check, layout, screen as screen_model, sheet, svgcheck, symbols, tokens


def _ok(data: dict[str, Any]) -> str:
    return format_result({"status": "ok", "data": data})


def _bad(message: str, **extra: Any) -> str:
    return error_envelope("ValidationError", message, **extra)


def _write(path: str, text: str) -> str:
    target = os.path.abspath(path)
    os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
    part = target + ".part"
    with open(part, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(part, target)
    return target


# One sentence for every HMI tool on a CODESYS without visualization scripting.
NEEDS_SP22 = ("%s needs the visualization scripting of CODESYS, which this CODESYS does not "
              "have (it came with V3.5 SP22). Nothing was changed. %s")

_ACTIONS = ("list", "ports", "svg", "elements", "sheet", "check_svg")


async def _symbols(ctx: ToolContext, args: dict[str, Any]) -> str:
    args = dict(args or {})
    action = args.get("action") or "list"
    path = args.get("path")
    try:
        palette = tokens.palette(args.get("palette"))
    except tokens.PaletteError as exc:
        return _bad(str(exc), problems=exc.problems, fix=exc.fix)
    if path and action not in ("svg", "sheet"):
        return _bad("`path` goes with the actions svg and sheet, not with %s." % action)
    if path and not str(path).lower().endswith((".svg", ".png")):
        return _bad("`path` must end in .svg or .png.")
    if action == "list":
        rows = symbols.catalogue()
        group = args.get("group")
        if group:
            if group not in symbols.GROUPS:
                return _bad("There is no group %r. The groups are: %s."
                            % (group, ", ".join(symbols.GROUPS)))
            rows = [r for r in rows if r["group"] == group]
        return _ok({"count": len(rows), "groups": list(symbols.GROUPS), "box": 100,
                    "symbols": [{k: v for k, v in r.items() if k != "ports"}
                                | {"ports": sorted(r["ports"])} for r in rows],
                    "note": "Drawn for this project in a box of 100 units. `ports` gives the "
                            "port positions of one symbol, `sheet` a picture of all."})
    if action == "check_svg":
        if not isinstance(args.get("svg"), str):
            return _bad("check_svg needs `svg`, the SVG text.")
        if args.get("name") is None:
            found = svgcheck.check_svg(args["svg"])
            return _ok({"accepted": not found, "problems": found,
                        "note": "Nothing was changed or stored. A refused SVG is used in no "
                                "part." if found else "The SVG can be used as a symbol."})
        try:
            record = svgcheck.custom_symbol(args["name"], args["svg"], args.get("ports"),
                                            args.get("kind") or "passive")
        except svgcheck.SvgRefused as exc:
            return _ok({"accepted": False, "problems": exc.problems,
                        "note": "Nothing was changed or stored. A refused SVG is used in no "
                                "part."})
        return _ok({"accepted": True, "problems": [], "name": record["name"],
                    "kind": record["kind"], "view_box": record["view_box"],
                    "ports": record["ports"],
                    "svg": svgcheck.render(record, int(args.get("size") or 96),
                                           args.get("state") or "off", palette)})
    if action == "sheet":
        names = args.get("symbols")
        try:
            svg = sheet.contact_sheet_svg(palette, names)
        except KeyError as exc:
            return _bad(exc.args[0])
        width, height = sheet.sheet_size(len(names) if names else None)
        out: dict[str, Any] = {"symbols": len(names) if names else len(symbols.SYMBOLS),
                               "width": width, "height": height, "palette": palette["name"]}
        if not path:
            out["svg"] = svg
        elif str(path).lower().endswith(".svg"):
            out["written"] = _write(path, svg)
        else:
            try:
                out.update(sheet.render_png(svg, path, width, height))
            except RuntimeError as exc:
                # Only the file that was named is ever replaced. The SVG goes
                # beside it when no file of that name is there, else into
                # the answer.
                beside = os.path.splitext(os.path.abspath(path))[0] + ".svg"
                out["png"] = None
                if os.path.exists(beside):
                    out["svg"] = svg
                    out["note"] = ("%s Nothing was written: %s is there already and was not "
                                   "named, so it was left as it is. The SVG is in `svg`."
                                   % (exc, beside))
                else:
                    out["written"] = _write(beside, svg)
                    out["note"] = "%s The SVG was written to %s instead." % (exc, beside)
        return _ok(out)
    name = args.get("symbol")
    if not name:
        return _bad("The action %s needs `symbol`. `action: list` gives the names." % action)
    try:
        symbol = symbols.get(name)
    except KeyError as exc:
        return _bad(exc.args[0])
    size = int(args.get("size") or (100 if action == "ports" else 96))
    rotation = int(args.get("rotation") or 0)
    x, y = int(args.get("x") or 0), int(args.get("y") or 0)
    try:
        if action == "ports":
            words = symbols.state_words(symbol)
            return _ok({"symbol": name, "title": symbol["title"], "kind": symbol["kind"],
                        "states": list(words) if words else [], "native": symbols.native(name),
                        "x": x, "y": y, "size": size, "rotation": rotation,
                        "ports": symbols.ports(name, x, y, size, rotation),
                        "note": "Port positions for the symbol with its top left corner at "
                                "(x, y), `size` pixels wide and high. `dir` is the way a pipe "
                                "leaves."})
        if action == "elements":
            return _ok({"symbol": name, "elements": symbols.to_elements(
                name, x, y, size, args.get("name") or name, palette,
                args.get("state_variable"), rotation),
                "ports": symbols.ports(name, x, y, size, rotation),
                "note": "Pass `elements` to codesys.visu.add_elements."})
        if action == "svg":
            svg = symbols.to_svg(name, size, args.get("state", "off"), palette, args.get("tag"),
                                 bool(args.get("show_state")), bool(args.get("manual")),
                                 args.get("alarm"), rotation)
            if path:
                if not str(path).lower().endswith(".svg"):
                    return _bad("One symbol is written as .svg. A .png is made of the sheet.")
                return _ok({"symbol": name, "written": _write(path, svg),
                            "note": "Put it into an image pool with "
                                    "codesys.imagepool.set_image."})
            return _ok({"symbol": name, "svg": svg})
    except ValueError as exc:
        return _bad(str(exc))
    return _bad("There is no action %r. The actions are: %s." % (action, ", ".join(_ACTIONS)))


REGISTRY.register(ToolSpec(
    name="codesys.hmi.symbols",
    description=(
        "The symbol set for operator screens: pumps, valves, vessels, heat exchangers, "
        "separators, lines, ISA-5.1 instrument bubbles, discrete and electrical "
        "equipment. Every symbol was drawn for this project as plain shapes in a box of "
        "100 units; no third-party symbol is used. `action`: `list` (names, kind, "
        "states; `group` filters), `ports` (where pipes connect, for a symbol placed at "
        "`x`, `y` with `size` and `rotation`), `svg` (one symbol as a picture for an "
        "image pool: `state` off or on, `tag`, `show_state`, `manual`, `alarm` 1 to 4), "
        "`elements` (a symbol without curves as native elements for "
        "`visu.add_elements`, with `state_variable`), `sheet` (all symbols on one "
        "page), `check_svg` (is this SVG of your own safe to use as a symbol: an "
        "allow-list of shapes, no script, no link, no entity; it is refused with the "
        "reasons and never cleaned). Symbols follow ISA-101: grey, a state by "
        "brightness and a word, never green or red; an alarm is a badge with the "
        "colour, shape and number of its priority. `path` writes the result of `svg` "
        "or `sheet` to a file: .svg always, .png for the sheet when Edge, Chrome or "
        "Chromium is on the machine (otherwise the SVG is written and the answer "
        "says so)."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": list(_ACTIONS), "default": "list"},
            "symbol": {"type": "string", "description": "A name from `list`."},
            "group": {"type": "string", "enum": list(symbols.GROUPS)},
            "symbols": {"type": "array", "items": {"type": "string"},
                        "description": "sheet: only these symbols."},
            "x": {"type": "integer"}, "y": {"type": "integer"},
            "size": {"type": "integer", "minimum": 24, "maximum": 2048,
                     "description": "Width and height in pixels."},
            "rotation": {"type": "integer", "enum": [0, 1, 2, 3],
                         "description": "Quarter turns clockwise."},
            "state": {"enum": ["off", "on", None]},
            "tag": {"type": "string"}, "show_state": {"type": "boolean"},
            "manual": {"type": "boolean"},
            "alarm": {"type": "integer", "enum": [1, 2, 3, 4]},
            "state_variable": {"type": "string",
                               "description": "elements: the BOOL that is TRUE when running "
                                              "or open."},
            "name": {"type": "string",
                     "description": "elements: the name prefix of the elements. check_svg: "
                                    "the name of the custom symbol; with it the ports are "
                                    "checked too and the picture is returned."},
            "palette": {"description": "isa101 (default), isa101_dark, isa101_contrast, or "
                                       "{\"brand\": {\"accent\": \"#RRGGBB\"}}."},
            "svg": {"type": "string", "description": "check_svg: the SVG text."},
            "ports": {"type": "object",
                      "description": "check_svg: {port: {x, y, dir}} in viewBox units."},
            "kind": {"type": "string", "enum": list(symbols.KINDS)},
            "path": {"type": "string", "description": "Write the picture here (.svg or .png)."},
        },
        "additionalProperties": False,
    },
    handler=_symbols,
    needs_watcher=False,
    needs_install=False,
))


# ---------------------------------------------------------------------------
# codesys.hmi.check
# ---------------------------------------------------------------------------

_MAX_LOOKUPS = 40


async def _lookup_variables(ctx: ToolContext, base: dict[str, Any],
                            elements: list[dict[str, Any]]) -> tuple[dict[str, Any], list[str]]:
    """What the project declares for every object the elements name: the
    table rule B3 and B4 read. Objects are read with pou.list_variables;
    the types of instances are followed, up to a limit that is reported."""
    table: dict[str, Any] = {}
    notes: list[str] = []
    wanted = []
    for use in check._element_uses(elements, None):
        for path in check._vars_in(use["var"]):
            head = path.split(".")[0]
            if "." in path and head not in wanted:
                wanted.append(head)
    asked = 0
    for _round in range(3):
        todo = [name for name in wanted if name.lower() not in {k.lower() for k in table}]
        if not todo:
            break
        for name in todo:
            if asked >= _MAX_LOOKUPS:
                notes.append("More than %d objects are named: the rest was not looked up."
                             % _MAX_LOOKUPS)
                return table, notes
            asked += 1
            result = await ctx.ipc.call("pou.list_variables", dict(base, target=name),
                                        timeout_s=30.0)
            if result.status == "ok":
                table[name] = (result.data or {}).get("variables") or []
                for entry in table[name]:
                    kind = check._base_type(entry.get("type", ""))
                    if kind and kind.upper() not in check._ELEMENTARY and kind not in wanted:
                        wanted.append(kind)
            elif "Object not found" in str(result.error or ""):
                table[name] = None
            # Any other answer (no declaration, several objects of the name):
            # the object stays unknown and nothing is claimed about it.
    # A type that is not an object of the project is a library type, not a
    # missing one: only the first name of a path may be reported as missing.
    heads = set()
    for use in check._element_uses(elements, None):
        for path in check._vars_in(use["var"]):
            heads.add(path.split(".")[0].lower())
    for name in [n for n, v in table.items() if v is None and n.lower() not in heads]:
        del table[name]
    return table, notes


def _alarm_list(data: dict[str, Any]) -> list[dict[str, Any]]:
    rows = []
    for group in data.get("groups") or []:
        for alarm in group.get("alarms") or []:
            rows.append({"id": "%s/%s" % (group.get("name"), alarm.get("id")),
                         "text": alarm.get("message") or "", "kind": alarm.get("type") or "",
                         "hysteresis": alarm.get("hysteresis"),
                         "min_pending_time": alarm.get("min_pending_time")})
    return rows


async def _check(ctx: ToolContext, args: dict[str, Any]) -> str:
    args = dict(args or {})
    listing = args.get("list")
    if listing == "rules":
        return _ok({"rules": check.rules(),
                    "note": "Waive a rule with waive: [{\"rule\": id, \"reason\": why}]."})
    if listing == "panels":
        return _ok({"panels": [{"name": row["panel"]["name"], "k": row["panel"]["k"],
                                "grid": row["grid"], "navigation": row["panel"]["navigation"],
                                "banner_lines": row["panel"]["banner_lines"],
                                "step": row["panel"]["step"], "content": row["regions"]["content"],
                                "cell": {"width": row["cell"]["width"],
                                         "height": row["cell"]["height"]},
                                "type": row["type"], "touch": row["spacing"]["touch"]}
                               for row in layout.panel_table()],
                    "note": "Any other size works too: give panel as {width, height}. Sizes "
                            "are pixels; CODESYS font sizes are pixels as well, so 10 pt is "
                            "14 px."})
    if listing == "palettes":
        return _ok({"palettes": [{k: v for k, v in pal.items()}
                                 for pal in tokens.PALETTES.values()],
                    "note": "A brand palette is {\"brand\": {\"accent\": \"#RRGGBB\", "
                            "\"base\": \"isa101\"}}. An accent that could be taken for an "
                            "alarm colour or for green is refused."})
    if listing:
        return _bad("`list` is rules, panels or palettes.")
    has_screen, has_visu = args.get("screen") is not None, bool(args.get("visu"))
    if has_screen == has_visu:
        return _bad("Give either `screen` (a screen description) or `visu` (the name of a "
                    "visualization of the project), not both and not neither.")
    limit = int(args.get("max_findings") or 200)
    if has_screen:
        desc = args["screen"]
        if isinstance(desc, dict) and args.get("waive"):
            desc = dict(screen_model.normalise(desc))
            desc["waive"] = list(desc.get("waive") or []) + list(args["waive"])
        if isinstance(desc, dict) and args.get("variables") and "variables" not in desc:
            desc = dict(screen_model.normalise(desc), variables=args["variables"])
        result = check.check_screen(desc)
        return _ok(_trim(dict(result, checked="screen description"), limit))

    base = {k: args[k] for k in ("project_path",) if args.get(k)}
    if ctx.manager is not None:
        await ctx.manager.ensure_started()
    read = await ctx.ipc.call("visu.elements", dict(base, visu=args["visu"], detail=True),
                              timeout_s=120.0)
    if read.status != "ok":
        info = await ctx.ipc.call("visu.info", dict(base), timeout_s=60.0)
        if info.status != "ok":
            return error_envelope(
                "NotAvailable", NEEDS_SP22 % (
                    "codesys.hmi.check with `visu`",
                    "With `screen` it checks a description without CODESYS. (%s)"
                    % str(read.error or "").strip().split("\n")[-1]))
        return format_result(read)
    data = read.data or {}
    elements = data.get("elements") or []
    notes: list[str] = []
    width = height = background = None
    banner = True
    page = await ctx.ipc.call("visu.page", dict(base, visu=args["visu"]), timeout_s=60.0)
    if page.status == "ok" and isinstance(page.data, dict):
        if page.data.get("size") == "fixed":
            width, height = page.data.get("width"), page.data.get("height")
        background = page.data.get("background")
        banner = page.data.get("usage") in (None, "visualization")
    else:
        notes.append("The page settings could not be read, so the page size and background "
                     "are not known: %s" % _last_line(page.error))
    variables = args.get("variables")
    if variables is None and args.get("resolve", True):
        variables, more = await _lookup_variables(ctx, base, elements)
        notes.extend(more)
    alarms = None
    if args.get("alarms", True):
        got = await ctx.ipc.call("alarm.read", dict(base), timeout_s=60.0)
        if got.status == "ok" and isinstance(got.data, dict):
            alarms = _alarm_list(got.data)
        else:
            notes.append("The alarms could not be read: %s" % _last_line(got.error))
    try:
        palette = tokens.palette(args.get("palette"))
    except tokens.PaletteError as exc:
        return _bad(str(exc), problems=exc.problems, fix=exc.fix)
    result = check.check_elements(
        elements, name=str(data.get("visu") or args["visu"]), width=width, height=height,
        background=background, level=args.get("level"), grid_step=args.get("grid_step"),
        palette=palette, waive=args.get("waive"), variables=variables, alarms=alarms,
        banner=banner)
    out = dict(result, checked="visualization", visu=data.get("visu"), elements=len(elements),
               page={"width": width, "height": height, "background": background})
    if notes:
        out["notes"] = notes
    if args.get("greyscale"):
        out["greyscale_svg"] = check.greyscale(visu_svg.render(elements, str(data.get("visu") or "")))
    return _ok(_trim(out, limit))


def _last_line(error: Any) -> str:
    lines = [ln.strip() for ln in str(error or "no answer").splitlines() if ln.strip()]
    return lines[-1] if lines else "no answer"


def _trim(result: dict[str, Any], limit: int) -> dict[str, Any]:
    if len(result["findings"]) > limit:
        result["findings_not_shown"] = len(result["findings"]) - limit
        result["findings"] = result["findings"][:limit]
        result["note"] = ("The score and the counts are for all findings; the list shows "
                          "the first %d, errors first. Raise `max_findings` for more." % limit)
    return result


REGISTRY.register(ToolSpec(
    name="codesys.hmi.check",
    description=(
        "Check an operator screen against ISA-101 practice. Give `visu`, the name of a "
        "visualization of the project (also one drawn by hand in CODESYS: its elements "
        "are read back), or `screen`, a screen description that is not built yet. The "
        "answer is a `score` out of 100 and `findings`, each with a stable `rule` id, a "
        "`severity` (error, warning, info), the element or widget, a `message` and a "
        "`fix`. Rules: colour (C1 to C7: no green for a state, alarm colours for alarms "
        "only, no gradient), legibility (L1 to L6: text of 14 px or more, contrast "
        "against what is behind it, units, text that fits), touch and layout (T1 to T7: "
        "48 px targets 8 px apart, alignment, overlaps, the grid, the canvas, density), "
        "navigation (N1 to N5), alarms and commands (A1 to A8: an alarm never by colour "
        "alone, confirmation, no emergency stop on a screen), bindings (B1 to B4: every "
        "variable is looked up in the project with its type; a written input or "
        "constant is an error), the process diagram (P1 to P12) and a greyscale test "
        "(G1). `waive: [{rule, reason}]` sets a rule aside with a reason; waived "
        "findings are listed apart. `not_run` names the rules that could not look at "
        "this input and why. `list: rules | panels | palettes` gives the rule table, "
        "the panel table and the palettes. It changes nothing. Reading a visualization "
        "needs CODESYS V3.5 SP22; a screen description needs no CODESYS."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "visu": {"type": "string", "description": "A visualization of the project."},
            "screen": {"type": "object",
                       "description": "A screen description: {panel, palette, pages: [{name, "
                                      "title, level, parent, widgets: [{id, type, at, ...}], "
                                      "elements: [...]}], alarms: [...], waive: [...]}. One "
                                      "page may be given without `pages`."},
            "list": {"type": "string", "enum": ["rules", "panels", "palettes"]},
            "level": {"type": "integer", "enum": [1, 2, 3, 4],
                      "description": "visu: 1 overview, 2 unit, 3 detail, 4 support. The "
                                     "density rule T7 applies to 1 and 2."},
            "grid_step": {"type": "integer", "minimum": 1,
                          "description": "visu: the grid in pixels. Found from the elements "
                                         "when not given."},
            "palette": {"description": "visu: the palette the page was made with."},
            "waive": {"type": "array", "items": {
                "type": "object", "required": ["rule", "reason"],
                "properties": {"rule": {"type": "string"}, "reason": {"type": "string"},
                               "element": {"type": "string"}, "widget": {"type": "string"},
                               "page": {"type": "string"}},
                "additionalProperties": False}},
            "variables": {"type": "object",
                          "description": "Object name -> the list pou.list_variables gives, "
                                         "to check bindings against. For `visu` it is read "
                                         "from the project when not given."},
            "resolve": {"type": "boolean", "default": True,
                        "description": "visu: look the bound variables up in the project."},
            "alarms": {"type": "boolean", "default": True,
                       "description": "visu: also check the alarms of the application."},
            "greyscale": {"type": "boolean", "default": False,
                          "description": "visu: add the preview picture in greyscale."},
            "max_findings": {"type": "integer", "minimum": 1, "default": 200},
            "project_path": {"type": "string", "description": "Already-open project to target."},
        },
        "additionalProperties": False,
    },
    handler=_check,
    needs_watcher=False,
    needs_install=False,
))

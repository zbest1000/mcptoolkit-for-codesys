# -*- coding: utf-8 -*-
"""
Tiny helpers that wrap awkward parts of the CODESYS Scripting API.

IronPython 2.7. No f-strings, no type hints, no Pydantic.

The global names `system`, `projects`, `online`, `device_repository`, ... are
injected by the CODESYS script host into the RUNSCRIPT's module globals
(i.e., watcher.py's globals). Imported modules don't share that namespace —
they only see __builtin__, which has just stdlib names. So at startup
watcher.py calls `register_injected(globals())` and `_g` looks names up
there first.
"""

import codecs
import json
import locale
import os
import re

try:
    import __builtin__ as _b
except ImportError:  # CPython 3 — lets the host-side tests import this module
    import builtins as _b

# Populated by watcher.py at startup via register_injected(globals()).
_INJECTED = {}


def register_injected(g):
    """Capture the runscript's globals dict so helpers can see CODESYS-injected names.

    `g` is the watcher module's globals() dict. We hold a reference (not a
    copy), so anything CODESYS adds to those globals after this call is also
    visible. Safe to call multiple times.
    """
    global _INJECTED
    _INJECTED = g


def _g(name):
    """Get a CODESYS-injected global by name, or raise a clean error."""
    if _INJECTED and name in _INJECTED:
        return _INJECTED[name]
    if hasattr(_b, name):
        return getattr(_b, name)
    # Actionable diagnostic: show what IS visible so we can spot rename/drift.
    visible = sorted(k for k in _INJECTED if not k.startswith("_")) if _INJECTED else []
    raise RuntimeError(
        "CODESYS global '" + name + "' not found. "
        "Did watcher.py call _codesys_helpers.register_injected(globals())? "
        "Visible injected names: " + (", ".join(visible) if visible else "(none)")
    )


def list_injected():
    """Return the names of all currently-registered injected globals (diagnostic)."""
    return sorted(k for k in _INJECTED if not k.startswith("_"))


# ---------------------------------------------------------------------------
# JSON-serialization safety
# ---------------------------------------------------------------------------

# IronPython 2.7 has two string types: `str` (bytes) and `unicode` (text).
# CPython 3 has only `str` (text) plus `bytes`. Resolve both once.
try:
    _TEXT_TYPE = unicode  # noqa: F821 — IronPython 2.7 builtin
except NameError:
    _TEXT_TYPE = str

try:
    _BINARY_TYPE = bytes
except NameError:  # pragma: no cover — py2 always has bytes
    _BINARY_TYPE = str


def _locale_encoding():
    """The process ANSI code page (cp1252 on a Spanish Windows)."""
    try:
        enc = locale.getpreferredencoding(False)
    except Exception:
        enc = ""
    return enc or "latin-1"


def safe_text(value):
    """Return a string that survives a JSON round-trip.

    On CPython this normalizes `bytes` to text. On IronPython 2.7 `str` and
    `unicode` are the SAME type (both are System.String) while `bytes` is a
    distinct type, so bytes still need decoding and text is left alone.

    The real protection for non-ASCII characters is the serializer —
    `json_payload` below dumps with ensure_ascii=False and writes UTF-8.
    Without that, IronPython's json.dumps decodes every string as UTF-8 and
    raises UnicodeDecodeError on the first non-ASCII character, silently
    killing the whole response.
    """
    if isinstance(value, _TEXT_TYPE):
        return value
    if isinstance(value, _BINARY_TYPE):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError:
            pass
        for enc in (_locale_encoding(), "latin-1"):
            try:
                return value.decode(enc, "replace")
            except (LookupError, UnicodeDecodeError):
                continue
        return repr(value)
    try:
        return str(value)
    except Exception:
        return repr(value)


# ---------------------------------------------------------------------------
# File / JSON plumbing
# ---------------------------------------------------------------------------
#
# ENCODING CONTRACT (host <-> watcher):
#   host -> watcher : UTF-8   (commands/*.json)
#   watcher -> host : UTF-8   (results/*.json, watcher.ready, watcher.heartbeat)
#   log             : UTF-8   (log/watcher.log)
#
# The IronPython 2.7 facts that break this contract if you ignore them:
#   - `str is unicode` (both are System.String), but `bytes is not str`.
#   - `open(path, "r")` decodes with the process ANSI code page (cp1252 on a
#     Spanish Windows) — NOT UTF-8. Reading a host-written command file that
#     way silently mangles every accented character in the arguments.
#   - `json.dumps(..., ensure_ascii=True)` (the default) decodes every string
#     as UTF-8 before escaping it, so the first non-ASCII character raises
#     UnicodeDecodeError and the whole response is lost.
#   - `str.encode("utf-8")` returns a `str`, not `bytes` — so the payload is
#     built with `bytes(text, "utf-8")`, which is real bytes on both runtimes.


def json_payload(obj):
    """Serialize `obj` to a UTF-8 JSON payload (real bytes on both runtimes)."""
    return utf8_bytes(json.dumps(obj, ensure_ascii=False))


def utf8_bytes(text):
    """`text` as UTF-8 bytes (real bytes on both runtimes)."""
    if isinstance(text, _BINARY_TYPE) and not isinstance(text, _TEXT_TYPE):
        return text
    try:
        return bytes(text, "utf-8")
    except UnicodeEncodeError:
        # Lone surrogates (a non-BMP character that JSON split into a pair).
        # Replace them instead of losing the whole response.
        #
        # `text.encode` returns real `bytes` on CPython but a chars-as-bytes
        # `str` on IronPython 2.7, so the two runtimes need different
        # recoveries. Re-wrapping the CPython result in `bytes(..., "utf-8")`
        # raises TypeError ("encoding without a string argument"); re-encoding
        # the IronPython result as UTF-8 would double-encode it. Latin-1 maps
        # those chars back to the bytes they already are.
        cleaned = text.encode("utf-8", "replace")
        if isinstance(cleaned, _BINARY_TYPE) and not isinstance(cleaned, _TEXT_TYPE):
            return cleaned
        return bytes(cleaned, "latin-1")


def atomic_write(path, payload):
    """Write `payload` (UTF-8 bytes) to `path` atomically.

    The payload is written verbatim in binary mode. Re-encoding here would
    double-encode the bytes.
    """
    tmp = path + ".tmp"
    f = open(tmp, "wb")
    try:
        f.write(payload)
    finally:
        f.close()
    if os.path.exists(path):
        os.remove(path)
    os.rename(tmp, path)


def replace_file(tmp, path):
    """Put the finished file `tmp` in the place of `path`.

    The old file is only let go once the new one is in place: a failure on
    the way leaves the old file where it was. IronPython 2.7 has no
    os.replace, and os.rename will not overwrite on Windows, so there the
    old file steps aside as `<path>.bak` first and comes back on failure.
    """
    if hasattr(os, "replace"):
        os.replace(tmp, path)
        return
    backup = path + ".bak"
    had_old = os.path.exists(path)
    if had_old:
        if os.path.exists(backup):
            os.remove(backup)
        os.rename(path, backup)
    try:
        os.rename(tmp, path)
    except Exception:
        if had_old:
            os.rename(backup, path)
        raise
    if had_old:
        try:
            os.remove(backup)
        except Exception:
            pass


def read_json(path):
    """Read a UTF-8 JSON file. Returns None on any failure.

    MUST decode as UTF-8: the host writes command files as UTF-8, and
    `open(path, "r")` on IronPython decodes with the ANSI code page, which
    silently corrupts accented characters in the arguments.

    A file that is not valid UTF-8 is treated like any other unreadable
    file (None), not raised: the poll loop must survive a half-written or
    foreign-encoded command file rather than die on it.
    """
    try:
        f = codecs.open(path, "r", "utf-8")
        try:
            raw = f.read()
        finally:
            f.close()
    except (IOError, OSError, UnicodeDecodeError, ValueError):
        return None
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return None


def coerce_for_json(value):
    """Recursively coerce IronPython-isms into json-serializable Python.

    IronPython 2.7 sometimes returns .NET integer types (`long`, `Int64`, etc.)
    that Python's stdlib `json` cannot serialize natively. The CODESYS message
    service in particular returns severity bitmasks as `long` on some SPs.
    This walker converts anything `int`/`float`/`str`/`bool`/None straight
    through, recurses into list/tuple/dict, and falls back to `str(value)` for
    anything else (CLR objects, COM proxies, ...).

    Safe to apply at the result-serialization boundary; cost is O(n) walk and
    we accept that for the safety it buys us.
    """
    # Fast path for cheap immutable types.
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value
    # IronPython 2.7 `long` — not the same isinstance class on .NET hosts; the
    # int branch above catches CPython longs. Try a numeric cast.
    try:
        # Catches IronPython `long`, `System.Int64`, etc.
        if isinstance(value, long):  # noqa: F821 — IronPython 2.7 builtin
            return int(value)
    except NameError:
        # CPython 3 — `long` doesn't exist. The int branch above handled it.
        pass
    # Strings: in IronPython `str` and `unicode` are the SAME type (both are
    # System.String), so there is no byte/text distinction to act on here —
    # the serializer (watcher._json_payload) is what keeps non-ASCII
    # characters from killing the response. safe_text normalizes them anyway.
    if isinstance(value, _TEXT_TYPE) or isinstance(value, _BINARY_TYPE):
        return safe_text(value)
    if isinstance(value, dict):
        return dict((k, coerce_for_json(v)) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return [coerce_for_json(v) for v in value]
    # Unknown CLR / COM / opaque object — render to string so the LLM sees
    # something rather than a JSON encode error. `str()` on a CLR object gives
    # ANSI bytes in IronPython, so run it through safe_text as well.
    try:
        return safe_text(str(value))
    except Exception:
        return repr(value)


def projects_obj():
    return _g("projects")


def system_obj():
    return _g("system")


def online_obj():
    return _g("online")


def device_repository_obj():
    return _g("device_repository")


# ---------------------------------------------------------------------------
# Project resolution
# ---------------------------------------------------------------------------


def primary_project():
    p = projects_obj().primary
    if p is None:
        raise RuntimeError(
            "No primary (active) project. Open a project first via "
            "projects.open(path) or use the 'codesys.project.open' tool."
        )
    return p


def find_project_by_path(path):
    """Return an already-open project by file path, or None."""
    try:
        return projects_obj().get_by_path(path)
    except Exception:
        return None


def resolve_project(args):
    """Pick which project a command targets.

    Lookup order:
      1. args['project_path'] -> open project at that path (must already be open)
      2. primary project
    """
    p = args.get("project_path")
    if p:
        proj = find_project_by_path(p)
        if proj is None:
            raise RuntimeError("Project not open: " + p)
        return proj
    return primary_project()


# ---------------------------------------------------------------------------
# Tree object resolution
# ---------------------------------------------------------------------------


# Stable type GUIDs of objects that LOOK like POUs by name but aren't.
# A "task-reference" object appears under MainTask in a Standard.project and
# has the same name as the POU it references — this would otherwise make
# pou.set_text("PLC_PRG") ambiguous.
_TYPEGUID_TASK_REFERENCE = "413e2a7d-adb1-4d2c-be29-6ae6e4fab820"


_KIND_RE = re.compile(
    r"^\s*(?:\{[^}]*\}\s*)*(PROGRAM|FUNCTION_BLOCK|FUNCTION|INTERFACE|METHOD|"
    r"PROPERTY|ACTION|TYPE|VAR_GLOBAL|UNION|STRUCT)\b", re.IGNORECASE)


def declared_kind(decl_text):
    """PROGRAM, FUNCTION_BLOCK, ... as the declaration states it, or None.
    Comments and pragmas ahead of the keyword are skipped."""
    code = blank_comments_and_strings(decl_text or "")
    m = _KIND_RE.match(code)
    return m.group(1).upper() if m else None


def _is_textual(obj):
    """A textual code-bearing object exposes textual_declaration and/or
    textual_implementation. POUs, DUTs, GVLs match; task references and
    folders don't."""
    return (hasattr(obj, "textual_declaration")
            or hasattr(obj, "textual_implementation"))


def _type_guid(obj):
    try:
        return str(getattr(obj, "type", "")).lower()
    except Exception:
        return ""


def find_object(proj, name_or_path, prefer_textual=True):
    """Find a tree object by name (case-sensitive) or '/'-separated path.

    Falls back to ScriptObject.find which already does recursive name search.

    When `prefer_textual=True` (the default), an ambiguous name match is
    resolved in favor of objects that look textual (POU/DUT/GVL — anything
    with textual_declaration/textual_implementation). Task references that
    appear under MainTask shadow the POU they reference; this filter drops
    them so callers like `pou.set_text("PLC_PRG")` work without forcing a
    full path. Set `prefer_textual=False` if you specifically want the
    legacy strict-ambiguity behavior.
    """
    if not name_or_path:
        raise RuntimeError("find_object: empty name_or_path")

    if "/" in name_or_path:
        return _find_by_path(proj, name_or_path)

    matches = list(proj.find(name_or_path, True))
    if not matches:
        raise RuntimeError("Object not found: " + name_or_path)
    if len(matches) == 1:
        return matches[0]

    if prefer_textual:
        # First filter: drop known non-textual reference types (task refs).
        filtered = [m for m in matches
                    if _type_guid(m) != _TYPEGUID_TASK_REFERENCE]
        # Second filter: keep only ones that actually have text attributes.
        textual = [m for m in filtered if _is_textual(m)]
        if len(textual) == 1:
            return textual[0]
        if len(filtered) == 1:
            return filtered[0]
        # Still ambiguous after filtering — fall through to error.

    names = [_safe_name(m) + " [" + _type_guid(m)[:8] + "]" for m in matches]
    raise RuntimeError(
        "Ambiguous name '" + name_or_path + "' matches " + str(len(matches))
        + " objects: " + ", ".join(names) + ". Use a '/' path instead."
    )


def _find_by_path(proj, path):
    """Resolve a '/'-separated path to a tree object.

    The first component is looked up RECURSIVELY anywhere in the project
    (so `FB_Counter/Current/Get` works even when FB_Counter is nested
    under a folder). Subsequent components are direct-child lookups from
    the previous match. Use a leading '/' to force root-relative semantics
    when you specifically want disambiguation.

    Examples:
      "FB_Counter/Current/Get"            -> finds FB_Counter anywhere
      "/POUs/FB_Counter"                  -> root-relative: POUs at root only
      "PLCWinNT/Plc Logic/Application/PLC_PRG"  -> works either way (PLCWinNT is at root)
    """
    root_relative = path.startswith("/")
    parts = [p for p in path.split("/") if p]
    if not parts:
        raise RuntimeError("Empty path")

    # Locate the first component.
    if root_relative:
        # Direct child of project root only.
        current = None
        for child in proj.get_children(False):
            if _safe_name(child) == parts[0]:
                current = child
                break
        if current is None:
            raise RuntimeError(
                "Path component not found at root: '" + parts[0] + "' in '" + path + "'"
            )
    else:
        # Recursive find — first match wins, with task-reference filtering
        # already baked into find_object's contract (use _is_textual + the
        # task-reference type guid blacklist when the name is ambiguous).
        matches = list(proj.find(parts[0], True))
        if not matches:
            raise RuntimeError(
                "Path component not found anywhere: '" + parts[0] + "' in '" + path + "'"
            )
        if len(matches) > 1:
            # Apply same disambiguation as find_object's name-only path.
            filtered = [m for m in matches
                        if _type_guid(m) != _TYPEGUID_TASK_REFERENCE]
            if len(filtered) == 1:
                current = filtered[0]
            else:
                # Still ambiguous. Caller needs root-relative path.
                names = [_safe_name(m) + " [" + _type_guid(m)[:8] + "]" for m in matches]
                raise RuntimeError(
                    "Ambiguous starting component '" + parts[0]
                    + "' matches " + str(len(matches)) + ": " + ", ".join(names)
                    + ". Prefix with '/' for root-relative."
                )
        else:
            current = matches[0]

    # Walk the rest as direct children.
    for part in parts[1:]:
        found = None
        try:
            children = list(current.get_children(False))
        except Exception:
            children = []
        for child in children:
            if _safe_name(child) == part:
                found = child
                break
        if found is None:
            raise RuntimeError(
                "Path component not found: '" + part
                + "' (under '" + _safe_name(current) + "') in '" + path + "'"
            )
        current = found
    return current


def _safe_name(obj):
    try:
        return obj.get_name()
    except Exception:
        try:
            return obj.name
        except Exception:
            return "<unnamed>"


# ---------------------------------------------------------------------------
# Implementation languages — string -> ScriptImplementationLanguage enum
# ---------------------------------------------------------------------------


def language_from_string(s):
    """Map a friendly string to the ImplementationLanguages enum.

    Accepts: st, ld, fbd, sfc, cfc, il, page_cfc, uml.

    Note: CODESYS V3.5 SP22 injects this enum as `ImplementationLanguages`
    (not `ScriptImplementationLanguage` as some older docs suggest). The
    enum's member names are lowercase identifiers — verified at runtime via
    the ping diagnostic.
    """
    s = (s or "st").strip().lower()
    try:
        lang = _g("ImplementationLanguages")
    except Exception:
        # Fallback for older SPs that may still use the legacy name.
        try:
            lang = _g("ScriptImplementationLanguage")
        except Exception:
            raise

    mapping = {
        "st": getattr(lang, "st", None),
        "structured_text": getattr(lang, "st", None),
        "ld": getattr(lang, "ladder", None),
        "ladder": getattr(lang, "ladder", None),
        "fbd": getattr(lang, "fbd", None),
        "sfc": getattr(lang, "sfc", None),
        "cfc": getattr(lang, "cfc", None),
        "il": getattr(lang, "instruction_list", None),
        "instruction_list": getattr(lang, "instruction_list", None),
        "page_cfc": getattr(lang, "page_oriented_cfc", None),
        "uml": getattr(lang, "uml_statechart", None),
    }
    val = mapping.get(s)
    if val is None:
        raise RuntimeError(
            "Unknown implementation language: " + repr(s)
            + ". Use one of: st, ld, fbd, sfc, cfc, il, page_cfc, uml."
        )
    return val


def pou_type_from_string(s):
    """Map a friendly string to PouType enum: program, function_block, function.

    Note: SP22's PouType uses PascalCase member names (`Program`,
    `FunctionBlock`, `Function`) — verified at runtime via the ping
    diagnostic. We accept lowercase strings from callers and translate.
    """
    s = (s or "program").strip().lower()
    pt = _g("PouType")
    mapping = {
        "program": getattr(pt, "Program", None),
        "prg": getattr(pt, "Program", None),
        "function_block": getattr(pt, "FunctionBlock", None),
        "fb": getattr(pt, "FunctionBlock", None),
        "function": getattr(pt, "Function", None),
        "fun": getattr(pt, "Function", None),
    }
    v = mapping.get(s)
    if v is None:
        raise RuntimeError(
            "Unknown POU type: " + repr(s) + ". Use program / function_block / function."
        )
    return v


# ---------------------------------------------------------------------------
# Textual editing — declaration + implementation
# ---------------------------------------------------------------------------


# Set by the watcher in shared mode (see _shared.Person.check_text): asked
# before a text is replaced, and raises when the person changed that text and
# the assistant has not read it since.
before_text_write = None
# _shared.Person while the shared mode runs, else None. A write that is held
# over several commands asks it what the person did in the meantime.
person = None


def set_text_object_content(text_obj, new_text):
    """Replace the contents of a textual object (declaration or implementation).

    The scripting docs use `replace()` on `textual_declaration` /
    `textual_implementation`. This wrapper centralizes the call so we can
    swap to a different mechanism if SP22 changes it.
    """
    if text_obj is None:
        raise RuntimeError("textual object is None (POU may be graphical, not textual)")
    if before_text_write is not None:
        before_text_write(text_obj)
    text_obj.replace(new_text)


def get_text_object_content(text_obj):
    if text_obj is None:
        return ""
    try:
        return text_obj.text
    except Exception:
        # Some versions expose a `get_text` method instead.
        if hasattr(text_obj, "get_text"):
            return text_obj.get_text()
        return ""


def read_text_object(text_obj):
    """The text of a textual object, or an error when it cannot be read.

    get_text_object_content answers "" for a failed read, which is fine for
    showing code and wrong for anything that stores the text to write it
    back later: an empty string would then stand for code that exists.
    """
    if text_obj is None:
        return ""
    try:
        return text_obj.text
    except Exception as first:
        # Some versions expose a `get_text` method instead.
        if hasattr(text_obj, "get_text"):
            return text_obj.get_text()
        raise RuntimeError("the text could not be read (%s)" % first)


# A plain-text build message: "... : error C0032: ..." or "[ERROR] ...".
_TEXT_SEVERITY = re.compile(
    r"(?:^\s*\[?\s*|[:\]]\s*)(fatal error|fatal|error|warning)"
    r"(?=\s*\]|\s*:|\s+[A-Za-z]{0,3}\d)", re.IGNORECASE)
# The closing line of a build: "... 2 error(s), 0 warning(s) ...".
_TEXT_TOTALS = re.compile(
    r"(\d+)\s+errors?\b|(\d+)\s+error\(s\)|(\d+)\s+warnings?\b|(\d+)\s+warning\(s\)",
    re.IGNORECASE)


def text_message_severity(text):
    """"error", "warning" or "info" for a build message that came as plain
    text, read from the words CODESYS puts in front of a message."""
    match = _TEXT_SEVERITY.search(str(text or ""))
    if not match:
        return "info"
    return "warning" if match.group(1).lower() == "warning" else "error"


def text_message_totals(text):
    """(errors, warnings) from a closing line such as "0 error(s), 1
    warning(s)". A count the line does not give is None."""
    errors = warnings = None
    for err_a, err_b, warn_a, warn_b in _TEXT_TOTALS.findall(str(text or "")):
        if err_a or err_b:
            errors = int(err_a or err_b)
        if warn_a or warn_b:
            warnings = int(warn_a or warn_b)
    return errors, warnings


# ---------------------------------------------------------------------------
# Library names
# ---------------------------------------------------------------------------

def _version_key(version):
    """Sort key for a dotted version string. Non-numeric parts sort lowest."""
    key = []
    for part in str(version or "").split("."):
        try:
            key.append(int(part))
        except ValueError:
            key.append(-1)
    return tuple(key)


def resolve_library_name(name, installed, version=None):
    """Turn what a caller typed into a name `add_library` resolves.

    `add_library` wants a full reference name, "Util, * (System)" or
    "Util, 3.5.19.0 (System)". Callers type "Util". A bare name is not a
    library to CODESYS: SP19 and SP20 refuse it ("The placeholder library
    'Util' could not be resolved") and SP22 adds a reference that resolves to
    nothing. So a bare name is looked up among the installed libraries here.

    `installed` is a list of dicts with `title`, `version`, `company` and
    `default_namespace`, as `library.list_installed` returns them.

    Returns (resolved_name, candidates):
      - a name that already has a comma is a full name and comes back as is;
      - a bare name matching an installed library's title, or failing that its
        namespace, becomes "<title>, * (<company>)", the newest one winning
        when several companies ship the title. With `version` it becomes
        "<title>, <version> (<company>)" and that version must be installed;
      - no match gives (None, candidates), where candidates are the installed
        versions of the title if only the version was wrong.
    """
    name = (name or "").strip()
    if "," in name:
        return name, []
    wanted = name.lower()
    matches = [lib for lib in installed
               if str(lib.get("title") or "").strip().lower() == wanted]
    if not matches:
        matches = [lib for lib in installed
                   if str(lib.get("default_namespace") or "").strip().lower() == wanted]
    if not matches:
        return None, []
    matches = sorted(matches, key=lambda lib: _version_key(lib.get("version")),
                     reverse=True)
    candidates = ["{}, {} ({})".format(lib.get("title"), lib.get("version"),
                                       lib.get("company")) for lib in matches]
    if version and version != "*":
        for lib in matches:
            if str(lib.get("version")) == str(version):
                return "{}, {} ({})".format(lib.get("title"), version,
                                            lib.get("company")), candidates
        return None, candidates
    best = matches[0]
    return "{}, * ({})".format(best.get("title"), best.get("company")), candidates


# CLR enum member names of _3S.CoDeSys.TaskConfig.KindOfTask, keyed by the
# spelling a caller may use.
_TASK_KINDS = {
    "cyclic": "Cyclic",
    "freewheeling": "Freewheeling",
    "event": "Event",
    "externalevent": "ExternalEvent",
    "status": "Status",
    "parentsynchron": "ParentSynchron",
}


def task_kind_member(kind):
    """Map a task type as a caller writes it to the KindOfTask member name.

    Case, spaces, "-" and "_" are ignored, so "external_event",
    "External Event" and "ExternalEvent" are the same. Raises RuntimeError
    naming the valid choices otherwise.
    """
    key = str(kind or "").lower()
    for ch in (" ", "_", "-"):
        key = key.replace(ch, "")
    if key in _TASK_KINDS:
        return _TASK_KINDS[key]
    raise RuntimeError(
        "Unknown task type '" + str(kind) + "'. Use one of: cyclic, "
        "freewheeling, event, external_event, status, parent_synchron."
    )


# ---------------------------------------------------------------------------
# Applications
# ---------------------------------------------------------------------------
TYPEGUID_APPLICATION = "639b491f-5557-464c-af91-1471bac9f549"


def parent_of(obj):
    try:
        return obj.parent
    except Exception:
        return None


def owning_device(obj):
    """The device a tree object sits under, or None."""
    node = parent_of(obj)
    for _ in range(40):     # bounded: never loop on a strange tree
        if node is None:
            return None
        try:
            if getattr(node, "is_device", False):
                return node
        except Exception:
            pass
        node = parent_of(node)
    return None


def tree_path(obj):
    """"Device/Plc Logic/Application/PLC_PRG" for a tree object."""
    names = []
    node = obj
    for _ in range(40):
        if node is None:
            break
        n = _safe_name(node)
        if n and n != "<unnamed>":
            names.append(n)
        node = parent_of(node)
    names.reverse()
    return "/".join(names)


def find_applications(root):
    """Every Application object under `root`, in tree order."""
    apps = []

    def visit(obj):
        try:
            children = list(obj.get_children(False))
        except Exception:
            children = []
        for ch in children:
            if _type_guid(ch) == TYPEGUID_APPLICATION:
                apps.append(ch)
            visit(ch)

    visit(root)
    return apps


def application_label(app_name, device_name):
    return (device_name + "/" + app_name) if device_name else app_name


def choose_application(entries, name=None):
    """Index of the application meant by `name`.

    `entries` is a list of (application name, owning device name or None).
    `name` may be the application's name, its device's name, or
    "Device/Application". A name that fits several applications is an error,
    never a pick: two PLCs that each hold the default "Application" used to
    resolve to whichever came first, and a login, write or reset then went
    to a controller nobody had named.
    """
    labels = [application_label(e[0], e[1]) for e in entries]
    if not entries:
        raise RuntimeError("No Application object found in the project.")
    if not name:
        if len(entries) == 1:
            return 0
        raise RuntimeError(
            "The project has several applications (" + ", ".join(labels)
            + "). Pass 'application' as Device/Application to say which.")
    wanted = str(name).replace("\\", "/").strip().lower()
    hits = []
    for i in range(len(entries)):
        e = entries[i]
        names = [e[0].lower(), labels[i].lower()]
        if e[1]:
            names.append(e[1].lower())
        if wanted in names:
            hits.append(i)
    if not hits:
        raise RuntimeError(
            "Application not found: " + str(name) + ". The project has: "
            + ", ".join(labels) + ".")
    if len(hits) > 1:
        raise RuntimeError(
            "'" + str(name) + "' fits several applications ("
            + ", ".join([labels[i] for i in hits])
            + "). Pass 'application' as Device/Application to say which.")
    return hits[0]


def resolve_application(proj, name=None):
    """The Application object meant by `name` (see choose_application)."""
    apps = find_applications(proj)
    entries = []
    for a in apps:
        dev = owning_device(a)
        entries.append((_safe_name(a), _safe_name(dev) if dev is not None else None))
    return apps[choose_application(entries, name)]


def objects_named(objects, name, what):
    """The one object in `objects` called `name`.

    Raises when there is none, and when there are several: a task or a
    symbol configuration of the same name exists once per application.
    """
    found = [o for o in objects if _safe_name(o) == name]
    if not found:
        raise RuntimeError(what + " not found: " + str(name))
    if len(found) > 1:
        raise RuntimeError(
            "Several " + what.lower() + "s are called '" + str(name) + "' ("
            + ", ".join([tree_path(o) for o in found])
            + "). Pass 'application' as Device/Application to say which.")
    return found[0]


# ---------------------------------------------------------------------------
# Symbol pragmas
# ---------------------------------------------------------------------------
import re as _re_sym

SYMBOL_ACCESS = ("read", "write", "readwrite", "none")

# A pragma line may carry a comment after it: {attribute ...} // for the HMI
_PRAGMA_TAIL = r"\s*(?://.*|\(\*.*\*\)\s*)?$"
_SYM_PRAGMA_RE = _re_sym.compile(
    r"^\s*\{\s*attribute\s+'symbol'\s*:=\s*'([A-Za-z]+)'\s*\}" + _PRAGMA_TAIL,
    _re_sym.I)
_ANY_PRAGMA_RE = _re_sym.compile(r"^\s*\{.*\}" + _PRAGMA_TAIL)
_VAR_DECL_RE = _re_sym.compile(
    r"^(\s*)([A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*)\s*(?:AT\s+%\S+\s*)?:(?!=)", _re_sym.I)
_HEADER_RE = _re_sym.compile(
    r"^(\s*)(PROGRAM|FUNCTION_BLOCK|FUNCTION|VAR_GLOBAL|TYPE|INTERFACE|METHOD|"
    r"PROPERTY)\b", _re_sym.I)


def _decl_names(line):
    m = _VAR_DECL_RE.match(line)
    if not m:
        return []
    return [n.strip() for n in m.group(2).split(",")]


def _pragma_above(lines, index):
    """Index of the symbol pragma among the pragma lines directly above
    lines[index], or None."""
    i = index - 1
    while i >= 0 and _ANY_PRAGMA_RE.match(lines[i]):
        if _SYM_PRAGMA_RE.match(lines[i]):
            return i
        i -= 1
    return None


def _header_index(lines):
    for i in range(len(lines)):
        if _HEADER_RE.match(lines[i]):
            return i
    return None


def _code_lines(text):
    """The lines of `text` with comments and strings blanked out.

    Headers and declarations are looked for in these, so that a word like
    "Program" inside a header comment, or a declaration that is commented
    out, is not taken for the real thing. Line numbers match the raw text.
    """
    return blank_comments_and_strings(text or "").replace("\r\n", "\n").split("\n")


def symbol_pragmas(decl_text):
    """Which symbols a declaration exports.

    Returns {"object": access-or-None, "variables": {name: access}}. "object"
    is the pragma above the PROGRAM / VAR_GLOBAL / ... line, which exports
    every variable of the object; a variable's own pragma overrides it.
    """
    lines = (decl_text or "").replace("\r\n", "\n").split("\n")
    code = _code_lines(decl_text)
    out = {"object": None, "variables": {}}
    head = _header_index(code)
    if head is not None:
        at = _pragma_above(lines, head)
        if at is not None:
            out["object"] = _SYM_PRAGMA_RE.match(lines[at]).group(1).lower()
    for i in range(len(lines)):
        names = _decl_names(code[i])
        if not names:
            continue
        at = _pragma_above(lines, i)
        if at is None:
            continue
        access = _SYM_PRAGMA_RE.match(lines[at]).group(1).lower()
        for n in names:
            out["variables"][n] = access
    return out


def set_symbol_pragma(decl_text, name, access, together=None):
    """Set, change or clear a symbol pragma in a declaration.

    A pragma applies to the whole line below it, so on `a, b : BOOL;` it
    marks both. That is refused unless every name on the line is listed in
    `together` (the names the caller asked for).

    `name` is a variable, or None for the whole object (the pragma goes above
    its PROGRAM / VAR_GLOBAL / ... line). `access` is one of SYMBOL_ACCESS, or
    None to take the pragma away. An existing pragma is replaced, never
    doubled. Returns (new_text, previous_access_or_None, changed).
    Raises RuntimeError if the variable or the header line is not there.
    """
    if access is not None:
        access = str(access).strip().lower()
        if access not in SYMBOL_ACCESS:
            raise RuntimeError("access must be one of: " + ", ".join(SYMBOL_ACCESS))
    text = decl_text or ""
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.replace("\r\n", "\n").split("\n")
    code = _code_lines(text)
    target = None
    if name is None:
        target = _header_index(code)
        if target is None:
            raise RuntimeError("no PROGRAM / VAR_GLOBAL / ... line found in the declaration")
    else:
        for i in range(len(lines)):
            if name in _decl_names(code[i]):
                target = i
                break
        if target is None:
            raise RuntimeError("variable '" + str(name) + "' is not declared here")
    at = _pragma_above(lines, target)
    previous = None
    if at is not None:
        previous = _SYM_PRAGMA_RE.match(lines[at]).group(1).lower()
    if previous == access:
        return text, previous, False
    if name is not None:
        asked = [str(x).lower() for x in (together or [name])]
        others = [x for x in _decl_names(code[target]) if x.lower() not in asked]
        if others:
            raise RuntimeError(
                "'" + str(name) + "' shares its declaration line with "
                + ", ".join(others) + ", and a symbol pragma applies to the "
                "whole line. Give '" + str(name) + "' a line of its own, or "
                "name every variable of that line in `names`.")
    indent = _re_sym.match(r"^(\s*)", lines[target]).group(1)
    if access is None:
        del lines[at]
    else:
        pragma = indent + "{attribute 'symbol' := '" + access + "'}"
        if at is not None:
            lines[at] = pragma
        else:
            lines.insert(target, pragma)
    return newline.join(lines), previous, True


def same_iec_value(current, new):
    """True if writing `new` would leave `current` as it is.

    CODESYS reads values back typed ("INT#1", "TRUE", "REAL#1.5"); callers
    write them plain ("1", "true", 1.5). Compares numbers as numbers,
    quoted strings exactly, and everything else as case-insensitive text,
    ignoring the type prefix.
    When unsure it answers False: a preview should not promise "no change".
    """
    def strip(v):
        s = str(v).strip()
        if "#" in s and not s.startswith("'") and not s.startswith('"'):
            head, tail = s.split("#", 1)
            # T#1s, TIME#1s, 16#FF keep their prefix: it is part of the value.
            if head.upper() not in ("T", "TIME", "LTIME", "D", "DATE", "DT", "TOD",
                                    "DATE_AND_TIME", "TIME_OF_DAY", "2", "8", "16"):
                s = tail
        return s
    a, b = strip(current), strip(new)
    if a[:1] in ("'", '"') or b[:1] in ("'", '"'):
        # A string: 'Start' and 'START' are different values. The caller may
        # leave the quotes off, the PLC never does.
        def unquote(s):
            if len(s) >= 2 and s[0] in ("'", '"') and s[-1] == s[0]:
                return s[1:-1]
            return s
        return unquote(a) == unquote(b)
    try:
        # Whole numbers as whole numbers: a float cannot tell two LINT
        # values above 2**53 apart.
        return int(a, 10) == int(b, 10)
    except (TypeError, ValueError):
        pass
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return a.lower() == b.lower()


# ---------------------------------------------------------------------------
# Variable declarations
# ---------------------------------------------------------------------------
_VAR_QUALIFIERS = ("CONSTANT", "RETAIN", "PERSISTENT", "NON_RETAIN")
_VAR_SECTION_RE = _re_sym.compile(
    r"^\s*(VAR_INPUT|VAR_OUTPUT|VAR_IN_OUT|VAR_GLOBAL|VAR_TEMP|VAR_STAT|"
    r"VAR_EXTERNAL|VAR_INST|VAR)\b((?:\s+(?:" + "|".join(_VAR_QUALIFIERS)
    + r")\b)*)", _re_sym.I)
_END_VAR_RE = _re_sym.compile(r"^\s*END_VAR\b", _re_sym.I)
_FULL_DECL_RE = _re_sym.compile(
    r"^\s*([A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*)\s*(?:AT\s+(%\S+)\s*)?"
    r":(?!=)\s*(.+?)\s*;", _re_sym.I)
# The same without the line anchor, for the second and later declarations
# on one line (a : INT; b : BOOL;).
_NEXT_DECL_RE = _re_sym.compile(
    r"\s*([A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*)\s*(?:AT\s+(%\S+)\s*)?"
    r":(?!=)\s*(.+?)\s*;", _re_sym.I)


def _section_of(code_line):
    """(base, sorted qualifier tuple) of a VAR... line, or None."""
    m = _VAR_SECTION_RE.match(code_line)
    if not m:
        return None
    quals = tuple(sorted([q.upper() for q in m.group(2).split()]))
    return m.group(1).upper(), quals


def _section_label(section):
    return " ".join([section[0]] + list(section[1]))


def parse_var_declarations(text):
    """Every variable a declaration text declares.

    Returns a list of {section, name, type, init, pragma}, plus "qualifiers"
    (["CONSTANT"], ...) and "address" (the AT %... location) where present.
    `a, b : INT;` yields one entry per name. Commented-out declarations are
    not counted.
    """
    raw = (text or "").replace("\r\n", "\n").split("\n")
    code = _code_lines(text)
    out = []
    current = None
    pending_pragma = None
    for i in range(len(raw)):
        if _END_VAR_RE.match(code[i]):
            current = None
            pending_pragma = None
            continue
        sec = _section_of(code[i])
        if sec is not None:
            current = sec
            continue
        if current is None:
            continue
        stripped = raw[i].strip()
        if _ANY_PRAGMA_RE.match(raw[i]):
            pending_pragma = stripped
            continue
        m = _FULL_DECL_RE.match(code[i])
        if not m:
            continue
        while m:
            # Positions come from the blanked line; the text from the real
            # one, so a string initial value keeps its characters.
            # The blanked string is spaces, which the pattern counts as the
            # gap before the ";", so the end is taken from the ";" itself.
            start, end = m.start(3), m.end() - 1
            init = None
            typ = raw[i][start:end].strip()
            cut = code[i][start:end].find(":=")
            if cut >= 0:
                typ = raw[i][start:start + cut].strip()
                init = raw[i][start + cut + 2:end].strip()
            for name in [n.strip() for n in m.group(1).split(",")]:
                entry = {"section": current[0], "name": name, "type": typ,
                         "init": init, "pragma": pending_pragma}
                if current[1]:
                    entry["qualifiers"] = list(current[1])
                if m.group(2):
                    entry["address"] = m.group(2)
                out.append(entry)
            # a : INT; b : BOOL;  -- the next declaration on the same line
            m = _NEXT_DECL_RE.match(code[i], m.end())
        pending_pragma = None
    return out


def add_variable_to_declaration(text, name, var_type, section=None, init=None,
                                comment=None, pragma=None):
    """Add one variable to a declaration text.

    `section` is "VAR", "VAR_INPUT", "VAR CONSTANT", ...; a block is only
    used when its qualifiers match exactly, so a plain variable never lands
    in a VAR CONSTANT or VAR RETAIN block. Without `section` it is
    VAR_GLOBAL for a global variable list and VAR otherwise. Raises if the
    name is already declared. Returns (new_text, section_label, created).
    """
    text = text or ""
    wanted_name = str(name).strip()
    for v in parse_var_declarations(text):
        if v["name"].lower() == wanted_name.lower():
            raise RuntimeError(
                "'" + wanted_name + "' is already declared here (in "
                + _section_label((v["section"], tuple(v.get("qualifiers", []))))
                + ").")
    # A declaration the line parser does not read (the name on one line and
    # its type on the next) still counts: look for "name ... :" anywhere in
    # the code, comments and strings left out.
    loose = _re_sym.compile(
        r"(?<![A-Za-z0-9_.])" + _re_sym.escape(wanted_name)
        + r"\s*(?:,\s*[A-Za-z_]\w*\s*)*(?:AT\s+%\S+\s*)?:(?!=)", _re_sym.I)
    if loose.search(blank_comments_and_strings(text)):
        raise RuntimeError("'" + wanted_name + "' is already declared here.")
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.replace("\r\n", "\n").split("\n")
    code = _code_lines(text)
    if section:
        words = str(section).upper().split()
        bad = [w for w in words[1:] if w not in _VAR_QUALIFIERS]
        if bad or _section_of(words[0]) is None:
            raise RuntimeError("unknown section: " + str(section))
        wanted = (words[0], tuple(sorted(words[1:])))
    else:
        is_gvl = False
        for c in code:
            sec = _section_of(c)
            if sec is not None:
                is_gvl = sec[0] == "VAR_GLOBAL"
                break
        wanted = ("VAR_GLOBAL" if is_gvl else "VAR", ())

    line = "\t" + wanted_name + " : " + str(var_type)
    if init is not None and str(init) != "":
        line += " := " + str(init)
    line += ";"
    if comment:
        line += "  // " + str(comment)
    block = []
    if pragma:
        block.append("\t" + str(pragma))
    block.append(line)

    out_lines = []
    inserted = False
    current = None
    for i in range(len(lines)):
        sec = _section_of(code[i])
        if sec is not None:
            current = sec
        if _END_VAR_RE.match(code[i]):
            if current == wanted and not inserted:
                out_lines.extend(block)
                inserted = True
            current = None
        out_lines.append(lines[i])
    if not inserted:
        out_lines.append(_section_label(wanted))
        out_lines.extend(block)
        out_lines.append("END_VAR")
    return newline.join(out_lines), _section_label(wanted), not inserted


# ---------------------------------------------------------------------------
# Build message positions
# ---------------------------------------------------------------------------
_POS_NUM_RE = _re_sym.compile(r"\d+")
_POS_PART_RE = _re_sym.compile(r"\(\s*(decl|impl)", _re_sym.I)


def parse_position(position_text):
    """"Line 4, Column 2 (Impl)" -> (4, 2, "impl"); None if it has no line.

    Only the numbers and the (Decl)/(Impl) tag are read, so a localized
    "Zeile 4, Spalte 2 (Impl)" parses the same.
    """
    text = str(position_text or "")
    nums = _POS_NUM_RE.findall(text)
    if not nums:
        return None
    line = int(nums[0])
    column = int(nums[1]) if len(nums) > 1 else 1
    m = _POS_PART_RE.search(text)
    part = m.group(1).lower() if m else None
    return (line, column, part)


def source_line(text, line):
    """Line number `line` (1-based) of `text`, without its line ending; None
    if the text has no such line."""
    lines = (text or "").replace("\r\n", "\n").split("\n")
    if line < 1 or line > len(lines):
        return None
    return lines[line - 1]


# ---------------------------------------------------------------------------
# Find references
# ---------------------------------------------------------------------------
def blank_comments_and_strings(text):
    """Replace comments and string literals by spaces, keeping every line
    and column where it was. Handles // line comments, (* ... *) block
    comments (nested), and '...' / "..." literals with $ escapes."""
    src = text or ""
    out = []
    i = 0
    n = len(src)
    depth = 0
    quote = None
    line_comment = False
    while i < n:
        ch = src[i]
        nxt = src[i + 1] if i + 1 < n else ""
        if ch == "\n":
            line_comment = False
            out.append(ch)
            i += 1
            continue
        if ch == "\r":
            out.append(ch)
            i += 1
            continue
        if line_comment:
            out.append(" ")
            i += 1
        elif depth:
            if ch == "(" and nxt == "*":
                depth += 1
                out.append("  ")
                i += 2
            elif ch == "*" and nxt == ")":
                depth -= 1
                out.append("  ")
                i += 2
            else:
                out.append(" ")
                i += 1
        elif quote:
            if ch == "$" and nxt and nxt != "\n":
                out.append("  ")
                i += 2
            else:
                if ch == quote:
                    quote = None
                out.append(" ")
                i += 1
        elif ch == "/" and nxt == "/":
            line_comment = True
            out.append("  ")
            i += 2
        elif ch == "(" and nxt == "*":
            depth = 1
            out.append("  ")
            i += 2
        elif ch in ("'", '"'):
            quote = ch
            out.append(" ")
            i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def find_identifier(text, name, part="impl"):
    """Where `name` is used in a declaration or implementation text.

    Whole identifiers only, case-insensitive as IEC is, comments and strings
    skipped. `name` may be qualified ("GVL.xRun"). Returns a list of
    {"line", "column", "text", "kind"}; kind is "declaration" (declared
    here), "write" (assigned with :=, S=, R= or REF=, or filled by a call's
    `=>` output), or "read". A hit reached through a qualifier
    ("GVL.xRun" when looking for "xRun") also carries "qualified": True: it
    is the same name, but may be a different variable.
    """
    if not name:
        return []
    code = blank_comments_and_strings(text)
    pattern = _re_sym.compile(
        r"(?<![A-Za-z0-9_])" + _re_sym.escape(name) + r"(?![A-Za-z0-9_])", _re_sym.I)
    raw_lines = (text or "").replace("\r\n", "\n").split("\n")
    code_lines = code.replace("\r\n", "\n").split("\n")
    hits = []
    depth = 0   # open parentheses at the start of the line
    for idx in range(len(code_lines)):
        line = code_lines[idx]
        for m in pattern.finditer(line):
            after = line[m.end():]
            before = line[:m.start()]
            in_call = depth + before.count("(") - before.count(")") > 0
            # A statement may break anywhere: `x` on one line and `:= 1;`
            # on the next, or `fb(Q =>` with the variable below it. Where
            # the line ends (or starts) at the name, look at the lines
            # around it as well.
            if not after.strip():
                after = after + " " + " ".join(code_lines[idx + 1:idx + 4])
            if not before.strip():
                before = " ".join(code_lines[max(0, idx - 3):idx]) + " " + before
            kind = "read"
            if part == "decl" and name.lower() in [x.lower() for x in _decl_names(line)]:
                kind = "declaration"
            elif _re_sym.search(r"=>\s*$", before):
                kind = "write"      # fb(Q => name): the call writes it
            elif _assignment_follows(after) and not in_call:
                # Inside a call's parentheses `name := x` hands x to the
                # parameter called `name`; it assigns no variable.
                kind = "write"
            hit = {
                "line": idx + 1, "column": m.start() + 1,
                "text": raw_lines[idx].strip(), "kind": kind,
            }
            if _re_sym.search(r"\.\s*$", before):
                hit["qualified"] = True
            hits.append(hit)
        depth = max(0, depth + line.count("(") - line.count(")"))
    return hits


def _assignment_follows(after):
    """True if the text after an identifier makes it an assignment target.

    Steps over what may sit between the name and the operator: an index,
    nested ones included (a[b[1]] := ...), and member access (st.a := ...,
    which changes `st` too).
    """
    i, n = 0, len(after)
    while i < n:
        c = after[i]
        if c in " \t":
            i += 1
        elif c == "[":
            level = 0
            while i < n:
                if after[i] == "[":
                    level += 1
                elif after[i] == "]":
                    level -= 1
                    if level == 0:
                        break
                i += 1
            if i >= n:
                return False    # the index runs on to the next line
            i += 1
        elif c == "." or c == "^":
            i += 1
            while i < n and (after[i].isalnum() or after[i] in "_ \t"):
                i += 1
        else:
            break
    rest = after[i:]
    return bool(_re_sym.match(r"(?::=|S=|R=|REF=)", rest))


# ---------------------------------------------------------------------------
# Watching values over time
# ---------------------------------------------------------------------------
def iec_number(value):
    """A value read from the PLC as a number, or None ("INT#5" -> 5.0,
    "TRUE" -> 1.0, "REAL#1.5" -> 1.5, "'abc'" -> None)."""
    s = str(value).strip()
    if s.upper() == "TRUE":
        return 1.0
    if s.upper() == "FALSE":
        return 0.0
    if "#" in s and not s.startswith("'") and not s.startswith('"'):
        head, tail = s.split("#", 1)
        if head in ("16", "8", "2"):
            try:
                return float(int(tail.replace("_", ""), int(head)))
            except ValueError:
                return None
        s = tail
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def series_summary(values):
    """Summarise one variable's samples: first, last, how often it changed,
    and min / max when every sample is a number."""
    values = list(values)
    out = {"samples": len(values)}
    if not values:
        return out
    out["first"] = values[0]
    out["last"] = values[-1]
    changes = 0
    for i in range(1, len(values)):
        if values[i] != values[i - 1]:
            changes += 1
    out["changes"] = changes
    numbers = [iec_number(v) for v in values]
    if all(x is not None for x in numbers):
        out["min"] = min(numbers)
        out["max"] = max(numbers)
    return out


def walk_textual(root, unread=None):
    """Every object under `root` that carries text, as (path, object).

    Children that cannot be listed are written into `unread` (a list of
    {object, error}) when one is given. A caller that stores or changes
    what it finds has to pass one: without it a failed read looks the
    same as a place with nothing in it.
    """
    out = []

    def visit(o, path):
        try:
            children = list(o.get_children(False))
        except Exception as exc:
            children = []
            if unread is not None:
                unread.append({"object": path or "(project)",
                               "error": str(exc)[:200]})
        for ch in children:
            name = _safe_name(ch)
            here = path + "/" + name if path else name
            if _is_textual(ch):
                out.append((here, ch))
            visit(ch, here)

    visit(root, "")
    return out


# ---------------------------------------------------------------------------
# Searching and editing text
# ---------------------------------------------------------------------------

def search_text(text, pattern, ignore_case=False):
    """Lines of `text` that match the regular expression `pattern`.

    Returns [{"line", "column", "text"}], one entry per matching line.
    """
    try:
        rx = _re_sym.compile(pattern, _re_sym.I if ignore_case else 0)
    except Exception as exc:
        raise RuntimeError("Not a valid regular expression: %s (%s)" % (pattern, exc))
    hits = []
    lines = (text or "").replace("\r\n", "\n").split("\n")
    for idx in range(len(lines)):
        m = rx.search(lines[idx])
        if m:
            hits.append({"line": idx + 1, "column": m.start() + 1,
                         "text": lines[idx].strip()})
    return hits


def replace_in_text(text, old, new, expected=1, regex=False, ignore_case=False):
    """Replace `old` by `new` in `text`. Returns (new_text, count).

    The number of matches has to be `expected` (default 1), so a text that
    occurs more often, or not at all, is an error instead of a guess.
    `expected` 0 means "every match, at least one". Line endings of the
    original are kept; `old` and `new` are written with "\\n".
    """
    if not old:
        raise RuntimeError("The text to replace is empty.")
    text = text or ""
    crlf = "\r\n" in text
    body = text.replace("\r\n", "\n")
    old = old.replace("\r\n", "\n")
    new = (new or "").replace("\r\n", "\n")
    if regex:
        try:
            rx = _re_sym.compile(old, (_re_sym.I if ignore_case else 0) | _re_sym.M)
        except Exception as exc:
            raise RuntimeError("Not a valid regular expression: %s (%s)" % (old, exc))
    else:
        rx = _re_sym.compile(_re_sym.escape(old), _re_sym.I if ignore_case else 0)
    count = len(rx.findall(body))
    if count == 0:
        raise RuntimeError("The text to replace was not found.")
    if expected and count != expected:
        raise RuntimeError(
            "The text to replace occurs %d times, expected %d. Give more of the "
            "surrounding text to make it unique, or pass the count you expect."
            % (count, expected))
    if regex:
        result = rx.sub(new, body)
    else:
        result = rx.sub(lambda m: new, body)
    if crlf:
        result = result.replace("\n", "\r\n")
    return result, count


def slice_lines(text, start_line=None, end_line=None):
    """Lines `start_line`..`end_line` (1-based, inclusive) of `text`, and
    the total number of lines."""
    lines = (text or "").replace("\r\n", "\n").split("\n")
    total = len(lines)
    if not start_line and not end_line:
        return text or "", total
    first = max(1, int(start_line or 1))
    last = min(total, int(end_line or total))
    if first > last:
        return "", total
    return "\n".join(lines[first - 1:last]), total


def glob_to_regex(pattern):
    """A "/"-separated glob as a regular expression: `*` stays inside one
    path segment, `**` crosses segments, `?` is one character."""
    out = []
    i = 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "*":
            if pattern[i:i + 2] == "**":
                i += 2
                if pattern[i:i + 1] == "/":
                    i += 1
                    out.append("(?:.*/)?")
                else:
                    out.append(".*")
                continue
            out.append("[^/]*")
        elif ch == "?":
            out.append("[^/]")
        else:
            out.append(_re_sym.escape(ch))
        i += 1
    return "^" + "".join(out) + "$"


def glob_match(path, pattern):
    """Whether a tree path matches a glob. A pattern without "/" is matched
    against the object's name alone. Case is ignored, as in IEC names."""
    pattern = (pattern or "").strip().replace("\\", "/")
    if not pattern:
        return False
    subject = path if "/" in pattern else path.rsplit("/", 1)[-1]
    return _re_sym.match(glob_to_regex(pattern), subject, _re_sym.I) is not None


def replace_identifier(text, old, new, part="impl", include_qualified=True):
    """Rename the identifier `old` to `new` wherever `find_identifier` sees
    it. Returns (new_text, hits). Comments and strings are left alone."""
    hits = find_identifier(text, old, part)
    if not include_qualified:
        hits = [x for x in hits if not x.get("qualified")]
    if not hits:
        return text, []
    crlf = "\r\n" in (text or "")
    lines = (text or "").replace("\r\n", "\n").split("\n")
    for hit in sorted(hits, key=lambda x: (x["line"], x["column"]), reverse=True):
        line = lines[hit["line"] - 1]
        start = hit["column"] - 1
        lines[hit["line"] - 1] = line[:start] + new + line[start + len(old):]
    return ("\r\n" if crlf else "\n").join(lines), hits


def rename_at(text, old, new, spots, part="impl", owner=True):
    """Rename `old` to `new` at exactly the given places and nowhere else.

    `spots` is a list of (line, column); both count from 1. A column of None
    means "the identifier on that line", which is how a declaration is
    reported. Such a line may hold the name more than once, as in
    `x : INT := GVL.x;`, where the two are different variables. Then only
    one kind is renamed: the plain name when this text belongs to the
    object that declares the variable (`owner`), and otherwise the
    qualified one, since a plain name declared here is a local variable
    that only shares the name. Returns (new_text, problems): with any
    problem the text comes back unchanged, so a caller can stop before
    touching anything.
    """
    crlf = "\r\n" in (text or "")
    lines = (text or "").replace("\r\n", "\n").split("\n")
    edits, problems = set(), []
    hits = None
    asked = {}
    for line_no, column in spots:
        if column is None:
            asked[line_no] = asked.get(line_no, 0) + 1
    for line_no, column in spots:
        if line_no < 1 or line_no > len(lines):
            problems.append("line %d does not exist" % line_no)
            continue
        if column is None:
            if hits is None:
                hits = find_identifier(text, old, part)
            on_line = [x for x in hits if x["line"] == line_no]
            if not on_line:
                problems.append("'%s' was not found on line %d" % (old, line_no))
            plain = [x for x in on_line if not x.get("qualified")]
            qualified = [x for x in on_line if x.get("qualified")]
            if plain and qualified:
                if owner:
                    on_line = plain
                elif [x for x in plain if x.get("kind") == "declaration"]:
                    on_line = qualified
            if len(on_line) > asked.get(line_no, 0):
                # More places than the compiler named. Reached through
                # different qualifiers (A.x and B.x) they are different
                # variables, and nothing here says which one is meant.
                reached = set(_qualifier_before(lines[line_no - 1], x["column"])
                              for x in on_line)
                if len(reached) > 1:
                    message = ("line %d holds '%s' %d times (through %s) and the "
                               "compiler names %d without saying which"
                               % (line_no, old, len(on_line),
                                  ", ".join(sorted(q or "no qualifier" for q in reached)),
                                  asked.get(line_no, 0)))
                    if message not in problems:
                        problems.append(message)
                    continue
            for x in on_line:
                edits.add((line_no, x["column"]))
            continue
        found = lines[line_no - 1][column - 1:column - 1 + len(old)]
        if found.lower() != old.lower():
            problems.append("line %d, column %d holds '%s', not '%s'"
                            % (line_no, column, found, old))
            continue
        edits.add((line_no, column))
    if problems:
        return text, problems
    for line_no, column in sorted(edits, reverse=True):
        line = lines[line_no - 1]
        lines[line_no - 1] = line[:column - 1] + new + line[column - 1 + len(old):]
    return ("\r\n" if crlf else "\n").join(lines), []


_QUALIFIER_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)(?:\[[^\]]*\])?\s*\.\s*$")


def _qualifier_before(line, column):
    """The name in front of the dot before `column` (from 1), lower case:
    'a' for the x in `A.x`. '' when the identifier stands alone."""
    m = _QUALIFIER_RE.search(line[:column - 1])
    return m.group(1).lower() if m else ""


def parse_location(text):
    """(line, column or None) from the IDE's location text, in any UI
    language: "Line 2, Column 5 (Impl)" or "Line 3 (Decl)"."""
    import re
    numbers = re.findall(r"\d+", text or "")
    if not numbers:
        return None, None
    return int(numbers[0]), (int(numbers[1]) if len(numbers) > 1 else None)


# ---------------------------------------------------------------------------
# Comparing controller values with expected ones
# ---------------------------------------------------------------------------

def _quoted(text):
    return len(text) >= 2 and text[0] in ("'", '"') and text[-1] == text[0]


_STRING_PREFIX_RE = re.compile(r"^W?STRING#", re.IGNORECASE)


def _string_text(text):
    """What is inside the quotes of 'abc', STRING#'abc' or WSTRING#"abc".
    None when `text` is not a string literal."""
    m = _STRING_PREFIX_RE.match(text)
    body = text[m.end():] if m else text
    return body[1:-1] if _quoted(body) else None


def plain_value(value):
    """A controller value without its type prefix: 'INT#5' -> '5',
    'T#1S500MS' stays, 'TRUE' -> 'TRUE'. Strings keep their quotes off,
    and what is inside the quotes is left alone: the # in 'Batch#42' is
    part of the text."""
    text = str(value).strip()
    if _quoted(text):
        return text[1:-1]
    if "#" in text:
        head, tail = text.split("#", 1)
        if head.upper() not in ("T", "TIME", "LTIME", "D", "DATE", "TOD", "DT",
                                "TIME_OF_DAY", "DATE_AND_TIME", "LDATE", "LTOD", "LDT") \
                and not head.isdigit():
            text = tail          # INT#5, REAL#1.5, BOOL#TRUE; 16#FF keeps its base
    if _quoted(text):
        text = text[1:-1]
    return text


def _as_int(text):
    """A whole number as an exact integer (5, -5, 16#FF, 1_000), else None."""
    low = text.strip().lower().replace("_", "")
    try:
        if "#" in low:
            base, digits = low.split("#", 1)
            return int(digits, int(base))
        return int(low, 10)
    except Exception:
        return None


def _as_number(text):
    low = text.strip().lower()
    if low in ("true", "false"):
        return 1.0 if low == "true" else 0.0
    try:
        if "#" in low:
            base, digits = low.split("#", 1)
            return float(int(digits.replace("_", ""), int(base)))
        return float(low.replace("_", ""))
    except Exception:
        return None


def values_match(actual, expected, tolerance=0.0):
    """Does what the controller reports equal what a test expects? Numbers
    compare as numbers (5, 5.0, 'INT#5', TRUE and 1), within `tolerance`.
    A tolerance of 0 means equal: nothing is added to it. Whole numbers
    compare as whole numbers, so two LINT values that differ by one are
    different however large they are. A string the controller reports in
    quotes compares exactly, case included, with or without quotes on the
    expected side. Everything else compares as text without regard to case.
    """
    if isinstance(expected, bool):
        expected = "TRUE" if expected else "FALSE"
    raw_a, raw_e = str(actual).strip(), str(expected).strip()
    text_a, text_e = _string_text(raw_a), _string_text(raw_e)
    if text_a is not None:
        # A string, with or without its STRING# in front: text, as it is.
        return text_a == (text_e if text_e is not None else raw_e)
    if text_e is not None:
        # The expected side is a string and the controller's value is not.
        return plain_value(raw_a) == text_e
    a, e = plain_value(actual), plain_value(expected)
    bound = abs(float(tolerance or 0.0))
    ia, ie = _as_int(a), _as_int(e)
    if ia is not None and ie is not None:
        diff = abs(ia - ie)
        return diff == 0 if bound == 0 else diff <= bound
    na, ne = _as_number(a), _as_number(e)
    if na is not None and ne is not None:
        return abs(na - ne) <= bound
    return a.lower() == e.lower()


def compare_snapshots(before, now):
    """Rows of what differs between two snapshots. Each snapshot maps
    an object's guid to {path, declaration, implementation}."""
    rows = []
    for guid, old in before.items():
        new = now.get(guid)
        if new is None:
            rows.append({"change": "removed", "object": old["path"], "before": old})
            continue
        parts = [p for p in ("declaration", "implementation")
                 if old.get(p) != new.get(p)]
        renamed = old["path"] != new["path"]
        if parts or renamed:
            row = {"change": "changed", "object": new["path"], "parts": parts,
                   "before": old, "after": new}
            if renamed:
                row["was"] = old["path"]
                if not parts:
                    row["change"] = "renamed"
            rows.append(row)
    for guid, new in now.items():
        if guid not in before:
            rows.append({"change": "added", "object": new["path"], "after": new})
    return sorted(rows, key=lambda r: r["object"].lower())


# ---------------------------------------------------------------------------
# Visualizations: the parts that need no CODESYS
# ---------------------------------------------------------------------------

VISU_COLORS = {
    "black": (0, 0, 0), "white": (255, 255, 255), "red": (255, 0, 0),
    "green": (0, 160, 0), "blue": (0, 0, 255), "yellow": (255, 255, 0),
    "orange": (255, 140, 0), "gray": (128, 128, 128), "grey": (128, 128, 128),
    "lightgray": (211, 211, 211), "lightgrey": (211, 211, 211),
    "darkgray": (64, 64, 64), "darkgrey": (64, 64, 64),
    "cyan": (0, 255, 255), "magenta": (255, 0, 255),
}


def parse_color(value):
    """(alpha, red, green, blue) from '#RRGGBB', '#AARRGGBB', a colour name,
    or a list of three or four numbers. Raises ValueError with the forms
    that are accepted."""
    if isinstance(value, (list, tuple)) and len(value) in (3, 4):
        parts = [int(x) for x in value]
        if all(0 <= x <= 255 for x in parts):
            return tuple([255] + parts) if len(parts) == 3 else tuple(parts)
    text = str(value).strip().lower()
    if text in VISU_COLORS:
        return (255,) + VISU_COLORS[text]
    if text == "transparent":
        return (0, 255, 255, 255)
    digits = text[1:] if text.startswith("#") else ""
    if len(digits) in (6, 8) and all(c in "0123456789abcdef" for c in digits):
        numbers = [int(digits[i:i + 2], 16) for i in range(0, len(digits), 2)]
        return tuple([255] + numbers) if len(numbers) == 3 else tuple(numbers)
    raise ValueError(
        "%r is not a colour. Use '#RRGGBB', '#AARRGGBB', [r, g, b] or one of: %s."
        % (value, ", ".join(sorted(VISU_COLORS))))


VISU_EVENTS = {
    "click": "OnMouseClick", "down": "OnMouseDown", "up": "OnMouseUp",
    "move": "OnMouseMove", "enter": "OnMouseEnter", "leave": "OnMouseLeave",
    "value_changed": "OnValueChanged", "dialog_closed": "OnDialogClosed",
}

VISU_ALIGN = {
    "left": 0, "center": 1, "centre": 1, "centered": 1, "right": 2,
    "top": 0, "middle": 1, "bottom": 2,
}

# A short name for the properties most screens need. Each lists the places
# the property lives in the different element types, first match wins.
VISU_SHORT = {
    "name": ["Element name"],
    "x": ["Position.X"], "y": ["Position.Y"],
    "width": ["Position.Width"], "height": ["Position.Height"],
    "text": ["Texts.Text"], "tooltip": ["Texts.Tooltip"],
    "text_variable": ["Text variables.Text variable"],
    "tooltip_variable": ["Text variables.Tooltip variable"],
    "variable": ["Variable", "Button state variable.Digital variable", "Value"],
    "fill_color": ["Colors.Normal state.Fill color", "Colors.Color"],
    "frame_color": ["Colors.Normal state.Frame color", "Colors.Color"],
    "alarm_fill_color": ["Colors.Alarm state.Fill color", "Colors.Alarm color"],
    "alarm_frame_color": ["Colors.Alarm state.Frame color", "Colors.Alarm color"],
    "color": ["Colors.Color", "Colors.Normal state.Fill color"],
    "alarm_color": ["Colors.Alarm color", "Colors.Alarm state.Fill color"],
    "alarm_variable": ["Color variables.Toggle color"],
    "invisible_variable": ["State variables.Invisible"],
    "disable_variable": ["State variables.Deactivate inputs"],
    "toggle_variable": ["Input configuration.Toggle.Variable"],
    "tap_variable": ["Input configuration.Tap.Variable"],
    "line_width": ["Appearance.Line width"],
    "h_align": ["Text properties.Horizontal alignment"],
    "v_align": ["Text properties.Vertical alignment"],
    "font": ["Text properties.Font"],
    "begin": ["Begin"], "end": ["End"],
    "begin_variable": ["Variable for begin"], "end_variable": ["Variable for end"],
    "image": ["Static ID", "Bitmap info.Static ID", "Background.Image"],
    "switch_variable": ["Switch frame variable.Variable"],
    "move_x_variable": ["Absolute movement.Movement.X"],
    "move_y_variable": ["Absolute movement.Movement.Y"],
    "rotation_variable": ["Absolute movement.Rotation"],
}

# Keys of an element description that are not properties.
VISU_SPEC_KEYS = ("type", "element", "points", "visualizations", "actions", "properties",
                  "radius", "wrap", "access", "parameters")

# Element types the scripting enumeration leaves out. CODESYS makes them for
# the editor's toolbox by the name on the right. Each one here was created
# and read back once in a probe on CODESYS V3.5 SP22 Patch 1. The live test
# places and compiles seven of them: AlarmTable, AlarmBanner, Trend, Meter,
# BarDisplay, Label and Slider.
VISU_EXTRA_TYPES = (
    ("AlarmTable", "VisuFbElemAlarmTable"),
    ("AlarmBanner", "VisuFbElemAlarmBanner"),
    ("Trend", "VisuFbElemTrend"),
    ("Meter", "VisuFbElemMeter360"),
    ("Meter180", "VisuFbElemMeter180"),
    ("Meter90", "VisuFbElemMeter90"),
    ("BarDisplay", "VisuFbElemBarDisplayImage"),
    ("Label", "VisuFbLabel"),
    ("TextField", "VisuFbElemTextfield"),
    ("Slider", "VisuFbElemSlider"),
    ("Scrollbar", "VisuFbElemScrollbar"),
    ("Checkbox", "VisuFbCheckbox"),
    ("ProgressBar", "VisuFbProgressBar"),
    ("SpinBox", "VisuFbElemSpinControl"),
    ("InvisibleInput", "VisuFbElemInvisibleInput"),
    ("GroupBox", "VisuFbGroupBox"),
)

# "Text properties.Text format" in the editor's list.
VISU_WRAP = {"none": 0, "wrap": 1, "ellipsis": 2}
VISU_WRAP_NAMES = {0: "none", 1: "wrap", 2: "ellipsis"}

# What a user group may do with an element.
VISU_ACCESS = {"operable": "Operable", "visible": "OnlyVisible", "invisible": "Invisible"}
VISU_ACCESS_NAMES = dict((v, k) for k, v in VISU_ACCESS.items())
# CODESYS's own group for a client where nobody is logged in.
VISU_NO_USER_GROUP = "None"

# The dialogs of the visualization user management an element can open.
VISU_USER_DIALOGS = {"login": "Login", "logout": "Logout",
                     "change_password": "ChangeUserPassword",
                     "user_configuration": "OpenUserConfiguration"}

# What a visualization is used as (its object properties in CODESYS).
VISU_USAGE = {"visualization": "Visualization", "dialog": "Dialog",
              "numpad": "NumKeypad", "login": "Login"}
VISU_USAGE_NAMES = dict((v, k) for k, v in VISU_USAGE.items())

# The polygon family is made with 5 points by CODESYS; with other counts
# the element is built from its points.
VISU_POLYGONS = ("Polygon", "Polyline", "BezierCurve")
VISU_MAX_SIDE = 8192


def visu_wrap_index(value):
    """The editor's list index for `wrap`: true, false, 'wrap', 'none' or
    'ellipsis'. Raises ValueError."""
    if value is True:
        return 1
    if value is False or value is None:
        return 0
    key = str(value).strip().lower()
    if key in VISU_WRAP:
        return VISU_WRAP[key]
    raise ValueError("'wrap' is true, false or 'ellipsis', got %r" % (value,))


def _is_whole(value):
    return isinstance(value, int) and not isinstance(value, bool)


def visu_page_problems(args):
    """What is wrong with a visu.set_page request, before CODESYS sees it."""
    problems = []
    keys = ("width", "height", "size", "usage", "background", "interface")
    if not any(args.get(k) is not None for k in keys):
        problems.append("nothing to change: give width and height, size: 'auto', "
                        "usage, background or interface")
    width, height = args.get("width"), args.get("height")
    if (width is None) != (height is None):
        problems.append("'width' and 'height' go together")
    for key, value in (("width", width), ("height", height)):
        if value is not None and not (_is_whole(value) and 1 <= value <= VISU_MAX_SIDE):
            problems.append("'%s' is a whole number of pixels from 1 to %d, got %r"
                            % (key, VISU_MAX_SIDE, value))
    size = args.get("size")
    if size is not None:
        if str(size).lower() != "auto":
            problems.append("'size' is 'auto' (CODESYS takes the size from the "
                            "elements); a fixed size is given as width and height")
        elif width is not None:
            problems.append("give either size: 'auto' or width and height, not both")
    usage = args.get("usage")
    if usage is not None and str(usage).lower() not in VISU_USAGE:
        problems.append("'usage' is one of %s, got %r" % (", ".join(sorted(VISU_USAGE)), usage))
    background = args.get("background")
    if background is not None and str(background).lower() != "none":
        try:
            parse_color(background)
        except ValueError as exc:
            problems.append("background: %s; 'none' takes it away" % exc)
        if str(background).strip().lower() == "transparent":
            problems.append("background: a page has no transparent colour; 'none' takes it away")
    interface = args.get("interface")
    if interface is not None and not isinstance(interface, type(u"")) \
            and not isinstance(interface, str):
        problems.append("'interface' is the declaration text of the page, such as "
                        "'VAR_IN_OUT\\n\\tinst : FB_Motor;\\nEND_VAR'")
    return problems


def visu_render_size(width, height, scale):
    """(pixels wide, pixels high) of the picture of a width x height page.
    Raises ValueError with what to do when there is nothing to draw or the
    picture would be too large."""
    if isinstance(scale, bool) or not isinstance(scale, (int, float)) or not 0.1 <= scale <= 4:
        raise ValueError("'scale' is a number from 0.1 to 4, got %r" % (scale,))
    if width < 1 or height < 1:
        raise ValueError(
            "the visualization has no elements and no fixed size, so there is "
            "nothing to draw. Add elements, or give it a size with visu.set_page")
    out = (max(1, int(width * scale + 0.5)), max(1, int(height * scale + 0.5)))
    if max(out) > VISU_MAX_SIDE:
        raise ValueError(
            "the picture would be %dx%d pixels; the limit is %d on a side. "
            "Use a smaller 'scale'" % (out[0], out[1], VISU_MAX_SIDE))
    return out


def visu_spec_problems(spec, types, adding):
    """What is wrong with one element description, before CODESYS sees it."""
    problems = []
    if not isinstance(spec, dict):
        return ["an element is described by an object, got %r" % (spec,)]
    if adding:
        kind = spec.get("type")
        if not kind:
            problems.append("'type' is missing")
        elif str(kind).lower() not in [t.lower() for t in types]:
            problems.append("unknown type %r; the types are: %s" % (kind, ", ".join(types)))
    elif spec.get("element") in (None, ""):
        problems.append("'element' is missing: the id or name of the element to change")
    for key in spec:
        if key not in VISU_SHORT and key not in VISU_SPEC_KEYS:
            problems.append("unknown key %r; for a property without a short name use "
                            "'properties': {\"<path>\": value}" % key)
    for key in ("fill_color", "frame_color", "alarm_fill_color", "alarm_frame_color",
                "color", "alarm_color"):
        if key in spec:
            try:
                parse_color(spec[key])
            except ValueError as exc:
                problems.append("%s: %s" % (key, exc))
    for key in ("h_align", "v_align"):
        if key in spec and not isinstance(spec[key], int) \
                and str(spec[key]).lower() not in VISU_ALIGN:
            problems.append("%s: %r is not one of %s" % (
                key, spec[key], ", ".join(sorted(VISU_ALIGN))))
    for action in spec.get("actions") or []:
        if not isinstance(action, dict) or not action.get("kind"):
            problems.append("an action needs a 'kind'")
            continue
        if str(action.get("event", "click")).lower() not in VISU_EVENTS:
            problems.append("action event %r is not one of %s" % (
                action.get("event"), ", ".join(sorted(VISU_EVENTS))))
        needs = {"write_variable": ["variable"], "execute_st": ["code"],
                 "change_visualization": [], "open_dialog": ["dialog"],
                 "close_dialog": ["dialog"], "switch_frame": ["frame", "index"],
                 "user_management": []}
        kind = str(action["kind"]).lower()
        if kind not in needs:
            problems.append("unknown action kind %r; the kinds are: %s" % (
                action["kind"], ", ".join(sorted(needs))))
            continue
        if kind == "user_management" and str(
                action.get("dialog") or "login").lower() not in VISU_USER_DIALOGS:
            problems.append("action user_management: 'dialog' is one of %s"
                            % ", ".join(sorted(VISU_USER_DIALOGS)))
        if action.get("parameters") is not None:
            if kind != "open_dialog":
                problems.append("'parameters' belongs to an open_dialog action")
            elif not _text_map(action["parameters"]):
                problems.append("action open_dialog: 'parameters' maps each parameter "
                                "of the dialog to a variable or expression, as text")
        for key in needs[kind]:
            if action.get(key) in (None, ""):
                problems.append("action %s needs '%s'" % (kind, key))
        if kind == "change_visualization" and not (
                action.get("visualization") or action.get("expression")
                or action.get("go") in ("previous", "next")):
            problems.append("action change_visualization needs 'visualization', "
                            "'expression' or 'go': 'previous' | 'next'")
    points = spec.get("points")
    if points is not None:
        if not isinstance(points, list) or not all(
                isinstance(p, (list, tuple)) and len(p) == 2 for p in points):
            problems.append("'points' is a list of [x, y] pairs")
        elif len(points) < 2:
            problems.append("'points' needs at least 2 points")
    kind = str(spec.get("type") or "").lower()
    if "radius" in spec:
        radius = spec["radius"]
        if not (_is_whole(radius) and 0 <= radius <= 1000):
            problems.append("'radius' is a whole number of pixels from 0 to 1000, got %r"
                            % (radius,))
        if adding and kind and kind != "roundedrectangle":
            problems.append("'radius' applies to a RoundedRectangle, not a %s" % spec["type"])
    if "wrap" in spec:
        try:
            visu_wrap_index(spec["wrap"])
        except ValueError as exc:
            problems.append(str(exc))
    if "access" in spec:
        access = spec["access"]
        if not isinstance(access, dict) or not access:
            problems.append("'access' maps a user group to operable, visible or "
                            "invisible, e.g. {\"Operator\": \"visible\"}")
        else:
            for group in sorted(access):
                if str(access[group]).lower() not in VISU_ACCESS:
                    problems.append("access of group %r is one of %s, got %r" % (
                        group, ", ".join(sorted(VISU_ACCESS)), access[group]))
    if "parameters" in spec:
        params = spec["parameters"]
        good = isinstance(params, dict) and bool(params)
        if good:
            for name in params:
                if not _text_map(params[name]):
                    good = False
        if not good:
            problems.append("'parameters' maps a visualization of the Frame to its "
                            "parameters, e.g. {\"Dlg_Motor\": {\"inst\": \"PLC_PRG.fbM1\"}}")
        if adding and kind and kind != "frame":
            problems.append("'parameters' applies to a Frame, not a %s" % spec["type"])
    return problems


def _text_map(value):
    """True for a non-empty object whose values are text or numbers."""
    if not isinstance(value, dict) or not value:
        return False
    for key in value:
        item = value[key]
        if isinstance(item, (dict, list, tuple)) or item is None or isinstance(item, bool):
            return False
    return True


# ---------------------------------------------------------------------------
# Alarms
# ---------------------------------------------------------------------------
ALARM_OBSERVATIONS = {"digital": "Digital", "upper_limit": "UpperLimit", "lower_limit": "LowerLimit",
                "change": "Change"}
ALARM_KEYS = ("id", "type", "expression", "equals", "not_equal", "limit", "inclusive",
              "hysteresis", "class", "message", "min_pending_time", "deactivation",
              "latch_variables")


def alarm_problems(spec, index):
    """Why an alarm spec cannot be used, as a list of sentences."""
    where = "alarms[%d]" % index
    if not isinstance(spec, dict):
        return [where + " is not an object."]
    out = []
    for key in spec:
        if key not in ALARM_KEYS:
            out.append("%s: '%s' is not known. Known: %s." % (where, key, ", ".join(ALARM_KEYS)))
    if spec.get("id") in (None, ""):
        out.append(where + " needs 'id'.")
    kind = str(spec.get("type") or "digital").lower()
    if kind not in ALARM_OBSERVATIONS:
        out.append("%s: type is one of %s." % (where, ", ".join(sorted(ALARM_OBSERVATIONS))))
    if not spec.get("expression"):
        out.append(where + " needs 'expression': the variable or expression that is watched.")
    if kind in ("upper_limit", "lower_limit") and spec.get("limit") in (None, ""):
        out.append(where + " needs 'limit'.")
    if len(spec.get("latch_variables") or []) > 2:
        out.append(where + ": at most two latch variables.")
    return out


# ---------------------------------------------------------------------------
# Access to a controller
# ---------------------------------------------------------------------------
# The server starts at "simulation": nothing reaches a real controller. The
# person who starts the server can raise that to "monitor" (connect and read)
# or "control" (start, stop, write, force, download). The host sends the level
# with every command; a command without one is treated as "simulation".

PLC_LEVELS = ("simulation", "monitor", "control")

# These change what a controller does or what runs on it.
PLC_CONTROL_OPS = frozenset([
    "online.start", "online.stop", "online.reset", "online.write",
    "online.force", "online.unforce_all", "online.create_boot",
    "online.source_download", "online.single_cycle", "online.set_breakpoint",
    "online.clear_breakpoint", "online.step",
])
# online.test is not here: it runs in simulation only and says so itself.

# These connect to a controller or read from it.
PLC_MONITOR_OPS = frozenset([
    "online.state", "online.read", "online.preview", "online.snapshot",
    "online.forced", "online.watch", "online.breakpoints", "online.where",
    "online.device_log", "online.set_credentials", "device.scan_network",
])

# These have no application behind them: they are never "in simulation".
PLC_NO_TARGET_OPS = frozenset(["device.scan_network"])


def plc_need(op, args):
    """The level an op needs on a real controller, or None for an op that
    does not reach one."""
    if op == "online.login":
        args = args or {}
        mode = str(args.get("mode") or "never").strip().lower()
        plain = (mode == "keep" and not args.get("delete_foreign_apps")
                 and not args.get("setup_initial_user"))
        return "monitor" if plain else "control"
    if op in PLC_CONTROL_OPS:
        return "control"
    if op in PLC_MONITOR_OPS:
        return "monitor"
    return None


def plc_stamp(args):
    """(level, allowed controllers) the host sent with a command. Anything
    missing or malformed is the locked default."""
    stamp = (args or {}).get("_plc")
    if not isinstance(stamp, dict):
        return "simulation", []
    level = stamp.get("level")
    if level not in PLC_LEVELS:
        return "simulation", []
    allow = stamp.get("allow")
    if not isinstance(allow, (list, tuple)):
        allow = []
    return level, [str(a).strip().lower() for a in allow if str(a).strip()]


def plc_refusal(op, need, level, simulation, names, allow):
    """Why an op is refused, as (code, message), or None when it may run.

    `simulation` is True only when the target is known to be simulated.
    `names` are the names the target goes by: device name and address.
    """
    if need is None or simulation is True:
        return None
    where = " / ".join([n for n in names if n]) or "an unknown controller"
    if PLC_LEVELS.index(level) < PLC_LEVELS.index(need):
        if level == "simulation":
            now = "This server works with simulation only."
        else:
            now = "This server may connect to a controller and read, not change it."
        if op in PLC_NO_TARGET_OPS:
            does = " looks for real controllers on the network"
        else:
            does = " would reach the real controller (" + where + ")"
        return ("level", now + " " + op + does
                + " and needs the access level '" + need + "'. Only the "
                "person who starts the server can raise it, with --plc-access. "
                "It cannot be changed from a tool call. Tell the user, and do "
                "not look for another way.")
    if level == "control" and not allow and op not in PLC_NO_TARGET_OPS:
        return ("allowlist", "Changing a real controller needs it named when the "
                "server is started (--allow-plc). None is named, so " + op
                + " on " + where + " is refused.")
    if allow and op not in PLC_NO_TARGET_OPS:
        known = [str(n).strip().lower() for n in names if n]
        if not [n for n in known if n in allow]:
            return ("allowlist", op + " would reach " + where + ", which is not "
                    "one of the controllers this server may use ("
                    + ", ".join(allow) + "). Only the person who starts the "
                    "server can change that, with --allow-plc.")
    return None

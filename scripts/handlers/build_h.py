# -*- coding: utf-8 -*-
"""
Build / compile handlers.

Ops:
  build.build              incremental build of an application
  build.rebuild            full rebuild
  build.clean              drop compile output
  build.clean_all          project-wide
  build.generate_code      codegen pass
  build.messages           read recent build messages (errors/warnings/info)
"""
import _registry
import _codesys_helpers as h

# Well-known message-category GUIDs on SP22 (discovered at runtime via
# the introspection probes — system.get_message_categories() returns
# System.Guid instances, NOT category objects with methods. To fetch
# messages from a specific category we pass the GUID into
# system.get_message_objects(guid) or system.get_messages(guid). The
# Build category contains the actual compile errors that show up in
# the IDE's Messages window.
_BUILD_CATEGORY_GUID_STR = "97f48d64-a2a3-4856-b640-75c046e37ea9"


def _build_guid():
    """System.Guid for the Build category. Returns None if CLR not available."""
    try:
        import System
        return System.Guid(_BUILD_CATEGORY_GUID_STR)
    except Exception:
        return None


def _clear_build_messages():
    """Clear messages in the Build category specifically (not Guid.Empty,
    which would also wipe library / device / MCP-log entries we want to
    keep across calls)."""
    g = _build_guid()
    if g is None:
        return False
    try:
        h.system_obj().clear_messages(g)
        return True
    except Exception:
        return False


# Backward-compat alias for callers we already wrote.
def _clear_all_messages():
    return _clear_build_messages()


def _guid_of(obj):
    try:
        return str(obj.guid)
    except Exception:
        return None


def _find_application(proj, name=None):
    """Return the build-capable ScriptApplication, or the one named explicitly.

    On SP22, walking the tree via `proj.get_children(False)` returns generic
    ScriptObject wrappers WITHOUT the application extension methods (no
    `build`, `rebuild`, `generate_code`). Calling those methods raises
    AttributeError. The properly-wrapped Application — with extension methods
    dispatched dynamically — is available as `proj.active_application`.

    Strategy:
      1. If `name` is None, return `proj.active_application` (set by the IDE
         when the project loaded; for a Standard.project there's exactly one).
      2. If `name` is given, walk the tree to locate the candidate by name +
         Application type GUID, make it the active one (`active_application`
         is a property; there is no setter method), then return
         `proj.active_application`. This guarantees we hand back the
         build-capable wrapper, not the raw ScriptObject.
    """
    if not name:
        active = getattr(proj, "active_application", None)
        if active is None:
            raise RuntimeError(
                "No active application on the project. Open a project with at "
                "least one Application object, or pass `application=...` to "
                "select one explicitly."
            )
        return active

    # Specific application requested: find it, then activate it. The type
    # GUID used here before was the task configuration's, so no application
    # was ever found and every named build failed with "not found".
    wanted = h.resolve_application(proj, name)
    try:
        proj.active_application = wanted
    except Exception as exc:
        raise RuntimeError(
            "Could not make %s the active application: %s" % (name, exc))
    return proj.active_application


def _on_application(args, action):
    """Run `action(app)` on the application a build op names.

    Building a named application means making it the active one. That is
    the user's setting, so it is put back afterwards.
    """
    proj = h.resolve_project(args)
    name = args.get("application")
    previous = getattr(proj, "active_application", None) if name else None
    app = _find_application(proj, name)
    try:
        return action(app)
    finally:
        if previous is not None and _guid_of(previous) != _guid_of(app):
            try:
                proj.active_application = previous
            except Exception:
                pass


def _classify_severity(sev):
    """Classify a CLR Severity value into one of:
      - "error"   (Error, FatalError)
      - "warning" (Warning)
      - "info"    (Information)
      - "status"  (Text — section headers / progress lines like
                  "Build started: ...", "Typify code...")

    The IDE renders Severity.Text differently from Information (no icon,
    used for build log section markers). We treat it as status so it
    doesn't inflate info-message counts.

    Also handles SuppressedInformation / SuppressedWarning, which the IDE
    hides by default — return them as "info" / "warning" but tag them
    via the display string.
    """
    try:
        Sev = h._g("Severity")
    except Exception:
        Sev = None
    s_str = str(sev).lower()
    if Sev is not None:
        try:
            if sev == Sev.Error or sev == Sev.FatalError:
                return ("error", str(sev))
        except Exception:
            pass
        try:
            if sev == Sev.Warning or sev == Sev.SuppressedWarning:
                return ("warning", str(sev))
        except Exception:
            pass
        try:
            if sev == Sev.Information or sev == Sev.SuppressedInformation:
                return ("info", str(sev))
        except Exception:
            pass
        try:
            if sev == Sev.Text:
                return ("status", str(sev))
        except Exception:
            pass
    # Fallback to string match.
    if "fatal" in s_str or "error" in s_str:
        return ("error", str(sev))
    if "warn" in s_str:
        return ("warning", str(sev))
    if s_str == "text":
        return ("status", str(sev))
    return ("info", str(sev))


def _summarize_message(m):
    """Pull a structured dict out of a SP22 IScriptMessage. Fields are best-
    effort — older SPs returned strings here, so be defensive."""
    if isinstance(m, str):
        # `system.get_messages()` returns formatted strings (deprecated path).
        # They carry no severity field, so it is read from the text.
        return {"severity": h.text_message_severity(m), "text": m, "prefix": "",
                "position": "", "from_text": True}
    sev = getattr(m, "severity", "")
    text = getattr(m, "text", "") or ""
    prefix = getattr(m, "prefix", "") or ""
    try:
        position_text = getattr(m, "position_text", "") or ""
    except Exception:
        # CODESYS raises here ("The project handle 0 is invalid") for a
        # message whose place it can no longer name, seen on the first
        # build after a project was closed and opened again. The message
        # itself is kept.
        position_text = ""
    number = getattr(m, "number", None)
    sev_kind, sev_display = _classify_severity(sev)
    try:
        # Resolve the source object's name when available.
        src_obj = getattr(m, "object", None)
        src_name = h._safe_name(src_obj) if src_obj is not None else ""
    except Exception:
        src_name = ""
    out = {
        "severity": sev_kind,
        "severity_raw": sev_display,
        "text": str(text),
        "prefix": str(prefix),
        "position": str(position_text),
        "number": _coerce_int(number),
        "source": src_name,
    }
    if sev_kind in ("error", "warning"):
        _attach_source_line(out, m)
    return out


def _attach_source_line(out, m):
    """Add the line of code a message points at, so a caller need not fetch
    the whole POU to see what is wrong. Best effort: left out when the
    message has no position or its object has no text."""
    try:
        pos = h.parse_position(out.get("position"))
        obj = getattr(m, "object", None)
        if pos is None or obj is None:
            return
        line, column, part = pos
        attr = "textual_declaration" if part == "decl" else "textual_implementation"
        text_obj = getattr(obj, attr, None)
        if text_obj is None:
            return
        code = h.source_line(h.get_text_object_content(text_obj), line)
        if code is None:
            return
        out["line"] = line
        out["column"] = column
        out["part"] = "declaration" if part == "decl" else "implementation"
        out["code"] = code
    except Exception:
        pass


def _coerce_int(v):
    if v is None:
        return None
    try:
        return int(v)
    except Exception:
        return None


def _build_summary(messages):
    err = 0
    warn = 0
    out = []
    text_only = False
    totals = (None, None)
    for m in messages:
        info = _summarize_message(m)
        if info.pop("from_text", False):
            text_only = True
            stated = h.text_message_totals(info["text"])
            totals = (stated[0] if stated[0] is not None else totals[0],
                      stated[1] if stated[1] is not None else totals[1])
        if info["severity"] == "error":
            err += 1
        elif info["severity"] == "warning":
            warn += 1
        out.append(info)
    summary = {"errors": err, "warnings": warn, "messages": out}
    if text_only:
        # Plain text has no severity field. What the closing line of the
        # build states wins over a count of recognized lines; without that
        # line, zero recognized errors is not proof of a clean build.
        if totals[0] is not None:
            summary["errors"] = max(err, totals[0])
        if totals[1] is not None:
            summary["warnings"] = max(warn, totals[1])
        summary["diagnostics"] = "text"
        summary["severity_confirmed"] = totals[0] is not None
    problem = getattr(messages, "unavailable", None)
    if problem:
        # No call for the messages came back, so the empty list says
        # nothing about the build.
        summary["diagnostics"] = "unavailable"
        summary["severity_confirmed"] = False
        summary["diagnostics_error"] = problem
    return summary


class _NoMessages(list):
    """An empty message list that stands for "could not be read"."""
    unavailable = ""


def _drain_messages():
    """Collect build/compile messages from CODESYS's message service.

    SP22 facts (verified at runtime, see CHANGES.md):
      - `system.get_message_service()` does NOT exist; methods are direct on
        `system`.
      - `system.get_message_categories()` returns System.Guid INSTANCES, not
        category objects. Calling .get_messages() on a Guid fails silently
        (which is why earlier versions of this code returned 0 messages
        even when builds were emitting real errors).
      - The correct API is `system.get_message_objects(category_guid)`
        which returns structured IScriptMessage objects. The Build
        category GUID is 97f48d64-a2a3-4856-b640-75c046e37ea9 and contains
        the actual compile errors that show in the IDE Messages window.
      - `system.get_message_objects()` with no args returns messages from
        the "default" category (typically empty or status-only — not
        where the compiler writes errors).
    """
    system_obj = h.system_obj()
    g = _build_guid()
    answered = False
    last = ""
    # Preferred path: query the Build category by GUID. This is where
    # the compiler actually writes errors/warnings.
    if g is not None:
        try:
            msgs = list(system_obj.get_message_objects(g))
            answered = True
            if msgs:
                return msgs
        except Exception as exc:
            last = str(exc)[:200]
        # String fallback within Build category.
        try:
            return list(system_obj.get_messages(g))
        except Exception as exc:
            last = last or str(exc)[:200]
    # Last resort: parameter-less get_message_objects (may be empty).
    try:
        return list(system_obj.get_message_objects())
    except Exception as exc:
        last = last or str(exc)[:200]
    if answered:
        return []
    # Every way of asking failed. That is not the same as no messages.
    out = _NoMessages()
    out.unavailable = last or "the message list could not be read"
    return out


@_registry.handler("build.build")
def op_build(args):
    def run(app):
        _clear_all_messages()
        app.build()
        return _build_summary(_drain_messages())
    return _on_application(args, run)


@_registry.handler("build.rebuild")
def op_rebuild(args):
    def run(app):
        _clear_all_messages()
        app.rebuild()
        return _build_summary(_drain_messages())
    return _on_application(args, run)


@_registry.handler("build.clean")
def op_clean(args):
    def run(app):
        app.clean()
        return {"cleaned": True, "application": h._safe_name(app)}
    return _on_application(args, run)


@_registry.handler("build.clean_all")
def op_clean_all(args):
    proj = h.resolve_project(args)
    proj.clean_all()
    return {"cleaned_all": True}


@_registry.handler("build.generate_code")
def op_generate(args):
    def run(app):
        _clear_all_messages()
        app.generate_code()
        return _build_summary(_drain_messages())
    return _on_application(args, run)


@_registry.handler("build.messages")
def op_messages(args):
    return _build_summary(_drain_messages())

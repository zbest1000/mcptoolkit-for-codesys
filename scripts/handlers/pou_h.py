# -*- coding: utf-8 -*-
"""
POU / DUT / GVL handlers.

Ops:
  pou.create        create a POU (Program / FB / Function) with a given language
  pou.create_dut    create a DUT (Struct / Enum / Union / Alias)
  pou.create_gvl    create a Global Variable List
  pou.set_text      replace declaration and/or implementation text
  pou.get_text      read declaration and/or implementation text
  pou.delete        remove a tree object
  pou.rename        rename a tree object
  pou.find          look up an object by name or '/'-path; return metadata
"""
import _registry
import _codesys_helpers as h


def _resolve_parent(proj, args):
    """Where to create the new object. Defaults to the project root."""
    parent_path = args.get("parent")
    if not parent_path:
        return proj
    return h.find_object(proj, parent_path)


def _summarize(obj):
    return {
        "name": h._safe_name(obj),
        "type": str(getattr(obj, "type", "")),
        "guid": str(getattr(obj, "guid", "")),
        "parent": h._safe_name(obj.parent) if getattr(obj, "parent", None) else None,
    }


@_registry.handler("pou.create")
def op_create_pou(args):
    name = args.get("name")
    if not name:
        raise RuntimeError("pou.create: 'name' is required")
    proj = h.resolve_project(args)
    parent = _resolve_parent(proj, args)

    pou_type = h.pou_type_from_string(args.get("pou_type", "program"))
    language = h.language_from_string(args.get("language", "st"))
    return_type = args.get("return_type")

    if str(pou_type).lower().endswith("function") and return_type:
        new_obj = parent.create_pou(name, pou_type, language, return_type)
    else:
        new_obj = parent.create_pou(name, pou_type, language)

    summary = _summarize(new_obj)
    declaration = args.get("declaration")
    implementation = args.get("implementation")
    if declaration is not None:
        h.set_text_object_content(getattr(new_obj, "textual_declaration", None), declaration)
    if implementation is not None:
        h.set_text_object_content(getattr(new_obj, "textual_implementation", None), implementation)
    summary["declaration_set"] = declaration is not None
    summary["implementation_set"] = implementation is not None
    return summary


@_registry.handler("pou.create_dut")
def op_create_dut(args):
    name = args.get("name")
    if not name:
        raise RuntimeError("pou.create_dut: 'name' is required")
    proj = h.resolve_project(args)
    parent = _resolve_parent(proj, args)

    dut_kind = (args.get("kind") or "structure").strip().lower()
    try:
        DutType = h._g("DutType")
    except Exception:
        raise RuntimeError("DutType enum not found in this SP. Pass kind=structure or upgrade.")

    # SP22 DutType uses PascalCase member names (Alias, Enumeration,
    # EnumerationWithTextList, Structure, Union) — confirmed at runtime via
    # the ping diagnostic.
    mapping = {
        "structure": getattr(DutType, "Structure", None),
        "struct": getattr(DutType, "Structure", None),
        "enumeration": getattr(DutType, "Enumeration", None),
        "enum": getattr(DutType, "Enumeration", None),
        "enumeration_with_textlist": getattr(DutType, "EnumerationWithTextList", None),
        "enum_textlist": getattr(DutType, "EnumerationWithTextList", None),
        "union": getattr(DutType, "Union", None),
        "alias": getattr(DutType, "Alias", None),
    }
    kind = mapping.get(dut_kind)
    if kind is None:
        raise RuntimeError("Unknown DUT kind: " + repr(dut_kind))

    new_obj = parent.create_dut(name, kind)
    summary = _summarize(new_obj)
    declaration = args.get("declaration")
    if declaration is not None:
        h.set_text_object_content(getattr(new_obj, "textual_declaration", None), declaration)
        summary["declaration_set"] = True
    return summary


@_registry.handler("pou.create_gvl")
def op_create_gvl(args):
    name = args.get("name")
    if not name:
        raise RuntimeError("pou.create_gvl: 'name' is required")
    proj = h.resolve_project(args)
    parent = _resolve_parent(proj, args)
    new_obj = parent.create_gvl(name)
    summary = _summarize(new_obj)
    declaration = args.get("declaration")
    if declaration is not None:
        h.set_text_object_content(getattr(new_obj, "textual_declaration", None), declaration)
        summary["declaration_set"] = True
    return summary


@_registry.handler("pou.set_text")
def op_set_text(args):
    target = args.get("target")
    if not target:
        raise RuntimeError("pou.set_text: 'target' is required")
    proj = h.resolve_project(args)
    obj = h.find_object(proj, target)

    declaration = args.get("declaration")
    implementation = args.get("implementation")
    if declaration is None and implementation is None:
        raise RuntimeError("pou.set_text: provide at least one of declaration / implementation")

    out = {"name": h._safe_name(obj)}
    decl_obj = getattr(obj, "textual_declaration", None)
    impl_obj = getattr(obj, "textual_implementation", None)
    # Both parts are checked before either is written, so a request that
    # cannot be done in full changes nothing.
    if declaration is not None and decl_obj is None:
        raise RuntimeError("pou.set_text: %s has no textual declaration. Nothing was changed."
                           % h._safe_name(obj))
    if implementation is not None and impl_obj is None:
        raise RuntimeError(
            "pou.set_text: %s has no textual implementation (it may be graphical, "
            "or an object with a declaration only). Nothing was changed."
            % h._safe_name(obj))
    before = None
    if declaration is not None:
        if implementation is not None:
            # Kept to put the declaration back if the second write fails.
            try:
                before = h.read_text_object(decl_obj)
            except Exception:
                before = None
        h.set_text_object_content(decl_obj, declaration)
        out["declaration_set"] = True
    if implementation is not None:
        try:
            h.set_text_object_content(impl_obj, implementation)
        except Exception as exc:
            if declaration is None:
                raise
            restored = False
            if before is not None:
                try:
                    h.set_text_object_content(decl_obj, before)
                    restored = True
                except Exception:
                    restored = False
            if restored:
                raise RuntimeError(
                    "pou.set_text: the implementation of %s could not be written (%s). "
                    "The declaration was put back, so nothing was changed."
                    % (h._safe_name(obj), exc))
            raise RuntimeError(
                "pou.set_text: the implementation of %s could not be written (%s). "
                "The declaration WAS changed and could not be put back: read the "
                "object and check it." % (h._safe_name(obj), exc))
        out["implementation_set"] = True
    return out


@_registry.handler("pou.get_text")
def op_get_text(args):
    target = args.get("target")
    if not target:
        raise RuntimeError("pou.get_text: 'target' is required")
    proj = h.resolve_project(args)
    obj = h.find_object(proj, target)
    decl = h.get_text_object_content(getattr(obj, "textual_declaration", None))
    impl = h.get_text_object_content(getattr(obj, "textual_implementation", None))
    out = {"name": h._safe_name(obj), "declaration": decl, "implementation": impl}
    start, end = args.get("start_line"), args.get("end_line")
    if start or end:
        # A line range, for a body too long to read whole. It applies to
        # the part named by `part` (default: the implementation).
        part = args.get("part") or "implementation"
        if part not in ("declaration", "implementation"):
            raise RuntimeError("pou.get_text: part must be declaration or implementation")
        text, total = h.slice_lines(out[part], start, end)
        out = {"name": out["name"], "part": part, part: text, "total_lines": total,
               "start_line": max(1, int(start or 1)),
               "end_line": min(total, int(end or total))}
    return out


@_registry.handler("pou.delete")
def op_delete(args):
    target = args.get("target")
    if not target:
        raise RuntimeError("pou.delete: 'target' is required")
    proj = h.resolve_project(args)
    obj = h.find_object(proj, target)
    name = h._safe_name(obj)
    obj.remove()
    return {"deleted": True, "name": name}


@_registry.handler("pou.rename")
def op_rename(args):
    target = args.get("target")
    new_name = args.get("new_name")
    if not target or not new_name:
        raise RuntimeError("pou.rename: 'target' and 'new_name' are required")
    proj = h.resolve_project(args)
    obj = h.find_object(proj, target)
    old = h._safe_name(obj)
    dry_run = bool(args.get("dry_run"))
    if not args.get("update_references"):
        if dry_run:
            return {"dry_run": True, "changed_nothing": True, "from": old, "to": new_name}
        obj.rename(new_name)
        return {"renamed": True, "from": old, "to": new_name}

    # Rename and rewrite every use. The script API renames the object only,
    # so the uses are found the way project.find_references finds them:
    # whole identifiers outside comments and strings.
    if old.lower() == new_name.lower() and old != new_name:
        pass        # a change of case only: nothing can collide
    else:
        taken = _uses(proj, new_name)
        if taken["count"]:
            raise RuntimeError(
                "pou.rename: '%s' is already used in %d place(s), first in %s. "
                "Renaming would mix the two up; nothing was changed."
                % (new_name, taken["count"], taken["objects"][0]["object"]))
    # First choice: the places the compiler resolves to this object. That
    # leaves a same-named variable of another POU alone. It needs code the
    # compiler can read; otherwise the text search below is used.
    compiled = _compiler_rename(proj, obj, old, new_name)
    if compiled is not None:
        edits, listing, count = compiled
        plan = {"from": old, "to": new_name, "references": count,
                "objects": listing, "resolved_by": "compiler"}
        if dry_run:
            plan["dry_run"] = True
            plan["changed_nothing"] = True
            return plan
        from handlers import internal_h
        internal_h.apply_edits(edits, lambda: obj.rename(new_name))
        plan["renamed"] = True
        return plan

    uses = _uses(proj, old)
    plan = {"from": old, "to": new_name, "references": uses["count"],
            "objects": uses["objects"], "resolved_by": "text"}
    if uses["unread"]:
        # A text that could not be read may hold uses of the old name.
        # Renaming now would leave them behind without a word.
        where = "; ".join("%s (%s)" % (u["object"], u["error"]) for u in uses["unread"][:5])
        if not dry_run:
            raise RuntimeError(
                "pou.rename: nothing was changed. The search for uses of %s is "
                "not complete, because this could not be read: %s. Try again, "
                "or pass update_references: false to rename the object alone."
                % (old, where))
        plan["incomplete"] = True
        plan["unread"] = uses["unread"]
    if uses["qualified"]:
        plan["qualified"] = uses["qualified"]
        plan["note"] = ("Uses reached through a qualifier (x.%s) are renamed too. "
                        "If another object has a member of the same name, check "
                        "those lines." % old)
    if dry_run:
        plan["dry_run"] = True
        plan["changed_nothing"] = True
        return plan
    changed = []
    try:
        for path, o, attr, part in uses["texts"]:
            text_obj = getattr(o, attr)
            before = _read_for_edit(text_obj, o, part)
            after, hits = h.replace_identifier(before, old, new_name, part)
            if hits:
                h.set_text_object_content(text_obj, after)
                changed.append((text_obj, before))
        obj.rename(new_name)
    except Exception:
        # All or nothing: put back the texts already rewritten.
        for text_obj, before in changed:
            try:
                h.set_text_object_content(text_obj, before)
            except Exception:
                pass
        raise
    plan["renamed"] = True
    return plan


def _compiler_rename(proj, obj, old, new_name):
    """(edits, listing, count) from the compiler's references, or None when
    they cannot be had: an older CODESYS, code with errors, or a place the
    compiler names that does not hold the old name."""
    try:
        from handlers import internal_h
        edits, listing, problems, count = internal_h.plan_rename(
            proj, obj, None, old, new_name)
    except Exception:
        return None
    if problems or not count:
        return None
    return edits, listing, count


def _texts(proj, root=None, unread=None):
    """Every text of the project as (path, object, attribute, part).
    Places whose children cannot be listed go into `unread` when given."""
    if root is not None:
        objects = [(h.tree_path(root), root)] + [
            (h.tree_path(root) + "/" + p, o) for p, o in h.walk_textual(root, unread)]
    else:
        objects = h.walk_textual(proj, unread)
    out = []
    for path, o in objects:
        for part, attr in (("decl", "textual_declaration"), ("impl", "textual_implementation")):
            try:
                text_obj = getattr(o, attr, None)
            except Exception:
                text_obj = None
            if text_obj is not None:
                out.append((path, o, attr, part))
    return out


def _uses(proj, name):
    """Where `name` is used. `unread` lists every text and every part of
    the tree that could not be read: with anything in it, the count is a
    lower bound and not the whole answer."""
    texts, objects, count, qualified, unread = [], [], 0, 0, []
    for path, o, attr, part in _texts(proj, None, unread):
        try:
            text = h.read_text_object(getattr(o, attr))
        except Exception as exc:
            unread.append({"object": "%s, %s" % (
                path, "declaration" if part == "decl" else "implementation"),
                "error": str(exc)[:200]})
            continue
        hits = h.find_identifier(text, name, part)
        if not hits:
            continue
        texts.append((path, o, attr, part))
        count += len(hits)
        qualified += len([x for x in hits if x.get("qualified")])
        objects.append({"object": path,
                        "part": "declaration" if part == "decl" else "implementation",
                        "lines": [x["line"] for x in hits]})
    return {"texts": texts, "objects": objects, "count": count, "qualified": qualified,
            "unread": unread}


@_registry.handler("pou.replace_text")
def op_replace_text(args):
    """Replace one piece of text inside an object, leaving the rest as it
    is. The number of matches has to be the expected one."""
    target = args.get("target")
    old = args.get("old_text")
    if not target or not old:
        raise RuntimeError("pou.replace_text: 'target' and 'old_text' are required")
    if args.get("new_text") is None:
        # Taking text out is asked for with an empty string, not by leaving
        # the argument away.
        raise RuntimeError("pou.replace_text: 'new_text' is required. Pass an empty "
                           "string to delete the text.")
    new = args.get("new_text")
    part = args.get("part") or "implementation"
    attr = {"declaration": "textual_declaration",
            "implementation": "textual_implementation"}.get(part)
    if attr is None:
        raise RuntimeError("pou.replace_text: part must be declaration or implementation")
    proj = h.resolve_project(args)
    obj = h.find_object(proj, target)
    text_obj = getattr(obj, attr, None)
    if text_obj is None:
        raise RuntimeError("pou.replace_text: %s has no %s text" % (h._safe_name(obj), part))
    before = _read_for_edit(text_obj, obj, part)
    expected = args.get("expected_count")
    expected = 1 if expected is None else int(expected)
    after, count = h.replace_in_text(before, old, new, expected,
                                     bool(args.get("regex")), bool(args.get("ignore_case")))
    out = {"name": h._safe_name(obj), "part": part, "replacements": count}
    if args.get("dry_run"):
        out["dry_run"] = True
        out["changed_nothing"] = True
        out["would_change"] = after != before
        return out
    out["changed"] = after != before
    if after != before:
        h.set_text_object_content(text_obj, after)
    return out


@_registry.handler("project.search")
def op_search(args):
    """Search the texts of the project with a regular expression."""
    pattern = args.get("pattern")
    if not pattern:
        raise RuntimeError("project.search: 'pattern' is required")
    proj = h.resolve_project(args)
    limit = min(int(args.get("limit") or 200), 2000)
    root = h.find_object(proj, args["target"]) if args.get("target") else None
    path_glob = args.get("path")
    results, total, searched, truncated = [], 0, 0, False
    for path, o, attr, part in _texts(proj, root):
        if path_glob and not h.glob_match(path, path_glob):
            continue
        searched += 1
        hits = h.search_text(h.get_text_object_content(getattr(o, attr)), pattern,
                             bool(args.get("ignore_case")))
        if not hits:
            continue
        total += len(hits)
        room = limit - sum(len(r["matches"]) for r in results)
        if room <= 0:
            truncated = True
            continue
        if len(hits) > room:
            truncated = True
        results.append({"object": path,
                        "part": "declaration" if part == "decl" else "implementation",
                        "matches": hits[:room]})
    return {"pattern": pattern, "count": total, "results": results,
            "truncated": truncated, "texts_searched": searched}


@_registry.handler("project.find_objects")
def op_find_objects(args):
    """Objects of the project tree whose path matches a glob."""
    pattern = args.get("pattern")
    if not pattern:
        raise RuntimeError("project.find_objects: 'pattern' is required")
    proj = h.resolve_project(args)
    limit = min(int(args.get("limit") or 200), 2000)
    found, total = [], 0

    def visit(o, path):
        try:
            children = list(o.get_children(False))
        except Exception:
            children = []
        counts = {"total": 0}
        for ch in children:
            here = path + "/" + h._safe_name(ch) if path else h._safe_name(ch)
            if h.glob_match(here, pattern):
                counts["total"] += 1
                if len(found) < limit:
                    found.append({"path": here, "name": h._safe_name(ch),
                                  "type": h._type_guid(ch),
                                  "textual": bool(h._is_textual(ch)),
                                  "folder": bool(getattr(ch, "is_folder", False))})
            counts["total"] += visit(ch, here)
        return counts["total"]

    total = visit(proj, "")
    return {"pattern": pattern, "count": total, "objects": found,
            "truncated": total > len(found)}


@_registry.handler("pou.find")
def op_find(args):
    target = args.get("target")
    if not target:
        raise RuntimeError("pou.find: 'target' is required")
    proj = h.resolve_project(args)
    obj = h.find_object(proj, target)
    return _summarize(obj)


@_registry.handler("pou.create_folder")
def op_create_folder(args):
    """Create a folder under a parent (default: project root). The SP22 API
    requires positional args; passing `name=...` raises TypeError (this is
    the phobicdotno open-bug we want to avoid).

    Note: `create_folder()` on SP22 returns void (None), not the folder
    object — so we re-query the parent's children to find the freshly
    created folder for the response.
    """
    name = args.get("name")
    if not name:
        raise RuntimeError("pou.create_folder: 'name' is required")
    proj = h.resolve_project(args)
    parent = _resolve_parent(proj, args)
    new_obj = parent.create_folder(name)  # positional, NOT keyword
    # SP22 returns None from create_folder. Re-query.
    if new_obj is None:
        try:
            for child in parent.get_children(False):
                if h._safe_name(child) == name and getattr(child, "is_folder", False):
                    new_obj = child
                    break
        except Exception:
            pass
    if new_obj is None:
        return {"created": True, "name": name, "note": "folder created but handle not recoverable"}
    return _summarize(new_obj)


@_registry.handler("pou.create_method")
def op_create_method(args):
    """Create a method on a Function Block parent. `parent` arg must resolve
    to a Function Block POU (methods only make sense there). `return_type`
    is the IEC type name (e.g. 'BOOL', 'INT', 'REAL', or a user-defined
    DUT name). Omit return_type for a 'void' (no return value) method."""
    name = args.get("name")
    parent_target = args.get("parent")
    if not name:
        raise RuntimeError("pou.create_method: 'name' is required")
    if not parent_target:
        raise RuntimeError(
            "pou.create_method: 'parent' is required (must be a Function Block)"
        )
    proj = h.resolve_project(args)
    parent = h.find_object(proj, parent_target)
    return_type = args.get("return_type")
    language = h.language_from_string(args.get("language", "st"))
    # CODESYS create_method signatures vary by SP: try with return_type if
    # given, else without; try language as kwarg if available.
    if return_type:
        try:
            new_obj = parent.create_method(name, return_type, language)
        except Exception:
            new_obj = parent.create_method(name, return_type)
    else:
        try:
            new_obj = parent.create_method(name, language)
        except Exception:
            new_obj = parent.create_method(name)
    summary = _summarize(new_obj)
    declaration = args.get("declaration")
    implementation = args.get("implementation")
    if declaration is not None:
        h.set_text_object_content(getattr(new_obj, "textual_declaration", None), declaration)
        summary["declaration_set"] = True
    if implementation is not None:
        h.set_text_object_content(getattr(new_obj, "textual_implementation", None), implementation)
        summary["implementation_set"] = True
    return summary


@_registry.handler("pou.create_property")
def op_create_property(args):
    """Create a property on a Function Block parent. `return_type` is the
    IEC type the property exposes (e.g. 'INT'). Returns the property
    container; per-accessor (get/set) bodies must be set via subsequent
    pou.set_text calls targeting `<parent>/<name>/Get` or `<parent>/<name>/Set`.
    """
    name = args.get("name")
    parent_target = args.get("parent")
    if not name:
        raise RuntimeError("pou.create_property: 'name' is required")
    if not parent_target:
        raise RuntimeError(
            "pou.create_property: 'parent' is required (must be a Function Block)"
        )
    proj = h.resolve_project(args)
    parent = h.find_object(proj, parent_target)
    return_type = args.get("return_type")
    if not return_type:
        raise RuntimeError("pou.create_property: 'return_type' is required")
    try:
        new_obj = parent.create_property(name, return_type)
    except Exception:
        # Some SPs expect different signatures; try language-bearing form.
        language = h.language_from_string(args.get("language", "st"))
        new_obj = parent.create_property(name, return_type, language)
    return _summarize(new_obj)


# ---------------------------------------------------------------------------
# Variable-level declaration editing
#
# These parse/rewrite the textual_declaration so callers can add a single
# variable or a symbol pragma without re-sending the whole declaration. The
# parser targets the common one-declaration-per-line ST style.
# ---------------------------------------------------------------------------
def _read_for_edit(text_obj, obj, part):
    """The text of an object that is about to be changed and written back.

    A read that fails must stop the edit: carrying on with "" would write
    the new piece over everything that was there.
    """
    try:
        return h.read_text_object(text_obj) or ""
    except Exception as exc:
        raise RuntimeError(
            "the %s of %s could not be read, so it was left as it is (%s)"
            % (part, h._safe_name(obj), exc))


def _decl_obj(args):
    target = args.get("target")
    if not target:
        raise RuntimeError("'target' is required")
    proj = h.resolve_project(args)
    obj = h.find_object(proj, target)
    decl_obj = getattr(obj, "textual_declaration", None)
    if decl_obj is None:
        raise RuntimeError("'%s' has no textual declaration" % h._safe_name(obj))
    return obj, decl_obj


@_registry.handler("pou.list_variables")
def op_list_variables(args):
    """Parse the target's declaration into structured variables."""
    obj, decl_obj = _decl_obj(args)
    text = h.get_text_object_content(decl_obj)
    variables = h.parse_var_declarations(text)
    return {"name": h._safe_name(obj), "count": len(variables), "variables": variables}


@_registry.handler("pou.add_variable")
def op_add_variable(args):
    """Insert one variable into a VAR section without rewriting the whole
    declaration. `name` + `type` required; optional `init`, `comment`,
    `section` (default VAR), `pragma`. Creates the section if absent."""
    name = args.get("name")
    var_type = args.get("type")
    if not name or not var_type:
        raise RuntimeError("pou.add_variable: 'name' and 'type' are required")
    obj, decl_obj = _decl_obj(args)
    text = _read_for_edit(decl_obj, obj, "declaration")
    # The text work is in the helpers, where it is unit-tested: only a block
    # whose qualifiers match is used (never VAR CONSTANT for a plain VAR),
    # a name that exists is refused, and a GVL defaults to VAR_GLOBAL.
    new_text, section, created = h.add_variable_to_declaration(
        text, name, var_type, args.get("section"), args.get("init"),
        args.get("comment"), args.get("pragma"))
    h.set_text_object_content(decl_obj, new_text)
    return {"name": h._safe_name(obj), "added": name, "section": section,
            "created_section": created}


@_registry.handler("pou.add_symbol_pragma")
def op_add_symbol_pragma(args):
    """Mark a declared variable for symbol export by inserting
    `{attribute 'symbol' := '<access>'}` on the line before it. `access` is
    read / write / readwrite / none (default readwrite)."""
    name = args.get("name")
    if not name:
        raise RuntimeError("pou.add_symbol_pragma: 'name' is required")
    access = (args.get("access") or "readwrite").strip().lower()
    if access not in ("read", "write", "readwrite", "none"):
        raise RuntimeError("access must be read/write/readwrite/none")
    obj, decl_obj = _decl_obj(args)
    pragma = "{attribute 'symbol' := '" + access + "'}"

    text = _read_for_edit(decl_obj, obj, "declaration")
    # Replaces a pragma that is already there: calling this twice used to
    # stack two pragmas on the variable.
    try:
        new_text, _previous, changed = h.set_symbol_pragma(text, name, access)
    except RuntimeError as exc:
        if "shares its declaration line" in str(exc):
            raise
        raise RuntimeError("variable %r not found in declaration of '%s'"
                           % (name, h._safe_name(obj)))
    if changed:
        h.set_text_object_content(decl_obj, new_text)
    return {"name": h._safe_name(obj), "variable": name, "pragma": pragma}


def _parent_name(obj):
    try:
        return h._safe_name(obj.parent)
    except Exception:
        return None


@_registry.handler("pou.move")
def op_move(args):
    """Move a tree object under another parent (a folder, the application)."""
    target = args.get("target")
    parent = args.get("parent")
    if not target or not parent:
        raise RuntimeError("pou.move: 'target' and 'parent' are required")
    proj = h.resolve_project(args)
    obj = h.find_object(proj, target)
    new_parent = h.find_object(proj, parent)
    before = _parent_name(obj)
    # -1 lets CODESYS place it. Most parents sort their children themselves
    # and refuse any other index; only ordered ones (a task's calls) take one.
    index = args.get("index")
    obj.move(new_parent, -1 if index is None else int(index))
    after = _parent_name(obj)
    return {"moved": before != after, "name": h._safe_name(obj),
            "from": before, "to": after}


@_registry.handler("project.find_references")
def op_find_references(args):
    """Where an identifier is declared, written and read, across the texts
    of the project. A text search that knows comments, strings and whole
    words; it is not the compiler's cross reference."""
    name = args.get("name")
    if not name:
        raise RuntimeError("project.find_references: 'name' is required")
    proj = h.resolve_project(args)
    limit = min(int(args.get("limit") or 200), 2000)
    target = args.get("target")
    if target:
        root = h.find_object(proj, target)
        objects = [(h._safe_name(root), root)] + [
            (h._safe_name(root) + "/" + p, o) for p, o in h.walk_textual(root)]
    else:
        objects = h.walk_textual(proj)
    hits = []
    counts = {"declaration": 0, "write": 0, "read": 0}
    truncated = False
    searched = 0
    qualified = 0
    for path, obj in objects:
        for part, attr in (("decl", "textual_declaration"), ("impl", "textual_implementation")):
            try:
                text_obj = getattr(obj, attr, None)
            except Exception:
                text_obj = None
            if text_obj is None:
                continue
            searched += 1
            for hit in h.find_identifier(h.get_text_object_content(text_obj), name, part):
                counts[hit["kind"]] += 1
                if hit.get("qualified"):
                    qualified += 1
                if len(hits) >= limit:
                    truncated = True
                    continue
                hit["object"] = path
                hit["part"] = "declaration" if part == "decl" else "implementation"
                hits.append(hit)
    out = {"name": name, "count": sum(counts.values()), "by_kind": counts,
           "references": hits, "truncated": truncated, "texts_searched": searched}
    if qualified:
        # GVL.xRun when looking for xRun: the same name, reached through a
        # qualifier. Usually the variable meant, but it can be another
        # object's member of the same name.
        out["qualified"] = qualified
    return out

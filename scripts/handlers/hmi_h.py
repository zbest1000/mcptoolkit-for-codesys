# -*- coding: utf-8 -*-
"""
What an operator screen needs besides the screen itself.

  textlist.list / textlist.read / textlist.write    texts and their translations
  imagepool.read / imagepool.set_image / imagepool.remove_image
  visu.settings / visu.set_settings                 Visualization Manager, WebVisu, TargetVisu
  alarm.read / alarm.write                          alarm classes, groups and alarms
  trend.read / trend.write                          trend recordings

Text lists and image pools use CODESYS's own scripting interface. The
manager settings, alarms and trends use the objects behind the CODESYS
editors, which CODESYS does not document for scripting: a version that
lacks one of them makes the op say so.
"""
import _codesys_helpers as h
import _registry
from handlers import internal_h as ih

T_MANAGER = "4d3fdb8f-ab50-4c35-9d3a-d4bb9bb9a628"
T_WEB = "0fdbf158-1ae0-47d9-9269-cd84be308e9d"
T_TARGET = "bc63f5fa-d286-4786-994e-7b27e4f97bd5"
T_ALARM_CONFIG = "c0a56ce5-14a3-4757-ac56-3eab44c974b3"
T_ALARM_CLASS = "b8b46f61-c7c1-4259-87e4-26fe674798f9"
T_ALARM_GROUP = "21f4ed1d-ec95-4666-820e-4abf64d93d6b"
T_ALARM_STORAGE = "5bd56248-46fc-4108-be33-ed01ad87d070"
T_TREND_MANAGER = "49395b8d-29d2-40db-a655-eae6a5627611"
T_TREND = "abf325da-edef-4010-9b49-0de4ec1bb653"
T_TASK = "98a2708a-9b18-4f31-82ed-a1465b24fa2d"

ALARM_NS = "_3S.CoDeSys.AlarmConfigurationObjects."
TREND_NS = "_3S.CoDeSys.TrendRecordingObjects."


def _type(obj):
    try:
        return str(obj.type).lower()
    except Exception:
        return ""


def _kids(obj, type_guid=None):
    out = []
    for c in obj.get_children(False):
        if type_guid is None or _type(c) == type_guid:
            out.append(c)
    return out


def _named(objects, name):
    for o in objects:
        if h._safe_name(o) == name:
            return o
    return None


def _app(proj, args):
    return h.resolve_application(proj, args.get("application"))


def _om():
    return ih._system_instance("ObjectMgr")


def _read_obj(script_obj):
    return _om().GetObjectToRead(ih._project_handle(), script_obj.guid).Object


class _Modify(object):
    """`with _Modify(obj) as o:` changes the object behind a tree entry and
    always gives it back to CODESYS, also when the change fails. An object
    left checked out blocks the project."""

    def __init__(self, script_obj):
        self.meta = _om().GetObjectToModify(ih._project_handle(), script_obj.guid)

    def __enter__(self):
        return self.meta.Object

    def __exit__(self, kind, value, trace):
        _om().SetObject(self.meta, True, None)
        return False


def _make(factory, parent, name):
    """Create an object the way the Add Object dialog does."""
    import System
    f = System.Activator.CreateInstance(ih._find_type(factory))
    obj = f.Create()
    guid = _om().AddObject(ih._project_handle(), parent.guid, System.Guid.NewGuid(), obj, name, -1)
    try:
        f.ObjectCreated(ih._project_handle(), guid)
    except Exception:
        pass
    for c in parent.get_children(False):
        if str(c.guid) == str(guid):
            return c
    raise RuntimeError("CODESYS did not create %s." % name)


# ---------------------------------------------------------------------------
# Text lists
# ---------------------------------------------------------------------------
def _is_textlist(obj):
    try:
        return bool(obj.is_textlist)
    except Exception:
        return False


def _textlists(proj):
    return [o for o in proj.get_children(True) if _is_textlist(o)]


def _search_root(proj, args):
    """Where a named list or pool is looked for: the application the
    caller gave, else the whole project. With an application given, one
    of the same name somewhere else is not the one that was meant."""
    if args and args.get("application"):
        return _app(proj, args)
    return proj


def _not_found(what, name, args):
    where = (" in application %s" % args.get("application")
             if args and args.get("application") else "")
    return RuntimeError("%s not found%s: %s" % (what, where, name))


def _find_textlist(proj, name, args=None):
    if not name:
        raise RuntimeError("'textlist' is required: the name of the text list.")
    found = [o for o in _textlists(_search_root(proj, args))
             if h._safe_name(o) == name or h.tree_path(o) == name]
    if not found:
        return None
    if len(found) > 1:
        raise RuntimeError("Several text lists are called '%s' (%s). Give the full path."
                           % (name, ", ".join([h.tree_path(o) for o in found])))
    return found[0]


def _languages(tl):
    return [str(tl.getlanguage(i)) for i in range(tl.languagecount())]


def _rows(tl):
    langs = _languages(tl)
    out = []
    for row in tl.rows:
        rid = str(row.id)
        if rid.endswith("}-Version"):
            continue                    # CODESYS's own bookkeeping row
        item = {"id": rid, "text": row.defaulttext}
        texts = {}
        for i in range(min(len(langs), row.languagetextcount())):
            t = row.languagetext(i)
            if t:
                texts[langs[i]] = t
        if texts:
            item["translations"] = texts
        out.append(item)
    return out


@_registry.handler("textlist.list")
def op_textlist_list(args):
    proj = h.resolve_project(args)
    out = []
    for tl in _textlists(proj):
        out.append({"name": h._safe_name(tl), "path": h.tree_path(tl),
                    "languages": _languages(tl), "rows": len(_rows(tl))})
    return {"textlists": out, "count": len(out)}


@_registry.handler("textlist.read")
def op_textlist_read(args):
    proj = h.resolve_project(args)
    tl = _find_textlist(proj, args.get("textlist"), args)
    if tl is None:
        raise _not_found("Text list", args.get("textlist"), args)
    return {"textlist": h.tree_path(tl), "languages": _languages(tl), "rows": _rows(tl)}


@_registry.handler("textlist.write")
def op_textlist_write(args):
    proj = h.resolve_project(args)
    name = args.get("textlist")
    rows = args.get("rows") or []
    remove = [str(x) for x in (args.get("remove") or [])]
    for i, r in enumerate(rows):
        if not isinstance(r, dict) or r.get("id") in (None, "") or "text" not in r:
            raise RuntimeError("rows[%d] needs 'id' and 'text'." % i)
    tl = _find_textlist(proj, name, args)
    created = False
    if tl is None:
        app = _app(proj, args)
        if not hasattr(app, "create_textlist"):
            raise RuntimeError("This CODESYS has no scripting interface for text lists.")
        tl = app.create_textlist(name)
        created = True
    have = _languages(tl)
    wanted = list(args.get("languages") or [])
    for r in rows:
        for lang in (r.get("translations") or {}):
            if lang not in wanted:
                wanted.append(lang)
    for lang in wanted:
        if lang not in have:
            tl.addlanguage(lang)
            have.append(lang)
    existing = dict((str(r.id), r) for r in tl.rows)
    added = changed = 0
    for r in rows:
        rid = str(r["id"])
        row = existing.get(rid)
        if row is None:
            row = tl.rows.add(rid, r["text"])
            existing[rid] = row
            added += 1
        else:
            if row.defaulttext != r["text"]:
                row.setdefaulttext(r["text"])
            changed += 1
        for lang, text in (r.get("translations") or {}).items():
            if not row.setlanguagetext(lang, text):
                raise RuntimeError("CODESYS did not take the %s text of row %s." % (lang, rid))
    removed = []
    for rid in remove:
        if rid in existing:
            tl.rows.remove(rid)
            removed.append(rid)
    return {"textlist": h.tree_path(tl), "created": created, "added": added,
            "updated": changed, "removed": removed, "languages": _languages(tl),
            "rows": _rows(tl)}


# ---------------------------------------------------------------------------
# Image pools
# ---------------------------------------------------------------------------
def _is_imagepool(obj):
    try:
        return bool(obj.is_imagepool)
    except Exception:
        return False


def _pools(proj):
    return [o for o in proj.get_children(True) if _is_imagepool(o)]


def _find_pool(proj, name, args=None):
    if not name:
        raise RuntimeError("'pool' is required: the name of the image pool.")
    found = [o for o in _pools(_search_root(proj, args))
             if h._safe_name(o) == name or h.tree_path(o) == name]
    if len(found) > 1:
        raise RuntimeError("Several image pools are called '%s' (%s). Give the full path."
                           % (name, ", ".join([h.tree_path(o) for o in found])))
    return found[0] if found else None


def _images(pool):
    out = []
    for it in pool.images:
        out.append({"id": str(it.id), "file": h.safe_text(it.filepath),
                    "link": str(it.linktype).lower()})
    return out


LINKS = {"embedded": "Embedded", "linked": "Linked", "embedded_and_linked": "EmbeddedAndLinked"}


@_registry.handler("imagepool.read")
def op_imagepool_read(args):
    proj = h.resolve_project(args)
    name = args.get("pool")
    pools = [p for p in _pools(proj) if not h._safe_name(p).startswith("__")]   # CODESYS's own
    if name:
        one = _find_pool(proj, name, args)
        if one is None:
            raise _not_found("Image pool", name, args)
        pools = [one]
    return {"pools": [{"name": h._safe_name(p), "path": h.tree_path(p), "images": _images(p)}
                      for p in pools]}


@_registry.handler("imagepool.set_image")
def op_imagepool_set_image(args):
    import os
    import System
    proj = h.resolve_project(args)
    image_id = args.get("id")
    path = args.get("file")
    if not image_id or not path:
        raise RuntimeError("imagepool.set_image: 'id' and 'file' are required.")
    if not os.path.isfile(path):
        raise RuntimeError("imagepool.set_image: no such file: %s" % path)
    link = str(args.get("link") or "embedded").lower()
    if link not in LINKS:
        raise RuntimeError("'link' is one of: %s." % ", ".join(sorted(LINKS)))
    pool = _find_pool(proj, args.get("pool"), args)
    created = False
    if pool is None:
        app = _app(proj, args)
        if not hasattr(app, "create_imagepool"):
            raise RuntimeError("This CODESYS has no scripting interface for image pools.")
        pool = app.create_imagepool(args.get("pool"))
        created = True
    link_type = System.Enum.Parse(
        ih._find_type("_3S.CoDeSys.ScriptEngine.BasicFunctionality.ImageLinkType"), LINKS[link])
    update = System.Enum.Parse(ih._find_type("_3S.CoDeSys.Core.External.AutoUpdateMode"), "Never")
    replaced = False
    for it in pool.images:
        if str(it.id) == str(image_id):
            pool.images.remove(str(image_id))
            replaced = True
            break
    pool.images.add(str(image_id), str(path), link_type, update)
    return {"pool": h.tree_path(pool), "created_pool": created, "replaced": replaced,
            "id": str(image_id), "use_as": "%s.%s" % (h._safe_name(pool), image_id),
            "images": _images(pool)}


@_registry.handler("imagepool.remove_image")
def op_imagepool_remove_image(args):
    proj = h.resolve_project(args)
    pool = _find_pool(proj, args.get("pool"), args)
    if pool is None:
        raise _not_found("Image pool", args.get("pool"), args)
    image_id = str(args.get("id") or "")
    if image_id not in [str(it.id) for it in pool.images]:
        raise RuntimeError("Image pool %s has no image '%s'." % (h._safe_name(pool), image_id))
    pool.images.remove(image_id)
    return {"pool": h.tree_path(pool), "removed": image_id, "images": _images(pool)}


# ---------------------------------------------------------------------------
# Visualization Manager, WebVisu, TargetVisu
# ---------------------------------------------------------------------------
MANAGER_KEYS = {
    "start_visu": "StartVisu", "best_fit": "BestFit", "language": "Language",
    "max_clients": "MaxNumOfClients", "touch_handling": "TouchHandlingActive",
    "semi_transparent_drawing": "SemiTransparentDrawingActive",
    "paint_buffer_size": "PaintBufferSize", "memory_buffer_size": "MemoryBufferSize",
    "animation_duration_ms": "AnimationDuration",
    "use_current_visu_globally": "UseCurrentVisuGlobally",
    "extended_settings": "ExtendedSettings", "transfer_files_to_plc": "TransferFilesToPlc",
    "standard_keyboard_handling": "UseStandardKeyboardHandling",
    "grey_out_disabled_elements": "PaintDeactiveElementsGrayedOut",
}
CLIENT_KEYS = {
    "start_visu": "StartVisu", "update_rate_ms": "UpdateRate", "buffer_size": "CommBufferSize",
    "best_fit": "BestFit", "isotropic": "ScaleTypeIsotropic", "antialiasing": "AntiAliasing",
    "fill_background": "FillBackground", "scaling_for_dialogs": "UseScalingOptionsForDialogs",
    "size_mode": "ClientSizeMode", "input": "ClientOperationType",
}
WEB_KEYS = dict(CLIENT_KEYS, htm_file="HtmFileName", login_visu="LoginVisu",
                browser_language="UseBrowserLanguage", handle_touch_events="HandleTouchEvents",
                force_web_client="ForceWebVisuClient")
TARGET_KEYS = dict(CLIENT_KEYS, task_cycle_time_ms="VisuTaskCycleTime",
                   task_priority="VisuTaskPriority")


def _manager(proj, args):
    app = _app(proj, args)
    found = _kids(app, T_MANAGER)
    if not found:
        raise RuntimeError("%s has no Visualization Manager. CODESYS adds one with the "
                           "first visualization: create one with visu.create."
                           % h.tree_path(app))
    return found[0]


def _plain(value):
    import System
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, System.Enum):
        return str(value)
    try:
        if isinstance(value, long):                          # noqa: F821 (IronPython 2)
            return int(value)
    except NameError:
        pass
    return h.safe_text(value)


def _settings(view, keys):
    out = {}
    for key, prop in keys.items():
        try:
            out[key] = _plain(getattr(view, prop))
        except Exception:
            continue
    try:
        size = view.ClientSize
        out["width"] = int(size.Width)
        out["height"] = int(size.Height)
    except Exception:
        pass
    return out


def _apply_settings(view, keys, wanted, where):
    import System
    done = {}
    wanted = dict(wanted)
    width = wanted.pop("width", None)
    height = wanted.pop("height", None)
    for key in wanted:
        if key not in keys:
            raise RuntimeError("%s has no setting '%s'. It has: %s, width, height."
                               % (where, key, ", ".join(sorted(keys))))
    for key, value in wanted.items():
        prop = keys[key]
        now = getattr(view, prop)
        if isinstance(now, System.Enum):
            try:
                value = System.Enum.Parse(now.GetType(), str(value), True)
            except Exception:
                raise RuntimeError("%s.%s is one of: %s." % (
                    where, key, ", ".join([str(n) for n in System.Enum.GetNames(now.GetType())])))
        elif isinstance(now, bool):
            if not isinstance(value, bool):
                raise RuntimeError("%s.%s is true or false." % (where, key))
        elif isinstance(now, int) and not isinstance(value, bool):
            value = int(value)
        elif value is not None:
            value = str(value)
        setattr(view, prop, value)
        done[key] = _plain(getattr(view, prop))
    if width is not None or height is not None:
        import clr
        clr.AddReference("System.Drawing")
        import System.Drawing
        size = view.ClientSize
        view.ClientSize = System.Drawing.Size(int(width if width is not None else size.Width),
                                              int(height if height is not None else size.Height))
        done["width"] = int(view.ClientSize.Width)
        done["height"] = int(view.ClientSize.Height)
    return done


def _clients(manager):
    return {"web": (_kids(manager, T_WEB) or [None])[0],
            "target": (_kids(manager, T_TARGET) or [None])[0]}


def user_groups(manager):
    """The user groups of the visualization user management: [{name, id}].
    Empty when the application has none."""
    try:
        management = _read_obj(manager).VisuUserMgmt
    except Exception:
        return []
    if management is None:
        return []
    out = []
    for group in management.GetGroups():
        out.append({"name": h.safe_text(group.Name), "id": int(group.Id)})
    return out


def _add_user_groups(manager, names):
    """Add the groups that are missing. No user is made and no password is
    set: who belongs to a group is the engineer's to decide in CODESYS.
    Method: johannesPettersson80/codesys-mcp-toolkit (MIT)."""
    have = set(g["name"] for g in user_groups(manager))
    missing = [n for n in names if n not in have]
    if not missing:
        return []
    import System
    meta = _om().GetObjectToModify(ih._project_handle(), manager.guid)
    keep = False
    try:
        owner = meta.Object
        management = owner.VisuUserMgmt
        if management is None:
            management = owner.CreateVisuUserManagement()
            owner.InsertVisuUserManagement(management)
        groups = management.GetGroups()
        for name in missing:
            group = groups.Create(name)
            groups.AddGroupToObject(group, -1, management)
            group.GroupNameIndex = groups.AddGroupNameToGlobalTextList(manager.guid, name)
        keep = True
    finally:
        _om().SetObject(meta, keep, None)
    try:
        inserter = ih._find_type("_3S.CoDeSys.VisualObject.VisuUserMgmtLibraryInserter")
        System.Activator.CreateInstance(inserter).TryToInsertVisuUserMgmtLibrary(
            ih._project_handle(), manager.guid)
    except Exception:
        pass                    # the compiler names the library when it is missing
    return missing


def user_group_problems(names):
    if not isinstance(names, list) or not names:
        return ["'user_groups' is a list of group names to add, e.g. [\"Operator\"]"]
    problems = []
    for name in names:
        text = name if isinstance(name, type(u"")) or isinstance(name, str) else ""
        if not text or not (text[0].isalpha() or text[0] == "_") \
                or not all(c.isalnum() or c == "_" for c in text) or len(text) > 40:
            problems.append("a user group name is letters, digits and _ and starts "
                            "with a letter, got %r" % (name,))
        elif text == h.VISU_NO_USER_GROUP:
            problems.append("'None' is CODESYS's own group for a client where nobody "
                            "is logged in; it is always there")
    if len(set(names)) != len(names) and not problems:
        problems.append("a user group is named twice")
    return problems


@_registry.handler("visu.settings")
def op_visu_settings(args):
    proj = h.resolve_project(args)
    manager = _manager(proj, args)
    view = _read_obj(manager).ViewSettings
    out = {"manager": _settings(view, MANAGER_KEYS)}
    try:
        out["manager"]["style"] = _plain(view.VisualizationStyle)
    except Exception:
        pass
    clients = _clients(manager)
    if clients["web"] is not None:
        out["web"] = _settings(_read_obj(clients["web"]).ViewSettings, WEB_KEYS)
    if clients["target"] is not None:
        out["target"] = _settings(_read_obj(clients["target"]).ViewSettings, TARGET_KEYS)
    out["path"] = h.tree_path(manager)
    out["user_groups"] = user_groups(manager)
    return out


@_registry.handler("visu.set_settings")
def op_visu_set_settings(args):
    proj = h.resolve_project(args)
    manager = _manager(proj, args)
    wanted = {"manager": dict(args.get("manager") or {}), "web": dict(args.get("web") or {}),
              "target": dict(args.get("target") or {})}
    start = args.get("start_visu")
    if start:
        from handlers import visu_h
        # The pages of this application come first: another one may have a
        # page of the same name. Without one here it raises when there is none.
        from handlers import hmi_page_h
        mine = [v for v in hmi_page_h._visus_under(_app(proj, args))
                if h._safe_name(v) == start]
        if not mine:
            visu_h._find_visu(proj, start)
        for part in wanted:
            wanted[part].setdefault("start_visu", start)
    groups = args.get("user_groups")
    if groups is not None:
        problems = user_group_problems(groups)
        if problems:
            raise RuntimeError("visu.set_settings: nothing was changed. "
                               + "; ".join(problems) + ".")
    if not any(wanted.values()) and groups is None:
        raise RuntimeError("visu.set_settings: nothing to change. Pass start_visu, "
                           "manager, web, target or user_groups.")
    clients = _clients(manager)
    for part in ("web", "target"):
        if wanted[part] and clients[part] is None:
            if part in (args.get("web") and "web", args.get("target") and "target"):
                raise RuntimeError("This application has no %s object."
                                   % ("WebVisu" if part == "web" else "TargetVisu"))
            wanted[part] = {}
    changed = {}
    if wanted["manager"]:
        with _Modify(manager) as o:
            changed["manager"] = _apply_settings(o.ViewSettings, MANAGER_KEYS,
                                                 wanted["manager"], "manager")
    for part, keys in (("web", WEB_KEYS), ("target", TARGET_KEYS)):
        if wanted[part]:
            with _Modify(clients[part]) as o:
                changed[part] = _apply_settings(o.ViewSettings, keys, wanted[part], part)
    added = None
    if groups is not None:
        try:
            added = _add_user_groups(manager, groups)
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(
                "visu.set_settings: the user groups were not added. This CODESYS does "
                "not let a script add them (%s)." % str(exc)[:160])
    now = op_visu_settings(args)
    for part, values in changed.items():
        for key, value in values.items():
            if now.get(part, {}).get(key) != value:
                raise RuntimeError("CODESYS did not keep %s.%s." % (part, key))
    out = {"changed": changed, "settings": now}
    if groups is not None:
        have = set(g["name"] for g in now["user_groups"])
        lost = [n for n in groups if n not in have]
        if lost:
            raise RuntimeError("CODESYS did not keep the user group(s) %s." % ", ".join(lost))
        out["user_groups_added"] = added
        if added:
            out["note"] = ("The groups have no users. Add users and their passwords in "
                           "CODESYS, in the Visualization Manager under User Management.")
    return out


# ---------------------------------------------------------------------------
# Alarms
# ---------------------------------------------------------------------------
OBSERVATIONS = h.ALARM_OBSERVATIONS
alarm_problems = h.alarm_problems


def _st(value):
    """A JSON value as Structured Text: true -> TRUE, 80 -> 80, text as it is."""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    return str(value)


def _alarm_config(app, create):
    found = _kids(app, T_ALARM_CONFIG)
    if found:
        return found[0], False
    if not create:
        return None, False
    return _make(ALARM_NS + "AlarmConfigurationObjectFactory", app, "Alarm Configuration"), True


def _new_class(config, name):
    """A new alarm class. CODESYS's own factory for alarm classes fails
    outside its editor, so the object is constructed directly and CODESYS
    then gives it an internal id of its own."""
    import System
    obj = System.Activator.CreateInstance(ih._find_type(ALARM_NS + "AlarmClassObject"))
    guid = _om().AddObject(ih._project_handle(), config.guid, System.Guid.NewGuid(), obj, name, -1)
    try:
        service = ih._service(ALARM_NS + "IAlarmIdGeneratorService")
        service.FindAndUpdateAllDuplicateInternalIDs(_read_obj(config))
    except Exception:
        pass
    for c in config.get_children(False):
        if str(c.guid) == str(guid):
            return c
    raise RuntimeError("CODESYS did not create the alarm class %s." % name)


def _give_storage(config, group):
    """Newer versions give a new group the alarm storage themselves; older
    ones leave it without, and an archiving class then does not compile."""
    storages = _kids(config, T_ALARM_STORAGE)
    if not storages:
        return
    try:
        if _read_obj(group).GetAlarmStorage(ih._project_handle()) is not None:
            return
        with _Modify(group) as o:
            o.SetAlarmStorage(_read_obj(storages[0]))
    except Exception:
        pass


def _group_textlist(config, group):
    for c in config.get_children(False):
        if _is_textlist(c) and h._safe_name(c) == h._safe_name(group):
            return c
    return None


def _observation(spec):
    import System
    kind = OBSERVATIONS[str(spec.get("type") or "digital").lower()]
    factory = System.Activator.CreateInstance(ih._find_type(ALARM_NS + "ObservationTypeFactory"))
    proto = [o for o in factory.SupportedInstances if str(o.Type) == kind]
    if not proto:
        raise RuntimeError("This CODESYS has no %s alarm." % kind)
    obs = proto[0].NewInstance
    obs.Expression = str(spec["expression"])
    wanted_op = None
    if kind == "Digital":
        if spec.get("not_equal") not in (None, ""):
            obs.ExpressionToCompare = _st(spec["not_equal"])
            wanted_op = "NotEqual"
        else:
            value = spec.get("equals")
            obs.ExpressionToCompare = "TRUE" if value in (None, "") else _st(value)
            wanted_op = "Equal"
    elif kind in ("UpperLimit", "LowerLimit"):
        obs.ExpressionToCompare = _st(spec["limit"])
        obs.Hysteresis = "" if spec.get("hysteresis") in (None, "") else _st(spec["hysteresis"])
        if kind == "UpperLimit":
            wanted_op = "GreaterEqual" if spec.get("inclusive") else "Greater"
        else:
            wanted_op = "LessEqual" if spec.get("inclusive") else "Less"
    if wanted_op:
        for op in obs.SupportedOperators:
            if str(op) == wanted_op:
                obs.Comparison = op
                break
    return obs


def _class_name(alarm):
    try:
        return h.safe_text(alarm.FullAlarmClassName)
    except Exception:
        pass
    try:                                                 # older versions
        return h.safe_text(alarm.GetAlarmClass(ih._project_handle()).MetaObject.Name)
    except Exception:
        return None


def _alarm_row(alarm, texts):
    obs = alarm.ObservationType
    row = {"id": h.safe_text(alarm.ID), "class": _class_name(alarm)}
    try:
        kind = str(obs.Type)
        row["type"] = dict((v, k) for k, v in OBSERVATIONS.items()).get(kind, kind)
        row["condition"] = h.safe_text(obs.Details)
    except Exception:
        pass
    try:
        hysteresis = h.safe_text(obs.Hysteresis)
        if hysteresis:
            row["hysteresis"] = hysteresis
    except Exception:
        pass
    for key, prop in (("min_pending_time", "MinPendingTime"), ("deactivation", "Deactivation")):
        value = getattr(alarm, prop, None)
        if value:
            row[key] = h.safe_text(value)
    latch = [x for x in (alarm.LatchVariable1, alarm.LatchVariable2) if x]
    if latch:
        row["latch_variables"] = [h.safe_text(x) for x in latch]
    if row["id"] in texts:
        row["message"] = texts[row["id"]]
    return row


def _class_row(c):
    o = _read_obj(c)
    return {"name": h._safe_name(c), "priority": int(o.Priority),
            "acknowledge": str(o.AcknowledgeMethod), "archiving": bool(o.Archiving)}


@_registry.handler("alarm.read")
def op_alarm_read(args):
    proj = h.resolve_project(args)
    app = _app(proj, args)
    config, _ = _alarm_config(app, False)
    if config is None:
        return {"application": h.tree_path(app), "configured": False, "classes": [], "groups": []}
    groups = []
    for g in _kids(config, T_ALARM_GROUP):
        tl = _group_textlist(config, g)
        texts = dict((r["id"], r["text"]) for r in _rows(tl)) if tl is not None else {}
        o = _read_obj(g)
        row = {"name": h._safe_name(g),
               "alarms": [_alarm_row(a, texts) for a in o.Alarms]}
        if o.Deactivation:
            row["deactivation"] = h.safe_text(o.Deactivation)
        if tl is not None:
            row["textlist"] = h.tree_path(tl)
        groups.append(row)
    return {"application": h.tree_path(app), "configured": True,
            "classes": [_class_row(c) for c in _kids(config, T_ALARM_CLASS)],
            "groups": groups}


ACK_METHODS = ("ACK", "REP", "REP_ACK", "ACK_REP", "ACK_REP_ACK")


@_registry.handler("alarm.write")
def op_alarm_write(args):
    import System
    proj = h.resolve_project(args)
    app = _app(proj, args)
    group_name = args.get("group")
    alarms = args.get("alarms") or []
    remove = [str(x) for x in (args.get("remove") or [])]
    classes = args.get("classes") or []
    if (alarms or remove) and not group_name:
        raise RuntimeError("alarm.write: 'group' is required with 'alarms' and 'remove'.")
    if not (alarms or remove or classes or group_name):
        raise RuntimeError("alarm.write: nothing to do. Pass group and alarms, or classes.")
    problems = []
    for i, a in enumerate(alarms):
        problems.extend(alarm_problems(a, i))
    for i, c in enumerate(classes):
        if not isinstance(c, dict) or not c.get("name"):
            problems.append("classes[%d] needs 'name'." % i)
        elif c.get("acknowledge") and str(c["acknowledge"]).upper() not in ACK_METHODS:
            problems.append("classes[%d]: acknowledge is one of %s." % (i, ", ".join(ACK_METHODS)))
    if problems:
        raise RuntimeError("alarm.write: " + " ".join(problems))

    config, made_config = _alarm_config(app, True)
    made = []
    if made_config:
        made.append("Alarm Configuration")
    for c in classes:
        obj = _named(_kids(config, T_ALARM_CLASS), c["name"])
        if obj is None:
            obj = _new_class(config, c["name"])
            made.append("class " + c["name"])
        with _Modify(obj) as o:
            if c.get("priority") is not None:
                o.Priority = System.Byte(int(c["priority"]))
            if c.get("acknowledge"):
                o.AcknowledgeMethod = System.Enum.Parse(
                    ih._find_type(ALARM_NS + "AcknowledgeMethod"), str(c["acknowledge"]).upper())
            if c.get("archiving") is not None:
                o.Archiving = bool(c["archiving"])
    by_class = dict((h._safe_name(c), c) for c in _kids(config, T_ALARM_CLASS))
    for i, a in enumerate(alarms):
        cls = a.get("class") or "Error"
        if cls not in by_class:
            raise RuntimeError("alarms[%d]: there is no alarm class '%s'. There are: %s. "
                               "New ones go in 'classes'."
                               % (i, cls, ", ".join(sorted(by_class))))
    written = removed = 0
    if group_name:
        group = _named(_kids(config, T_ALARM_GROUP), group_name)
        if group is None:
            group = _make(ALARM_NS + "AlarmGroupObjectFactory", config, group_name)
            made.append("group " + group_name)
            _give_storage(config, group)
        tl = _group_textlist(config, group)
        observations = [(a, _observation(a)) for a in alarms]     # fails before anything changes
        alarm_type = ih._find_type(ALARM_NS + "Alarm")
        handle = ih._project_handle()
        with _Modify(group) as o:
            existing = dict((str(x.ID), x) for x in o.Alarms)
            for rid in remove:
                if rid in existing:
                    o.RemoveAlarm(existing.pop(rid))
                    removed += 1
            for a, obs in observations:
                rid = str(a["id"])
                if rid in existing:
                    o.RemoveAlarm(existing.pop(rid))
                alarm = System.Activator.CreateInstance(alarm_type)
                # Every text field has to be a string before the alarm joins
                # the group: CODESYS stops on an error dialog otherwise.
                alarm.ID = rid
                latch = [str(x) for x in (a.get("latch_variables") or [])] + ["", ""]
                wanted = {"Deactivation": str(a.get("deactivation") or ""),
                          "HigherPrioAlarm": "", "LatchVariable1": latch[0],
                          "LatchVariable2": latch[1],
                          "MinPendingTime": str(a.get("min_pending_time") or ""),
                          "OffDelayTime": ""}
                for prop, value in wanted.items():
                    if hasattr(alarm, prop):                 # older versions have fewer
                        setattr(alarm, prop, value)
                alarm.ObservationType = obs
                cls = by_class[a.get("class") or "Error"]
                try:
                    alarm.SetAlarmClass(_read_obj(cls), handle, cls.guid)
                except TypeError:                            # older versions
                    alarm.SetAlarmClass(_read_obj(cls))
                o.AddAlarm(alarm)
                written += 1
        if tl is not None:
            rows = dict((str(r.id), r) for r in tl.rows)
            for a in alarms:
                if a.get("message") is None:
                    continue
                rid = str(a["id"])
                if rid in rows:
                    rows[rid].setdefaulttext(a["message"])
                else:
                    tl.rows.add(rid, a["message"])
            for rid in remove:
                if rid in rows:
                    tl.rows.remove(rid)
    out = op_alarm_read(args)
    out.update({"written": written, "removed": removed, "created": made})
    return out


# ---------------------------------------------------------------------------
# Trends
# ---------------------------------------------------------------------------
OWN_TASKS = ("VISU_TASK", "AlarmManagerTask", "TrendRecordingTask")


def _tasks(app):
    out = []
    for c in app.get_children(True):
        if _type(c) == T_TASK:
            out.append(h._safe_name(c))
    return out


def _trend_row(t):
    o = _read_obj(t)
    pk = o.Packet
    variables = []
    for v in pk.Variables:
        item = {"variable": h.safe_text(v.VariableName)}
        if v.DescriptionText:
            item["description"] = h.safe_text(v.DescriptionText)
        try:
            argb = int(v.GraphColor) & 0xFFFFFFFF
            item["color"] = "#%06X" % (argb & 0xFFFFFF)
        except Exception:
            pass
        variables.append(item)
    row = {"name": h._safe_name(t), "path": h.tree_path(t), "task": h.safe_text(pk.TaskName),
           "variables": variables, "max_variables": int(o.MaxNumberOfVariables),
           "store_every_ms": int(o.StoreEveryNMilliseconds)}
    if pk.Condition:
        row["condition"] = h.safe_text(pk.Condition)
    return row


def _trends(app):
    out = []
    for m in _kids(app, T_TREND_MANAGER):
        out.extend(_kids(m, T_TREND))
    return out


@_registry.handler("trend.read")
def op_trend_read(args):
    proj = h.resolve_project(args)
    app = _app(proj, args)
    return {"application": h.tree_path(app), "trends": [_trend_row(t) for t in _trends(app)]}


@_registry.handler("trend.write")
def op_trend_write(args):
    import System
    proj = h.resolve_project(args)
    app = _app(proj, args)
    name = args.get("trend")
    if not name:
        raise RuntimeError("trend.write: 'trend' is required: the name of the trend recording.")
    variables = args.get("variables") or []
    remove = [str(x) for x in (args.get("remove") or [])]
    colors = []
    for i, v in enumerate(variables):
        if not isinstance(v, dict) or not v.get("variable"):
            raise RuntimeError("variables[%d] needs 'variable'." % i)
        colors.append(h.parse_color(v["color"]) if v.get("color") else None)
    tasks = _tasks(app)
    trend = _named(_trends(app), name)
    task = args.get("task")
    if task and task not in tasks:
        raise RuntimeError("There is no task '%s'. There are: %s." % (task, ", ".join(tasks)))
    if trend is None and not task:
        own = [t for t in tasks if t not in OWN_TASKS]
        if len(own) != 1:
            raise RuntimeError("trend.write: say which task records, with 'task'. "
                               "There are: %s." % ", ".join(tasks))
        task = own[0]
    made = []
    if trend is None:
        managers = _kids(app, T_TREND_MANAGER)
        if managers:
            manager = managers[0]
        else:
            manager = _make(TREND_NS + "TrendRecordingManagerObjectFactory", app,
                            "Trend Recording Manager")
            made.append("Trend Recording Manager")
        trend = _make(TREND_NS + "TrendRecordingObjectFactory", manager, name)
        made.append("trend " + name)
    var_type = ih._find_type("_3S.CoDeSys.VisualElem.Trace.Objects.TraceMgrVariable")
    with _Modify(trend) as o:
        pk = o.Packet
        pk.PacketName = name
        if task:
            pk.TaskName = task
        if args.get("condition") is not None:
            pk.Condition = str(args["condition"])
        if args.get("store_every_ms") is not None:
            o.StoreEveryNMilliseconds = System.UInt32(int(args["store_every_ms"]))
        existing = dict((str(v.VariableName), v) for v in pk.Variables)
        for rid in remove:
            if rid in existing:
                pk.RemoveVariable(existing.pop(rid))
        count = len(existing) + len([v for v in variables if v["variable"] not in existing])
        if count > int(o.MaxNumberOfVariables):
            if count > 255:
                raise RuntimeError("A trend records at most 255 variables.")
            o.MaxNumberOfVariables = System.Byte(count)
        for v, color in zip(variables, colors):
            var = existing.get(v["variable"])
            if var is None:
                var = System.Activator.CreateInstance(var_type)
                var.VariableName = str(v["variable"])
                pk.AddVariable(var)
            if v.get("description") is not None:
                var.DescriptionText = str(v["description"])
            if color is not None:
                a, r, g, b = color
                var.GraphColor = _argb(r, g, b)
    out = op_trend_read(args)
    out["created"] = made
    if not _kids(app, T_MANAGER):
        out["warning"] = ("A trend recording uses the visualization libraries, which CODESYS "
                          "adds with the first visualization. This application has none yet, "
                          "and does not compile until it has one.")
    out["trend"] = [t for t in out["trends"] if t["name"] == name][0]
    return out


def _argb(r, g, b):
    """Opaque colour as the signed 32-bit number .NET uses."""
    value = (255 << 24) | (int(r) << 16) | (int(g) << 8) | int(b)
    return value - (1 << 32) if value >= (1 << 31) else value

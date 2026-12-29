# -*- coding: utf-8 -*-
"""
Device Repository + device-tree handlers.

Ops:
  device.list_installed    search the system device repository
  device.categories        list category descriptors visible in the repo
  device.tree              list device nodes in the project with their versions
  device.add               add a device to the project tree
  device.update            change a device node's version (or type)

Device-tree manipulation IS supported by the SP22 script API — the methods
just don't show up under `dir()` because ScriptObject is a CLR proxy. Probed
at runtime, a device tree node exposes:

  node.add(name, device_id, module)                 # or (name, type, id, version, module)
  node.update(device_id, module)                    # or (type, id, version, module)
  node.get_device_identification() -> IDeviceId     # .type / .id / .version (lowercase)
  node.is_device                                    # bool

A DeviceId's attributes are lowercase: `.type` (int), `.id` (str like
'0000 100B'), `.version` (str like '4.5.1.0'). The repository device objects
expose the same IDeviceId via `.device_id`, so we resolve a target device by
name/type/id/version against the repo, then hand its `device_id` straight to
add/update.
"""
import os

import _registry
import _codesys_helpers as h


def _ver_tuple(v):
    """Parse '4.5.1.0' -> (4,5,1,0) for sortable version comparison.
    DeviceID versions can have hex-ish segments; non-int parts collapse to 0."""
    out = []
    for part in str(v or "").replace(",", ".").split("."):
        part = part.strip()
        try:
            out.append(int(part))
        except ValueError:
            try:
                out.append(int(part, 16))
            except (ValueError, TypeError):
                out.append(0)
    return tuple(out)


def _device_id_dict(did):
    if did is None:
        return None
    return {
        "type": int(getattr(did, "type", -1)),
        "id": str(getattr(did, "id", "")),
        "version": str(getattr(did, "version", "")),
    }


def _device_summary(d):
    info = d.device_info if hasattr(d, "device_info") else None
    name = ""
    vendor = ""
    description = ""
    order_number = ""
    category_ids = []
    families = []
    if info is not None:
        try: name = str(getattr(info, "name", ""))
        except Exception: pass
        try: vendor = str(getattr(info, "vendor", ""))
        except Exception: pass
        try: description = str(getattr(info, "description", ""))
        except Exception: pass
        try: order_number = str(getattr(info, "order_number", ""))
        except Exception: pass
        try:
            cats = getattr(info, "categories", None)
            if cats is not None:
                category_ids = [int(c) for c in list(cats)]
        except Exception:
            pass
        try:
            fams = getattr(info, "families", None)
            if fams is not None:
                families = [str(f) for f in list(fams)]
        except Exception:
            pass
    did = d.device_id if hasattr(d, "device_id") else None
    device_id_str = ""
    type_int = None
    id_str = ""
    version = ""
    if did is not None:
        try: device_id_str = repr(did)[:200]
        except Exception: pass
        # DeviceId attributes are lowercase on SP22 (type/id/version) — the
        # PascalCase variants (.Id/.Version) raise AttributeError, which is why
        # this used to report blanks.
        try: type_int = int(getattr(did, "type", -1))
        except Exception: pass
        try: id_str = str(getattr(did, "id", ""))
        except Exception: pass
        try: version = str(getattr(did, "version", ""))
        except Exception: pass
    return {
        "name": name,
        "vendor": vendor,
        "description": description,
        "order_number": order_number,
        "category_ids": category_ids,
        "families": families,
        "device_id": {
            "type": type_int,
            "id": id_str,
            "version": version,
            "repr": device_id_str,
        },
    }


def _resolve_category(cat_id):
    """Look up a category's display info by integer id. Returns dict or None."""
    try:
        cat = h._g("device_repository").get_device_category(int(cat_id))
    except Exception:
        return None
    if cat is None:
        return None
    out = {"id": int(cat_id)}
    for attr in ("name", "description"):
        try:
            out[attr] = str(getattr(cat, attr, ""))
        except Exception:
            out[attr] = ""
    return out


@_registry.handler("device.list_installed")
def op_list_installed(args):
    """Enumerate devices in the system device repository.

    Filters (all optional, all case-insensitive substring matches unless
    noted):
      name        match against device_info.name
      vendor      match against device_info.vendor
      description match against device_info.description
      family      match against any of device_info.families
      category    integer category id (exact). Use device.categories to
                  enumerate them.
      keywords    list of strings; ALL must match (against name + vendor +
                  description joined). Easier than chaining multiple
                  patterns when you don't care which field matches.
      limit       max results (default 50, cap 500)
      resolve_categories  default True; include resolved category info
                          ({id, name, description}) in each result.

    Returns: {count, truncated, devices: [...]}.
    """
    name_pat = (args.get("name") or "").strip().lower()
    vendor_pat = (args.get("vendor") or "").strip().lower()
    desc_pat = (args.get("description") or "").strip().lower()
    family_pat = (args.get("family") or "").strip().lower()
    category_id = args.get("category")
    keywords = [str(k).strip().lower() for k in (args.get("keywords") or [])]
    keywords = [k for k in keywords if k]
    limit = min(int(args.get("limit") or 50), 500)
    resolve_cats = bool(args.get("resolve_categories", True))

    repo = h._g("device_repository")
    out = []
    cat_cache = {}

    for d in repo.get_all_devices():
        s = _device_summary(d)
        if name_pat and name_pat not in s["name"].lower():
            continue
        if vendor_pat and vendor_pat not in s["vendor"].lower():
            continue
        if desc_pat and desc_pat not in s["description"].lower():
            continue
        if family_pat:
            joined = " ".join(s["families"]).lower()
            if family_pat not in joined:
                continue
        if category_id is not None:
            try:
                if int(category_id) not in s["category_ids"]:
                    continue
            except (TypeError, ValueError):
                pass
        if keywords:
            hay = " ".join([s["name"], s["vendor"], s["description"]]).lower()
            if not all(k in hay for k in keywords):
                continue

        if resolve_cats and s["category_ids"]:
            resolved = []
            for cid in s["category_ids"]:
                if cid not in cat_cache:
                    cat_cache[cid] = _resolve_category(cid)
                if cat_cache[cid] is not None:
                    resolved.append(cat_cache[cid])
            s["categories"] = resolved

        out.append(s)
        if len(out) >= limit:
            return {"count": len(out), "truncated": True, "devices": out}

    return {"count": len(out), "truncated": False, "devices": out}


@_registry.handler("device.categories")
def op_categories(args):
    """List all device categories referenced by installed devices.

    The repo doesn't expose a direct `get_all_categories()` method, so
    we walk the device list, gather unique category IDs, and resolve
    each through `device_repository.get_device_category(id)`. Cached
    after the first call within a session if the watcher is reused.
    """
    repo = h._g("device_repository")
    seen = set()
    for d in repo.get_all_devices():
        try:
            cats = getattr(d.device_info, "categories", None)
            if cats is None:
                continue
            for c in cats:
                try:
                    seen.add(int(c))
                except (TypeError, ValueError):
                    pass
        except Exception:
            continue
    out = []
    for cid in sorted(seen):
        info = _resolve_category(cid)
        if info is not None:
            out.append(info)
    return {"count": len(out), "categories": out}


# ---------------------------------------------------------------------------
# Device-tree manipulation: tree / add / update
# ---------------------------------------------------------------------------


def _is_device_node(obj):
    try:
        return bool(getattr(obj, "is_device", False))
    except Exception:
        return False


def _node_device_id(obj):
    """Return the IDeviceId object for a device node, or None."""
    try:
        if hasattr(obj, "get_device_identification"):
            return obj.get_device_identification()
    except Exception:
        pass
    return None


def _walk_device_nodes(proj):
    """Yield (path, node, device_id_dict) for every device node in the tree."""
    out = []

    def visit(obj, prefix):
        try:
            children = list(obj.get_children(False))
        except Exception:
            children = []
        for ch in children:
            name = h._safe_name(ch)
            path = prefix + "/" + name if prefix else name
            if _is_device_node(ch):
                out.append((path, ch, _device_id_dict(_node_device_id(ch))))
            visit(ch, path)

    visit(proj, "")
    return out


def _resolve_repo_devices(name=None, type_=None, id_=None, version=None):
    """Find matching devices in the repository.

    Returns a list of dicts: {device_obj, device_id_obj, name, type, id, version}.
    `name` is a case-insensitive substring; type/id/version are exact when given.
    """
    repo = h._g("device_repository")
    matches = []
    nl = (name or "").strip().lower()
    for d in repo.get_all_devices():
        did = getattr(d, "device_id", None)
        if did is None:
            continue
        info = getattr(d, "device_info", None)
        dname = ""
        if info is not None:
            try:
                dname = str(getattr(info, "name", ""))
            except Exception:
                dname = ""
        dtype = int(getattr(did, "type", -1))
        d_id = str(getattr(did, "id", ""))
        dver = str(getattr(did, "version", ""))
        if nl and nl not in dname.lower():
            continue
        if type_ is not None and int(type_) != dtype:
            continue
        if id_ is not None and str(id_) != d_id:
            continue
        if version is not None and str(version) != dver:
            continue
        matches.append({
            "device_obj": d,
            "device_id_obj": did,
            "name": dname,
            "type": dtype,
            "id": d_id,
            "version": dver,
        })
    return matches


def _pick_highest(matches):
    """From repo matches, return the one with the highest version."""
    if not matches:
        return None
    return sorted(matches, key=lambda m: _ver_tuple(m["version"]))[-1]


def _iter_device_params(dev):
    """Yield (connector_id, parameter) for every host parameter of a device,
    across all its connectors. Device config + I/O channels both live here."""
    try:
        connectors = list(dev.connectors)
    except Exception:
        return
    for cn in connectors:
        cid = ""
        try:
            cid = str(cn.connector_id)
        except Exception:
            pass
        try:
            params = list(cn.host_parameters)
        except Exception:
            params = []
        for p in params:
            yield cid, p


def _param_summary(cid, p):
    def g(attr, default=""):
        try:
            return getattr(p, attr)
        except Exception:
            return default
    out = {
        "connector_id": cid,
        "name": str(g("name")),
        "value": str(g("value")),
        "iec_type": str(g("iec_type")),
        "is_mappable_io": bool(g("is_mappable_io", False)),
    }
    # Channel/mapping metadata only matters for mappable I/O.
    if out["is_mappable_io"]:
        out["channel_type"] = str(g("channel_type"))
        iom = g("io_mapping", None)
        out["mapped"] = iom is not None
    desc = str(g("description"))
    if desc:
        out["description"] = desc[:160]
    return out


def _resolve_device(proj, args):
    """Resolve a device node by `target`/`device` path, else the sole root PLC."""
    path = args.get("target") or args.get("device")
    if path:
        node = h.find_object(proj, path)
        if not _is_device_node(node):
            raise RuntimeError("'%s' is not a device node." % h._safe_name(node))
        return node
    return _resolve_target_node(proj, args)


@_registry.handler("device.parameters")
def op_parameters(args):
    """List a device's parameters across its connectors.

    Covers both configuration parameters (IP address, device name, comms
    settings) and I/O channels (where `is_mappable_io` is true). Filters:
      name          case-insensitive substring on parameter name
      mappable_only default False; only channels that can be I/O-mapped
      limit         cap (default 200)
    """
    proj = h.resolve_project(args)
    dev = _resolve_device(proj, args)
    name_pat = (args.get("name") or "").strip().lower()
    mappable_only = bool(args.get("mappable_only", False))
    limit = min(int(args.get("limit") or 200), 1000)
    out = []
    for cid, p in _iter_device_params(dev):
        s = _param_summary(cid, p)
        if name_pat and name_pat not in s["name"].lower():
            continue
        if mappable_only and not s["is_mappable_io"]:
            continue
        out.append(s)
        if len(out) >= limit:
            break
    return {"device": h._safe_name(dev), "count": len(out), "parameters": out}


@_registry.handler("device.set_parameter")
def op_set_parameter(args):
    """Set a device parameter's value by name.

    Value is the parameter's textual representation, e.g. IPAddress
    `"[192, 168, 0, 10]"`, DeviceName `"'plc1'"`, WebServer `"true"`. Use
    device.parameters to see current values and the exact format. Returns
    before/after.
    """
    proj = h.resolve_project(args)
    dev = _resolve_device(proj, args)
    name = args.get("name")
    if not name:
        raise RuntimeError("device.set_parameter: 'name' is required.")
    if "value" not in args:
        raise RuntimeError("device.set_parameter: 'value' is required.")
    new_value = args.get("value")
    target_cid = args.get("connector")
    matches = []
    for cid, p in _iter_device_params(dev):
        try:
            pname = str(p.name)
        except Exception:
            continue
        if pname != name:
            continue
        if target_cid is not None and cid != str(target_cid):
            continue
        matches.append((cid, p))
    connectors = []
    for cid, p in matches:
        if cid not in connectors:
            connectors.append(cid)
    if target_cid is None and len(connectors) > 1:
        # Which one is first depends on the order CODESYS lists them in.
        raise RuntimeError(
            "device.set_parameter: nothing was changed. '%s' has a parameter "
            "called %r on several connectors (%s). Pass 'connector' with the "
            "one that is meant; device.parameters shows each with its value."
            % (h._safe_name(dev), name, ", ".join(str(c) for c in connectors)))
    for cid, p in matches:
        before = str(getattr(p, "value", ""))
        p.value = new_value
        after = str(getattr(p, "value", ""))
        return {
            "device": h._safe_name(dev),
            "connector_id": cid,
            "name": name,
            "before": before,
            "after": after,
            "changed": before != after,
        }
    raise RuntimeError(
        "parameter %r not found on device '%s' (see device.parameters)"
        % (name, h._safe_name(dev))
    )


@_registry.handler("device.tree")
def op_tree(args):
    """List every device node in the project with its current type/id/version.

    The starting point for any device fix: it shows what's plugged where and
    at which version, so the caller knows what `device.update` should target.
    """
    proj = h.resolve_project(args)
    nodes = _walk_device_nodes(proj)
    out = []
    for path, _node, did in nodes:
        out.append({"path": path, "device_id": did})
    return {"count": len(out), "devices": out}


def _resolve_target_node(proj, args):
    """Resolve the node a device op targets.

    `parent`/`target` (path) wins. The sentinels "/", "root", and "project"
    mean the project root itself (where top-level PLCs are added). Otherwise
    default to the sole device node at the project root (the PLC) when there's
    exactly one; else raise so the caller disambiguates.
    """
    path = args.get("target") or args.get("parent")
    if path is not None and str(path).strip().lower() in ("/", "root", "project"):
        return proj
    if path:
        return h.find_object(proj, path)
    # Default: single root-level device node.
    roots = []
    try:
        for c in proj.get_children(False):
            if _is_device_node(c):
                roots.append(c)
    except Exception:
        pass
    if len(roots) == 1:
        return roots[0]
    if not roots:
        raise RuntimeError(
            "No device node found at project root. Pass 'parent'/'target' "
            "with a tree path (see device.tree)."
        )
    names = [h._safe_name(r) for r in roots]
    raise RuntimeError(
        "Multiple root device nodes (" + ", ".join(names)
        + "); pass 'parent'/'target' to disambiguate."
    )


@_registry.handler("device.add")
def op_add(args):
    """Add a device to the project tree.

    Args:
      name        instance name for the new node (required).
      parent      tree path of the node to add under (default: the single
                  root device / PLC). Fieldbus devices must go under a
                  compatible bus node — see device.tree for the structure.
      device_name repo device name (substring) to resolve the device id, OR
      type/id/version  explicit DeviceId triple (from device.list_installed).
      module      optional module string (default '').

    Resolution: if device_name is given, the highest-version repo match is
    used unless `version` is also specified. Returns the added node's
    device_id as confirmation.
    """
    proj = h.resolve_project(args)
    instance_name = args.get("name")
    if not instance_name:
        raise RuntimeError("device.add: 'name' (instance name) is required.")
    module = args.get("module") or ""

    type_ = args.get("type")
    d_id = args.get("id")
    version = args.get("version")
    device_name = args.get("device_name")

    if type_ is not None and d_id is not None:
        # Explicit triple — version may still be None (means 'any/highest' if
        # we resolve, but add needs a concrete version, so resolve it).
        matches = _resolve_repo_devices(type_=type_, id_=d_id, version=version)
        if not matches:
            raise RuntimeError(
                "No repo device for type=%s id=%s version=%s" % (type_, d_id, version)
            )
        chosen = matches[0] if version is not None else _pick_highest(matches)
    elif device_name:
        matches = _resolve_repo_devices(name=device_name, version=version)
        if not matches:
            raise RuntimeError("No repo device matching name=%r" % device_name)
        chosen = matches[0] if version is not None else _pick_highest(matches)
    else:
        raise RuntimeError(
            "device.add: provide 'device_name' or ('type' and 'id')."
        )

    parent = _resolve_target_node(proj, args)
    # Use the explicit-triple overload — most robust across SPs.
    try:
        parent.add(instance_name, int(chosen["type"]), str(chosen["id"]),
                   str(chosen["version"]), module)
    except Exception as exc:
        msg = str(exc)
        if "cannot be added" in msg.lower() or "inserted here" in msg.lower():
            # CODESYS enforces device-model compatibility: a fieldbus device
            # (EtherNet/IP scanner, Modbus master) must go under a compatible
            # bus/adapter node, not an arbitrary parent. Give the LLM the next
            # move instead of a bare CLR exception.
            raise RuntimeError(
                "CODESYS rejected adding '%s' (type=%s) under '%s': %s. That "
                "parent doesn't accept this device type. Fieldbus devices need "
                "a compatible parent (e.g. an EtherNet/IP scanner goes under an "
                "Ethernet adapter, which goes under a PLC that exposes a "
                "fieldbus slot). Call device.tree to inspect the structure and "
                "pass a valid 'parent'. Note: the legacy PLCWinNT soft PLC "
                "(device id '0000 0001') does not expose fieldbus slots; the "
                "'CODESYS Control Win V3' device does."
                % (chosen["name"], chosen["type"], h._safe_name(parent), msg)
            )
        raise
    return {
        "added": True,
        "name": instance_name,
        "parent": h._safe_name(parent),
        "device": {
            "name": chosen["name"],
            "type": chosen["type"],
            "id": chosen["id"],
            "version": chosen["version"],
        },
    }


@_registry.handler("device.update")
def op_update(args):
    """Change a device node's version (or swap its type/id).

    The fix for device-descriptor library pins: an old device version (e.g.
    PLCWinNT 3.1.3.0) drags in an old library reference (IoStandard 3.1.3.1)
    that may not be installed. Updating the device to a newer installed version
    re-points it at current libraries.

    Args:
      target      tree path of the device node (default: the single root PLC).
      version     desired version (default: highest installed for the same
                  type+id).
      type/id     optional — swap to a different device entirely.
      module      optional module string (default '').
    """
    proj = h.resolve_project(args)
    node = _resolve_target_node(proj, args)
    if not _is_device_node(node):
        raise RuntimeError(
            "Target '%s' is not a device node." % h._safe_name(node)
        )
    module = args.get("module") or ""
    cur = _device_id_dict(_node_device_id(node))

    want_type = args.get("type", cur["type"] if cur else None)
    want_id = args.get("id", cur["id"] if cur else None)
    want_version = args.get("version")  # None => highest available

    matches = _resolve_repo_devices(type_=want_type, id_=want_id, version=want_version)
    if not matches:
        # Surface what versions ARE available to guide the caller.
        avail = _resolve_repo_devices(type_=want_type, id_=want_id)
        raise RuntimeError(
            "No repo device for type=%s id=%s version=%s. Available versions: %s"
            % (want_type, want_id, want_version,
               sorted(set(m["version"] for m in avail)))
        )
    chosen = matches[0] if want_version is not None else _pick_highest(matches)

    node.update(int(chosen["type"]), str(chosen["id"]),
                str(chosen["version"]), module)
    return {
        "updated": True,
        "target": h._safe_name(node),
        "from": cur,
        "to": {
            "type": chosen["type"],
            "id": chosen["id"],
            "version": chosen["version"],
        },
    }


# ---------------------------------------------------------------------------
# Communication path and simulation
#
# A device node carries the gateway and the address online.login connects to:
# get_gateway() / get_address() / set_gateway_and_address(), and
# set_simulation_mode() to run the application inside CODESYS with no PLC.
# Gateways come from online.gateways (name, guid, perform_network_scan()).
# Seen on SP22 P1.
# ---------------------------------------------------------------------------

def _gateways():
    return list(h.online_obj().gateways)


def _gateway_summary(gw):
    out = {"name": str(getattr(gw, "name", "")), "guid": str(getattr(gw, "guid", ""))}
    try:
        params = gw.config_params
        out["config"] = [str(params[k]) for k in params]
    except Exception:
        pass
    return out


def _resolve_gateway(name):
    gws = _gateways()
    if not gws:
        raise RuntimeError("CODESYS has no gateway configured.")
    if name:
        for gw in gws:
            if str(gw.name) == name or str(gw.guid).lower() == str(name).lower():
                return gw
        raise RuntimeError(
            "No gateway named '" + str(name) + "'. Configured: "
            + ", ".join(str(g.name) for g in gws) + "."
        )
    if len(gws) > 1:
        raise RuntimeError(
            "Several gateways (" + ", ".join(str(g.name) for g in gws)
            + "); pass 'gateway'."
        )
    return gws[0]


def _communication(dev):
    out = {"device": h._safe_name(dev)}
    try:
        guid = str(dev.get_gateway())
        out["gateway_guid"] = guid
        out["gateway"] = None
        for gw in _gateways():
            if str(gw.guid).lower() == guid.lower():
                out["gateway"] = str(gw.name)
    except Exception as exc:  # noqa: BLE001
        out["gateway_error"] = str(exc)[:200]
    try:
        out["address"] = str(dev.get_address())
    except Exception as exc:  # noqa: BLE001
        out["address_error"] = str(exc)[:200]
    try:
        out["simulation"] = bool(dev.get_simulation_mode())
    except Exception:
        out["simulation"] = None
    return out


@_registry.handler("device.communication")
def op_communication(args):
    """Where online.login will connect: gateway, address, simulation mode."""
    proj = h.resolve_project(args)
    dev = _resolve_device(proj, args)
    out = _communication(dev)
    out["gateways"] = [_gateway_summary(g) for g in _gateways()]
    if out.get("gateway_guid") and out.get("gateway") is None:
        out["note"] = ("The gateway stored in the project is not configured in "
                       "this CODESYS. Set one with device.set_communication.")
    return out


@_registry.handler("device.set_communication")
def op_set_communication(args):
    proj = h.resolve_project(args)
    dev = _resolve_device(proj, args)
    before = _communication(dev)
    address = args.get("address")
    ip = args.get("ip")
    did = False
    if address and ip:
        raise RuntimeError("device.set_communication: give 'address' or 'ip', not both.")
    if address or ip:
        gw = _resolve_gateway(args.get("gateway"))
        if address:
            dev.set_gateway_and_address(gw.guid, str(address))
        else:
            port = args.get("port")
            if port is None:
                dev.set_gateway_and_ip_address(gw, str(ip))
            else:
                from System import UInt16
                dev.set_gateway_and_ip_address(gw, str(ip), UInt16(int(port)))
        did = True
    elif args.get("gateway"):
        raise RuntimeError(
            "device.set_communication: 'gateway' needs an 'address' or an 'ip'.")
    if args.get("simulation") is not None:
        dev.set_simulation_mode(bool(args["simulation"]))
        did = True
    if not did:
        raise RuntimeError(
            "device.set_communication: provide 'address' or 'ip' (with an "
            "optional 'gateway'), and/or 'simulation'."
        )
    after = _communication(dev)
    return {"device": h._safe_name(dev), "before": before, "after": after,
            "changed": before != after}


@_registry.handler("device.scan_network")
def op_scan_network(args):
    """Ask a gateway which PLCs it can see. Touches no project."""
    gw = _resolve_gateway(args.get("gateway"))
    targets = []
    for t in gw.perform_network_scan():
        row = {}
        for a in dir(t):
            if a.startswith("_"):
                continue
            try:
                v = getattr(t, a)
            except Exception:
                continue
            if callable(v):
                continue
            row[a] = str(v)[:200]
        targets.append(row)
    return {"gateway": str(gw.name), "count": len(targets), "targets": targets}


@_registry.handler("device.add_gateway")
def op_add_gateway(args):
    """Register a gateway in CODESYS (a setting of the installation, not of
    the project). A fresh install has none, and without one no device
    address can be set."""
    name = args.get("name") or "Gateway-1"
    host = str(args.get("host") or "localhost")
    port = int(args.get("port") or 1217)
    for gw in _gateways():
        if str(gw.name) == name:
            return {"added": False, "existed": True, "gateway": _gateway_summary(gw)}
    online = h.online_obj()
    driver = None
    for d in online.gateway_drivers:
        if str(d.name) == "TCP/IP":
            driver = d
    if driver is None:
        raise RuntimeError("CODESYS has no TCP/IP gateway driver.")
    # Parameter ids as an existing TCP/IP gateway reports them:
    # 0 = host name or IP address, 1 = port.
    gw = online.gateways.add_new_gateway(name, {0: host, 1: port}, driver)
    return {"added": True, "gateway": _gateway_summary(gw)}


@_registry.handler("device.remove_gateway")
def op_remove_gateway(args):
    name = args.get("name")
    if not name:
        raise RuntimeError("device.remove_gateway: 'name' is required.")
    gw = _resolve_gateway(name)
    summary = _gateway_summary(gw)
    h.online_obj().gateways.remove_gateway(gw)
    return {"removed": True, "gateway": summary,
            "remaining": [str(g.name) for g in _gateways()]}


# ---------------------------------------------------------------------------
# Enable / disable, plug / unplug
# ---------------------------------------------------------------------------

def _choose_repo_device(args, op):
    """The repository device an op names, by name or by type/id/version."""
    type_, d_id, version = args.get("type"), args.get("id"), args.get("version")
    device_name = args.get("device_name")
    if type_ is not None and d_id is not None:
        matches = _resolve_repo_devices(type_=type_, id_=d_id, version=version)
        if not matches:
            raise RuntimeError("No repo device for type=%s id=%s version=%s"
                               % (type_, d_id, version))
    elif device_name:
        matches = _resolve_repo_devices(name=device_name, version=version)
        exact = [m for m in matches if m["name"].lower() == device_name.strip().lower()]
        matches = exact or matches
        if not matches:
            raise RuntimeError("No repo device matching name=%r" % device_name)
        names = sorted(set(m["name"] for m in matches))
        if len(names) > 1:
            raise RuntimeError(
                "%s: '%s' fits several devices: %s. Give the full name, or "
                "type and id." % (op, device_name, ", ".join(names[:10])))
    else:
        raise RuntimeError("%s: provide 'device_name' or ('type' and 'id')." % op)
    return matches[0] if version is not None else _pick_highest(matches)


def _device_arg(proj, args, op):
    path = args.get("target") or args.get("device")
    if not path:
        raise RuntimeError("%s: 'target' (the device's name or tree path) is required." % op)
    node = h.find_object(proj, path)
    if not _is_device_node(node):
        raise RuntimeError("%s: '%s' is not a device node." % (op, h._safe_name(node)))
    return node


def _refuse_online(proj, op):
    """Device structure cannot be changed while an application is online."""
    try:
        online = h.online_obj()
        for app in h.find_applications(proj):
            if online.create_online_application(app).is_logged_in:
                raise RuntimeError(
                    "%s: an application is logged in. Log out first; the device "
                    "tree cannot be changed while online." % op)
    except RuntimeError:
        raise
    except Exception:
        pass


@_registry.handler("device.set_enabled")
def op_set_enabled(args):
    """Enable or disable a device. A disabled device is left out of the
    next download, and so are the devices below it."""
    proj = h.resolve_project(args)
    node = _device_arg(proj, args, "device.set_enabled")
    if args.get("enabled") is None:
        raise RuntimeError("device.set_enabled: 'enabled' (true or false) is required.")
    want = bool(args.get("enabled"))
    before = bool(node.is_enabled())
    if before != want:
        _refuse_online(proj, "device.set_enabled")
        if want:
            node.enable()
        else:
            node.disable()
    return {"device": h.tree_path(node), "enabled": bool(node.is_enabled()),
            "was_enabled": before, "changed": before != bool(node.is_enabled())}


@_registry.handler("device.plug")
def op_plug(args):
    """Plug a device into an empty slot."""
    proj = h.resolve_project(args)
    slot = _device_arg(proj, args, "device.plug")
    name = args.get("name")
    if not name:
        raise RuntimeError("device.plug: 'name' (the plugged device's name) is required.")
    chosen = _choose_repo_device(args, "device.plug")
    _refuse_online(proj, "device.plug")
    slot.plug(name, int(chosen["type"]), str(chosen["id"]), str(chosen["version"]),
              args.get("module") or "")
    return {"plugged": True, "slot": h.tree_path(slot), "name": name,
            "device": {"name": chosen["name"], "type": chosen["type"],
                       "id": chosen["id"], "version": chosen["version"]}}


@_registry.handler("device.unplug")
def op_unplug(args):
    """Take the device out of a slot. The slot stays, empty."""
    proj = h.resolve_project(args)
    slot = _device_arg(proj, args, "device.unplug")
    _refuse_online(proj, "device.unplug")
    path = h.tree_path(slot)
    below = len(list(slot.get_children(True)))
    try:
        slot.unplug()
    except Exception as exc:
        if "not a slot" in str(exc).lower():
            raise RuntimeError(
                "device.unplug: %s is not a slot. A device that was added below "
                "a bus is removed with pou.delete." % path)
        raise
    return {"unplugged": True, "slot": path, "objects_below_removed": below}


# ---------------------------------------------------------------------------
# I/O channels and mapping
# ---------------------------------------------------------------------------

def _g(obj, attr, default=None):
    try:
        return getattr(obj, attr)
    except Exception:
        return default


def _io_channels(dev):
    """Every mappable I/O element of a device, as a list of dicts that keep
    the element under "_el". Paths are built from the visible names."""
    out = []

    def walk(el, path, cid, direction, parent_bits):
        name = str(_g(el, "visible_name", "?"))
        here = path + [name]
        bits = _g(el, "bit_size", None)
        mapping = None
        if _g(el, "is_mappable_io", False):
            mapping = _g(el, "io_mapping", None)
        if mapping is not None:
            variable = _g(mapping, "variable", None)
            auto = _g(mapping, "automatic_iec_address", None)
            out.append({
                "channel": "/".join(here),
                "connector_id": cid,
                "direction": direction,
                "bit_size": int(bits) if bits is not None else None,
                "address": str(_g(mapping, "manual_iec_address", "") or ""),
                "address_is_automatic": bool(auto) if auto is not None else None,
                "variable": str(variable) if variable else None,
                "creates_variable": bool(_g(mapping, "mapping_creates_variable", False))
                if variable else None,
                "is_bit_of_larger": bool(bits == 1 and parent_bits and parent_bits > 1),
                "_el": el, "_mapping": mapping,
            })
        if _g(el, "has_sub_elements", False):
            try:
                subs = list(el)
            except Exception:
                subs = []
            for sub in subs:
                walk(sub, here, cid, direction, bits)

    for cid, par in _iter_device_params(dev):
        direction = str(_g(par, "channel_type", "") or "")
        walk(par, [], cid, direction, None)
    for row in out:
        el = row["_el"]
        typ = ""
        par = _g(el, "parameter", None) or el
        if row["bit_size"] == 1:
            typ = "BIT"
        if not typ:
            typ = str(_g(el, "type_string", "") or _g(par, "type_string", "") or "")
        row["type"] = typ
    return out


def _public(row):
    return dict((k, v) for k, v in row.items() if not k.startswith("_"))


@_registry.handler("device.io_channels")
def op_io_channels(args):
    """List a device's I/O channels with their address, type and the
    variable mapped to each."""
    proj = h.resolve_project(args)
    dev = _device_arg(proj, args, "device.io_channels")
    rows = _io_channels(dev)
    total = len(rows)
    mapped = len([r for r in rows if r["variable"]])
    if not args.get("include_bits"):
        # The single bits of a word are channels too, sixteen per register.
        # Leave them out unless asked for or mapped.
        rows = [r for r in rows if not r["is_bit_of_larger"] or r["variable"]]
    if args.get("mapped_only"):
        rows = [r for r in rows if r["variable"]]
    flt = (args.get("filter") or "").strip().lower()
    if flt:
        rows = [r for r in rows if flt in r["channel"].lower()
                or flt in (r["variable"] or "").lower()]
    limit = min(int(args.get("limit") or 200), 2000)
    return {"device": h.tree_path(dev), "channels_total": total, "mapped": mapped,
            "listed": min(len(rows), limit), "truncated": len(rows) > limit,
            "bits_hidden": not args.get("include_bits"),
            "channels": [_public(r) for r in rows[:limit]]}


_IO_VAR_RE = None


def _check_io_variable(proj, variable):
    """Why `variable` cannot be mapped, or None. An unqualified name makes a
    new variable; a qualified one has to exist, which CODESYS itself only
    finds out at the next build."""
    import re
    if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*(\[[^\]]+\])?(\.[A-Za-z_][A-Za-z0-9_]*(\[[^\]]+\])?)*$",
                    variable):
        return "'%s' is not a variable name" % variable
    parts = [re.sub(r"\[.*$", "", p) for p in variable.split(".")]
    if len(parts) == 1 or len(parts) > 3:
        return None          # a new variable, or too deep to check from text
    everything = h.walk_textual(proj)

    def called(n):
        return [o for p, o in everything if h._safe_name(o).lower() == n.lower()]

    owner, name = parts[-2], parts[-1]
    owners = called(owner)
    if len(parts) == 3:
        if owners:
            # Application.Object.variable: the object has to be in that
            # application, not just somewhere in the project.
            # An object outside every application (the POUs view) is seen
            # from each of them, so it counts for any application there is.
            apps = [h._safe_name(a).lower() for a in h.find_applications(proj)]

            def reached(o):
                above = [s.lower() for s in h.tree_path(o).split("/")[:-1]]
                if parts[0].lower() in above:
                    return True
                return parts[0].lower() in apps and not [s for s in above if s in apps]
            inside = [o for o in owners if reached(o)]
            if not inside:
                return ("'%s' has no '%s' (needed for '%s'). '%s' is at %s"
                        % (parts[0], owner, variable, owner,
                           ", ".join(h.tree_path(o) for o in owners)))
            owners = inside
        else:
            # Object.instance.member: the instance has to be declared in
            # the object. Its members are the build's to check.
            owner, name = parts[0], parts[1]
            owners = called(owner)
    if not owners:
        return "'%s' was not found in the project (needed for '%s')" % (owner, variable)
    for o in owners:
        text_obj = _g(o, "textual_declaration", None)
        if text_obj is None:
            continue
        declared = [v["name"].lower() for v in
                    h.parse_var_declarations(h.get_text_object_content(text_obj))]
        if name.lower() in declared:
            return None
    return "'%s' is not declared in '%s'" % (name, owner)


def _find_channel(rows, wanted):
    low = wanted.strip().lower().replace("\\", "/")
    exact = [r for r in rows if r["channel"].lower() == low]
    if len(exact) == 1:
        return exact[0], None
    tail = [r for r in rows if r["channel"].lower().endswith("/" + low)] if not exact else exact
    if len(tail) == 1:
        return tail[0], None
    by_addr = [r for r in rows if r["address"].lower() == low]
    if len(by_addr) == 1:
        return by_addr[0], None
    if not tail and not by_addr:
        return None, "channel '%s' was not found" % wanted
    return None, "channel '%s' fits %d channels; give its full path" % (
        wanted, len(tail) or len(by_addr))


@_registry.handler("device.map_io")
def op_map_io(args):
    """Map variables to I/O channels, or clear mappings. Every entry is
    checked first: if one is rejected, nothing is changed."""
    proj = h.resolve_project(args)
    dev = _device_arg(proj, args, "device.map_io")
    entries = args.get("mappings")
    if not isinstance(entries, list) or not entries:
        raise RuntimeError(
            "device.map_io: 'mappings' is required: a list of "
            "{channel, variable}. An empty variable clears the mapping.")
    rows = _io_channels(dev)
    plan, problems, seen = [], [], {}
    for entry in entries:
        channel = str((entry or {}).get("channel") or "")
        variable = (entry or {}).get("variable")
        variable = str(variable).strip() if variable else ""
        if not channel:
            problems.append("an entry has no 'channel'")
            continue
        row, why = _find_channel(rows, channel)
        if row is None:
            problems.append(why)
            continue
        if row["channel"] in seen:
            problems.append("channel '%s' is named twice" % row["channel"])
            continue
        seen[row["channel"]] = True
        if variable:
            why = _check_io_variable(proj, variable)
            if why:
                problems.append("%s: %s" % (row["channel"], why))
                continue
        plan.append((row, variable))
    if problems:
        raise RuntimeError("device.map_io: nothing was changed. " + "; ".join(problems))

    result = [{"channel": row["channel"], "address": row["address"],
               "variable": variable or None, "previous": row["variable"]}
              for row, variable in plan]
    if args.get("dry_run"):
        return {"device": h.tree_path(dev), "dry_run": True, "changed_nothing": True,
                "mappings": result}
    done = []
    rejected = None
    try:
        for row, variable in plan:
            rejected = row["channel"]
            row["_mapping"].variable = variable
            done.append(row)
    except Exception as exc:
        stuck = []
        for earlier in done:
            try:
                earlier["_mapping"].variable = earlier["variable"] or ""
            except Exception:
                stuck.append(earlier["channel"])
                continue
            now = _g(earlier["_mapping"], "variable", None)
            if (str(now) if now else "") != (earlier["variable"] or ""):
                stuck.append(earlier["channel"])
        if stuck:
            raise RuntimeError(
                "device.map_io: CODESYS rejected the mapping of '%s': %s. The "
                "mappings made before it could not all be put back. These "
                "channels still carry the new mapping: %s. Check them with "
                "device.io_channels." % (rejected, exc, ", ".join(stuck)))
        raise RuntimeError("device.map_io: nothing was changed. CODESYS rejected "
                           "the mapping of '%s': %s" % (rejected, exc))
    for item, (row, variable) in zip(result, plan):
        now = _g(row["_mapping"], "variable", None)
        item["variable"] = str(now) if now else None
        item["creates_variable"] = bool(_g(row["_mapping"], "mapping_creates_variable", False)) \
            if now else None
    return {"device": h.tree_path(dev), "changed": len(result), "mappings": result}


@_registry.handler("device.io_export_csv")
def op_io_export_csv(args):
    proj = h.resolve_project(args)
    dev = _device_arg(proj, args, "device.io_export_csv")
    path = args.get("path")
    if not path:
        raise RuntimeError("device.io_export_csv: 'path' is required.")
    if os.path.exists(path) and not args.get("overwrite"):
        raise RuntimeError("device.io_export_csv: %s exists. Pass overwrite=true." % path)
    dev.export_io_mappings_as_csv(path)
    return {"device": h.tree_path(dev), "path": path,
            "bytes": os.path.getsize(path) if os.path.exists(path) else 0}


@_registry.handler("device.io_import_csv")
def op_io_import_csv(args):
    proj = h.resolve_project(args)
    dev = _device_arg(proj, args, "device.io_import_csv")
    path = args.get("path")
    if not path or not os.path.isfile(path):
        raise RuntimeError("device.io_import_csv: file not found: %s" % path)
    before = len([r for r in _io_channels(dev) if r["variable"]])
    dev.import_io_mappings_from_csv(path)
    after = len([r for r in _io_channels(dev) if r["variable"]])
    return {"device": h.tree_path(dev), "path": path,
            "mapped_before": before, "mapped_after": after}


# ---------------------------------------------------------------------------
# Device descriptions in the repository
# ---------------------------------------------------------------------------

def _repo_keys():
    keys = {}
    for d in h._g("device_repository").get_all_devices():
        did = _g(d, "device_id", None)
        if did is None:
            continue
        key = (int(_g(did, "type", -1)), str(_g(did, "id", "")), str(_g(did, "version", "")))
        info = _g(d, "device_info", None)
        keys[key] = str(_g(info, "name", "")) if info is not None else ""
    return keys


def _repo_source(args):
    sources = list(h._g("device_repository").sources)
    wanted = args.get("repository")
    if wanted:
        for s in sources:
            if str(s.name).lower() == str(wanted).lower():
                return s
        raise RuntimeError("No device repository named '%s'. There are: %s"
                           % (wanted, ", ".join(str(s.name) for s in sources)))
    if not sources:
        raise RuntimeError("CODESYS has no device repository configured.")
    return sources[0]


@_registry.handler("device.install_description")
def op_install_description(args):
    """Install device description files into the device repository."""
    files = args.get("files") or ([args["path"]] if args.get("path") else [])
    if not files:
        raise RuntimeError("device.install_description: 'files' is required.")
    if len(files) > 20:
        raise RuntimeError("device.install_description: at most 20 files per call.")
    missing = [f for f in files if not os.path.isfile(f)]
    if missing:
        raise RuntimeError("device.install_description: nothing was installed. "
                           "Not found: " + ", ".join(missing))
    repo = h._g("device_repository")
    source = _repo_source(args)
    before = _repo_keys()
    installed, failed = [], []
    for f in files:
        try:
            repo.import_device(f, source)
            installed.append(f)
        except Exception as exc:
            failed.append({"file": f, "error": str(exc)[:300]})
    after = _repo_keys()
    new = [{"name": after[k], "type": k[0], "id": k[1], "version": k[2]}
           for k in sorted(after) if k not in before]
    return {"repository": str(source.name), "files_installed": installed,
            "failed": failed, "new_devices": new,
            "note": None if new or not installed else
            "No new device appeared: the same versions were already installed "
            "and have been overwritten."}


@_registry.handler("device.uninstall_description")
def op_uninstall_description(args):
    """Remove one device description from the repository. This affects
    every project that uses the device."""
    type_, d_id, version = args.get("type"), args.get("id"), args.get("version")
    if type_ is None or not d_id or not version:
        raise RuntimeError(
            "device.uninstall_description: 'type', 'id' and 'version' are all "
            "required, exactly as device.list_installed gives them.")
    matches = _resolve_repo_devices(type_=type_, id_=d_id, version=version)
    if not matches:
        raise RuntimeError("device.uninstall_description: no device type=%s id=%s "
                           "version=%s is installed." % (type_, d_id, version))
    chosen = matches[0]
    used = []
    try:
        for path, node, ident in _walk_device_nodes(h.primary_project()):
            if ident and int(ident.get("type", -1)) == int(type_) and str(ident.get("id")) == str(d_id) \
                    and str(ident.get("version")) == str(version):
                used.append(path)
    except Exception:
        pass
    if used and not args.get("even_if_used"):
        raise RuntimeError(
            "device.uninstall_description: the open project uses this device (%s). "
            "Nothing was removed. Pass even_if_used=true to remove it anyway."
            % ", ".join(used[:5]))
    source = _repo_source(args)
    h._g("device_repository").remove_device(chosen["device_id_obj"], source)
    still = _resolve_repo_devices(type_=type_, id_=d_id, version=version)
    return {"removed": not still, "repository": str(source.name),
            "device": {"name": chosen["name"], "type": chosen["type"],
                       "id": chosen["id"], "version": chosen["version"]},
            "used_in_open_project": used}

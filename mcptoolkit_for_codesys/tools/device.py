"""Device Repository MCP tools.

Discovery and metadata for devices installed in the system device
repository. Direct programmatic addition is NOT exposed (the SP22
script API has no `add_device` method on any tree node); for adding
devices use `project.import_xml` with a pre-baked PLCopenXML snippet,
or install missing device packages via `system.install_package`.
"""
from __future__ import annotations

from typing import Any

from . import REGISTRY, ToolContext, ToolSpec, format_result


async def _call(ctx: ToolContext, op: str, args: dict[str, Any], timeout: float) -> str:
    return format_result(await ctx.ipc.call(op, args, timeout_s=timeout))


REGISTRY.register(ToolSpec(
    name="codesys.device.list_installed",
    description=(
        "Enumerate devices in the system device repository (typically 3000+ "
        "entries on a base SP22 install — Modbus masters/slaves, EtherNet/"
        "IP scanners/adapters, EtherCAT slaves, PROFINET devices, Soft PLCs, "
        "etc.). Filter by `name`/`vendor`/`description` (case-insensitive "
        "substrings), `family`, or `category` (integer id from "
        "`device.categories`). Pass `keywords` as a list to require ALL "
        "to match across name+vendor+description. Each result includes the "
        "DeviceID (type/id/version) you need to build a PLCopenXML import."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Substring match on device_info.name."},
            "vendor": {"type": "string", "description": "Substring match on vendor."},
            "description": {"type": "string", "description": "Substring match on description."},
            "family": {"type": "string", "description": "Substring match against families."},
            "category": {
                "type": "integer",
                "description": "Exact category id; see `device.categories`.",
            },
            "keywords": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "All must match against name+vendor+description "
                    "combined (case-insensitive)."
                ),
            },
            "limit": {
                "type": "integer",
                "default": 50,
                "minimum": 1,
                "maximum": 500,
            },
            "resolve_categories": {
                "type": "boolean",
                "default": True,
                "description": (
                    "Include resolved category info ({id, name, description}) "
                    "in each result. Set False for a leaner payload."
                ),
            },
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "device.list_installed", args, 30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.device.categories",
    description=(
        "List device categories visible in the repository. The repo "
        "doesn't expose a direct enumeration, so the watcher walks the "
        "device list, gathers unique category ids, and resolves each "
        "through `get_device_category`. Use the returned ids with "
        "`device.list_installed { category: <id> }`."
    ),
    input_schema={"type": "object", "properties": {}, "additionalProperties": False},
    handler=lambda ctx, args: _call(ctx, "device.categories", args, 30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.device.tree",
    description=(
        "List every device node in the open project with its current "
        "DeviceId (type/id/version) and tree path. This is the starting "
        "point for `device.update` (what's plugged where, at which version) "
        "and for choosing a `parent` for `device.add`. Many projects' build "
        "errors trace to an old device version dragging in an uninstalled "
        "library — this surfaces those versions."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "project_path": {
                "type": "string",
                "description": "Target an already-open project by path; default primary.",
            },
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "device.tree", args, 30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.device.add",
    description=(
        "Add a device to the project tree. Resolve the device either by "
        "`device_name` (substring; highest installed version is chosen unless "
        "`version` is given) or by an explicit `type`+`id`(+`version`) DeviceId "
        "triple from `device.list_installed`. `name` is the new node's instance "
        "name. `parent` is the tree path to add under (default: the single root "
        "PLC node). NOTE: fieldbus devices (e.g. an EtherNet/IP scanner) must be "
        "added under a compatible bus/adapter node, not directly under the PLC — "
        "check `device.tree` for the structure and pass `parent` accordingly."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "name": {"type": "string", "description": "Instance name for the new node."},
            "device_name": {
                "type": "string",
                "description": "Repo device name (substring) to resolve the DeviceId.",
            },
            "type": {"type": "integer", "description": "Explicit DeviceId type."},
            "id": {"type": "string", "description": "Explicit DeviceId id (e.g. '0000 100B')."},
            "version": {"type": "string", "description": "Specific version; default highest."},
            "parent": {
                "type": "string",
                "description": (
                    "Tree path of the node to add under; default the root PLC. "
                    "Use '/' (or 'root'/'project') to add a top-level PLC at the "
                    "project root."
                ),
            },
            "module": {"type": "string", "description": "Optional module string (default '')."},
            "project_path": {"type": "string"},
        },
        "required": ["name"],
        "additionalProperties": False,
    },
    # Device add/reconfig triggers a library reload and can take well over a
    # minute on the first add; give it room before declaring a timeout.
    handler=lambda ctx, args: _call(ctx, "device.add", args, 180.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.device.parameters",
    description=(
        "List a device's parameters across its connectors — both configuration "
        "parameters (IPAddress, SubnetMask, DeviceName, comms settings) and I/O "
        "channels (`is_mappable_io: true`, with `channel_type` and whether "
        "they're `mapped`). Filter by `name` (substring) or `mappable_only`. "
        "Use this to read current device config and to discover I/O channels "
        "before binding them. `target` is the device tree path (default the "
        "root PLC)."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "target": {"type": "string", "description": "Device tree path; default root PLC."},
            "name": {"type": "string", "description": "Substring filter on parameter name."},
            "mappable_only": {"type": "boolean", "default": False},
            "limit": {"type": "integer", "default": 200, "minimum": 1, "maximum": 1000},
            "project_path": {"type": "string"},
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "device.parameters", args, 60.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.device.set_parameter",
    description=(
        "Set a device parameter's value by name — e.g. configure a fieldbus "
        "adapter's `IPAddress` to `\"[192, 168, 0, 10]\"`, `DeviceName` to "
        "`\"'plc1'\"`, or `WebServer` to `\"true\"`. The `value` is the "
        "parameter's textual representation; call `device.parameters` first to "
        "see the exact current format. `target` is the device tree path "
        "(default the root PLC); `connector` disambiguates if the same name "
        "appears on multiple connectors. Returns before/after."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "target": {"type": "string", "description": "Device tree path; default root PLC."},
            "name": {"type": "string", "description": "Parameter name (exact)."},
            "value": {"type": "string", "description": "New value, in the parameter's textual format."},
            "connector": {"type": "string", "description": "Connector id, if name is ambiguous."},
            "project_path": {"type": "string"},
        },
        "required": ["name", "value"],
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "device.set_parameter", args, 60.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.device.update",
    description=(
        "Change a device node's version (or swap its type/id). The fix for "
        "device-descriptor library pins: an old device version (e.g. PLCWinNT "
        "3.1.3.0) references an old library (IoStandard 3.1.3.1) that may not be "
        "installed, breaking the build. Updating the device to a newer installed "
        "version re-points it at current libraries. `target` is the device tree "
        "path (default: the single root PLC); `version` defaults to the highest "
        "installed for the same type+id. Pair with `device.tree` to find targets "
        "and `build.build` to confirm the fix."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "target": {
                "type": "string",
                "description": "Tree path of the device node; default the root PLC.",
            },
            "version": {
                "type": "string",
                "description": "Desired version; default highest installed for type+id.",
            },
            "type": {"type": "integer", "description": "Optional — swap to a different device type."},
            "id": {"type": "string", "description": "Optional — swap to a different device id."},
            "module": {"type": "string", "description": "Optional module string (default '')."},
            "project_path": {"type": "string"},
        },
        "additionalProperties": False,
    },
    # Updating a device version reconfigures its whole subtree + reloads
    # libraries — this is slow (observed >60s on PLCWinNT). Allow 180s.
    handler=lambda ctx, args: _call(ctx, "device.update", args, 180.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.device.communication",
    description=(
        "Show where `online.login` will connect for a PLC device: the "
        "`gateway`, the device `address`, and whether `simulation` mode is "
        "on. Also lists the gateways configured in CODESYS. Read this when a "
        "login fails to find the target."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "target": {"type": "string", "description": "Device tree path; default the root PLC."},
            "project_path": {"type": "string"},
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "device.communication", args, 30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.device.set_communication",
    description=(
        "Set the communication path of a PLC device, so `online.login` needs "
        "no manual step in the IDE. Give the device `address` as CODESYS "
        "shows it (e.g. `0301.A05B`), or its `ip`; `gateway` names the "
        "gateway (default the only one). `simulation: true` runs the "
        "application inside CODESYS with no PLC at all, which is the safe way "
        "to try `online.*` tools; set it back to false before going to real "
        "hardware. Returns the settings before and after. The path is stored "
        "in the project: save to keep it."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "target": {"type": "string", "description": "Device tree path; default the root PLC."},
            "gateway": {"type": "string", "description": "Gateway name; default the only one."},
            "address": {"type": "string", "description": "Device address, e.g. '0301.A05B'."},
            "ip": {"type": "string", "description": "IP address or host name of the PLC."},
            "port": {"type": "integer", "description": "Port for `ip`; default the CODESYS default."},
            "simulation": {"type": "boolean", "description": "Turn simulation mode on or off."},
            "project_path": {"type": "string"},
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "device.set_communication", args, 60.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.device.scan_network",
    description=(
        "Ask a gateway which PLCs it can reach on the network, to find the "
        "`address` for `device.set_communication`. Changes nothing. An empty "
        "list means no PLC answered (is the runtime started?)."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "gateway": {"type": "string", "description": "Gateway name; default the only one."},
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "device.scan_network", args, 120.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.device.add_gateway",
    description=(
        "Register a gateway in CODESYS so a device address can be set. A "
        "fresh installation has none. Defaults to the local gateway service: "
        "`name` Gateway-1, `host` localhost, `port` 1217. Does nothing if a "
        "gateway of that name exists. This is a setting of the CODESYS "
        "installation, not of the project."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "name": {"type": "string", "default": "Gateway-1"},
            "host": {"type": "string", "default": "localhost"},
            "port": {"type": "integer", "default": 1217},
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "device.add_gateway", args, 60.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.device.remove_gateway",
    description=(
        "Remove a gateway from the CODESYS installation by `name`. Projects "
        "whose device points at it will need another gateway to log in."
    ),
    input_schema={
        "type": "object",
        "properties": {"name": {"type": "string"}},
        "required": ["name"],
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "device.remove_gateway", args, 60.0),
))


_DEVICE_TARGET = {
    "target": {
        "type": "string",
        "description": "The device: its name or tree path (see `device.tree`).",
    },
    "project_path": {"type": "string"},
}
_DEVICE_CHOICE = {
    "device_name": {"type": "string", "description": "Repository device name."},
    "type": {"type": "integer"},
    "id": {"type": "string"},
    "version": {"type": "string", "description": "Default: the newest installed."},
    "module": {"type": "string"},
}


REGISTRY.register(ToolSpec(
    name="codesys.device.set_enabled",
    description=(
        "Enable or disable a device, module or plugged slot in the project. A "
        "disabled device is left out of the next download, and so is "
        "everything below it. Not possible while an application is logged in."
    ),
    input_schema={
        "type": "object",
        "required": ["target", "enabled"],
        "properties": {"enabled": {"type": "boolean"}, **_DEVICE_TARGET},
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "device.set_enabled", args, 30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.device.plug",
    description=(
        "Plug a device into an empty slot of a modular device (`target` is "
        "the slot). Name the device as in `device.add`: by `device_name`, or "
        "by `type` and `id` from `device.list_installed`. For a device that "
        "is added below a bus rather than plugged into a slot, use `device.add`."
    ),
    input_schema={
        "type": "object",
        "required": ["target", "name"],
        "properties": {
            "name": {"type": "string", "description": "Name for the plugged device."},
            **_DEVICE_CHOICE, **_DEVICE_TARGET,
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "device.plug", args, 60.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.device.unplug",
    description=(
        "Take the device out of a slot (`target` is the slot). The device, "
        "everything below it and its I/O mappings are removed from the "
        "project; the empty slot stays."
    ),
    input_schema={
        "type": "object",
        "required": ["target"],
        "properties": dict(_DEVICE_TARGET),
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "device.unplug", args, 30.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.device.io_channels",
    description=(
        "List the I/O channels of a device: each channel's path, direction, "
        "data type, IEC address and the variable mapped to it. The single "
        "bits of a word are left out unless `include_bits` is true or the "
        "bit is mapped. `filter` is a substring of the channel path or the "
        "variable; `mapped_only` lists only channels that have a variable."
    ),
    input_schema={
        "type": "object",
        "required": ["target"],
        "properties": {
            "include_bits": {"type": "boolean", "default": False},
            "mapped_only": {"type": "boolean", "default": False},
            "filter": {"type": "string"},
            "limit": {"type": "integer", "default": 200, "minimum": 1, "maximum": 2000},
            **_DEVICE_TARGET,
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "device.io_channels", args, 60.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.device.map_io",
    description=(
        "Map variables to I/O channels of a device, or clear mappings. "
        "`mappings` is a list of `{channel, variable}`: `channel` is the "
        "channel's path from `device.io_channels` (its last part or its IEC "
        "address also works when unique); `variable` is either an existing "
        "variable written with its path (`Application.GVL_IO.xStart`, "
        "`Application.PLC_PRG.wValue`) or a plain new name, which makes "
        "CODESYS create a variable at that channel. An empty `variable` "
        "clears the mapping. Every entry is checked first, including that a "
        "qualified variable is declared: if one entry is rejected, nothing "
        "is changed. A previous mapping of the channel is replaced and "
        "reported. `dry_run: true` checks and changes nothing. The mapping "
        "reaches the controller with the next download."
    ),
    input_schema={
        "type": "object",
        "required": ["target", "mappings"],
        "properties": {
            "mappings": {
                "type": "array", "minItems": 1,
                "items": {
                    "type": "object",
                    "required": ["channel"],
                    "properties": {
                        "channel": {"type": "string"},
                        "variable": {"type": "string"},
                    },
                    "additionalProperties": False,
                },
            },
            "dry_run": {"type": "boolean", "default": False},
            **_DEVICE_TARGET,
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "device.map_io", args, 60.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.device.io_export_csv",
    description=(
        "Export a device's I/O mapping to a CSV file, in the format of the "
        "device editor's own export. Edit it and bring it back with "
        "`device.io_import_csv`."
    ),
    input_schema={
        "type": "object",
        "required": ["target", "path"],
        "properties": {
            "path": {"type": "string", "description": "Absolute path of the .csv file."},
            "overwrite": {"type": "boolean", "default": False},
            **_DEVICE_TARGET,
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "device.io_export_csv", args, 60.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.device.io_import_csv",
    description=(
        "Import a device's I/O mapping from a CSV file written by "
        "`device.io_export_csv` or the device editor. Mappings in the file "
        "replace the device's current ones."
    ),
    input_schema={
        "type": "object",
        "required": ["target", "path"],
        "properties": {
            "path": {"type": "string"},
            **_DEVICE_TARGET,
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "device.io_import_csv", args, 60.0),
))


REGISTRY.register(ToolSpec(
    name="codesys.device.install_description",
    description=(
        "Install device description files into the device repository "
        "(devdesc.xml, EtherCAT ESI, CANopen EDS, PROFINET GSDML, IO-Link "
        "IODD, ...), at most 20 per call. Returns the devices that became "
        "available. A description of the same version that is already "
        "installed is overwritten. The repository is shared by all projects."
    ),
    input_schema={
        "type": "object",
        "required": ["files"],
        "properties": {
            "files": {"type": "array", "items": {"type": "string"},
                      "minItems": 1, "maxItems": 20,
                      "description": "Absolute paths of the description files."},
            "repository": {"type": "string",
                           "description": "Repository name; default: the first (System Repository)."},
        },
        "additionalProperties": False,
    },
    handler=lambda ctx, args: _call(ctx, "device.install_description", args, 300.0),
))


async def _uninstall_description(ctx: ToolContext, args: dict[str, Any]) -> str:
    args = dict(args or {})
    if not bool(args.pop("confirm", False)):
        from . import error_envelope
        return error_envelope(
            "ConfirmationRequired",
            "This removes the device description from the repository for "
            "every project on this computer, and cannot be undone without the "
            "description file. Ask the user first, then re-call with "
            "confirm: true.",
            requires="confirm: true",
        )
    return await _call(ctx, "device.uninstall_description", args, 120.0)


REGISTRY.register(ToolSpec(
    name="codesys.device.uninstall_description",
    description=(
        "Remove one device description from the device repository. Requires "
        "`confirm: true`; ask the user first. It affects every project on "
        "this computer that uses the device, and cannot be undone without "
        "the description file. Name the device exactly, with `type`, `id` "
        "and `version` from `device.list_installed`. Refused if the open "
        "project uses the device, unless `even_if_used` is true."
    ),
    input_schema={
        "type": "object",
        "required": ["type", "id", "version"],
        "properties": {
            "type": {"type": "integer"},
            "id": {"type": "string"},
            "version": {"type": "string"},
            "even_if_used": {"type": "boolean", "default": False},
            "repository": {"type": "string"},
            "confirm": {"type": "boolean"},
        },
        "additionalProperties": False,
    },
    handler=_uninstall_description,
))

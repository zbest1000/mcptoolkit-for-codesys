"""
MCP tool registry.

Each tool module declares one or more `ToolSpec`s and self-registers in
`REGISTRY`. The registry is what `server.py` enumerates for `list_tools()`
and dispatches via `call_tool()`.

A tool's `handler` does ONE thing: call into the watcher via `ctx.ipc.call(op, args)`
and format the result as a human-readable string. The Pydantic/JSON-schema
validation of `arguments` happens in the MCP framework before the handler runs.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from mcp.types import Tool, ToolAnnotations

from ..ipc import IpcClient
from ..watcher_manager import CodesysInstall, WatcherManager


@dataclass
class ToolContext:
    ipc: IpcClient
    install: CodesysInstall
    manager: WatcherManager
    # The server's review core (review.Review). None in tests that do not
    # need it: the review tools then make one on the same workdir.
    review: Any = None
    # The server's file rules (file_access.FileAccess), for a file a tool
    # writes that no argument names. None in tests: nothing is refused.
    file_access: Any = None


ToolHandler = Callable[[ToolContext, dict[str, Any]], Awaitable[str]]


# --- Tool risk classification (single source of truth) -----------------------
# MCP tool annotations are advisory hints a client surfaces to the user and the
# model — badge read-only tools, flag/confirm destructive ones. We classify
# centrally by name (not per-ToolSpec across 10 modules) so the entire risk
# picture is reviewable in one place; the test suite guards these sets against
# typos and against drift as tools are added/renamed.

# A pause (pause.py) refuses every tool that is NOT in _READ_ONLY. A new tool
# is therefore held during a pause until it is listed here, and listing a
# tool here that changes anything would let it through a pause.
#
# Tools that only QUERY state — no change to project, IDE, or device. Note a
# tool that writes a file to disk (e.g. *.export_xml, *.save_archive) is NOT
# read-only: it modifies the filesystem.
_READ_ONLY = {
    "codesys.ping", "codesys.info", "codesys.diagnose", "codesys.health",
    "codesys.project.info", "codesys.project.tree", "codesys.project.list_open",
    "codesys.project.diff",
    "codesys.build.messages",
    "codesys.pou.find", "codesys.pou.get_text", "codesys.pou.list_variables",
    "codesys.online.read", "codesys.online.state", "codesys.online.snapshot",
    "codesys.online.forced", "codesys.online.watch",
    "codesys.project.find_references",
    "codesys.library.list_installed", "codesys.library.list_project",
    "codesys.library.find_on_disk", "codesys.library.repositories",
    "codesys.library.diagnose",
    "codesys.device.list_installed", "codesys.device.categories",
    "codesys.device.tree", "codesys.device.parameters",
    "codesys.device.communication", "codesys.device.scan_network",
    "codesys.symbol.list", "codesys.symbol.exported",
    "codesys.task.list",
    "codesys.system.list_installations",
    "codesys.project.search", "codesys.project.find_objects",
    "codesys.device.io_channels",
    "codesys.library.contents", "codesys.library.search",
    "codesys.library.declaration", "codesys.library.signature",
    "codesys.project.selection",
    "codesys.online.breakpoints", "codesys.online.where",
    "codesys.online.device_log",
    "codesys.project.changes",
    "codesys.visu.info", "codesys.visu.list", "codesys.visu.elements",
    "codesys.visu.element_properties", "codesys.visu.settings",
    "codesys.visu.page",
    "codesys.textlist.list", "codesys.textlist.read", "codesys.imagepool.read",
    "codesys.alarm.read", "codesys.trend.read", "codesys.pou.read_diagram",
    # Reads a visualization or judges a description; changes nothing.
    # codesys.hmi.symbols is not here: with `path` it writes a file.
    "codesys.hmi.check",
    # codesys.hmi.build is not here: it changes the project.
    "codesys.hmi.template", "codesys.hmi.scaffold", "codesys.hmi.adopt",
    # The assistant may look at the review; deciding is the user's.
    "codesys.review.changes", "codesys.review.status",
    # codesys.bridge.set_mode is not here: a pause holds it.
    "codesys.bridge.get_mode",
}

# Irreversible or physically-actuating tools. Mirrors online.py's confirm-gated
# set (start/reset/write/force — equipment may move / state may be cleared) plus
# recursive tree deletion. Keep in sync when adding a high-impact op.
_DESTRUCTIVE = {
    "codesys.visu.remove_elements", "codesys.imagepool.remove_image",
    "codesys.online.start", "codesys.online.reset",
    "codesys.online.write", "codesys.online.force",
    "codesys.pou.delete", "codesys.task.delete",
    "codesys.device.remove_gateway",
    # Login can download: it replaces the program on the controller and, when
    # asked to, removes the other applications there.
    "codesys.online.login",
    # These change what live equipment does.
    "codesys.online.stop", "codesys.online.unforce_all",
    # These can delete or replace files and project content.
    "codesys.project.mirror_export", "codesys.project.create",
    "codesys.project.create_standard", "codesys.project.close",
    "codesys.library.remove", "codesys.library.install_missing",
    # Replaces whole pages, the text of the helper program, alarms and the
    # start page.
    "codesys.hmi.build",
    # Restarts the IDE.
    "codesys.build.force_recompile",
    # Runs the machine for a cycle.
    "codesys.online.single_cycle",
    # Halt the machine, or run code on it.
    "codesys.online.set_breakpoint", "codesys.online.step",
    # Remove devices, mappings or repository content.
    "codesys.device.unplug", "codesys.device.uninstall_description",
    "codesys.device.io_import_csv",
    # A batch can hold any of the tools above. A client that shows only the
    # outer call has to be told the most it can do.
    "codesys.batch",
}

# Tools that reach an EXTERNAL entity: the live PLC (all online.*) or remote
# library repositories (the online-fetch resolvers). Everything else operates on
# the local IDE/project/filesystem and is closed-world.
_OPEN_WORLD = {
    "codesys.online.login", "codesys.online.logout", "codesys.online.read",
    "codesys.online.write", "codesys.online.force", "codesys.online.forced",
    "codesys.online.unforce_all", "codesys.online.start", "codesys.online.stop",
    "codesys.online.reset", "codesys.online.state", "codesys.online.snapshot",
    "codesys.online.create_boot", "codesys.online.source_download",
    "codesys.online.set_credentials", "codesys.online.watch",
    "codesys.online.single_cycle",
    "codesys.online.set_breakpoint", "codesys.online.clear_breakpoint",
    "codesys.online.breakpoints", "codesys.online.where",
    "codesys.online.step", "codesys.online.device_log",
    "codesys.online.test",
    "codesys.device.scan_network",
    "codesys.library.install_missing", "codesys.library.resolve_missing",
    # A batch can hold calls that reach the controller.
    "codesys.batch",
}


def annotations_for(name: str) -> ToolAnnotations:
    """Derive MCP tool annotations from a tool's name — see the sets above."""
    read_only = name in _READ_ONLY
    return ToolAnnotations(
        readOnlyHint=read_only,
        # destructiveHint is only meaningful when the tool is NOT read-only.
        # Leave it unset for read-only tools; otherwise set it explicitly so the
        # safe-mutating majority is marked non-destructive (the spec default is
        # True, which would wrongly flag every editing tool).
        destructiveHint=None if read_only else (name in _DESTRUCTIVE),
        openWorldHint=name in _OPEN_WORLD,
    )


def wire_name(name: str) -> str:
    """The name this tool is advertised and called by over MCP.

    The Anthropic Messages API validates tool names against
    `^[a-zA-Z0-9_-]{1,64}$`, which excludes the dot. A client that forwards
    MCP tool names straight through -- claude.ai's remote connector, for one
    -- gets the whole request rejected before any tool is called, so the
    server is unusable there (issue #2).

    Dots become underscores. The longest name is well inside 64 characters,
    and `_normalized_collisions()` keeps the mapping injective.
    """
    return name.replace(".", "_")


@dataclass
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: ToolHandler
    # False for a tool that answers from the host alone. The server then does
    # not start CODESYS for it, and does not restart a hung one first: a tool
    # that reports on a hang must not remove the hang before it looks.
    needs_watcher: bool = True
    # False for a tool that works without a resolved CODESYS install, so it
    # still answers when the configuration is what is broken.
    needs_install: bool = True

    def to_mcp_tool(self) -> Tool:
        return Tool(
            name=wire_name(self.name),
            description=self.description,
            inputSchema=self.input_schema,
            annotations=annotations_for(self.name),
        )


class _Registry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        key = wire_name(spec.name)
        existing = self._tools.get(key)
        if existing is not None:
            # Either a true duplicate, or two dotted names that collapse onto
            # the same wire name. The second would silently shadow a tool, so
            # it is a hard error either way.
            raise ValueError(
                f"Tool already registered: {spec.name}"
                if existing.name == spec.name
                else f"Tool name collides on the wire: {spec.name} and "
                     f"{existing.name} both normalize to {key}"
            )
        self._tools[key] = spec

    def get(self, name: str) -> ToolSpec | None:
        """Look a tool up by wire name, or by its dotted internal name.

        Accepting both keeps older clients -- and every existing test and
        doc that spells tools `codesys.project.open` -- working unchanged.
        """
        return self._tools.get(wire_name(name))

    def specs(self) -> list[ToolSpec]:
        return list(self._tools.values())


REGISTRY = _Registry()


def format_result(result: Any) -> str:
    """Render a watcher Result (or other payload) as a compact, LLM-friendly string.

    When the Result is an error, add a concise `error_summary` (the last line
    of the traceback) so the LLM gets the actionable gist without parsing the
    full multi-line `error` blob. The full traceback stays in `error` for when
    detail is needed.
    """
    # Accept Result Pydantic model, plain dict, or anything JSON-able.
    if hasattr(result, "model_dump"):
        result = result.model_dump()
    if isinstance(result, dict) and result.get("status") == "error":
        err = result.get("error")
        if err and "error_summary" not in result:
            last = next(
                (ln.strip() for ln in reversed(str(err).splitlines()) if ln.strip()),
                None,
            )
            if last:
                result = {**result, "error_summary": last}
    return json.dumps(result, indent=2, default=str)


def error_envelope(kind: str, message: str, **extra: Any) -> str:
    """Build a consistent, parseable error envelope for host-side failures.

    Every tool error the LLM sees should have the same shape: a machine-
    readable `error_kind`, a human `error`, and `status: error` — never a bare
    string it has to regex. `extra` carries tool-specific context (e.g.
    hang_diagnosis, advice)."""
    payload = {"status": "error", "error_kind": kind, "error": message}
    payload.update(extra)
    return json.dumps(payload, indent=2, default=str)


# Side-effect imports register their tools with REGISTRY.
from . import meta  # noqa: E402, F401
from . import project  # noqa: E402, F401
from . import build  # noqa: E402, F401
from . import pou  # noqa: E402, F401
from . import online  # noqa: E402, F401
from . import library  # noqa: E402, F401
from . import device  # noqa: E402, F401
from . import symbol  # noqa: E402, F401
from . import task  # noqa: E402, F401
from . import system  # noqa: E402, F401
from . import batch  # noqa: E402, F401
from . import visu  # noqa: E402, F401
from . import hmi  # noqa: E402, F401
from . import hmi_design  # noqa: E402, F401
from . import hmi_build  # noqa: E402, F401
from . import graph  # noqa: E402, F401
from . import review  # noqa: E402, F401
from . import bridge  # noqa: E402, F401

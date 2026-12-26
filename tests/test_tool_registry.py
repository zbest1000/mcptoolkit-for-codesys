"""Sanity tests for the MCP tool registry: every tool has a unique name, a
well-formed JSON schema, and an async handler.

A bad ToolSpec breaks the entire MCP list_tools call, which breaks the
client's view of the server. These tests catch the kind of typo that takes
down the whole tool surface.
"""
from __future__ import annotations

import inspect
import re

import pytest

from mcptoolkit_for_codesys.tools import REGISTRY, ToolSpec, wire_name


def all_specs() -> list[ToolSpec]:
    return REGISTRY.specs()


class TestRegistryShape:
    def test_registry_is_populated(self):
        specs = all_specs()
        # We expect 30+ tools (Phase 5 count was 39 prod / 41 with dev ops).
        assert len(specs) >= 30, "registry too small — tools failed to import?"

    def test_no_duplicate_names(self):
        names = [s.name for s in all_specs()]
        dupes = {n for n in names if names.count(n) > 1}
        assert not dupes, "duplicate tool names: " + ", ".join(sorted(dupes))

    def test_names_are_dotted_codesys_prefix(self):
        for s in all_specs():
            assert s.name.startswith("codesys."), (
                "tool name should start with 'codesys.': " + s.name
            )

    def test_descriptions_nonempty(self):
        for s in all_specs():
            assert s.description and s.description.strip(), (
                "tool '" + s.name + "' has empty description"
            )

    def test_handlers_are_callable(self):
        for s in all_specs():
            assert callable(s.handler), (
                "tool '" + s.name + "' handler is not callable"
            )


class TestInputSchemas:
    def test_input_schema_is_object(self):
        for s in all_specs():
            schema = s.input_schema
            assert schema.get("type") == "object", (
                "tool '" + s.name + "' input_schema.type must be 'object'"
            )

    def test_properties_block_present(self):
        for s in all_specs():
            # MCP tools may have empty properties for no-arg tools, but the
            # 'properties' key should be present (consistency).
            assert "properties" in s.input_schema, (
                "tool '" + s.name + "' missing 'properties' in input_schema"
            )

    def test_required_fields_exist_in_properties(self):
        for s in all_specs():
            required = s.input_schema.get("required", [])
            properties = s.input_schema.get("properties", {})
            for req in required:
                assert req in properties, (
                    "tool '" + s.name + "' marks '" + req
                    + "' as required but it's not in properties"
                )

    def test_no_additional_properties_for_strict_tools(self):
        """Most tools should disallow extra args to catch typos. Allow opt-out
        per-tool but make it explicit."""
        opt_out = set()  # currently none
        for s in all_specs():
            if s.name in opt_out:
                continue
            ap = s.input_schema.get("additionalProperties")
            assert ap is False, (
                "tool '" + s.name + "' should set "
                "additionalProperties: false (got " + repr(ap) + ")"
            )

    def test_to_mcp_tool_renders(self):
        """to_mcp_tool() shouldn't raise — the Tool model is what MCP serves."""
        for s in all_specs():
            tool = s.to_mcp_tool()
            assert tool.name == wire_name(s.name)
            assert tool.description == s.description


class TestExpectedCoreTools:
    """Sanity: known tools we ship should be present. Catches accidental
    deregistration."""

    @pytest.mark.parametrize("name", [
        "codesys.ping",
        "codesys.info",
        "codesys.health",
        "codesys.diagnose",
        "codesys.project.open",
        "codesys.project.create",
        "codesys.project.create_standard",
        "codesys.project.save",
        "codesys.project.close",
        "codesys.project.tree",
        "codesys.pou.create",
        "codesys.pou.create_dut",
        "codesys.pou.create_gvl",
        "codesys.pou.create_folder",
        "codesys.pou.create_method",
        "codesys.pou.create_property",
        "codesys.pou.list_variables",
        "codesys.pou.add_variable",
        "codesys.pou.add_symbol_pragma",
        "codesys.pou.set_text",
        "codesys.pou.get_text",
        "codesys.build.build",
        "codesys.build.rebuild",
        "codesys.build.validate",
        "codesys.project.diff",
        "codesys.build.messages",
        "codesys.build.force_recompile",
        "codesys.online.login",
        "codesys.online.set_credentials",
        "codesys.online.logout",
        "codesys.online.read",
        "codesys.online.write",
        "codesys.online.snapshot",
        "codesys.online.forced",
        "codesys.library.list_installed",
        "codesys.library.list_project",
        "codesys.library.add",
        "codesys.library.remove",
        "codesys.library.update",
        "codesys.project.set_info",
        "codesys.project.mirror_export",
        "codesys.project.import_xml",
        "codesys.project.export_xml",
        "codesys.device.list_installed",
        "codesys.device.categories",
        "codesys.device.tree",
        "codesys.device.add",
        "codesys.device.update",
        "codesys.device.parameters",
        "codesys.device.set_parameter",
        "codesys.device.communication",
        "codesys.device.set_communication",
        "codesys.device.scan_network",
        "codesys.symbol.create_config",
        "codesys.symbol.list",
        "codesys.symbol.exported",
        "codesys.symbol.set",
        "codesys.task.list",
        "codesys.task.set",
        "codesys.task.create",
        "codesys.task.add_call",
        "codesys.task.remove_call",
        "codesys.task.delete",
        "codesys.pou.move",
        "codesys.online.watch",
        "codesys.device.add_gateway",
        "codesys.device.remove_gateway",
        "codesys.project.find_references",
        "codesys.library.diagnose",
        "codesys.library.find_on_disk",
        "codesys.library.install_missing",
        "codesys.library.create_repository",
        "codesys.library.repositories",
        "codesys.library.install",
        "codesys.library.resolve_missing",
        "codesys.system.list_installations",
        "codesys.system.install_package",
    ])
    def test_tool_registered(self, name):
        assert REGISTRY.get(name) is not None, (
            "expected tool '" + name + "' to be registered"
        )


class TestHandlerSignature:
    """Tool handlers are `async def fn(ctx, args) -> str` (or a lambda that
    returns the awaitable from `_call`). Both shapes should be detectable."""

    def test_handler_callable_with_two_args(self):
        for s in all_specs():
            # Inspect parameters — either a real async function or a lambda.
            sig = inspect.signature(s.handler)
            params = list(sig.parameters.values())
            # Allow self for bound methods, vararg for lambdas.
            non_self = [
                p for p in params
                if p.name not in ("self",) and p.kind != inspect.Parameter.VAR_POSITIONAL
            ]
            assert len(non_self) >= 2, (
                "tool '" + s.name + "' handler should accept (ctx, args); got "
                + str([p.name for p in params])
            )


class TestWireNames:
    """Tool names as the Anthropic Messages API will accept them (issue #2).

    The API validates tool names against `^[a-zA-Z0-9_-]{1,64}$`. A client
    that forwards MCP names straight through -- claude.ai's remote connector
    -- has the WHOLE request rejected if any name carries a dot, so not one
    tool call is attempted. Dotted names stay the internal identity; the wire
    name is what `list_tools` advertises and `call_tool` resolves.
    """

    WIRE_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")

    def test_every_advertised_name_is_api_valid(self):
        offenders = [
            s.to_mcp_tool().name
            for s in all_specs()
            if not self.WIRE_PATTERN.match(s.to_mcp_tool().name)
        ]
        assert offenders == []

    def test_no_advertised_name_exceeds_the_length_cap(self):
        assert all(len(s.to_mcp_tool().name) <= 64 for s in all_specs())

    def test_dispatch_resolves_the_advertised_name(self):
        """The half of the fix that matters most.

        Renaming only the advertised name would turn "rejected by the API"
        into "connects, and every tool call returns Unknown tool".
        """
        for s in all_specs():
            assert REGISTRY.get(s.to_mcp_tool().name) is s

    def test_dispatch_still_resolves_the_dotted_name(self):
        """Back-compat: clients, docs and tests that spell the dotted form."""
        for s in all_specs():
            assert REGISTRY.get(s.name) is s

    def test_unknown_name_still_resolves_to_nothing(self):
        assert REGISTRY.get("codesys_definitely_not_a_tool") is None

    def test_wire_names_are_unique(self):
        wire = [s.to_mcp_tool().name for s in all_specs()]
        assert len(wire) == len(set(wire))

    def test_a_wire_collision_is_rejected_at_registration(self):
        """Two dotted names that collapse onto one wire name must not
        silently shadow each other."""
        from mcptoolkit_for_codesys.tools import _Registry

        reg = _Registry()
        reg.register(ToolSpec(
            name="codesys.a.b",
            description="d",
            input_schema={"type": "object"},
            handler=lambda ctx, args: None,
        ))
        with pytest.raises(ValueError, match="collides on the wire"):
            reg.register(ToolSpec(
                name="codesys.a_b",
                description="d",
                input_schema={"type": "object"},
                handler=lambda ctx, args: None,
            ))

    def test_a_true_duplicate_is_still_rejected(self):
        from mcptoolkit_for_codesys.tools import _Registry

        reg = _Registry()
        spec = ToolSpec(
            name="codesys.a.b",
            description="d",
            input_schema={"type": "object"},
            handler=lambda ctx, args: None,
        )
        reg.register(spec)
        with pytest.raises(ValueError, match="already registered"):
            reg.register(spec)

"""Several tool calls in one request.

Every call in a batch goes through the same door as a call made on its own:
the folder whitelist, the confirm gates, the watcher checks. A batch is a
way to save round trips, not a way around anything.
"""
from __future__ import annotations

import json
from typing import Any, Awaitable, Callable

from . import REGISTRY, ToolContext, ToolSpec, error_envelope, format_result

BATCH_TOOL = "codesys.batch"
MAX_CALLS = 50


def _argument_problem(spec: ToolSpec, arguments: Any) -> str | None:
    """Why `arguments` do not fit the tool's own schema, or None.

    A call made on its own is checked against the schema before it reaches
    the tool. A call inside a batch has to pass the same check, or a
    missing required argument slips through as "not given".
    """
    if not isinstance(arguments, dict):
        return "'arguments' must be an object"
    schema = spec.input_schema or {}
    try:
        import jsonschema
    except ImportError:  # pragma: no cover -- comes with the mcp package
        missing = [k for k in schema.get("required", []) if k not in arguments]
        return ("missing required argument(s): " + ", ".join(missing)) if missing else None
    try:
        jsonschema.validate(arguments, schema)
    except jsonschema.ValidationError as exc:
        where = ".".join(str(x) for x in exc.absolute_path)
        return (where + ": " if where else "") + exc.message
    except jsonschema.SchemaError:  # pragma: no cover -- a broken tool schema
        return None
    return None


def _is_error(result: Any) -> bool:
    return isinstance(result, dict) and (
        result.get("status") == "error" or bool(result.get("error_kind")))


async def run_batch(args: dict[str, Any],
                    call_one: Callable[[str, dict[str, Any]], Awaitable[list[Any]]]) -> str:
    calls = args.get("calls")
    if not isinstance(calls, list) or not calls:
        return error_envelope("ValidationError", "'calls' is required: a list of {tool, arguments}.")
    if len(calls) > MAX_CALLS:
        return error_envelope("ValidationError", f"At most {MAX_CALLS} calls in one batch.")
    for i, call in enumerate(calls):
        name = call.get("tool") if isinstance(call, dict) else None
        spec = REGISTRY.get(name) if isinstance(name, str) else None
        if spec is None:
            return error_envelope(
                "ValidationError",
                f"Call {i + 1} names no known tool ({name!r}). Nothing was run.")
        if spec.name == BATCH_TOOL:
            return error_envelope(
                "ValidationError", f"Call {i + 1} is a batch inside a batch. Nothing was run.")
        arguments = call.get("arguments")
        problem = _argument_problem(spec, {} if arguments is None else arguments)
        if problem:
            return error_envelope(
                "ValidationError",
                f"Call {i + 1} ({spec.name}) has arguments that do not fit the tool: "
                f"{problem}. Nothing was run.")
    stop_on_error = bool(args.get("stop_on_error", True))
    results: list[dict[str, Any]] = []
    failed = 0
    for call in calls:
        content = await call_one(call["tool"], call.get("arguments") or {})
        text = content[0].text if content else ""
        try:
            parsed: Any = json.loads(text)
        except ValueError:
            parsed = {"text": text}
        bad = _is_error(parsed)
        failed += int(bad)
        results.append({"tool": call["tool"], "ok": not bad, "result": parsed})
        if bad and stop_on_error:
            break
    return json.dumps({
        "status": "ok" if failed == 0 else "error",
        "ran": len(results), "failed": failed, "not_run": len(calls) - len(results),
        "results": results,
    }, ensure_ascii=False)


async def _direct(ctx: ToolContext, args: dict[str, Any]) -> str:
    # The server runs a batch itself, so that each call takes the normal
    # path. Reaching this handler means something called it directly.
    return error_envelope("ValidationError", "codesys.batch is run by the server.")


REGISTRY.register(ToolSpec(
    name=BATCH_TOOL,
    description=(
        "Run up to 50 tool calls in one request, in order: much faster than "
        "separate calls for a series of small steps (create several objects, "
        "set their text, build). `calls` is a list of `{tool, arguments}` with "
        "the tool names as listed, e.g. `codesys.pou.create`. It stops at the "
        "first call that fails unless `stop_on_error` is false, and reports "
        "which calls ran. Every call is checked exactly as if made on its own: "
        "a call that needs `confirm: true` still needs it, in its own arguments."
    ),
    input_schema={
        "type": "object",
        "required": ["calls"],
        "properties": {
            "calls": {
                "type": "array", "minItems": 1, "maxItems": MAX_CALLS,
                "items": {
                    "type": "object",
                    "required": ["tool"],
                    "properties": {
                        "tool": {"type": "string"},
                        "arguments": {"type": "object"},
                    },
                    "additionalProperties": False,
                },
            },
            "stop_on_error": {"type": "boolean", "default": True},
        },
        "additionalProperties": False,
    },
    handler=_direct,
    needs_watcher=False,
    needs_install=False,
))

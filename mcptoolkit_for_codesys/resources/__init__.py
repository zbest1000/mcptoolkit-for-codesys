"""Reference texts the server offers as MCP resources.

A client can attach them to the conversation; they perform no action.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent

# uri -> (file, name, description)
RESOURCES: dict[str, tuple[str, str, str]] = {
    "codesys://reference/structured-text": (
        "structured_text.md",
        "CODESYS Structured Text reference",
        "Syntax reference for CODESYS Structured Text: where declaration and "
        "implementation go, variable sections, data types, literals, "
        "operators, statements, calls, the standard function blocks, "
        "interfaces and inheritance, and the mistakes the compiler reports "
        "most. Use it when writing or checking ST.",
    ),
    "codesys://guide/working-safely": (
        "working_safely.md",
        "Working safely with a controller",
        "What to check before a login, start, reset, write or force, what "
        "each login mode and reset kind does, and which project operations "
        "cannot be undone.",
    ),
}


def listing() -> list[Any]:
    from mcp.types import Resource
    from pydantic import AnyUrl
    return [
        Resource(uri=AnyUrl(uri), name=name, description=description,
                 mimeType="text/markdown")
        for uri, (_file, name, description) in RESOURCES.items()
    ]


def text(uri: str) -> str:
    entry = RESOURCES.get(uri.rstrip("/"))
    if entry is None:
        raise ValueError(f"Unknown resource: {uri}")
    return (_HERE / entry[0]).read_text(encoding="utf-8")


def read(uri: str) -> list[Any]:
    from mcp.server.lowlevel.helper_types import ReadResourceContents
    return [ReadResourceContents(content=text(uri), mime_type="text/markdown")]

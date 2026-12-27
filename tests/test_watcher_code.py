"""Checks on the code that runs inside CODESYS, where CI cannot run it.

`scripts/` is loaded by IronPython 2.7. A Python 3 only construct there
parses fine on the interpreter that runs these tests and then stops the
watcher from loading in CODESYS, so it is looked for here.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
TOOLS = ROOT / "mcptoolkit_for_codesys" / "tools"
FILES = sorted(p for p in SCRIPTS.rglob("*.py"))


def _python3_only(tree: ast.AST) -> list[str]:
    found = []
    for node in ast.walk(tree):
        where = "line %s" % getattr(node, "lineno", "?")
        if isinstance(node, ast.JoinedStr):
            found.append(where + ": f-string")
        elif isinstance(node, (ast.AsyncFunctionDef, ast.Await, ast.AsyncFor, ast.AsyncWith)):
            found.append(where + ": async/await")
        elif isinstance(node, ast.Nonlocal):
            found.append(where + ": nonlocal")
        elif isinstance(node, ast.YieldFrom):
            found.append(where + ": yield from")
        elif isinstance(node, ast.NamedExpr):
            found.append(where + ": := expression")
        elif isinstance(node, ast.AnnAssign):
            found.append(where + ": annotated assignment")
        elif isinstance(node, ast.Raise) and node.cause is not None:
            found.append(where + ": raise ... from")
        elif isinstance(node, ast.Starred) and isinstance(getattr(node, "ctx", None), ast.Store):
            found.append(where + ": starred assignment")
        elif isinstance(node, ast.FunctionDef):
            a = node.args
            if a.kwonlyargs or getattr(a, "posonlyargs", None):
                found.append(where + ": keyword-only or positional-only argument")
            if node.returns is not None or any(
                    x.annotation is not None for x in a.args + a.kwonlyargs):
                found.append(where + ": annotation on " + node.name)
        elif isinstance(node, ast.Constant) and isinstance(node.value, bytes):
            pass
    return found


class TestPython2Syntax:
    @pytest.mark.parametrize("path", FILES, ids=lambda p: p.relative_to(SCRIPTS).as_posix())
    def test_no_python3_only_syntax(self, path: Path):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        assert _python3_only(tree) == []

    @pytest.mark.parametrize("path", FILES, ids=lambda p: p.relative_to(SCRIPTS).as_posix())
    def test_non_ascii_source_declares_its_encoding(self, path: Path):
        # Python 2 refuses a non-ASCII byte in a file without a coding line.
        raw = path.read_bytes()
        try:
            raw.decode("ascii")
        except UnicodeDecodeError:
            head = b"\n".join(raw.split(b"\n")[:2])
            assert re.search(br"coding[:=]\s*utf-?8", head), "needs '# -*- coding: utf-8 -*-'"

    def test_the_check_itself_catches_what_it_should(self):
        bad = ast.parse(
            "def f(a, *, b: int = 1) -> int:\n"
            "    x: int = 1\n"
            "    return f'{a}'\n"
        )
        kinds = " ".join(_python3_only(bad))
        for expected in ("f-string", "keyword-only", "annotation", "annotated assignment"):
            assert expected in kinds
        assert _python3_only(ast.parse("def f(a, b=1):\n    return '%s' % a\n")) == []


def _ops_the_host_sends() -> set[str]:
    sent = set()
    pattern = re.compile(
        r"""(?:ipc\.call|_call|_online_call)\(\s*(?:ctx\s*,\s*)?["']([a-z_]+(?:\.[a-z_]+)*)["']""")
    for path in TOOLS.glob("*.py"):
        sent.update(pattern.findall(path.read_text(encoding="utf-8")))
    return sent


def _ops_the_watcher_handles() -> set[str]:
    handled = set()
    pattern = re.compile(r"""_registry\.handler\(\s*["']([^"']+)["']\s*\)""")
    for path in FILES:
        handled.update(pattern.findall(path.read_text(encoding="utf-8")))
    return handled


class TestEveryOpHasAHandler:
    def test_the_host_sends_nothing_the_watcher_does_not_know(self):
        # A renamed op otherwise only fails against a real CODESYS.
        sent = _ops_the_host_sends()
        assert len(sent) > 60, "the pattern stopped finding the ops"
        assert sorted(sent - _ops_the_watcher_handles()) == []

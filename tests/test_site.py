"""The website generator (site/build.py) renders, and lists every tool."""
from __future__ import annotations

import importlib.util
from pathlib import Path

from mcptoolkit_for_codesys.tools import REGISTRY

BUILD = Path(__file__).resolve().parent.parent / "site" / "build.py"


def _load():
    spec = importlib.util.spec_from_file_location("_site_build", BUILD)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_tool_is_on_the_page():
    page = _load().render()
    names = [spec.to_mcp_tool().name for spec in REGISTRY.specs()]
    assert names
    missing = [n for n in names if f"<code>{n}</code>" not in page]
    assert missing == []
    assert f"All {len(names)} tools" in page


def test_the_page_is_self_contained(tmp_path):
    module = _load()
    page = module.render()
    assert "<script" not in page
    assert 'rel="stylesheet"' not in page and "@import" not in page


def test_main_writes_the_files(tmp_path, monkeypatch):
    module = _load()
    monkeypatch.setattr("sys.argv", ["build.py", str(tmp_path / "out")])
    module.main()
    assert (tmp_path / "out" / "index.html").read_text(encoding="utf-8").startswith("<!DOCTYPE html>")
    assert (tmp_path / "out" / ".nojekyll").exists()

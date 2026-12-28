"""`mcptoolkit-for-codesys setup` writes client configs without losing anything."""
from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from mcptoolkit_for_codesys import client_setup as cs

ROOT = Path(__file__).resolve().parent.parent
COMMAND = ["server.exe"]


def _env(tmp_path, desktop=True, store=False):
    env = {"APPDATA": str(tmp_path / "roaming"), "LOCALAPPDATA": str(tmp_path / "local")}
    dirs = cs.desktop_config_dirs(env)
    if desktop:
        dirs[0].mkdir(parents=True)
    if store:
        dirs[1].mkdir(parents=True)
    return env


def _run(tmp_path, argv, env=None, which=lambda name: None, run=None):
    return cs.setup_cli(
        argv, env=env if env is not None else _env(tmp_path), home=tmp_path / "home",
        which=which, run=run or (lambda *a, **k: pytest.fail("no program should run")),
        command=COMMAND,
    )


def _servers(path):
    return json.loads(path.read_text(encoding="utf-8"))["mcpServers"]


def test_adds_the_server_and_keeps_the_others(tmp_path, capsys):
    env = _env(tmp_path)
    config = cs.desktop_config_files(env)[0]
    before = {"theme": "dark", "mcpServers": {"other": {"command": "x", "args": []}}}
    config.write_text(json.dumps(before), encoding="utf-8")

    assert _run(tmp_path, ["--sp", "22"], env=env) == 0

    data = json.loads(config.read_text(encoding="utf-8"))
    assert data["theme"] == "dark"
    assert data["mcpServers"]["other"] == {"command": "x", "args": []}
    assert data["mcpServers"]["codesys"] == {"command": "server.exe", "args": ["--sp", "22"]}
    backup = config.with_name(config.name + ".bak")
    assert json.loads(backup.read_text(encoding="utf-8")) == before
    assert "Claude Desktop: added" in capsys.readouterr().out


def test_a_second_run_changes_nothing(tmp_path, capsys):
    env = _env(tmp_path)
    assert _run(tmp_path, [], env=env) == 0
    config = cs.desktop_config_files(env)[0]
    first = config.read_bytes()
    capsys.readouterr()
    assert _run(tmp_path, [], env=env) == 0
    assert config.read_bytes() == first
    assert "unchanged" in capsys.readouterr().out


def test_a_new_setting_updates_the_entry(tmp_path, capsys):
    env = _env(tmp_path)
    _run(tmp_path, ["--sp", "20"], env=env)
    capsys.readouterr()
    _run(tmp_path, ["--sp", "22"], env=env)
    assert _servers(cs.desktop_config_files(env)[0])["codesys"]["args"] == ["--sp", "22"]
    assert "updated" in capsys.readouterr().out


def test_a_broken_config_file_is_left_alone(tmp_path, capsys):
    env = _env(tmp_path)
    config = cs.desktop_config_files(env)[0]
    config.write_text('{"mcpServers": {', encoding="utf-8")
    assert _run(tmp_path, [], env=env) == 1
    assert config.read_text(encoding="utf-8") == '{"mcpServers": {'
    assert not config.with_name(config.name + ".bak").exists()
    assert "not valid JSON" in capsys.readouterr().out


def test_an_empty_or_bom_file_is_accepted(tmp_path):
    env = _env(tmp_path)
    config = cs.desktop_config_files(env)[0]
    config.write_bytes(b"\xef\xbb\xbf{}")
    assert _run(tmp_path, [], env=env) == 0
    assert "codesys" in _servers(config)


def test_the_store_build_of_claude_desktop_gets_the_entry_too(tmp_path):
    env = _env(tmp_path, desktop=True, store=True)
    assert _run(tmp_path, [], env=env) == 0
    files = cs.desktop_config_files(env)
    assert len(files) == 2
    assert all("codesys" in _servers(f) for f in files)


def test_cursor_is_set_up_when_its_folder_exists(tmp_path):
    home = tmp_path / "home"
    (home / ".cursor").mkdir(parents=True)
    env = _env(tmp_path, desktop=False)
    assert _run(tmp_path, [], env=env) == 0
    assert "codesys" in _servers(cs.cursor_config_file(home))
    assert not cs.desktop_config_files(env)[0].exists()


def test_claude_code_goes_through_its_own_command(tmp_path, capsys):
    calls = []

    def run(cmd, **kwargs):
        calls.append(cmd)
        return SimpleNamespace(returncode=1 if cmd[2] == "remove" else 0, stdout="", stderr="")

    env = _env(tmp_path, desktop=False)
    code = _run(tmp_path, ["--sp", "22"], env=env,
                which=lambda name: "claude.cmd" if name == "claude" else None, run=run)
    assert code == 0
    assert calls[0] == ["claude.cmd", "mcp", "remove", "--scope", "user", "codesys"]
    assert calls[1] == ["claude.cmd", "mcp", "add", "--scope", "user", "codesys", "--",
                        "server.exe", "--sp", "22"]
    assert "Claude Code: added" in capsys.readouterr().out


def test_a_failing_claude_command_is_reported(tmp_path, capsys):
    def run(cmd, **kwargs):
        return SimpleNamespace(returncode=1, stdout="", stderr="boom")

    code = _run(tmp_path, ["--client", "claude-code"], which=lambda name: "claude", run=run)
    assert code == 1
    assert "boom" in capsys.readouterr().out


def test_print_shows_the_entry_and_writes_nothing(tmp_path, capsys):
    env = _env(tmp_path)
    assert _run(tmp_path, ["--print", "--name", "plc"], env=env) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown == {"mcpServers": {"plc": {"command": "server.exe", "args": []}}}
    assert not cs.desktop_config_files(env)[0].exists()


def test_no_client_found_prints_the_entry(tmp_path, capsys):
    assert _run(tmp_path, [], env=_env(tmp_path, desktop=False)) == 0
    out = capsys.readouterr().out
    assert "No MCP client was found" in out and '"codesys"' in out


def test_remove_takes_only_this_server_out(tmp_path, capsys):
    env = _env(tmp_path)
    config = cs.desktop_config_files(env)[0]
    config.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}}), encoding="utf-8")
    _run(tmp_path, [], env=env)
    capsys.readouterr()
    assert _run(tmp_path, ["--remove"], env=env) == 0
    assert _servers(config) == {"other": {"command": "x"}}
    assert "removed" in capsys.readouterr().out
    assert _run(tmp_path, ["--remove"], env=env) == 0
    assert "absent" in capsys.readouterr().out


def test_server_options_after_a_double_dash_are_passed_on(tmp_path):
    env = _env(tmp_path)
    _run(tmp_path, ["--sp", "22", "--", "--allow-dir", "projects"], env=env)
    args = _servers(cs.desktop_config_files(env)[0])["codesys"]["args"]
    assert args == ["--sp", "22", "--allow-dir", "projects"]


def test_setup_never_raises_the_plc_access_level(tmp_path):
    env = _env(tmp_path)
    _run(tmp_path, ["--sp", "22"], env=env)
    entry = _servers(cs.desktop_config_files(env)[0])["codesys"]
    assert not any("plc" in str(a) for a in entry["args"])
    assert "env" not in entry


def test_server_command_points_at_something_that_starts_the_server():
    command = cs.server_command()
    assert Path(command[0]).is_file()
    assert "mcptoolkit" in " ".join(command)


def test_the_installer_script_installs_this_repository():
    script = (ROOT / "install.ps1").read_text(encoding="utf-8")
    assert "zbest1000/mcptoolkit-for-codesys" in script
    assert "archive/$Ref.zip" in script
    assert '"setup"' in script
    # Plain ASCII, so Windows PowerShell 5 reads it the same as PowerShell 7.
    assert re.fullmatch(r"[\x09\x0a\x0d\x20-\x7e]*", script)

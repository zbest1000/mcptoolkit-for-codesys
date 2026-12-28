"""
`mcptoolkit-for-codesys setup`: add this server to the MCP clients on this PC.

Writes the entry a client needs to start the server, so nobody has to edit a
JSON file by hand:

    Claude Desktop   claude_desktop_config.json (both places it can live)
    Cursor           ~/.cursor/mcp.json
    Claude Code      through its own `claude mcp add` command

A config file is copied to `<name>.bak` before it is changed, other servers in
it are kept, and a file that is not valid JSON is left alone.

The entry never raises the access level for real controllers. That is a choice
for the person who starts the server (see docs/security.md).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path
from typing import Any, Callable, Mapping

CLIENTS = ("claude-desktop", "claude-code", "cursor")
DEFAULT_NAME = "codesys"
EXE_NAME = "mcptoolkit-for-codesys"
# Folder name of the Microsoft Store build of Claude Desktop.
STORE_PACKAGE = "Claude_pzs8sxrjxfjjc"


class SetupError(Exception):
    """A config file could not be changed safely. Nothing was written."""


def server_command() -> list[str]:
    """How a client starts the server from this install."""
    scripts = Path(sysconfig.get_path("scripts"))
    for candidate in (scripts / (EXE_NAME + ".exe"), scripts / EXE_NAME):
        if candidate.is_file():
            return [str(candidate)]
    return [sys.executable, "-m", "mcptoolkit_for_codesys.server"]


def build_entry(command: list[str], server_args: list[str]) -> dict[str, Any]:
    return {"command": command[0], "args": list(command[1:]) + list(server_args)}


def desktop_config_dirs(env: Mapping[str, str]) -> list[Path]:
    """Folders Claude Desktop may read its config from."""
    dirs = []
    if env.get("APPDATA"):
        dirs.append(Path(env["APPDATA"]) / "Claude")
    if env.get("LOCALAPPDATA"):
        dirs.append(
            Path(env["LOCALAPPDATA"]) / "Packages" / STORE_PACKAGE
            / "LocalCache" / "Roaming" / "Claude"
        )
    return dirs


def desktop_config_files(env: Mapping[str, str]) -> list[Path]:
    """The config files to write: every folder that exists, else the usual one."""
    dirs = desktop_config_dirs(env)
    present = [d for d in dirs if d.is_dir()]
    return [d / "claude_desktop_config.json" for d in (present or dirs[:1])]


def cursor_config_file(home: Path) -> Path:
    return home / ".cursor" / "mcp.json"


def _load(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8-sig")
    if not text.strip():
        return {}
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise SetupError("%s is not valid JSON (%s). It was left unchanged." % (path, exc))
    if not isinstance(data, dict):
        raise SetupError("%s does not hold a JSON object. It was left unchanged." % path)
    servers = data.get("mcpServers", {})
    if not isinstance(servers, dict):
        raise SetupError('"mcpServers" in %s is not an object. It was left unchanged.' % path)
    return data


def _save(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        shutil.copyfile(path, path.with_name(path.name + ".bak"))
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def write_entry(path: Path, name: str, entry: dict[str, Any]) -> str:
    """Add or update one server. Returns "added", "updated" or "unchanged"."""
    data = _load(path)
    servers = data.setdefault("mcpServers", {})
    if servers.get(name) == entry and path.exists():
        return "unchanged"
    outcome = "updated" if name in servers else "added"
    servers[name] = entry
    _save(path, data)
    return outcome


def remove_entry(path: Path, name: str) -> str:
    """Take one server out. Returns "removed" or "absent"."""
    if not path.exists():
        return "absent"
    data = _load(path)
    servers = data.get("mcpServers", {})
    if name not in servers:
        return "absent"
    del servers[name]
    _save(path, data)
    return "removed"


def detect(env: Mapping[str, str], home: Path, which: Callable[[str], str | None]) -> list[str]:
    """The clients that look installed on this PC."""
    found = []
    if any(d.is_dir() for d in desktop_config_dirs(env)):
        found.append("claude-desktop")
    if which("claude"):
        found.append("claude-code")
    if (home / ".cursor").is_dir():
        found.append("cursor")
    return found


def _claude_code(
    name: str,
    entry: dict[str, Any] | None,
    which: Callable[[str], str | None],
    run: Callable[..., Any],
) -> str:
    """Add (or with entry None, remove) the server through the `claude` command."""
    exe = which("claude")
    if not exe:
        raise SetupError("The `claude` command was not found on PATH.")
    # Remove first: `claude mcp add` refuses a name that is already there.
    removed = run([exe, "mcp", "remove", "--scope", "user", name],
                  capture_output=True, text=True)
    if entry is None:
        return "removed" if removed.returncode == 0 else "absent"
    added = run(
        [exe, "mcp", "add", "--scope", "user", name, "--", entry["command"]] + entry["args"],
        capture_output=True, text=True,
    )
    if added.returncode != 0:
        detail = (added.stderr or added.stdout or "").strip()
        raise SetupError("`claude mcp add` failed: %s" % (detail or "no message"))
    return "updated" if removed.returncode == 0 else "added"


def _install_note(sp: int | None) -> str:
    """One line on which CODESYS the server will drive, or why it cannot."""
    try:
        from .watcher_manager import pick_install

        install = pick_install(prefer_sp=sp)
    except Exception as exc:  # reported, never fatal: setup still writes the entry
        return "Warning: %s" % exc
    return "CODESYS found: V3.5 SP%d Patch %d (%s)" % (install.sp, install.patch, install.exe)


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="mcptoolkit-for-codesys setup",
        description="Add this server to the MCP clients on this PC "
        "(Claude Desktop, Claude Code, Cursor).",
        epilog="Options for the server itself go after a double dash, for example: "
        'setup --sp 22 -- --allow-dir "C:\\Projects"',
    )
    p.add_argument("--client", action="append", choices=CLIENTS + ("all",),
                   help="Client to set up. Repeat for several. Default: every client found.")
    p.add_argument("--sp", type=int, help="CODESYS service pack the server should use, e.g. 22.")
    p.add_argument("--name", default=DEFAULT_NAME,
                   help="Name the server gets in the client (default: %(default)s).")
    p.add_argument("--print", dest="print_only", action="store_true",
                   help="Show the config entry and change nothing.")
    p.add_argument("--remove", action="store_true",
                   help="Take the server out of the clients again.")
    return p


def setup_cli(
    argv: list[str],
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
    which: Callable[[str], str | None] = shutil.which,
    run: Callable[..., Any] = subprocess.run,
    command: list[str] | None = None,
) -> int:
    env = os.environ if env is None else env
    home = Path.home() if home is None else home
    own, extra = argv, []
    if "--" in argv:
        cut = argv.index("--")
        own, extra = argv[:cut], argv[cut + 1:]
    args = _parser().parse_args(own)

    server_args = (["--sp", str(args.sp)] if args.sp is not None else []) + extra
    entry = build_entry(command or server_command(), server_args)
    block = json.dumps({"mcpServers": {args.name: entry}}, indent=2)

    if args.print_only:
        print(block)
        return 0

    wanted = args.client or []
    if "all" in wanted:
        clients = list(CLIENTS)
    elif wanted:
        clients = [c for c in CLIENTS if c in wanted]
    else:
        clients = detect(env, home, which)
        if not clients:
            print("No MCP client was found on this PC (Claude Desktop, Claude Code, Cursor).")
            print("Add this to your client's MCP config yourself:")
            print(block)
            return 0

    if not args.remove:
        print(_install_note(args.sp))

    failed = False
    for client in clients:
        try:
            if client == "claude-code":
                outcome = _claude_code(args.name, None if args.remove else entry, which, run)
                print("Claude Code: %s" % outcome)
                continue
            if client == "claude-desktop":
                label, files = "Claude Desktop", desktop_config_files(env)
                if not files:
                    raise SetupError("APPDATA is not set, so the config folder is unknown.")
            else:
                label, files = "Cursor", [cursor_config_file(home)]
            for path in files:
                if args.remove:
                    outcome = remove_entry(path, args.name)
                else:
                    outcome = write_entry(path, args.name, entry)
                print("%s: %s (%s)" % (label, outcome, path))
        except (SetupError, OSError) as exc:
            failed = True
            print("%s: failed. %s" % (client, exc))

    if not args.remove and not failed:
        print("Done. Quit the client fully and open it again, then ask it to use "
              "the %s ping tool." % args.name)
    return 1 if failed else 0

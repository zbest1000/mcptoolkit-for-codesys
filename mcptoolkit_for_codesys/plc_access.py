"""Who may reach a real controller through this server.

The server starts at the level "simulation": every tool works on the project
and in CODESYS's simulation, and nothing reaches a real controller. The
person who starts the server can raise the level:

    simulation  default. No connection to a real controller.
    monitor     connect to a controller and read. Nothing is changed.
    control     start, stop, write, force, download. Only on controllers
                named with --allow-plc, and only after the operator has
                typed the operator passphrase into a window on this
                computer.

The level is fixed when the server starts. No tool changes it. The watcher
inside CODESYS enforces it, because only CODESYS knows whether a device is
simulated; this module tells the watcher the level with every command and
asks the operator.

What this does not stop: a program that runs as the same Windows user can
drive CODESYS without this server. The controller's own user management is
the barrier against that.
"""
from __future__ import annotations

import asyncio
import getpass
import hashlib
import hmac
import json
import logging
import os
import secrets
import sys
import time
from pathlib import Path
from typing import Any, Callable

from .schemas import Result

log = logging.getLogger("mcptoolkit_for_codesys.plc_access")

LEVELS = ("simulation", "monitor", "control")
DEFAULT_LEVEL = "simulation"
DEFAULT_UNLOCK_MINUTES = 15.0
DENIED = "PlcAccessDenied"
MIN_PASSPHRASE = 10
_ITERATIONS = 300_000
_MAX_FAILURES = 3
_LOCKOUT_S = 300.0
_DIALOG_TIMEOUT_S = 120


def parse_level(flag: str | None, env: str | None) -> str:
    """Flag before environment. Anything unknown is the locked default."""
    for raw in (flag, env):
        if raw is None or not str(raw).strip():
            continue
        value = str(raw).strip().lower()
        if value in LEVELS:
            return value
        log.warning("unknown PLC access level %r: using %r", raw, DEFAULT_LEVEL)
        return DEFAULT_LEVEL
    return DEFAULT_LEVEL


def parse_allowed(flags: list[str] | None, env: str | None) -> list[str]:
    raw = list(flags or [])
    if not raw and env:
        raw = env.replace(";", ",").split(",")
    seen: list[str] = []
    for item in raw:
        name = str(item).strip().lower()
        if name and name not in seen:
            seen.append(name)
    return seen


# ---------------------------------------------------------------------------
# The operator passphrase
# ---------------------------------------------------------------------------

def operator_file() -> Path:
    override = os.environ.get("MCPTOOLKIT_OPERATOR_FILE")
    if override:
        return Path(override)
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "mcptoolkit-for-codesys" / "operator.json"


def _digest(passphrase: str, salt: bytes, iterations: int) -> str:
    return hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, iterations).hex()


def set_passphrase(passphrase: str, path: Path | None = None) -> Path:
    if len(passphrase) < MIN_PASSPHRASE:
        raise ValueError("The passphrase needs at least %d characters." % MIN_PASSPHRASE)
    path = path or operator_file()
    salt = secrets.token_bytes(16)
    record = {"salt": salt.hex(), "iterations": _ITERATIONS,
              "hash": _digest(passphrase, salt, _ITERATIONS)}
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record), encoding="utf-8")
    os.replace(tmp, path)
    return path


def has_passphrase(path: Path | None = None) -> bool:
    return _load(path) is not None


def _load(path: Path | None = None) -> dict[str, Any] | None:
    try:
        record = json.loads((path or operator_file()).read_text(encoding="utf-8"))
        bytes.fromhex(record["salt"])
        int(record["iterations"])
        str(record["hash"])
        return record
    except (OSError, ValueError, KeyError, TypeError):
        return None


def check_passphrase(passphrase: str, path: Path | None = None) -> bool:
    record = _load(path)
    if record is None or not passphrase:
        return False
    found = _digest(passphrase, bytes.fromhex(record["salt"]), int(record["iterations"]))
    return hmac.compare_digest(found, str(record["hash"]))


# ---------------------------------------------------------------------------
# Asking the operator
# ---------------------------------------------------------------------------

def ask_in_window(question: str) -> str | None:
    """Show a window on this computer and return what the operator typed,
    or None when they declined, the window timed out, or there is no desktop."""
    try:
        import tkinter as tk
    except Exception:  # noqa: BLE001
        return None
    answer: dict[str, str | None] = {"value": None}
    try:
        root = tk.Tk()
    except Exception:  # noqa: BLE001
        return None
    try:
        root.title("CODESYS MCP: operator approval")
        root.attributes("-topmost", True)
        root.resizable(False, False)
        tk.Label(root, text=question, justify="left", wraplength=460,
                 padx=16, pady=12).pack()
        entry = tk.Entry(root, show="*", width=40)
        entry.pack(padx=16, pady=4)
        row = tk.Frame(root)
        row.pack(pady=12)

        def allow(_event: Any = None) -> None:
            answer["value"] = entry.get()
            root.destroy()

        def deny(_event: Any = None) -> None:
            root.destroy()

        tk.Button(row, text="Deny", width=12, command=deny).pack(side="left", padx=6)
        tk.Button(row, text="Allow", width=12, command=allow).pack(side="left", padx=6)
        root.bind("<Return>", allow)
        root.bind("<Escape>", deny)
        root.protocol("WM_DELETE_WINDOW", deny)
        root.after(_DIALOG_TIMEOUT_S * 1000, deny)
        entry.focus_force()
        root.mainloop()
    except Exception:  # noqa: BLE001
        return None
    return answer["value"]


# ---------------------------------------------------------------------------
# The policy the server holds
# ---------------------------------------------------------------------------

class PlcPolicy:
    def __init__(self, level: str = DEFAULT_LEVEL, allow: list[str] | None = None,
                 unlock_minutes: float = DEFAULT_UNLOCK_MINUTES,
                 ask: Callable[[str], str | None] = ask_in_window,
                 passphrase_file: Path | None = None,
                 audit_file: Path | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self.level = level if level in LEVELS else DEFAULT_LEVEL
        self.allow = list(allow or [])
        self.unlock_s = max(0.0, float(unlock_minutes)) * 60.0
        self._ask = ask
        self._file = passphrase_file
        self._audit_file = audit_file
        self._clock = clock
        self._unlocked_until = 0.0
        self._once = False
        self._failures = 0
        self._locked_out_until = 0.0

    # -- what goes to the watcher -----------------------------------------
    def unlocked(self) -> bool:
        return self._once or self._clock() < self._unlocked_until

    def stamp(self) -> dict[str, Any]:
        level = self.level
        if level == "control" and not self.unlocked():
            level = "monitor"
        self._once = False
        return {"level": level, "allow": list(self.allow)}

    def describe(self) -> dict[str, Any]:
        out: dict[str, Any] = {"level": self.level, "allowed_controllers": list(self.allow)}
        if self.level == "control":
            out["operator_passphrase_set"] = has_passphrase(self._file)
            out["unlocked"] = self._clock() < self._unlocked_until
        return out

    # -- when the watcher refuses ------------------------------------------
    def wants_operator(self, result: Result) -> bool:
        data = result.data or {}
        return (result.status == "error" and result.error_kind == DENIED
                and self.level == "control" and data.get("reason") == "level"
                and data.get("need") == "control")

    def problem(self) -> str | None:
        """Why the operator cannot be asked at all, or None."""
        if not self.allow:
            return ("The server was started with --plc-access control but without "
                    "--allow-plc. Changing a real controller needs the controller "
                    "named when the server is started.")
        if not has_passphrase(self._file):
            return ("No operator passphrase is set on this computer. The person "
                    "responsible for the machine sets one in a terminal with: "
                    "mcptoolkit-for-codesys operator set-passphrase")
        if self._clock() < self._locked_out_until:
            return ("The operator passphrase was wrong %d times. Approval is "
                    "blocked for a few minutes." % _MAX_FAILURES)
        return None

    async def ask_operator(self, op: str, result: Result) -> str | None:
        """Ask the operator to approve. Returns None when approved, or why not."""
        problem = self.problem()
        if problem:
            self._audit(op, result, "not_asked")
            return problem
        data = result.data or {}
        names = [str(n) for n in (data.get("controller") or []) if n]
        if not [n for n in names if n.strip().lower() in self.allow]:
            self._audit(op, result, "not_asked")
            return ("%s is not one of the controllers this server may use (%s)."
                    % (" / ".join(names) or "This controller", ", ".join(self.allow)))
        length = ("for this one call" if self.unlock_s <= 0
                  else "for %g minutes" % (self.unlock_s / 60.0))
        question = (
            "An AI assistant asks to change a REAL controller.\n\n"
            "Tool: %s\nController: %s\nApplication: %s\n\n"
            "This can start, stop or move the machine. Allow it only if you "
            "are responsible for this machine and it is safe now.\n\n"
            "Type the operator passphrase to allow control %s."
            % (op, " / ".join(names), data.get("application") or "?", length))
        typed = await asyncio.to_thread(self._ask, question)
        if typed is None:
            self._audit(op, result, "declined")
            return ("The operator did not approve it in the window on the "
                    "computer that runs the server.")
        if not check_passphrase(typed, self._file):
            self._failures += 1
            if self._failures >= _MAX_FAILURES:
                self._failures = 0
                self._locked_out_until = self._clock() + _LOCKOUT_S
            self._audit(op, result, "wrong_passphrase")
            return "The operator passphrase was wrong."
        self._failures = 0
        if self.unlock_s <= 0:
            self._once = True
        else:
            self._unlocked_until = self._clock() + self.unlock_s
        self._audit(op, result, "approved")
        return None

    def lock(self) -> None:
        self._unlocked_until = 0.0
        self._once = False

    def _audit(self, op: str, result: Result, outcome: str) -> None:
        if self._audit_file is None:
            return
        data = result.data or {}
        record = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "op": op,
                  "operator": outcome, "controller": data.get("controller"),
                  "application": data.get("application")}
        try:
            with open(self._audit_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(record) + "\n")
        except OSError:
            pass


# ---------------------------------------------------------------------------
# `mcptoolkit-for-codesys operator ...`
# ---------------------------------------------------------------------------

def operator_cli(argv: list[str]) -> int:
    command = argv[0] if argv else ""
    path = operator_file()
    if command == "status":
        print("Operator passphrase: %s (%s)" % ("set" if has_passphrase() else "not set", path))
        return 0
    if command not in ("set-passphrase", "clear"):
        print("usage: mcptoolkit-for-codesys operator set-passphrase | status | clear")
        return 2
    # A person at a keyboard, not a program: the passphrase must not come
    # through a pipe, where an assistant could supply it.
    if not sys.stdin.isatty():
        print("Run this yourself in a terminal window. It does not accept input from a program.")
        return 1
    if has_passphrase() and not check_passphrase(getpass.getpass("Current operator passphrase: ")):
        print("Wrong passphrase. Nothing was changed.")
        return 1
    if command == "clear":
        try:
            path.unlink()
        except OSError:
            pass
        print("Operator passphrase removed. Control of real controllers is off until one is set.")
        return 0
    first = getpass.getpass("New operator passphrase (at least %d characters): " % MIN_PASSPHRASE)
    if first != getpass.getpass("Again: "):
        print("The two did not match. Nothing was changed.")
        return 1
    try:
        set_passphrase(first)
    except ValueError as exc:
        print(str(exc))
        return 1
    print("Operator passphrase set (%s)." % path)
    return 0

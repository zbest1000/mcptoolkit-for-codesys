"""
Spawn and supervise the CODESYS.exe watcher process.

The watcher is `CODESYS.exe --profile=... --runscript=watcher.py
--scriptargs="<workdir>"`. We hand it our workdir; it polls commands/ and
writes results/.

Discovery order for the CODESYS install + profile:

  1. Explicit env vars CODESYS_EXE and CODESYS_PROFILE.
  2. APInstaller.CLI.exe --getInstallations (canonical, JSON).
  3. Fallback: well-known paths under Program Files / D:\\Program Files.

We prefer the newest install that has the Script Engine, unless the user pins
one.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .ipc import purge_dead_commands

log = logging.getLogger(__name__)


class WatcherUnresponsive(RuntimeError):
    """A CODESYS this server did not start has stopped answering.

    It is reported, not killed: see `WatcherProcess.may_be_killed`.
    """


APINSTALLER_CLI = Path(
    r"C:\Program Files (x86)\CODESYS\APInstaller\APInstaller.CLI.exe"
)


# How long a heartbeat may be stale before we judge the watcher hung.
# - When idle, the watcher ticks every ~2s; 30s of silence means it's wedged.
# - When busy, we allow the in-flight op's own deadline + this grace before
#   declaring a hang (a legitimate long build shouldn't be killed).
HEARTBEAT_IDLE_STALE_S = 30.0
HEARTBEAT_BUSY_GRACE_S = 30.0


def _pid_alive(pid: int) -> bool:
    """True if a process with this PID currently exists. Cross-platform,
    dependency-free (no psutil)."""
    if not pid or pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid)
        )
        if not handle:
            return False
        try:
            code = wintypes.DWORD()
            if kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return code.value == STILL_ACTIVE
            return True  # couldn't read exit code, but the handle opened
        finally:
            kernel32.CloseHandle(handle)
    else:
        try:
            os.kill(int(pid), 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True  # exists but not ours to signal
        except OSError:
            return False
        return True


def _pid_image(pid: int) -> str | None:
    """File name of the program behind a PID, lower case. None if unknown."""
    if not pid or pid <= 0:
        return None
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid)
        )
        if not handle:
            return None
        try:
            buf = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(buf))
            if not kernel32.QueryFullProcessImageNameW(
                handle, 0, buf, ctypes.byref(size)
            ):
                return None
            return os.path.basename(buf.value).lower() or None
        finally:
            kernel32.CloseHandle(handle)
    try:
        return os.path.basename(os.readlink(f"/proc/{int(pid)}/exe")).lower() or None
    except OSError:
        return None


def _pid_started_at(pid: int) -> float | None:
    """When the process behind a PID started (epoch seconds). None if unknown."""
    if not pid or pid <= 0:
        return None
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid)
        )
        if not handle:
            return None
        try:
            created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
            if not kernel32.GetProcessTimes(
                handle, ctypes.byref(created), ctypes.byref(exited),
                ctypes.byref(kernel), ctypes.byref(user),
            ):
                return None
            ticks = (created.dwHighDateTime << 32) | created.dwLowDateTime
            # FILETIME counts 100 ns steps from 1601-01-01.
            return ticks / 10_000_000 - 11_644_473_600
        finally:
            kernel32.CloseHandle(handle)
    try:
        return os.stat(f"/proc/{int(pid)}").st_mtime
    except OSError:
        return None


def _could_be_watcher(pid: int, ready: Path, exe_name: str) -> bool:
    """False when the PID in a ready marker plainly is not that watcher.

    Nothing removes the marker when CODESYS crashes or the PC restarts, and
    Windows hands old PIDs to new programs. A PID that merely exists is
    therefore not proof: before this check a stale marker could get an
    unrelated program adopted as the watcher and then killed as "hung".
    A program that cannot be inspected is given the benefit of the doubt;
    it is never killed for it (see `WatcherProcess.spawned_by_server`).
    """
    image = _pid_image(pid)
    if image is not None and image != exe_name.lower():
        return False
    started = _pid_started_at(pid)
    if started is not None:
        try:
            written = ready.stat().st_mtime
        except OSError:
            return True
        # The watcher writes the marker after CODESYS has started, so a
        # process younger than the marker is a different one.
        if started > written + 5.0:
            return False
    return True


def _kill_pid(pid: int) -> None:
    """Forcefully terminate a process by PID. Best-effort."""
    if not pid or pid <= 0:
        return
    if sys.platform == "win32":
        import ctypes

        PROCESS_TERMINATE = 0x0001
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_TERMINATE, False, int(pid))
        if handle:
            try:
                kernel32.TerminateProcess(handle, 1)
            finally:
                kernel32.CloseHandle(handle)
    else:
        try:
            os.kill(int(pid), 9)
        except OSError:
            pass


# Standard Win32 dialog window class. A visible top-level "#32770" owned by the
# CODESYS process is almost always a modal that's blocking the script thread.
_WIN32_DIALOG_CLASS = "#32770"


def capture_windows(pid: int) -> list[dict]:
    """Enumerate visible top-level windows owned by `pid` (Windows only).

    Returns a list of {title, class_name, is_dialog}. Used to explain a hang:
    when the watcher's primary thread is wedged, it's nearly always sitting
    behind a modal dialog, and the dialog's title is the single most useful
    breadcrumb we can hand the LLM/user ("CODESYS is asking: 'Download missing
    libraries?'"). Returns [] off-Windows or on any failure.
    """
    if sys.platform != "win32" or not pid:
        return []
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:
        return []

    user32 = ctypes.windll.user32
    found: list[dict] = []

    WNDENUMPROC = ctypes.WINFUNCTYPE(
        wintypes.BOOL, wintypes.HWND, wintypes.LPARAM
    )

    def _cb(hwnd, _lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            owner_pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner_pid))
            if owner_pid.value != int(pid):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            title_buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, title_buf, length + 1)
            cls_buf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cls_buf, 256)
            title = title_buf.value
            cls = cls_buf.value
            # Skip the empty-titled main shell windows that aren't dialogs.
            is_dialog = cls == _WIN32_DIALOG_CLASS
            if title or is_dialog:
                found.append(
                    {"title": title, "class_name": cls, "is_dialog": is_dialog}
                )
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:
        return []
    return found


def _dialog_details(pid: int) -> list[dict]:
    """For each #32770 dialog owned by `pid`, read its message text and button
    labels. Returns [{hwnd, text, buttons: [{hwnd, label}]}]. Windows only."""
    if sys.platform != "win32" or not pid:
        return []
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:
        return []

    user32 = ctypes.windll.user32
    dialogs: list[dict] = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _text(h) -> str:
        n = user32.GetWindowTextLengthW(h)
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(h, buf, n + 1)
        return buf.value

    def _cls(h) -> str:
        buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(h, buf, 256)
        return buf.value

    def _top_cb(hwnd, _l):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value != int(pid) or _cls(hwnd) != _WIN32_DIALOG_CLASS:
                return True
            buttons: list[dict] = []
            statics: list[str] = []

            ENUMCHILD = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

            def _child_cb(ch, _l2):
                c = _cls(ch)
                t = _text(ch)
                if c == "Button" and t.strip():
                    buttons.append({"hwnd": ch, "label": t.replace("&", "").strip()})
                elif c == "Static" and t.strip():
                    statics.append(t)
                return True

            user32.EnumChildWindows(hwnd, ENUMCHILD(_child_cb), 0)
            dialogs.append({
                "hwnd": hwnd,
                "title": _text(hwnd),
                "text": " ".join(statics)[:500],
                "buttons": buttons,
            })
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(WNDENUMPROC(_top_cb), 0)
    except Exception:
        return []
    return dialogs


def describe_dialogs(pid: int) -> dict:
    """Summarize any modal dialogs blocking the CODESYS process.

    Returns {dialog_count, dialogs: [{title, text, buttons}], all_windows}.
    `dialogs` is the filtered list of "#32770" modals with their message text
    and button labels — the LLM should surface these. Empty when nothing's
    blocking.
    """
    windows = capture_windows(pid)
    details = _dialog_details(pid)
    return {
        "dialog_count": len(details),
        "dialogs": [
            {"title": d["title"], "text": d["text"],
             "buttons": [b["label"] for b in d["buttons"]]}
            for d in details
        ],
        "all_windows": windows,
    }


# Buttons that are safe to auto-click on the watcher's OWN dialogs during a
# scripted op (no human present). Ordered by preference. We confirm/proceed —
# we never auto-click No/Cancel/Abort, so a dialog we don't understand is left
# alone and surfaced via diagnose instead.
_SAFE_DIALOG_BUTTONS = ("Yes", "OK", "Continue", "Save")

# If a dialog's message contains any of these, DO NOT auto-confirm it — even
# "Yes" could be destructive. Leave it for diagnose to surface so a human (or
# an explicit tool call) decides. Confirming "upgrade storage format" is safe;
# confirming "delete/overwrite/erase" is not something to do behind the user's
# back.
_DESTRUCTIVE_DIALOG_WORDS = (
    "delete", "remove", "erase", "overwrite", "format", "reset to",
    "discard", "factory", "wipe", "permanently",
    # Prompts that act on a controller. Confirming one of these starts a
    # download, changes running code or moves a machine, which is for the
    # caller to decide through the tool's own `confirm`, never for a
    # background click.
    "download", "online change", "log in", "login", "logout", "force",
    "boot application", "start the application", "stop the application",
    "running", "plc", "controller",
)

# Wording that contains one of the words above without meaning it. "format" is
# there for prompts that format something; "storage format" is the name of the
# project file format, and the prompt about upgrading it is the very one this
# guard exists to confirm. That prompt is a plain message box whose text can
# be read, so the word alone made the guard skip it and the op behind it
# blocked: creating a project from the Standard template on SP19, creating a
# symbol configuration on SP20.
_HARMLESS_DIALOG_PHRASES = (
    "storage format",
    # Fetching libraries from the repository, not a download to a PLC.
    "download missing libraries",
)


def _looks_destructive(text: str) -> bool:
    """True if a dialog's message must not be confirmed unattended."""
    low = (text or "").lower()
    for phrase in _HARMLESS_DIALOG_PHRASES:
        low = low.replace(phrase, " ")
    return any(word in low for word in _DESTRUCTIVE_DIALOG_WORDS)


def dismiss_dialogs(pid: int, prefer: tuple[str, ...] = _SAFE_DIALOG_BUTTONS,
                    still: Callable[[], bool] | None = None) -> list[dict]:
    """Click a safe default button on each of the watcher's modal dialogs.

    These dialogs are raised by OUR scripted operations (storage-format
    upgrade, save confirmations), not by a user — so auto-confirming the
    default is the right move for unattended automation. Dialogs whose text
    looks destructive are skipped (never auto-confirmed). `still` is asked
    once more just before a click. Returns a list of {title, clicked} for
    each dialog acted on. Windows only; best-effort.
    """
    if sys.platform != "win32":
        return []
    import ctypes

    BM_CLICK = 0x00F5
    user32 = ctypes.windll.user32
    acted: list[dict] = []
    for d in _dialog_details(pid):
        text = (d.get("text") or "").strip()
        if not text:
            # Not a plain message box, or one whose text could not be read.
            # Clicking "Yes" on a question nobody has seen is a guess.
            acted.append({"title": d["title"], "clicked": None,
                          "reason": "skipped: the message could not be read",
                          "buttons": [b["label"] for b in d["buttons"]]})
            continue
        if _looks_destructive((d.get("title") or "") + " " + text):
            acted.append({"title": d["title"], "clicked": None,
                          "reason": "skipped: potentially destructive",
                          "buttons": [b["label"] for b in d["buttons"]]})
            continue
        labels = {b["label"].lower(): b["hwnd"] for b in d["buttons"]}
        chosen = None
        for pref in prefer:
            if pref.lower() in labels:
                chosen = (pref, labels[pref.lower()])
                break
        if chosen is None:
            # Unknown dialog — don't guess. Leave it for diagnose to surface.
            acted.append({"title": d["title"], "clicked": None,
                          "buttons": [b["label"] for b in d["buttons"]]})
            continue
        if still is not None and not still():
            acted.append({"title": d["title"], "clicked": None,
                          "reason": "skipped: no command is waiting on it any more",
                          "buttons": [b["label"] for b in d["buttons"]]})
            continue
        try:
            user32.SendMessageW(chosen[1], BM_CLICK, 0, 0)
            acted.append({"title": d["title"], "clicked": chosen[0]})
        except Exception:
            acted.append({"title": d["title"], "clicked": None})
    return acted


def _quote_value(value: str) -> str:
    """Quote a command-line VALUE (never the whole `--flag=` token).

    CODESYS parses the raw command line and expects the quoting to sit
    around the value: `--profile="CODESYS V3.5 SP22 Patch 4"`. A value with
    no whitespace is left alone; a value that already contains a quote is
    rejected rather than silently mangled.
    """
    if '"' in value:
        raise ValueError(f"command-line value contains a quote: {value!r}")
    if not value:
        return '""'
    if any(ch in value for ch in " \t"):
        return f'"{value}"'
    return value


@dataclass
class CodesysInstall:
    key: str               # e.g. "CODESYS 3.5 SP22 (64 bit)"
    version: str           # e.g. "Patch 0" / "3.5.22.0"
    install_dir: Path      # e.g. D:\Program Files\CODESYS 3.5.22.0\CODESYS
    exe: Path              # <install_dir>\Common\CODESYS.exe
    profile: Path          # <install_dir>\Profiles\CODESYS V3.5 SP22.profile.xml
    sp: int                # service-pack number (e.g. 22)
    patch: int             # patch number (e.g. 0)
    additional_folder: Path | None = None

    def profile_name(self) -> str:
        """Name as expected by `--profile=...`. Stripped of `.profile.xml`."""
        return self.profile.stem.replace(".profile", "")


# The CODESYS Script Engine ships as a plugin under this GUID, installed by
# the "CODESYS Scripting" package. An installation without it cannot run
# `--runscript`. With `--noUI` CODESYS says so on stderr and exits 0; with the
# UI it says so in a dialog and then opens the IDE with no script running.
# Either way the only symptom on this side is a watcher that never signals
# ready.
SCRIPT_ENGINE_PLUGIN_GUID = "dc937c18-e9f0-434d-85b7-1b8f499e378a"

# CODESYS explains some startup failures on stderr and nowhere else, e.g.
# "there is no script engine implementation available" or "you must specify a
# profile". It is kept in the workdir so the error a tool call returns can
# quote it instead of guessing.
STDERR_LOG_NAME = "codesys.stderr.log"


def read_stderr_tail(path: Path, max_chars: int = 600) -> str:
    """The last thing CODESYS wrote to stderr, as one line, or ""."""
    try:
        raw = path.read_bytes()
    except OSError:
        return ""
    for encoding in ("utf-8", "mbcs", "latin-1"):
        try:
            text = raw.decode(encoding)
            break
        except (UnicodeDecodeError, LookupError):
            continue
    text = " ".join(text.split())
    return text[-max_chars:]


def _plugin_roots(install: "CodesysInstall") -> list[Path]:
    """Directories that can hold the plugins `install` loads.

    A normal install keeps them at `<install>/PlugIns`. An installation made
    by the CODESYS Installer keeps the add-on ones, the Script Engine among
    them, in an instance folder `<install>/AdditionalFolders/<name>`, which is
    what `--additionalfolder` selects.

    When no instance folder is known, every instance folder is searched.
    CODESYS falls back to the `Default` instance when it is started without
    `--additionalfolder`, so a CODESYS_PROFILE naming the base profile at
    `<install>/Profiles` still gets its Script Engine from
    `AdditionalFolders/Default`. Looking only at `<install>/PlugIns` there
    would report the engine missing on an install where it works.
    """
    roots = [install.install_dir]
    if install.additional_folder:
        roots.append(install.additional_folder)
    else:
        try:
            roots.extend(sorted(
                p for p in (install.install_dir / "AdditionalFolders").iterdir()
                if p.is_dir()
            ))
        except OSError:
            pass
    return [root / "PlugIns" for root in roots]


def script_engine_versions(install: "CodesysInstall") -> list[str] | None:
    """ScriptEngine plugin versions available to `install`.

    An empty list means the plugin directory exists but holds no Script
    Engine. None means no plugin directory could be inspected at all, so the
    question is unanswered -- the caller must not turn that into a diagnosis.

    Verified against four installs on one machine: 3.5.22.10 -> 4.2.0.0,
    3.5.20.10 -> 4.1.0.0, 3.5.19.70 -> 4.1.0.0, each matching the version the
    running watcher reports, and 3.5.22.60 -> absent, which is exactly the
    install whose watcher never comes up.
    """
    looked = False
    found: list[str] = []
    for plugins in _plugin_roots(install):
        try:
            if not plugins.is_dir():
                continue
            looked = True
            engine = plugins / SCRIPT_ENGINE_PLUGIN_GUID
            if engine.is_dir():
                found.extend(sorted(d.name for d in engine.iterdir() if d.is_dir()))
        except OSError:
            continue
    if not looked:
        return None
    return found


def scripting_advice(install: "CodesysInstall") -> str | None:
    """A sentence naming the missing Script Engine, or None if that isn't it.

    Returns None both when the Script Engine IS present and when the check
    could not run, so a startup failure is never misattributed to this.
    """
    versions = script_engine_versions(install)
    if versions is None or versions:
        return None
    return (
        f"The CODESYS Script Engine is not installed for "
        f"'{install.profile_name()}', so CODESYS cannot run --runscript and "
        f"the watcher never starts. Install the 'CODESYS Scripting' package "
        f"into this installation with the CODESYS Installer, or point --sp / "
        f"CODESYS_PROFILE at an installation that has it."
    )


def _additional_folder(entry: dict, install_path: Path) -> Path | None:
    """The `--additionalfolder` argument for this install, or None.

    An installation made by the CODESYS Installer keeps each instance's
    profile, add-on plugins and package database in a folder of its own,
    `<root>\\AdditionalFolders\\<name>`, apart from the binaries under
    `RootDirectory`. APInstaller reports that folder as `InstallationPath`
    (issue #1: SP19 Patch 7), and `--additionalfolder` tells CODESYS which
    instance to start. The Installer's own shortcuts pass the flag for these
    installs and for no others; this does the same.

    The flag is not what makes the first instance launch. CODESYS falls back
    to `Default` when it is absent: SP19 P7 and SP20 P1 both run the watcher
    without it, with and without the UI. The CODESYS documentation calls for
    it once an installation has more than one instance, which could not be
    tried here, so it is passed to name the instance rather than assume it.

    Returning None for the ordinary case matters: passing the flag when
    `InstallationPath` already IS the install root would change the command
    line for every install that works today.
    """
    raw_install = entry.get("InstallationPath")
    if not raw_install:
        return None
    candidate = Path(raw_install)
    return None if candidate == install_path else candidate


def _parse_installations(raw: str) -> list[CodesysInstall]:
    out: list[CodesysInstall] = []
    data = json.loads(raw)
    for entry in data:
        pid = entry.get("ProductId") or {}
        gen = (pid.get("Generation") or "").strip()      # "3.5.22.0"
        key = (pid.get("KeyString") or "").strip()       # "CODESYS 3.5 SP22 (64 bit)"
        ver = (pid.get("VersionString") or "").strip()   # "Patch 1"
        install_dir = entry.get("InstallationPath") or entry.get("RootDirectory")
        profiles = entry.get("ProfileFiles") or []
        if not (install_dir and profiles):
            continue
        install_path = Path(install_dir)
        exe = install_path / "Common" / "CODESYS.exe"
        if not exe.exists() and entry.get("RootDirectory"):
            root_path = Path(entry["RootDirectory"])
            if (root_path / "Common" / "CODESYS.exe").exists():
                install_path = root_path
                exe = root_path / "Common" / "CODESYS.exe"
        if not exe.exists():
            continue
        # SP comes from "3.5.<sp>.<patch>" generation but the patch field there
        # is always 0 — the real patch number lives in Setup.Version.Patch.
        sp = 0
        patch = 0
        parts = gen.split(".")
        if len(parts) >= 3:
            try:
                sp = int(parts[2])
            except ValueError:
                pass
        setup = entry.get("Setup") or {}
        setup_ver = setup.get("Version") or {}
        try:
            patch = int(setup_ver.get("Patch") or 0)
        except (TypeError, ValueError):
            patch = 0
        add_folder = _additional_folder(entry, install_path)
        out.append(
            CodesysInstall(
                key=key,
                version=ver,
                install_dir=install_path,
                exe=exe,
                profile=Path(profiles[0]),
                sp=sp,
                patch=patch,
                additional_folder=add_folder,
            )
        )
    return out


def discover_installs() -> list[CodesysInstall]:
    """Return all CODESYS installs known to APInstaller, sorted newest-first."""
    if not APINSTALLER_CLI.exists():
        log.warning("APInstaller not found at %s — falling back to none.", APINSTALLER_CLI)
        return []
    try:
        proc = subprocess.run(
            [str(APINSTALLER_CLI), "--getInstallations"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        log.error("APInstaller probe failed: %s", exc)
        return []
    if proc.returncode != 0:
        log.error("APInstaller exited %d: %s", proc.returncode, proc.stderr.strip())
        return []
    try:
        installs = _parse_installations(proc.stdout)
    except (ValueError, KeyError) as exc:
        log.error("APInstaller JSON parse failed: %s", exc)
        return []
    installs.sort(key=lambda i: (i.sp, i.patch), reverse=True)
    return installs


def _explicit_additional_folder(exe: Path, profile: Path) -> Path | None:
    """Derive `--additionalfolder` for an explicit CODESYS_EXE/_PROFILE pair.

    Discovery is bypassed on this path, so the APInstaller metadata that
    `_additional_folder` reads is not available. The layout is recoverable
    from the profile instead: a profile under
    `<root>\\AdditionalFolders\\<name>\\Profiles\\x.profile.xml` belongs to
    the instance `<root>\\AdditionalFolders\\<name>`, and that is the folder
    to pass.

    A profile that already lives under the exe's install root names no
    instance, so nothing is passed and CODESYS picks its own default.
    """
    folder = profile.parent.parent          # strip `Profiles/x.profile.xml`
    install_root = exe.parent.parent        # strip `Common/CODESYS.exe`
    if folder == install_root:
        return None
    if "additionalfolders" not in (part.lower() for part in folder.parts):
        return None
    return folder


def _first_scriptable(candidates: list[CodesysInstall]) -> CodesysInstall:
    """The newest of `candidates` that can run the watcher script.

    `candidates` is newest-first. An install known to have no Script Engine
    cannot host the watcher at all, so a newer one of those must not shadow an
    older one that works: with SP22 Patch 6 installed without the CODESYS
    Scripting package beside a working SP22 Patch 1, `--sp 22` has to mean
    Patch 1.

    An install whose plugins could not be inspected counts as usable. If none
    is usable the newest is returned, so that the startup error names the
    missing package.
    """
    for index, inst in enumerate(candidates):
        if script_engine_versions(inst) != []:
            for skipped in candidates[:index]:
                log.warning(
                    "skipping %s: it has no CODESYS Scripting package; "
                    "using %s.",
                    skipped.profile_name(), inst.profile_name(),
                )
            return inst
    return candidates[0]


def pick_install(
    prefer_sp: int | None = None,
    explicit_exe: Path | None = None,
    explicit_profile: Path | None = None,
) -> CodesysInstall:
    """Choose which CODESYS to drive. Raises if none found."""

    # 1. Fully explicit override
    if explicit_exe and explicit_profile:
        if not explicit_exe.exists():
            raise FileNotFoundError(f"CODESYS_EXE does not exist: {explicit_exe}")
        if not explicit_profile.exists():
            raise FileNotFoundError(f"CODESYS_PROFILE does not exist: {explicit_profile}")
        return CodesysInstall(
            key="explicit",
            version="explicit",
            install_dir=explicit_exe.parent.parent,
            exe=explicit_exe,
            profile=explicit_profile,
            sp=prefer_sp or 0,
            patch=0,
            additional_folder=_explicit_additional_folder(
                explicit_exe, explicit_profile
            ),
        )

    installs = discover_installs()
    if not installs:
        raise RuntimeError(
            "No CODESYS installations found. Install CODESYS via APInstaller, "
            "or set CODESYS_EXE and CODESYS_PROFILE."
        )

    if prefer_sp is not None:
        matching = [inst for inst in installs if inst.sp == prefer_sp]
        if not matching:
            raise RuntimeError(
                f"No CODESYS SP{prefer_sp} install found. Available: "
                + ", ".join(f"SP{i.sp}P{i.patch}" for i in installs)
            )
        return _first_scriptable(matching)

    return _first_scriptable(installs)


# ---------------------------------------------------------------------------


@dataclass
class WatcherProcess:
    install: CodesysInstall
    workdir: Path
    proc: subprocess.Popen | None = None
    # When we adopt a watcher spawned by a previous host run, we only have its
    # PID (read from watcher.ready), not a Popen handle. `pid` is the source of
    # truth for liveness in that case.
    pid: int | None = None
    adopted: bool = False
    # time.monotonic() at spawn, for a watcher this host started. Lets a later
    # call tell "still starting" from "the startup timeout has come and gone".
    spawned_at: float | None = None
    # For an adopted watcher: True when a server like this one launched that
    # CODESYS (it left a `watcher.owner` record). False means someone started
    # it by hand, in their own desktop session, and may be working in it.
    spawned_by_server: bool = False
    # The mode this CODESYS was started for. Only used until its heartbeat
    # says which one runs.
    ide_mode: str = "online"

    def running_mode(self) -> str:
        """The mode the watcher itself last reported: "online" or "shared".

        A heartbeat that cannot be read at this moment leaves the last
        answer standing. A watcher from before the modes reports none: it
        only has the online one.
        """
        hb = self.heartbeat()
        if hb is not None:
            self.ide_mode = "shared" if hb.get("mode") == "shared" else "online"
        return self.ide_mode

    @property
    def may_be_killed(self) -> bool:
        """Whether this server may terminate the process when it hangs.

        A CODESYS that a person started is theirs: it can hold unsaved work
        and a dialog they are in the middle of answering. That one is only
        ever reported as not answering, never killed. The same goes for any
        CODESYS in shared mode, where a person works in the window: a long
        command of theirs can stop the heartbeat too.
        """
        if self.running_mode() == "shared":
            return False
        return (not self.adopted) or self.spawned_by_server

    @property
    def ready_marker(self) -> Path:
        return self.workdir / "watcher.ready"

    @property
    def heartbeat_file(self) -> Path:
        return self.workdir / "watcher.heartbeat"

    @property
    def stop_sentinel(self) -> Path:
        return self.workdir / "STOP"

    @property
    def stderr_log(self) -> Path:
        """What CODESYS itself printed to stderr since it was spawned."""
        return self.workdir / STDERR_LOG_NAME

    def is_running(self) -> bool:
        if self.proc is not None:
            return self.proc.poll() is None
        if self.pid is not None:
            return _pid_alive(self.pid)
        return False

    def kill(self) -> None:
        if self.proc is not None:
            try:
                self.proc.kill()
            except OSError:
                pass
        elif self.pid is not None:
            _kill_pid(self.pid)

    def heartbeat(self) -> dict | None:
        """Read the watcher's heartbeat record, or None if absent/unreadable."""
        try:
            raw = self.heartbeat_file.read_text(encoding="utf-8")
            return json.loads(raw)
        except (OSError, ValueError):
            return None

    def liveness(self) -> str:
        """Classify the watcher: 'dead', 'hung', or 'healthy'.

        - dead   : the OS process is gone.
        - hung   : process alive but the heartbeat says it's wedged — idle and
                   silent past HEARTBEAT_IDLE_STALE_S, or busy past the op's own
                   deadline + grace.
        - healthy: process alive and heartbeat fresh (or no heartbeat yet, e.g.
                   just-spawned and still starting — callers gate on the ready
                   marker separately).
        """
        if not self.is_running():
            return "dead"
        hb = self.heartbeat()
        if hb is None:
            # No heartbeat file yet. Treat as healthy here; ready-marker logic
            # handles the startup window.
            return "healthy"
        now = time.time()
        ts = float(hb.get("ts") or 0)
        state = hb.get("state") or "idle"
        if state == "busy":
            started = float(hb.get("op_started_ts") or ts)
            deadline = float(hb.get("deadline_s") or 120.0)
            if (now - started) > (deadline + HEARTBEAT_BUSY_GRACE_S):
                return "hung"
            return "healthy"
        if state == "stopped":
            return "hung"       # the watcher ended and CODESYS stayed open
        # idle
        if (now - ts) > HEARTBEAT_IDLE_STALE_S:
            return "hung"
        return "healthy"


class WatcherManager:
    """Lifecycle owner for the CODESYS watcher process.

    Responsibilities:
      - Locate CODESYS install + profile.
      - Copy/locate the watcher.py to a path CODESYS can read.
      - Spawn CODESYS.exe --runscript --scriptargs=<workdir>.
      - Wait for watcher.ready marker.
      - Soft-stop via STOP sentinel; hard-kill on timeout.
    """

    def __init__(
        self,
        workdir: Path,
        watcher_script: Path,
        install: CodesysInstall,
        startup_timeout_s: float = 90.0,
        show_ide: bool = True,
        ide_mode: str = "online",
    ):
        self.workdir = Path(workdir).resolve()
        # Source watcher.py — may live on a UNC / shared-folder path when the
        # package is installed editably from a VM-mounted dir. We stage the
        # whole scripts/ tree to a local path under workdir before each start
        # so CODESYS reads from a stable local C:\ location.
        self.watcher_script = Path(watcher_script).resolve()
        self._staged_watcher_script: Path | None = None
        self.install = install
        self.startup_timeout_s = startup_timeout_s
        self.show_ide = show_ide
        # The mode asked for: by the start switch, later by set_mode. A
        # CODESYS this server starts is started in it. What really runs is
        # what the watcher reports (WatcherProcess.running_mode).
        self.ide_mode = ide_mode
        self._process: WatcherProcess | None = None
        self._start_lock: asyncio.Lock | None = None
        self._dialog_guard: asyncio.Task | None = None
        # How long past the startup timeout another server's start is waited
        # for before it is taken to be stuck.
        self.start_claim_grace_s = 120.0
        # Set by the server: True while a tool call is waiting on CODESYS.
        # The dialog guard only clicks then (see `_guard_should_act`).
        self.command_in_flight: Callable[[], bool] | None = None

    async def ensure_started(self) -> WatcherProcess:
        """Idempotent + concurrency-safe: ensure a HEALTHY watcher is running.

        Cheap fast-path when the tracked watcher is alive and its heartbeat is
        fresh (no lock acquired). Otherwise the slow path is serialized so
        concurrent callers don't race the spawn:
          - dead   → respawn (or adopt a watcher from a prior host run)
          - hung   → kill + respawn
          - healthy→ return it
        """
        wp = self._process
        if wp is not None:
            state = wp.liveness()
            if state == "healthy":
                return wp
            if state == "hung":
                if not wp.may_be_killed:
                    raise WatcherUnresponsive(self._unresponsive_message(wp))
                log.warning(
                    "watcher (pid=%s) appears hung; killing and respawning.",
                    wp.pid or (wp.proc.pid if wp.proc else "?"),
                )
                wp.kill()
                self._process = None
            else:  # dead
                self._process = None
        # Lazily build the lock on the running loop to avoid binding it to a
        # loop that's already closed (e.g. if _serve is re-entered).
        if self._start_lock is None:
            self._start_lock = asyncio.Lock()
        async with self._start_lock:
            # Re-check under the lock — another caller may have just recovered.
            wp = self._process
            if wp is not None and wp.liveness() == "healthy":
                return wp
            return await self.start()

    def _prepare_workdir(self) -> None:
        self.workdir.mkdir(parents=True, exist_ok=True)
        (self.workdir / "commands").mkdir(exist_ok=True)
        (self.workdir / "results").mkdir(exist_ok=True)
        # Clear stale markers from previous runs
        for stale in ("watcher.ready", "watcher.heartbeat", "watcher.owner",
                      "STOP", STDERR_LOG_NAME):
            p = self.workdir / stale
            if p.exists():
                try:
                    p.unlink()
                except OSError:
                    pass
        # Commands a server left behind when it was killed must not run in
        # the CODESYS that is about to start: nobody is waiting for them.
        dropped = purge_dead_commands(self.workdir / "commands", _pid_alive)
        if dropped:
            log.warning(
                "dropped %d queued command(s) whose sender is gone.", len(dropped)
            )
        self._stage_scripts()

    def _stage_scripts(self) -> None:
        """Copy the watcher scripts/ tree to a LOCAL path so CODESYS reads from
        C:\\ rather than a UNC/VM-shared mount. CODESYS `--runscript` silently
        fails to execute from `\\\\host\\share\\...`, so a local staged copy is
        required, not an optimization.

        On kill+respawn, the dying process can hold a lock on <workdir>/_scripts
        for ~1s. Falling back to the UNC source path reintroduces the flakiness
        staging exists to avoid, so the fallback order is:
          1. Refresh <workdir>/_scripts (retry a few times for lock release).
          2. If that fails but a previous staged copy exists, reuse it (stale
             but local and runnable).
          3. Stage to a fresh timestamped dir (sidesteps the locked one).
          4. Only as a last resort use the UNC source path.
        """
        source_dir = self.watcher_script.parent
        staged_dir = self.workdir / "_scripts"
        last_exc: Exception | None = None

        # 1. Try to refresh the canonical _scripts dir, retrying through the
        #    brief window where a just-killed watcher still holds file locks.
        for _ in range(3):
            try:
                if staged_dir.exists():
                    shutil.rmtree(staged_dir)
                shutil.copytree(source_dir, staged_dir)
                self._staged_watcher_script = staged_dir / self.watcher_script.name
                log.info("staged watcher scripts to %s", staged_dir)
                self._cleanup_alt_staging()
                return
            except OSError as exc:
                last_exc = exc
                time.sleep(0.5)

        # 2. Refresh failed (the dir is locked, e.g. AppContainer holding the
        #    old .pyc files). Stage to a FRESH timestamped dir — this always
        #    contains current code, sidestepping the locked _scripts. Preferred
        #    over reusing the existing copy, which may be stale after an edit.
        alt_dir = self.workdir / ("_scripts_%d" % int(time.time()))
        try:
            shutil.copytree(source_dir, alt_dir)
            self._staged_watcher_script = alt_dir / self.watcher_script.name
            log.warning(
                "could not refresh %s (%s); staged to fresh dir %s.",
                staged_dir, last_exc, alt_dir,
            )
            self._cleanup_alt_staging(keep=alt_dir)
            return
        except OSError as exc:
            last_exc = exc

        # 3. Couldn't make a fresh copy at all. Reuse an existing staged copy if
        #    present (stale but local and runnable) before resorting to UNC.
        existing = staged_dir / self.watcher_script.name
        if existing.exists():
            log.warning("reusing existing staged copy at %s (%s).", existing, last_exc)
            self._staged_watcher_script = existing
            return

        # 4. Last resort: UNC source path (flaky, but better than not running).
        log.warning(
            "all local staging failed (%s); falling back to source path %s",
            last_exc, source_dir,
        )
        self._staged_watcher_script = self.watcher_script

    def _cleanup_alt_staging(self, keep: Path | None = None) -> None:
        """Best-effort removal of stale `_scripts_<ts>` dirs from prior spawns
        so they don't accumulate. Skips `keep` and silently ignores locked ones."""
        try:
            for child in self.workdir.glob("_scripts_*"):
                if keep is not None and child == keep:
                    continue
                try:
                    shutil.rmtree(child)
                except OSError:
                    pass
        except OSError:
            pass

    def _build_command(self) -> str:
        """Build the raw command line used to launch CODESYS.

        This is a single string, NOT an argv list: CODESYS parses the raw
        command line (GetCommandLine), so the quoting style is part of the
        contract with the IDE.

        Why not `subprocess.Popen([...])`: list2cmdline wraps a token in
        quotes when it contains a space — so `--profile=CODESYS V3.5 SP22
        Patch 4` becomes `"--profile=CODESYS V3.5 SP22 Patch 4"`, i.e. the
        WHOLE token is quoted. CODESYS' profile lookup then fails, and in
        `--noUI` mode it aborts with "it must specify a profile" (exit 1).
        Quoting only the VALUE (`--profile="NAME"`) is what CODESYS expects.
        """
        script_path = self._staged_watcher_script or self.watcher_script
        parts = [
            _quote_value(str(self.install.exe)),
            f"--profile={_quote_value(self.install.profile_name())}",
        ]
        if self.install.additional_folder:
            parts.append(
                f"--additionalfolder="
                f"{_quote_value(str(self.install.additional_folder))}"
            )
        parts.extend([
            f"--runscript={_quote_value(str(script_path))}",
            f"--scriptargs={_quote_value(str(self.workdir))}",
        ])
        if not self.show_ide:
            parts.append("--noUI")
        return " ".join(parts)

    def _find_existing_watcher(self) -> WatcherProcess | None:
        """Return a handle to ANY watcher already owning this workdir, whether
        healthy or hung — based purely on a live PID in watcher.ready.

        Critical invariant: there must never be two watchers on one workdir
        (they race for command files and corrupt each other's results). So we
        never spawn alongside an existing live watcher — the caller either
        adopts it (if healthy) or kills it first (if hung) before spawning.
        Must run BEFORE _prepare_workdir (which wipes watcher.ready).
        """
        ready = self.workdir / "watcher.ready"
        try:
            marker = json.loads(ready.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        try:
            pid = int(marker.get("pid") or 0)
        except (TypeError, ValueError, AttributeError):
            return None
        if not pid or not _pid_alive(pid):
            return None
        if not _could_be_watcher(pid, ready, self.install.exe.name):
            log.warning(
                "watcher.ready names pid=%s, which is not the CODESYS that "
                "wrote it (the marker is stale); ignoring it.", pid,
            )
            return None
        return WatcherProcess(
            install=self.install, workdir=self.workdir, pid=pid, adopted=True,
            spawned_by_server=self._owner_record_names(pid),
        )

    @property
    def _owner_file(self) -> Path:
        return self.workdir / "watcher.owner"

    def _owner_record_names(self, pid: int) -> bool:
        """True if a server launched the CODESYS with this PID on this workdir."""
        try:
            record = json.loads(self._owner_file.read_text(encoding="utf-8"))
            return int(record.get("codesys_pid") or 0) == int(pid)
        except (OSError, ValueError, TypeError, AttributeError):
            return False

    def running_watcher(self) -> WatcherProcess | None:
        """The CODESYS on this workdir, attached to already or not, or None.
        Does not start or attach to anything."""
        wp = self._process
        if wp is not None and wp.is_running():
            return wp
        return self._find_existing_watcher()

    def _unresponsive_message(self, wp: WatcherProcess) -> str:
        hb = wp.heartbeat() or {}
        silent = ""
        try:
            silent = f" for {time.time() - float(hb.get('ts') or 0):.0f}s"
        except (TypeError, ValueError):
            pass
        if wp.running_mode() == "shared":
            if hb.get("state") == "stopped":
                return (
                    f"The watcher in this CODESYS (pid {self._pid_of(wp)}) was stopped, so "
                    f"no tool can reach it. CODESYS is left open, because a person may be "
                    f"working in it. Ask the user to save their work and close it. The next "
                    f"call then starts a new one."
                )
            return (
                f"CODESYS (pid {self._pid_of(wp)}) is in shared mode and has not answered"
                f"{silent}. It is left running, because a person may be working in it. "
                f"Something long that they started can be the reason: ask them, and try "
                f"again. codesys.diagnose lists any open dialog."
            )
        return (
            f"The CODESYS this server is attached to (pid {wp.pid}) was "
            f"started outside it and has not answered{silent}. It is left "
            f"running, because it may hold unsaved work or a dialog someone is "
            f"answering. Look at its window (codesys.diagnose lists any open "
            f"dialog), close the dialog or close that CODESYS, then retry."
        )

    @property
    def _start_marker(self) -> Path:
        return self.workdir / "watcher.starting"

    async def _claim_start(self) -> None:
        """Take the right to start CODESYS on this workdir, across processes.

        Two servers on one workdir (Claude Desktop and Claude Code share the
        default one) each used to see "no watcher yet" during the long
        startup, and each spawned a CODESYS on it. The asyncio lock only
        serializes callers inside one server; this marker does it between
        servers. A server that finds it held waits, then adopts the watcher
        the holder brought up.
        """
        patience = self.startup_timeout_s + self.start_claim_grace_s
        give_up = time.monotonic() + patience
        while True:
            try:
                fd = os.open(
                    str(self._start_marker),
                    os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                )
            except FileExistsError:
                pass
            except OSError:
                return   # cannot write the marker: carry on without it
            else:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump({"host_pid": os.getpid(), "ts": time.time()}, f)
                return
            holder, age = 0, 0.0
            try:
                record = json.loads(self._start_marker.read_text(encoding="utf-8"))
                holder = int(record.get("host_pid") or 0)
                age = time.time() - float(record.get("ts") or 0)
            except (OSError, ValueError, TypeError, AttributeError):
                # Just created and not written yet, or damaged: judge by age.
                try:
                    age = time.time() - self._start_marker.stat().st_mtime
                except OSError:
                    continue   # gone again: try to take it
                holder = 0 if age > 5.0 else -1
            stale = (
                holder == os.getpid()
                or (holder >= 0 and not _pid_alive(holder))
                or age > patience
            )
            if stale:
                try:
                    self._start_marker.unlink()
                except OSError:
                    pass
                continue
            if time.monotonic() >= give_up:
                raise TimeoutError(
                    f"another server (pid {holder}) has been starting CODESYS "
                    f"on {self.workdir} for {age:.0f}s. Give this server its "
                    f"own --workdir, or stop the other one."
                )
            await asyncio.sleep(0.5)

    def _release_start(self) -> None:
        try:
            record = json.loads(self._start_marker.read_text(encoding="utf-8"))
            if int(record.get("host_pid") or 0) != os.getpid():
                return
            self._start_marker.unlink()
        except (OSError, ValueError, TypeError, AttributeError):
            pass

    async def start(self) -> WatcherProcess:
        if self._process and self._process.is_running():
            return self._process
        await self._claim_start()
        try:
            return await self._start_claimed()
        finally:
            self._release_start()

    async def _start_claimed(self) -> WatcherProcess:
        # Never spawn a second watcher on the same workdir. If one is already
        # running, adopt it (healthy) or kill it (hung) — then spawn only if
        # there's nothing live to take over.
        existing = self._find_existing_watcher()
        if existing is not None:
            state = existing.liveness()
            if state == "healthy":
                log.info("adopting existing healthy watcher pid=%s", existing.pid)
                self._process = existing
                return existing
            if not existing.may_be_killed:
                raise WatcherUnresponsive(self._unresponsive_message(existing))
            log.warning(
                "existing watcher pid=%s is %s; killing before respawn.",
                existing.pid, state,
            )
            existing.kill()
            # Give the OS a moment to release the process + file handles.
            await asyncio.sleep(1.0)
        self._prepare_workdir()
        cmd = self._build_command()
        log.info("spawning watcher: %s (mode: %s)", cmd, self.ide_mode)
        # stderr goes to a file, not a pipe: nothing reads a pipe while
        # CODESYS runs, and a full one would block it.
        try:
            stderr_target = open(self.workdir / STDERR_LOG_NAME, "wb")
        except OSError:
            stderr_target = None
        try:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=stderr_target if stderr_target is not None else subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                cwd=str(self.workdir),
                # The watcher reads its first mode from here.
                env=dict(os.environ, MCPTOOLKIT_IDE_MODE=self.ide_mode),
            )
        finally:
            if stderr_target is not None:
                stderr_target.close()   # the child keeps its own handle
        wp = WatcherProcess(
            install=self.install, workdir=self.workdir, proc=proc,
            spawned_at=time.monotonic(), ide_mode=self.ide_mode,
        )
        self._process = wp
        try:
            # Lets a later server tell this CODESYS, which a server launched
            # and may therefore restart, from one a person started by hand.
            self._owner_file.write_text(
                json.dumps({"host_pid": os.getpid(), "codesys_pid": proc.pid}),
                encoding="utf-8",
            )
        except OSError:
            pass
        await self._await_ready(wp)
        return wp

    async def _await_ready(self, wp: WatcherProcess) -> None:
        deadline = time.monotonic() + self.startup_timeout_s
        while time.monotonic() < deadline:
            if wp.ready_marker.exists():
                log.info("watcher ready in %.1fs", time.monotonic() - (deadline - self.startup_timeout_s))
                return
            if not wp.is_running():
                # Exit code 0 with no ready marker is what a `--noUI` start
                # without the Script Engine looks like: CODESYS accepted the
                # command line, could not run --runscript, and shut down
                # normally. Saying "check the watcher.py path and --profile"
                # sends the user after two things that are already correct.
                detail = scripting_advice(self.install) or (
                    "Check that watcher.py path and --profile are correct."
                )
                raise RuntimeError(
                    f"CODESYS exited before signaling ready "
                    f"(code={wp.proc.returncode}). {detail}"
                    f"{self._said(wp)}"
                )
            await asyncio.sleep(0.25)
        raise TimeoutError(self._not_ready_message())

    def _said(self, wp: "WatcherProcess | None" = None) -> str:
        """" CODESYS said: ..." when it left anything on stderr, else ""."""
        wp = wp or self._process
        path = wp.stderr_log if wp is not None else self.workdir / STDERR_LOG_NAME
        tail = read_stderr_tail(path)
        return f" CODESYS said: {tail}" if tail else ""

    def _not_ready_message(self) -> str:
        """Why the watcher has not signaled ready within the startup timeout."""
        scripting = scripting_advice(self.install)
        return (
            f"watcher did not signal ready within {self.startup_timeout_s:.0f}s. "
            + (
                scripting
                or "A cold start (especially with --headless) can take longer "
                   "than that: raise it with --startup-timeout <seconds> or the "
                   "MCPTOOLKIT_STARTUP_TIMEOUT environment variable. "
                   "Is the CODESYS UI waiting on a dialog?"
            )
            + self._said()
        )

    def startup_problem(self) -> str | None:
        """Why the CODESYS we spawned has no watcher, or None if it has one.

        With the UI, a CODESYS that cannot start the watcher stays open: there
        is no exit to notice. `ensure_started` sees a live process and lets
        the next call through, which can only time out, and that timeout
        blames a slow operation for a watcher that was never there. This is
        the explanation to give instead.
        """
        wp = self._process
        if wp is None or wp.adopted or not wp.is_running():
            return None
        if wp.ready_marker.exists():
            return None
        if wp.spawned_at is not None:
            waited = time.monotonic() - wp.spawned_at
            if waited < self.startup_timeout_s:
                return (
                    f"CODESYS is still starting: the watcher has not signaled "
                    f"ready {waited:.0f}s after launch, out of the "
                    f"{self.startup_timeout_s:.0f}s it is given. Retry shortly."
                )
        return self._not_ready_message()

    async def stop(self, hard_kill_after_s: float = 15.0,
                   even_if_adopted: bool = False) -> None:
        if not self._process:
            return
        wp = self._process
        if not wp.is_running():
            self._process = None
            return
        if wp.running_mode() == "shared" and wp.ready_marker.exists():
            # A person works in this window and may have unsaved changes.
            # Neither "quit" nor a kill would ask them. The next server on
            # this workdir attaches to it again.
            log.info("leaving the shared CODESYS pid=%s open.", self._pid_of(wp))
            self._process = None
            return
        if wp.adopted and not (even_if_adopted and wp.may_be_killed):
            # We attached to a watcher we did NOT spawn — one left running by a
            # prior run, or (the SSH case) started in the user's interactive
            # desktop so its UI is visible on the physical machine. We don't own
            # its lifecycle: detach without stopping it, so a remote/secondary
            # client disconnecting never closes someone else's live IDE. The
            # owner stops it by closing CODESYS.
            log.info("detaching from adopted watcher pid=%s (left running).", wp.pid)
            self._process = None
            return
        # Soft stop: the STOP sentinel ends the watcher loop. "quit" also has
        # the watcher close CODESYS. With the IDE visible, a script that
        # merely ends leaves CODESYS open, so every shutdown used to sit out
        # the full grace period and then kill the process.
        try:
            wp.stop_sentinel.write_text("quit")
        except OSError:
            pass
        deadline = time.monotonic() + hard_kill_after_s
        while time.monotonic() < deadline:
            if not wp.is_running():
                self._process = None
                self._clear_markers()
                return
            await asyncio.sleep(0.25)
        log.warning("watcher did not exit after %ds; killing.", int(hard_kill_after_s))
        wp.kill()
        self._process = None
        self._clear_markers()

    def _clear_markers(self) -> None:
        """Remove the records of a CODESYS this server has just stopped.

        Left behind, `watcher.ready` keeps naming a PID that Windows will
        hand to some other program.
        """
        for name in ("watcher.ready", "watcher.heartbeat", "watcher.owner"):
            try:
                (self.workdir / name).unlink()
            except OSError:
                pass

    @property
    def process(self) -> WatcherProcess | None:
        return self._process

    def current_pid(self) -> int | None:
        """PID of the running watcher, whether spawned or adopted."""
        return self._pid_of(self._process)

    @staticmethod
    def _pid_of(wp: WatcherProcess | None) -> int | None:
        if wp is None:
            return None
        if wp.pid is not None:
            return wp.pid
        if wp.proc is not None:
            return wp.proc.pid
        return None

    def start_dialog_guard(self, interval_s: float = 2.0) -> None:
        """Run a background task that auto-confirms the watcher's safe modal
        dialogs (storage-format upgrade, save prompts) so scripted operations
        don't wedge waiting for input. Idempotent. Safe to call once the event
        loop is running (e.g. from the server's serve loop)."""
        if self._dialog_guard is not None and not self._dialog_guard.done():
            return
        self._dialog_guard = asyncio.ensure_future(self._dialog_guard_loop(interval_s))

    async def stop_dialog_guard(self) -> None:
        if self._dialog_guard is not None:
            self._dialog_guard.cancel()
            try:
                await self._dialog_guard
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._dialog_guard = None

    async def _dialog_guard_loop(self, interval_s: float) -> None:
        while True:
            try:
                await asyncio.sleep(interval_s)
                pid = self.current_pid()
                if not pid or not self._guard_should_act():
                    continue
                acted = await asyncio.to_thread(
                    dismiss_dialogs, pid, still=self._guard_should_act)
                for a in acted:
                    if a.get("clicked"):
                        log.info(
                            "dialog guard auto-clicked %r on '%s'",
                            a["clicked"], a.get("title"),
                        )
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 — guard must never die
                log.debug("dialog guard tick failed", exc_info=True)

    def _guard_should_act(self) -> bool:
        """Whether a dialog on screen now can be one a scripted op raised.

        The guard exists for prompts that block a tool call. With no call in
        flight, a message box in a visible CODESYS belongs to the person
        using it, and answering it for them is wrong: it used to be clicked
        within two seconds, before they could read it.
        """
        wp = self._process
        if wp is None:
            return False
        if not wp.adopted and not wp.ready_marker.exists():
            return True   # still starting: nobody else is using it yet
        hb = wp.heartbeat()
        if wp.running_mode() == "shared" and not self._command_raised_it(hb):
            return False
        if self.command_in_flight is None:
            return True
        try:
            return bool(self.command_in_flight())
        except Exception:  # noqa: BLE001 -- a broken probe must not click
            return False

    @staticmethod
    def _command_raised_it(hb: dict | None) -> bool:
        """In shared mode: whether a dialog on screen came from a command.

        A waiting call proves nothing there: it may wait because the person
        has a dialog open. The watcher runs no command while one is open, so
        a dialog seen while it is busy opened during the command. It is
        taken for the command's only when the person has not used the window
        since that began.
        """
        if not hb or hb.get("state") != "busy":
            return False
        try:
            return float(hb.get("person_ts") or 0) < float(hb.get("op_started_ts") or 0)
        except (TypeError, ValueError):
            return False

    def diagnose_hang(self) -> dict:
        """Explain why a call may be stuck: watcher liveness + any modal dialog.

        Called by the server when an IPC call times out. The dialog titles are
        the actionable part — they tell the caller exactly what CODESYS is
        waiting for (e.g. a 'Download missing libraries?' prompt).
        """
        wp = self._process
        pid = self.current_pid()
        info: dict = {
            "watcher_pid": pid,
            "liveness": wp.liveness() if wp is not None else "none",
        }
        if wp is not None:
            hb = wp.heartbeat()
            if hb is not None:
                info["heartbeat"] = hb
        problem = self.startup_problem()
        if problem is not None:
            # "healthy" above only means the process is alive. It says nothing
            # about a watcher that never came up, so say that here.
            info["startup_problem"] = problem
        said = read_stderr_tail(self.workdir / STDERR_LOG_NAME)
        if said:
            info["codesys_stderr"] = said
        if pid is not None:
            info.update(describe_dialogs(pid))
        return info


def find_watcher_script() -> Path:
    """Locate watcher.py shipped alongside this package."""
    # When installed via pip, hatch force-includes `scripts/` under
    # mcptoolkit_for_codesys/scripts/. In a source checkout it sits one dir above the
    # package.
    here = Path(__file__).resolve().parent
    candidates = [
        here / "scripts" / "watcher.py",
        here.parent / "scripts" / "watcher.py",
    ]
    for c in candidates:
        if c.exists():
            return c
    raise FileNotFoundError(
        "watcher.py not found near package; expected one of: "
        + ", ".join(str(c) for c in candidates)
    )

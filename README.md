<div align="center">

# mcptoolkit-for-codesys

**A CODESYS MCP server in Python: write PLC programs in all five IEC 61131-3 languages, build HMI screens, go online, and reach the IDE machine remotely, from any AI agent that speaks MCP.**

[![tests](https://github.com/zbest1000/mcptoolkit-for-codesys/actions/workflows/test.yml/badge.svg)](https://github.com/zbest1000/mcptoolkit-for-codesys/actions/workflows/test.yml)
[![release](https://img.shields.io/github/v/release/zbest1000/mcptoolkit-for-codesys)](https://github.com/zbest1000/mcptoolkit-for-codesys/releases)
[![license](https://img.shields.io/github/license/zbest1000/mcptoolkit-for-codesys)](https://github.com/zbest1000/mcptoolkit-for-codesys/blob/main/LICENSE)
![python](https://img.shields.io/badge/python-3.11%2B-blue)

</div>

<!-- mcp-name: io.github.zbest1000/mcptoolkit-for-codesys -->

A Model Context Protocol (MCP) server for CODESYS V3.5, written in Python. It
drives the CODESYS IDE through its Python ScriptEngine, so any AI agent or MCP client (Claude,
Cursor, or your own) can work in a real project:

- Write programs in all five IEC 61131-3 languages: Structured Text, ladder
  (LD), function block diagram (FBD), sequential function chart (SFC) with
  branches and step actions, and continuous function chart (CFC).
- Open and create projects, POUs, DUTs and GVLs with methods and properties,
  build, add and version devices, map I/O and manage libraries.
- Build HMI screens: operator pages from a description, checked against
  ISA-101 practice, with alarms, trends, text lists and image pools.
- Log into a live PLC or the simulation to read, write and force variables,
  and run test cases against the program.
- Keep checkpoints of a project and put single objects back.
- Run on the engineering PC and be used from another computer over SSH.

Access to a real controller is off until the person who starts the server
turns it on. See [Security model](#security-model).

> **Setup guide:** the [Setup Guide](https://github.com/zbest1000/mcptoolkit-for-codesys/blob/main/SETUP.md) is a plain-English,
> step-by-step install that assumes no programming experience.
>
> **Website:** <https://zbest1000.github.io/mcptoolkit-for-codesys/>
>
> **How it works:** the [`docs/`](https://github.com/zbest1000/mcptoolkit-for-codesys/tree/main/docs/) folder explains
> each part in plain language: [concepts](https://github.com/zbest1000/mcptoolkit-for-codesys/blob/main/docs/concepts.md), the
> [watch page](https://github.com/zbest1000/mcptoolkit-for-codesys/blob/main/docs/dashboard.md), [reliability](https://github.com/zbest1000/mcptoolkit-for-codesys/blob/main/docs/reliability.md),
> [configuration](https://github.com/zbest1000/mcptoolkit-for-codesys/blob/main/docs/configuration.md), [security](https://github.com/zbest1000/mcptoolkit-for-codesys/blob/main/docs/security.md),
> and [HMI screens](https://github.com/zbest1000/mcptoolkit-for-codesys/blob/main/docs/hmi.md).

**Status:** v0.3.0, verified end-to-end on a real CODESYS V3.5 SP22 Patch 1
instance. Everything from creating a project through the full online cycle
(login → run → read live values → write → stop → logout) works against a running
soft PLC, driven through the server's 165 tools. It is covered by a host
unit test suite and a live integration suite. You can run the live one yourself
(see [Install](#install)). SP19 Patch 7 and SP20 Patch 1 have been run through
the same live suite and pass it, the online cycle included (in simulation
mode). The full history is in [`CHANGES.md`](https://github.com/zbest1000/mcptoolkit-for-codesys/blob/main/CHANGES.md).

## Contents

- [Feature highlights](#feature-highlights)
- [Why another CODESYS MCP](#why-another-codesys-mcp)
- [How it works](#how-it-works)
- [Install](#install)
- [Configure Claude Desktop](#configure-claude-desktop)
- [Example: a first session](#example-a-first-session)
- [Remote access over SSH](#remote-access-over-ssh)
- [Environment variables](#environment-variables)
- [Reliability & modal-dialog defense](#reliability--modal-dialog-defense)
- [Observability](#observability)
- [Tools](#tools)
- [Version control](#version-control)
- [What's verified](#whats-verified)
- [Known limitations](#known-limitations)
- [Roadmap](#roadmap)
- [Security model](#security-model)
- [Architecture notes & gotchas](#architecture-notes--gotchas)
- [Acknowledgements](#acknowledgements)
- [License](#license)

## Feature highlights

- Full IEC authoring: projects, folders, POUs (Program/FB/Function in any
  IEC language), DUTs (struct/enum/union/alias), GVLs, FB methods + properties,
  declaration/implementation round-trip, variable-level editing, tree
  introspection, PLCopenXML import/export, and a git-friendly mirror export.
- Build pipeline with structured messages (severity/source/position) and a
  `build.validate` lint report that names root causes.
- Task configuration: list/set interval, priority, watchdog; create tasks.
- Device tools: search the 3000+ device repository, add devices
  (PLC → fieldbus chains, e.g. EtherNet/IP), and `device.update` to fix
  device-descriptor library pins.
- Library management: add/remove references, diagnose missing libraries,
  search disk, and an `install_missing` orchestrator that auto-fixes version
  pins; install packages via APInstaller.
- Online/runtime: login (user-supplied or env-var credentials), download,
  start/stop/reset, read/write/force live variables, timestamped monitoring
  snapshots. Physical-impact ops are `confirm`-gated.
- Reliability: heartbeat + liveness detection, hung-watcher auto-recovery,
  process adoption (no duplicate IDEs), and a background modal-dialog guard.
- Work in the same CODESYS window. In shared mode you can edit, click and
  log in while tools run. Started with `--ide-mode shared`, or switched with
  `codesys.bridge.set_mode` without a restart. A write over something you
  typed is refused. See [docs/shared-ide.md](docs/shared-ide.md).
- Change one part of a ladder, FBD or CFC program with
  `codesys.pou.edit_diagram`: one pin, one network, one box. Everything you
  do not name stays as it was, and that is checked.
- Observability: structured JSON logs and a hang-proof `codesys.diagnose`
  tool.
- A workspace page in your browser: status, project tree, code with a before
  and after diff, drawings of ladder, FBD, SFC and CFC, build problems, and a
  review list where you accept or revert what the assistant changed. You can
  pause the assistant from there.
- Operator screens from a description. `codesys.hmi.scaffold` proposes
  pages from your program's variables, `codesys.hmi.template` gives ten page
  templates for your panel, `codesys.hmi.check` checks a screen against
  ISA-101 practice, and `codesys.hmi.build` builds the pages as ordinary
  CODESYS elements, compiles, and compares what was built with the plan. A
  build that fails is taken back. Building again keeps what you drew by
  hand. Needs CODESYS V3.5 SP22. See [docs/hmi.md](docs/hmi.md).

## Why another CODESYS MCP

Earlier community CODESYS MCP projects inspired this one (see
[Acknowledgements](#acknowledgements)). This is a from-scratch implementation.
These design choices keep it stable on current service packs:

- Everything runs on the IDE's primary thread. There is no background
  thread and no `execute_on_primary_thread` (removed in SP21.5). By default
  the watcher is a loop. In shared mode a timer of the same thread does the
  work, so the window stays free for you.
- Atomic file-based IPC instead of a socket. Requests and results are
  exchanged as files (written `*.tmp` then renamed), so the exchange survives a
  frozen IDE and never reads a half-written message.
- Pydantic-validated wire contracts on the host side, so a malformed call
  fails before it reaches CODESYS.
- Self-registering handler modules. Each tool group is one small Python file
  that registers itself, which keeps the 165-tool surface easy to extend.

The tool list (165 tools), unattended operation (see
[Reliability](#reliability--modal-dialog-defense)) and the safety model
(see [Security model](#security-model)) each have their own section below.

## How it works

```
 AI agent ──── stdio ───▶ mcptoolkit_for_codesys.server (CPython 3.11+)
                              │
                              │ writes commands/<id>.json
                              ▼
                       <workdir>/
                              ▲
                              │ writes results/<id>.json
                              │
                       CODESYS.exe --runscript=watcher.py  (IronPython 2.7)
                              │
                              ▼
                       CODESYS Scripting API
                       (projects, online, system, ...)
```

**Two programs, two Pythons.** CODESYS can only be scripted from inside its own
embedded Python (IronPython 2.7), which is too old to speak modern MCP. So a
modern-Python server handles the assistant, and a small watcher running inside
CODESYS does the actual work. The server supervises one long-lived `CODESYS.exe`
running `watcher.py` on the IDE's primary UI thread. The watcher yields via
`system.delay()` and never touches `System.Threading`. While a script runs,
CODESYS locks its window. In [shared mode](docs/shared-ide.md) the script has
returned and a timer on the same thread takes the commands, so a person can use
the window.

**The `<workdir>` is the channel.** It is not a scratch folder. The two halves can't
call each other directly, so they exchange messages as files in one shared
folder: the server drops a request in `commands/`, the watcher writes the answer
to `results/`. The same folder also holds `watcher.ready` (a PID marker), a
`watcher.heartbeat`, a `STOP` sentinel, the staged `watcher.py`, and the log.
Three things follow:

- Both halves must point at the same workdir, or they can't talk to each
  other. This is why a remote SSH setup pins `--workdir` on both sides.
- It is the trust boundary. File IPC has no authentication, so whoever can write
  into `commands/` can drive CODESYS. Keep it a private, per-user folder, never a
  shared or network path (see [Security model](#security-model)).
- One watcher per workdir. Two IDEs sharing one folder would grab each other's
  messages and corrupt results, so a second server adopts a running watcher
  instead of spawning a rival (see [Reliability](#reliability--modal-dialog-defense)).

Files are used instead of a socket because IronPython 2.7's networking is
fragile and the IDE can freeze on a dialog. Files survive both, and each write
is atomic (`*.tmp` + rename), so a half-written message is never read.

**Startup is lazy.** CODESYS takes 30 to 90 s to open, so the server spawns it on
the first tool call, not at launch. Otherwise the assistant's ~60 s connect timeout
would trip every time. The first tool call is slow and the rest are fast.

## Install

Requires:

- Windows + CODESYS V3.5 SP22 installed via APInstaller (SP19 Patch 7 and SP20
  Patch 1 have also been run through the live suite; SP22 is the reference
  target).
- Python 3.11+ on the host.

You do not need to clone the repository. Open PowerShell and run:

```
irm https://raw.githubusercontent.com/zbest1000/mcptoolkit-for-codesys/main/install.ps1 | iex
```

The script creates a folder under `%LOCALAPPDATA%\mcptoolkit-for-codesys`,
installs the server into it, and adds it to the MCP clients it finds on the PC
(Claude Desktop, Claude Code, Cursor). It needs no Git and no administrator
rights. Run the same line again to update. To read the script before running
it, open [install.ps1](https://github.com/zbest1000/mcptoolkit-for-codesys/blob/main/install.ps1).

To pin a version or a service pack, set these before the line above:

```
$env:MCPTOOLKIT_INSTALL_REF = "v0.3.0"   # a branch, or a release tag from 0.3.0 on. Default: main
$env:MCPTOOLKIT_SP = "22"                # CODESYS service pack to use
$env:MCPTOOLKIT_NO_SETUP = "1"           # install only, do not touch client configs
```

If you prefer pip, this does the same install by hand:

```
py -3 -m venv "$env:LOCALAPPDATA\mcptoolkit-for-codesys\venv"
& "$env:LOCALAPPDATA\mcptoolkit-for-codesys\venv\Scripts\python.exe" -m pip install https://github.com/zbest1000/mcptoolkit-for-codesys/archive/main.zip
& "$env:LOCALAPPDATA\mcptoolkit-for-codesys\venv\Scripts\mcptoolkit-for-codesys.exe" setup --sp 22
```

`mcptoolkit-for-codesys setup` writes the client configuration for you:

| Command | What it does |
|---|---|
| `setup` | Adds the server to every client found on the PC. |
| `setup --sp 22` | Same, and pins the CODESYS service pack. |
| `setup --client claude-desktop` | Only that client. Also `claude-code`, `cursor`, `all`. |
| `setup --print` | Shows the config entry and changes nothing. |
| `setup --remove` | Takes the server out of the clients again. |
| `setup -- --allow-dir "C:\Projects"` | Options after the double dash go to the server. |

A config file is copied to `<name>.bak` before it is changed, and the other
servers in it are kept. A file that is not valid JSON is left alone. Setup
never raises the access level for real controllers.

To work on the code, clone the repository and install it in place:

```
git clone https://github.com/zbest1000/mcptoolkit-for-codesys.git
cd mcptoolkit-for-codesys
py -3 -m venv .venv
.venv\Scripts\activate
pip install -e .
```

The CODESYS install also needs the CODESYS Scripting package (the script
engine). The standard setup includes it. If it is missing, the server says so
and names the installs that have it.

For development (run the test suite):

```
pip install -e .[dev]
pytest
```

The host test suite covers: Pydantic schemas, install discovery
from APInstaller JSON, the full tool registry shape, end-to-end IPC against a
fake watcher, input validation, watcher liveness/adoption, error envelopes,
the dashboard status builder, and the online safety controls (confirm-gate +
env-var credentials). The watcher runs as IronPython 2.7 inside CODESYS. Its
text helpers and the handlers' decision logic are tested on the host against
stand-in objects, and its source is checked for Python 3 only syntax. The real
thing is exercised by the live integration suite under
`tests/integration/` (gated by `MCPTOOLKIT_LIVE=1`):

```
# PowerShell
$env:MCPTOOLKIT_LIVE = "1"; pytest tests/integration -v
```

That suite spawns/adopts a watcher, builds a full project, asserts
`device.update` takes the build 17 → 0 errors, and round-trips the online
surface. It's off by default so the normal `pytest` run does not need CODESYS.

## Configure Claude Desktop

`mcptoolkit-for-codesys setup` writes this for you (see [Install](#install)).
To do it by hand, add to `%APPDATA%\Claude\claude_desktop_config.json` (with Claude installed
from the Microsoft Store the file may instead be under
`%LOCALAPPDATA%\Packages\Claude_pzs8sxrjxfjjc\LocalCache\Roaming\Claude\`;
**Settings → Developer → Edit Config** in Claude Desktop opens the right one):

```json
{
  "mcpServers": {
    "codesys": {
      "command": "C:\\Users\\you\\AppData\\Local\\mcptoolkit-for-codesys\\venv\\Scripts\\mcptoolkit-for-codesys.exe",
      "args": ["--sp", "22"],
      "env": {
        "MCPTOOLKIT_WORKDIR": "C:\\Users\\you\\AppData\\Local\\mcptoolkit-for-codesys"
      }
    }
  }
}
```

**Command-line arguments** (pass these in the `args` list):

| Argument | Default | Purpose |
|---|---|---|
| `--workdir <dir>` | `%TEMP%\mcptoolkit-for-codesys` | The IPC mailbox folder (`commands/` + `results/`). |
| `--sp <n>` | newest that has the Scripting package | Pin a CODESYS service pack, e.g. `--sp 22`. |
| `--headless` | off (IDE visible) | Launch CODESYS with `--noUI`. |
| `--ide-mode <mode>` | `online` | `online`: the tools have CODESYS to themselves and its window is locked. `shared`: you can work in the window while tools run. Needs the window, so not with `--headless`. |
| `--startup-timeout <s>` | `90` (`180` with `--headless`) | How long to wait for CODESYS to bring the watcher up. A cold headless start was measured at ~110 s. |
| `--timeout-scale <f>` | `1.0` | Multiply every per-tool timeout, for slow machines (e.g. `2.5` in a VM). |
| `--log-level <lvl>` | `INFO` | `DEBUG` / `INFO` / `WARNING` / `ERROR`. |

**Arguments and environment variables: which wins.** Every flag above also has an
`MCPTOOLKIT_*` env-var equivalent. You can set it in the config's `args` list
or in its `env` block. The order of precedence is:

```
command-line flag   >   environment variable   >   built-in default
```

Use an argument for an explicit, per-launch setting. Use an environment
variable for one you set once. A few settings are env-only on
purpose: `CODESYS_EXE` / `CODESYS_PROFILE` (this machine's install paths, set
once and not per launch), the `MCPTOOLKIT_DEV` debug gate, and credential
references (`username_env` / `password_env`) that keep secrets out of `args`,
which are recorded in the conversation transcript. Full reference:
[Environment variables](#environment-variables) and
[docs/configuration.md](https://github.com/zbest1000/mcptoolkit-for-codesys/blob/main/docs/configuration.md).

The first call from the assistant spawns the IDE (visible by default; pass
`--headless` to launch with `--noUI`).

The assistant and CODESYS can run on different machines. You can drive a CODESYS IDE
on another PC over SSH and still watch the IDE on that PC's screen while the assistant
operates it. See [Remote access over SSH](#remote-access-over-ssh) below.

## Example: a first session

You drive everything through the assistant in plain language. You never call tools
directly. For example:

> **You:** Create a standard CODESYS project at `C:\work\demo.project`, add a
> function block `Motor` with a `Start` method, build it, and tell me whether it
> compiles.

The assistant calls, in order:

1. `codesys.project.create_standard`: copies the shipped Standard template
   (Device + Application + MainTask + PLC_PRG) to that path and opens it.
2. `codesys.pou.create`: adds the `Motor` function block.
3. `codesys.pou.create_method`: adds `Start` on `Motor`.
4. `codesys.build.build`: compiles and returns structured errors/warnings.

The assistant then summarizes the result. The first call opens CODESYS
(~60 to 90 s). The rest are quick, and you can watch each step in the IDE
window. More things you can ask for:

- *"Open `C:\plant\line2.project` and list any missing libraries."* →
  `project.open` (which auto-attaches a diagnosis) + `library.diagnose`.
- *"Log into the PLC, start it, and read `PLC_PRG.iCounter`."* → `online.login`
  → `online.start` (the assistant must pass `confirm: true` because it actuates equipment) →
  `online.read`.
- *"Export the project as a git-friendly source tree under `.\src`."* →
  `project.mirror_export`.

The full list of 165 tools is in [Tools](#tools) below.

## Remote access over SSH

You can run the assistant on one PC and CODESYS on another on the same network.
MCP's stdio transport means the client launches the server as a subprocess.
Set that command to `ssh`, and it runs the server on the remote machine and pipes
the JSON-RPC stream back:

```json
{
  "mcpServers": {
    "codesys": {
      "command": "ssh",
      "args": ["<user>@<codesys-pc>", "C:\\mcp\\codesys-mcp-stdio.cmd"]
    }
  }
}
```

The server, launcher, and config are otherwise unchanged. SSH carries the
same stdio stream and adds the authentication + encryption that the local file
IPC deliberately lacks. Three things to know:

- Seeing the IDE: a process launched by SSH runs in a non-interactive Windows
  session, so a CODESYS it spawns is invisible on the remote screen. To watch
  the IDE there, start it yourself first with the `start-codesys-visible` helper.
  The server then adopts that running instance instead of spawning a hidden
  one. If you don't need to see it, add `--headless`.
- Authentication: use an SSH key, because the headless subprocess can't answer a
  password prompt. Do not put `-t`/`-tt` in the `args`: a forced TTY corrupts the
  JSON-RPC stream.
- Security: this exposes live PLC control to a remote machine, so keep it on a
  private network or VPN, behind key auth.

Editable launcher templates are in
[`examples/remote-ssh/`](https://github.com/zbest1000/mcptoolkit-for-codesys/tree/main/examples/remote-ssh/), and the full walkthrough
(enabling OpenSSH, key setup, the day-to-day flow, and troubleshooting) is in
[REMOTE.md](https://github.com/zbest1000/mcptoolkit-for-codesys/blob/main/REMOTE.md).

## Environment variables

Set these in the config's `env` block or your shell. A command-line flag
overrides its env-var equivalent (see the precedence note above).

| Variable | Purpose |
|---|---|
| `MCPTOOLKIT_WORKDIR` | Where `commands/` + `results/` live. Default: `%TEMP%/mcptoolkit-for-codesys`. |
| `CODESYS_EXE` | Override discovery and use this `CODESYS.exe`. |
| `CODESYS_PROFILE` | Required when `CODESYS_EXE` is set; path to a `.profile.xml`. |
| `MCPTOOLKIT_SP` | Prefer this CODESYS SP (e.g. `22`). |
| `MCPTOOLKIT_HEADLESS` | `1` to launch with `--noUI`. |
| `MCPTOOLKIT_IDE_MODE` | `online` (default) or `shared`. Same as `--ide-mode`. |
| `MCPTOOLKIT_STARTUP_TIMEOUT` | Seconds to wait for the watcher to come up. Raise it if the first CODESYS start after a reboot times out. |
| `MCPTOOLKIT_TIMEOUT_SCALE` | Multiply every per-tool timeout, for slow machines (e.g. `2.5` in a VM). Default: `1.0`. |
| `MCPTOOLKIT_LOG` | `DEBUG` / `INFO` / `WARNING` / `ERROR`. |
| `MCPTOOLKIT_BROWSER` | Path of Edge, Chrome or Chromium, for the PNG of the symbol sheet (`codesys.hmi.symbols`). Only needed when the browser is not found by itself. |
| `MCPTOOLKIT_DEV` | Set to `1` to register the `_introspect` and `_eval` diagnostic ops in the watcher. These are NOT exposed as MCP tools. They are callable via direct file IPC into `<workdir>/commands/`, but `_eval` evaluates arbitrary IronPython in the watcher's namespace, so it's off by default. Useful for development/debugging API drift. Alternative: drop a sentinel file at `<workdir>/dev.flag` (same effect, no env-var needed). |

## Reliability & modal-dialog defense

The watcher runs single-threaded on the CODESYS UI thread, so a modal
dialog freezes it. Three layers keep the server drivable unattended:

1. Prompts are shown, not silently answered. The watcher sets
   `system.prompt_handling = ForwardSimplePrompts | LogSimplePrompts |
   LogMessageKeys` at startup. CODESYS then shows a simple prompt as a dialog
   and logs it, instead of answering it with its default. The dialog guard
   (layer 3) decides whether it is safe to confirm.
2. Heartbeat + liveness. The watcher writes `<workdir>/watcher.heartbeat`
   each loop tick (idle) and at each op boundary (busy + op + deadline). The
   host classifies it healthy / hung (idle-stale >30s, or busy past the
   op's deadline + grace) / dead (PID gone). A hung watcher that a server
   started is killed and respawned on the next call. A hung CODESYS that you
   started by hand is reported and left running. A restarted host adopts
   an already-running watcher instead of spawning a duplicate, after checking
   that the recorded PID really is that CODESYS. A call that is waiting when
   CODESYS exits ends at once instead of waiting out its timeout.
3. Dialog guard. A host-side background task auto-confirms the watcher's
   own safe dialogs (storage-format upgrade, save prompts) by clicking
   Yes/OK/Continue. It never clicks No/Cancel; an unrecognized dialog is left
   alone and surfaced. It only acts while CODESYS is starting or a tool call
   is waiting, so a dialog you opened yourself in a visible IDE is yours. It
   never confirms a dialog that mentions a download, an online change, a
   login or the controller, or one whose text it cannot read.

In shared mode a person works in the same window, so two rules differ. The
server never stops that CODESYS, not when it seems hung and not when the
server ends. The dialog guard leaves the person's own dialogs alone.

`codesys.diagnose` is the hang-proof health check. It reads only host-side
state (PID, heartbeat, the IDE's visible windows) and returns instantly even
when every other tool is timing out. It names the modal that's blocking the IDE.

## Observability

The watcher writes structured JSON-line logs to
`<workdir>/log/watcher.log`. Each dispatched op produces one record with
timestamp, level, pid, message, and an `extra` block carrying the op
name, correlation id, elapsed_ms, and status. The log rotates at ~5MB
(`watcher.log.1` is the previous segment).

Run the workspace page in a terminal for a live view. It uses only the
Python standard library:

```
mcptoolkit-for-codesys-dashboard --workdir <dir> [--port 8765]
```

Open the link it prints. The page shows status (liveness, heartbeat, queue
depth, log lines, any blocking dialog), the project tree, the object the
assistant works on, text with a before and after diff, drawings of ladder,
FBD, SFC and CFC, build problems, and the review list with Accept, Revert,
Undo, Accept all, Pause and Resume. The actions need the token printed in
that terminal. `--look-only` gives a page that shows and decides nothing.
See [docs/dashboard.md](docs/dashboard.md).

Pair with `codesys.health` / `codesys.diagnose` for fast liveness probes:

- tools timing out → `codesys.diagnose` names any blocking dialog and reports
  liveness (a hung watcher auto-respawns on the next call).
- queue depth growing → commands aren't being drained; the watcher is stuck.
- `injected_globals_count` of 0 → the `register_injected` bridge
  failed; nothing watcher-side works.

## Tools

165 tools, grouped by area below. Each is namespaced `codesys.<area>.<verb>`. Tool
descriptions (returned by `list_tools`) carry the per-argument detail. This
section is the map.

<details>
<summary><b>Browse all 165 tools by area</b></summary>
<br>

### Meta
- `codesys.ping`: round-trip the watcher; returns IronPython version + registered ops.
- `codesys.info`: which CODESYS install the host is driving.
- `codesys.health`: host + watcher liveness snapshot. CODESYS PID, watcher.ready age, queue depth on the host side; uptime, primary project, build-message count, injected-globals sanity on the watcher side. First call to make when something looks wedged.
- `codesys.diagnose`: hang-proof health check. Reads only host-side state (PID, heartbeat, the IDE's visible windows); never calls the watcher, so it answers instantly even when other tools time out. Names any modal dialog blocking the IDE and reports liveness (healthy/hung/dead).

- `codesys.bridge.get_mode`: the mode CODESYS runs in and the one asked for.
  Reads files only, so it answers when CODESYS is stuck.
- `codesys.bridge.set_mode`: `shared` lets a person work in the CODESYS
  window while tools run, `online` gives CODESYS back to the tools. CODESYS
  is not restarted, the project stays open and a login is kept. All tools
  work in both modes, the online ones too. Going to `online` is refused
  while the person types, and with unsaved changes unless `save: true`.
  See [docs/shared-ide.md](docs/shared-ide.md).

### Project
- `codesys.project.open` / `create` / `create_standard` / `save` / `save_as` /
  `save_archive` / `close`
  - `create_standard` copies the CODESYS-shipped `Templates/Standard.project`
    (Device + Application + MainTask + PLC_PRG) to your path and opens it. Use
    this instead of `create` for anything that needs to compile.
- `codesys.project.list_open` / `info` / `tree`
- `codesys.project.set_info`: update title / version / author /
  company / description. Merge-semantic; only supplied fields change.
- `codesys.project.mirror_export`: write a git-friendly source
  dump (`<name>.st` per code-bearing object, `__self__.st` for FB
  bodies, Get/Set as separate files under property dirs). Pair with
  `set_info { version: "x.y.z" }` for a CI bump-and-export pipeline.
- `codesys.project.diff`: diff two `mirror_export` snapshots into a
  structured change report (added/removed/changed + per-file line deltas).
  Pure host-side; `include_diff=true` for unified-diff text.
- `codesys.project.find_references`: where a variable, POU or type name is
  declared, written and read across the project, each hit with its object,
  line and the line of code. Whole names, case-insensitive, comments and
  strings skipped. A text search, not the compiler's cross reference: an
  unqualified name also matches a same-named variable of another POU.
- `codesys.project.search`: regular-expression search over the project's
  code. Matching lines grouped by object, with line and column. `target`
  limits it to one object and what is below it; `path` is a glob on object
  paths.
- `codesys.project.find_objects`: find objects by a glob on their tree path
  (`FB_*`, `**/Application/*`).
- `codesys.batch`: up to 50 tool calls in one request, in order. Much
  faster for a series of small steps. Each call is checked as if made on its
  own; a call that needs `confirm: true` still needs it.
- `codesys.project.checkpoint`: remember the code of every object.
  `codesys.project.changes` shows what changed since, with line diffs, and
  `codesys.project.revert_object` puts one object's text back.
- `codesys.project.selection`: what is selected in the IDE's Devices and
  POUs trees, and which editor is in front.

### POU / DUT / GVL
- `codesys.pou.create`: Program / Function Block / Function, any IEC language.
- `codesys.pou.create_dut`: Struct / Enum / Union / Alias / EnumerationWithTextList.
- `codesys.pou.create_gvl`
- `codesys.pou.create_folder`: organize POUs/DUTs/GVLs into a folder tree.
- `codesys.pou.create_method`: methods on a Function Block parent.
- `codesys.pou.create_property`: properties on a Function Block parent;
  Get/Set accessors are auto-created and addressable via
  `<parent>/<name>/Get` and `<parent>/<name>/Set`.
- `codesys.pou.set_text` / `get_text`: declaration + implementation.
  `get_text` takes `start_line` / `end_line` to read part of a long body.
- `codesys.pou.replace_text`: replace one piece of text in a body and leave
  the rest alone. The text has to occur exactly as often as expected (once by
  default), otherwise nothing changes. Has a `dry_run`.
- `codesys.pou.list_variables`: parse a declaration into structured
  variables (section/name/type/init/pragma).
- `codesys.pou.add_variable`: insert one variable into a VAR section
  (creates the section if absent) without rewriting the whole declaration.
- `codesys.pou.add_symbol_pragma`: mark a variable for symbol export
  with `{attribute 'symbol' := '<access>'}`.
- `codesys.pou.delete` / `rename` / `find`. `rename` with
  `update_references: true` also rewrites every use of the old name in code
  (whole identifiers, not comments or strings), all or nothing.
  Where the project compiles, the uses are the ones the compiler resolves
  to the object; otherwise a text search is used. The result says which
  (`resolved_by`). Use `dry_run` first, build after.
- `codesys.pou.rename_variable`: rename a variable and exactly the uses the
  compiler resolves to it. A same-named variable in another POU is left
  alone. Needs a project that compiles.
- `codesys.pou.move`: move a POU, DUT, GVL or folder under another parent.
- `codesys.pou.write_ladder`: a program in ladder diagram from a list of
  rungs: nested branches, edge and negated contacts, coils (normal, negated,
  set, reset), function blocks with their other outputs written to
  variables, operators on EN and ENO, and `jump`, `label` and `return`.
- `codesys.pou.write_fbd`: a program in function block diagram from a list
  of networks: nested boxes, negated inputs and results, an edge at a box
  input, several variables for one result, set and reset, in-out pins,
  functions of the project, and `jump`, `label` and `return`.
- `codesys.pou.write_sfc`: a program in sequential function chart: steps
  and transitions, alternative and parallel branches nested to any depth,
  jumps, and code on a step. A step takes `entry` and `exit` code, actions
  with the qualifiers N, S, R, P and the timed ones L, D, SD, DS and SL,
  and a minimum and maximum time. An action can have a name. One name is
  one action: S on one step and R on a later step start and stop the same
  code. `flags` turns on SFCInit, SFCReset, SFCError and the others.
- `codesys.pou.write_cfc`: a program in continuous function chart: boxes
  and wires, pages, connection marks between pages, comments, inputs and
  outputs with their own positions, a run order, EN and ENO, negated pins,
  set and reset outputs, in-out pins, jumps, labels and returns. Standard
  function blocks and operators get all their pins in declared order, and
  a pin that does not exist is refused with the valid names. Pins of
  project and library types are read from the project. What has no
  position is placed automatically from measured text widths.
- `codesys.pou.read_diagram`: read a ladder, FBD, SFC or CFC program. Each
  comes back in the form its write tool takes (`rungs`, `fbd_networks`,
  `sequence`, `chart`) with `editable: true`, so a program can be read,
  changed and written again. When writing it back would not give the same
  program, the answer is `editable: false` and `not_represented` lists
  what and why. Nothing is dropped without saying so.

  CODESYS has no scripting calls for the content of a graphical program, so
  these write and read PLCopenXML and let CODESYS import and export it.
  `codesys.pou.create` makes an empty program in any language.

  Every write is checked before the old program is given up. All problems
  in the input are reported at once, each with its place. The import
  messages of CODESYS are returned. The program is read back and compared
  with what was sent, element for element. If CODESYS kept anything else,
  the call fails with `DiagramNotKept`, names the first differences, and
  the program that was there stays as it was. `keep_if_different: true`
  keeps the result anyway and reports `same_as_sent: false`. A write whose
  server goes away before the comparison is taken back by CODESYS, and the
  next result says so in `unfinished_writes`.
  Methods, properties and actions the chart does not use survive an
  overwrite. A write that would turn a function block into a program, or
  the reverse, is refused unless `declaration` is given.

  Not written: EN and ENO in FBD and on a function in CFC, a coil in the
  middle of a rung, and CFC composers, selectors and macros. CODESYS did
  not import these reliably on the sandbox, so they are refused on write
  and read as not editable.
- `codesys.pou.edit_diagram`: change one part of a ladder, FBD or CFC
  program and leave the rest. `operations` are done in order and written as
  one change, or not at all:
  - all three: `bind` (a variable or value on a pin, a contact or a coil),
    `add_block` (a function block call, with its instance declared)
  - ladder and FBD: `add_network`, `replace_network`, `delete_network`,
    `move_network`, `set_title`, `set_comment`
  - CFC: `add`, `remove`, `connect`

  `dry_run: true` returns the plan. `fingerprint` from
  `codesys.pou.read_diagram` makes the call fail with `DiagramChanged` when
  the program is another one by now. After the import the result is
  compared with what was there. If anything you did not name differs, the
  change is taken back. What an edit cannot carry over is refused before
  anything is written, see
  [docs/shared-ide.md](docs/shared-ide.md#change-one-part-of-a-diagram).

**Path syntax** for `target=...` arguments: a bare name (recursive search
across the project, with task-reference shadows filtered out), a
`first/anywhere/then/relative` path (first component anywhere in the tree,
rest walked as direct children), or `/leading/slash/forces/root/relative`.

### Review and pause
- `codesys.review.changes`: what differs from what the person last accepted,
  per object, with the text before and after. Read-only. Answers
  `no_baseline: true` when no baseline is stored.
- `codesys.review.status`: whether a pause is on, where the baseline comes
  from, and how many objects wait for review. Read-only.

  Accept, revert, undo and pause belong to the person, not to the assistant.
  There is no tool for them. They are on the workspace page, and the pause
  is also a command: `mcptoolkit-for-codesys pause on`, `pause off` and
  `pause status`. While a pause is on, every tool that changes the project,
  the controller or files is refused with `PausedByUser`, and reading tools
  keep working. The pause survives a restart. A baseline is taken when a
  project is opened or before the assistant's first change, is kept in the
  workdir, and moves only when you accept. A revert is refused when the
  object changed since you looked at it, and a revert can be undone.
  `--pause` starts the server paused, `--no-review` takes no baseline on
  its own.

### Build
- `codesys.build.build` / `rebuild` / `clean` / `clean_all` / `generate_code` / `messages`.
  An error or warning that points into code carries `line`, `column`, `part`
  (declaration or implementation) and `code`, the line it points at.
- `codesys.build.validate`: build + lint report: a `verdict` (`clean`,
  `errors`, `warnings_only`, or `unverified` when CODESYS gave the messages
  as plain text and their severity could not be confirmed, or gave no
  messages because asking for them failed), errors
  grouped by source/number, detected `missing_libraries`, and `flags` for
  common root causes (device_not_installed, missing_library, task_limit) each
  naming the fix tool. One call instead of build + manual triage.
- `codesys.build.force_recompile` (power-user escape hatch):
  restart CODESYS, reopen the project, then build. Use it after installing a
  package, or if you suspect in-memory state is stuck. It saves first and
  does not restart if the save fails. With no project open it only restarts.
  It is refused for a CODESYS you started by hand and for one in shared
  mode. Costs the CODESYS startup
  time; not needed in normal use.

### Online / runtime
- `codesys.online.login`: `mode` maps to OnlineChangeOption:
  `never`/`download` (full download), `try`/`online_change`, `force`, `keep`.
  Requires the device's connection (gateway + node) configured and a runtime
  reachable. Credentials are user-supplied via `username`/`password` (or
  `username_env`/`password_env` to keep secrets out of the tool-call log) and
  are never auto-generated. `setup_initial_user` (default off) creates a new device
  user only when explicitly requested.
- `codesys.online.set_credentials`: register/​provision device-user credentials
  separately from login. Same user-supplied rule.
- `codesys.online.logout` / `state`
- `codesys.online.start`: `confirm: true` required (equipment may run).
- `codesys.online.stop`
- `codesys.online.reset`: `kind` warm/cold/origin + `force_kill`;
  `confirm: true` required (clears retained state/outputs).
- `codesys.online.read`: read one/many IEC expressions from the live device.
- `codesys.online.write`: write live values; `confirm: true` required.
- `codesys.online.force` / `unforce_all`: `force` requires `confirm: true`.
- `codesys.online.snapshot`: timestamped batch read of several
  expressions (monitoring). Read structs/arrays member-by-member
  (`st.member`, `arr[1]`), because SP22 can't read a whole struct/array in one go.
- `codesys.online.forced`: list currently forced/prepared expressions
  (read-only safety check).
- `codesys.online.single_cycle`: run the stopped application for one cycle
  (or `cycles` of them) and leave it stopped. Requires `confirm: true`.
- `codesys.online.set_breakpoint` / `clear_breakpoint` / `breakpoints`:
  breakpoints on lines of Structured Text. Setting one requires
  `confirm: true`: the application halts when it reaches the line.
- `codesys.online.where`: where a halted application stands: POU, line,
  code and instance.
- `codesys.online.step`: step `over`, `into` or `out`. Requires
  `confirm: true`.
- `codesys.online.device_log`: the controller's log, with severity and
  text filters.
- `codesys.online.test`: test cases in simulation: write inputs, run an
  exact number of cycles, compare values. Pass or fail per case. A case
  that compares nothing is refused. The tool is refused
  unless the device is in simulation mode.
- `codesys.online.watch`: sample expressions every `interval_ms` for
  `duration_s` (at most 60 s) and return the series with a per-expression
  summary: first, last, min, max, number of changes. Read-only.
- `codesys.online.create_boot` / `source_download`
- `dry_run: true` on `start`, `reset`, `write` and `force` previews the
  call and changes nothing: each current value next to the new one, the
  application state, what is already forced, and any expression that cannot be
  read. It needs no `confirm`, and it runs through a separate read-only
  operation, so a preview cannot turn into the real thing.

> **Trying the online tools without a PLC.**
> `codesys.device.set_communication` with `simulation: true` runs the
> application inside CODESYS. Login, start, read, write, force and reset all
> work there, and the live test suite runs that whole cycle this way. For real
> hardware, the same tool sets the gateway and the device address, and
> `codesys.device.scan_network` lists the PLCs a gateway can reach. Setting
> the path this way has been checked to store it in the project; a login to a
> real PLC through a path set this way has not been tested yet.

### Visualization
Operator screens, through CODESYS's own scripting interface for
visualizations. Newer CODESYS versions have it: V3.5 SP22 does, SP20 and
SP19 do not, and the tools then say so.
- `codesys.visu.create`: create a visualization, optionally with its
  elements in the same call. CODESYS adds the Visualization Manager itself.
- `codesys.visu.add_elements` / `set_properties` / `remove_elements`:
  rectangles, ellipses, lines, polygons, buttons, lamps, switches, pies,
  images and frames. Position, text, colours and font. Bind variables for
  shown values, alarm colours, visibility, toggle and tap. Input actions:
  write a variable, run ST, change the shown visualization, open or close a
  dialog, switch a frame, open a dialog of the user management.
  - 16 more element types come from the editor's own toolbox: AlarmTable,
    AlarmBanner, Trend, Meter, Meter180, Meter90, BarDisplay, Label,
    TextField, Slider, Scrollbar, Checkbox, ProgressBar, SpinBox,
    InvisibleInput and GroupBox.
  - `radius`: corner radius of a RoundedRectangle in pixels.
  - `wrap`: `true` breaks text that does not fit into lines, `"ellipsis"`
    cuts it with three dots.
  - `access`: user group to `operable`, `visible` or `invisible`, such as
    `{"None": "visible", "Operator": "operable"}`. `None` is the group of
    CODESYS for nobody logged in.
  - `parameters`: on a Frame, and on an `open_dialog` action, which
    instance the shown page gets, such as `{"inst": "PLC_PRG.fbM1"}`. One
    dialog page can then serve every instance of a function block.
  - A new Polygon or Polyline takes any number of `points`, a new
    BezierCurve 4, 7, 10 and so on. The number of points of an existing
    element cannot be changed.
- `codesys.visu.page`: the page settings of a visualization (`visu`): its
  size and whether it is fixed or taken from the elements, what it is used
  as, its background colour and its interface declaration.
- `codesys.visu.set_page`: change them. `width` and `height` give a fixed
  size, `size: "auto"` goes back to the size of the elements. `usage` is
  `visualization`, `dialog`, `numpad` or `login`. `background` is a colour
  or `none`. `interface` replaces the interface declaration. All of it is
  applied in one step and read back. If CODESYS does not take one part,
  nothing is changed.
- `codesys.visu.list` / `elements` / `element_properties`: what exists, what
  is on a screen, and every property of an element with its path.
- `codesys.visu.preview`: a sketch of the screen as SVG to check the
  layout, with a list of overlapping elements and design notes (small touch
  targets, weak contrast, colour without an alarm, edges that almost line
  up). Not CODESYS's own rendering.
- `codesys.visu.screenshot`: the page as CODESYS itself draws it, saved as
  a PNG at `path`. CODESYS paints the whole page at its own size without
  its window, so this works headless and nothing is cut off. `scale` (0.1
  to 4) enlarges or reduces the picture. It shows the design, not live
  values. On a CODESYS that cannot draw without its editor the picture
  comes from the editor window, and the result says `drawn_by: editor`.
- The resource `codesys://guide/hmi-design` is a design guide for operator
  screens after high-performance HMI practice (ISA-101). The same text is in
  `skills/hmi-scada-design/SKILL.md` for clients that load skills. Two more
  resources are served: `codesys://reference/structured-text` and
  `codesys://guide/working-safely`.
- `codesys.visu.info`: element types, events, action kinds, short property
  names and colour names.
- `codesys.visu.settings` / `set_settings`: the Visualization Manager and
  its WebVisu and TargetVisu objects: start visualization, client size and
  scaling, update rate, touch handling. `settings` also lists the user
  groups of the visualization user management. `set_settings` with
  `user_groups` adds groups. A group that exists is left as it is and none
  is removed. No user is created and no password is handled: users and
  passwords are set in CODESYS.
- `codesys.textlist.list` / `read` / `write`: text lists with translations,
  for dynamic texts and language switching.
- `codesys.imagepool.read` / `set_image` / `remove_image`: image pools. An
  Image element shows `Pool.id`.
- `codesys.alarm.read` / `write`: the alarm configuration: classes, groups
  and alarms (digital, upper limit, lower limit, change) with message, class,
  minimum pending time and deactivation. CODESYS adds the classes Error,
  Warning and Info, the alarm storage and the alarm task itself.
- `codesys.trend.read` / `write`: trend recordings: the task that records
  and the variables. A trend uses the visualization libraries, so the
  application compiles with one only once it has a visualization.

  Text lists and image pools use CODESYS's scripting interface. The manager
  settings, page settings, alarms and trends use the objects behind the
  CODESYS editors, which CODESYS does not document for scripting. The
  scripting interface has no alarm table, alarm banner, trend, meter or bar
  display. Those are placed through the editor's own toolbox, which is not
  documented for scripting either.

### HMI screens
Whole operator pages from a description, with a design check. The pages are
ordinary CODESYS visualizations with named elements. Building and reading a
visualization needs CODESYS V3.5 SP22. The check of a description, the
symbols, the templates and a dry run need no CODESYS. The full guide is
[docs/hmi.md](docs/hmi.md).
- `codesys.hmi.scaffold`: propose the pages of an HMI from the variables
  the project declares. Reads programs and global variable lists (`objects`,
  default all), guesses what each variable is and lays the templates
  (`templates`, default all) out for the `panel`. Also takes `palette`,
  `title` and `helper`. Returns the description, the model and every guess
  with its reason. It reads the first 40 programs and variable lists: name
  the ones that matter with `objects`. Changes nothing.
- `codesys.hmi.template`: a page template as a screen description for a
  `panel` (a name such as `800x480`, or `{width, height}`). `template` is
  one of overview, unit, detail, alarms, alarm_history, trends, parameters,
  service, diagnostics, user, a list of them, `"all"`, or `"process"` for a
  worked example of a process diagram with a faceplate. `palette` picks the
  colours, `model` says what the plant has, `program` names the demo
  program, `list: true` lists templates and panels. What has no room on
  the panel is named in `left_out`. Without `model` the pages read a demo
  program that the answer carries in `demo_program` (for `process`: `code`).
  Create it and call it from a task before you build. Changes nothing.
- `codesys.hmi.check`: check a screen against ISA-101 practice. Give
  `screen` (a description that is not built yet) or `visu` (a visualization
  of the project, also one drawn by hand). Returns a `score` out of 100 and
  `findings`, each with a `rule` id, a `severity`, a `message` and a `fix`.
  `waive: [{rule, reason}]` sets a rule aside with a reason. `not_run`
  names the rules that could not look at this input. `list` returns the
  table of `rules`, `panels` or `palettes`. For `visu` there are also
  `level`, `grid_step`, `palette`, `variables`, `resolve`, `alarms`,
  `greyscale` and `max_findings`. For `visu` the variables of at most 40
  objects are looked up, and a note says when more are named. Changes
  nothing.
- `codesys.hmi.build`: build the pages of a `screen` description and verify
  the result. It validates the description, runs the design check, looks
  every variable up in the project, writes the pictures, a helper program
  and its task call, makes the dialogs and pages, writes alarms and trend
  recordings, sets the start page, compiles, reads every element back and
  compares it with the plan. An error of the design check stops the build
  before anything is sent to CODESYS. Warnings are listed, and a waiver
  with a reason sets a rule aside. A failed step takes the build back.
  `dry_run` returns the plan and changes nothing (`elements` adds every
  planned element). A dry run does not ask CODESYS: variables and types are
  not looked up and conflicts with what is in the project are not found.
  The real build does both before it changes anything.
  `on_conflict` is `fail` (default), `keep` or
  `overwrite` and says what happens to something that was changed by hand.
  `task` names the task for the helper program, `helper` names the program
  (default `PRG_HMI`), `render_dir` gets a PNG of every page. Needs a
  project that is logged out. Save the project after the build.
- `codesys.hmi.adopt`: read a visualization (`visu`) that was drawn by hand
  into a screen description that `codesys.hmi.build` can build back after a
  waiver for N4 and with `on_conflict: "overwrite"`. `title` and `level`
  set the page title and display level. `not_represented` says what could
  not be read and has to be put back by hand, `suggestions` name elements
  that have the form of a widget, `check` and `notes` say what stands in
  the way of a build. Changes nothing.
- `codesys.hmi.symbols`: 56 process symbols drawn for this project, with
  ports. `action` is `list` (with `group`), `ports` and `elements` (with
  `symbol`, `x`, `y`, `size`, `rotation`; `elements` also `state_variable`
  and `name`), `svg` (with `state`, `tag`, `show_state`, `manual`, `alarm`),
  `sheet` (all symbols, or `symbols`) or `check_svg` (with `svg`, `ports`,
  `kind`, `name`: is an SVG of your own safe to use). `palette` picks the
  colours. `path` writes the picture to a file that ends in `.svg` or
  `.png`. One symbol is written as `.svg` only. An SVG that passes
  `check_svg` is not added to the symbol set: put it into an image pool and
  show it with an Image element. During a pause the whole tool is held,
  because it can write a file.

### Library Manager
- `codesys.library.list_installed`: enumerate libraries in the system repos.
  Filter with `pattern`, cap with `limit`.
- `codesys.library.contents`: what a library contains (function blocks,
  functions, types, interfaces) with documentation; `element` for one
  element's full text and members. Read from the repository on disk, so it
  works for compiled libraries and does not start CODESYS.
- `codesys.library.search`: which installed library provides a block or
  type: a regular expression over the element names of every library.
- `codesys.library.declaration`: the declaration of an element of a library
  that ships as source. Compiled libraries do not expose it.
- `codesys.library.signature`: inputs, outputs and in-outs of a library
  element with their types, as the compiler sees them. Works for compiled
  libraries that the open project references.
- `codesys.library.list_project`: references in the current project.
- `codesys.library.add`: add a reference. Pass `placeholder=<name>` to
  add as a placeholder pointing at the named library (placeholder
  resolution happens at compile time).
- `codesys.library.remove`: remove a reference by name.
- `codesys.library.update`: bump a referenced library to the latest
  installed version (or pin a specific one with `to`).

### Devices / PLCopenXML
- `codesys.device.list_installed`: search the system device repository
  (3000+ devices) by name / vendor / description / family / category /
  keywords. Returns the DeviceID (type/id/version).
- `codesys.device.categories`: enumerate device categories.
- `codesys.device.tree`: list device nodes in the project with their
  current type/id/version. The starting point for add/update.
- `codesys.device.add`: add a device to the tree. Resolve by
  `device_name` (highest installed version) or explicit `type`+`id`(+`version`);
  `parent` selects the node (`/` for a top-level PLC). Verified building a
  PLC → Ethernet → EtherNet/IP Scanner chain. Fieldbus devices need a
  compatible parent (CODESYS enforces this; the tool surfaces a clear hint).
- `codesys.device.update`: change a device node's version. The fix for
  device-descriptor library pins: updating an old PLC descriptor (e.g.
  PLCWinNT 3.1.3.0, which drags in an uninstalled IoStandard 3.1.3.1) to the
  installed version re-points it at current libraries, which turns a broken
  build clean.
- `codesys.device.parameters`: list a device's parameters across its
  connectors: config (IPAddress, SubnetMask, DeviceName, …) and I/O channels
  (`is_mappable_io`, `channel_type`, `mapped`). Filter by `name` or
  `mappable_only`.
- `codesys.device.set_parameter`: set a parameter value by name (e.g.
  `IPAddress` → `"[192, 168, 0, 10]"`, `DeviceName` → `"'plc1'"`). Returns
  before/after. I/O note: mappable channels appear in `device.parameters`,
  but channel→variable binding only materializes once the device's process-data
  connections are configured (an EtherNet/IP assembly, a Modbus map, …); a bare
  adapter has no channels to bind. Configuring those connections is
  device-specific and not exposed by the SP22 script API. Set them in the IDE or via
  a PLCopenXML import of a pre-configured device.
- `codesys.device.io_channels`: a device's I/O channels: path, direction,
  type, IEC address and mapped variable.
- `codesys.device.map_io`: map variables to channels or clear mappings. An
  existing variable is named with its path (`Application.GVL_IO.xStart`); a
  plain new name creates a variable at the channel. All entries are checked
  first and applied all or nothing. Has a `dry_run`.
- `codesys.device.io_export_csv` / `io_import_csv`: the device editor's
  I/O mapping CSV, out and back in.
- `codesys.device.set_enabled`: enable or disable a device or module.
- `codesys.device.plug` / `unplug`: put a module into a slot of a modular
  device, or take it out.
- `codesys.device.install_description`: install device description files
  (devdesc, ESI, EDS, GSDML, IODD) into the device repository.
- `codesys.device.uninstall_description`: remove one from the repository.
  Needs `confirm: true`: it affects every project on the computer.
- `codesys.device.communication`: the gateway, device address and simulation
  mode `online.login` will use, plus the gateways configured in CODESYS.
- `codesys.device.set_communication`: set the gateway and device `address`
  (or `ip`), and switch `simulation` mode on or off. Returns before/after.
- `codesys.device.scan_network`: the PLCs a gateway can reach.
- `codesys.device.add_gateway` / `remove_gateway`: register or remove a
  gateway in the CODESYS installation. A fresh install has none, and without
  one no device address can be set. Defaults to the local gateway service
  (`localhost:1217`).
- `codesys.project.import_xml`: import a PLCopenXML file (devices,
  POU trees, GVLs, whole subsystems). The clean alternative to the
  interactive `Add Device...` wizard. Pass `parent=<path>` to scope.
- `codesys.project.export_xml`: export tree objects to PLCopenXML.
  Pairs with `import_xml`: export once from a working project, replay
  in your CI.

### Symbol configuration
- `codesys.symbol.create_config`: add a Symbol Configuration under the
  application (`export_comments`, `support_opc_ua` flags). Idempotent.
- `codesys.symbol.list`: list the project's symbol configurations.
- `codesys.symbol.exported`: which variables are marked for export and with
  what access, per POU/GVL, across the project or for one `target`.
- `codesys.symbol.set`: set, change or remove the export of one variable,
  several, or a whole POU/GVL, without rewriting its declaration. Never stacks
  a second pragma.
- How symbols are selected: the script API has no per-symbol call. Export
  is controlled by the declaration pragma `{attribute 'symbol' := 'readwrite'}`
  (or `'read'`/`'write'`/`'none'`), which the configuration collects at build.
  These two tools read and edit those pragmas.

### Task configuration
- `codesys.task.list`: tasks with `kind`, `interval`, `event`, `priority`,
  `watchdog` and the POU calls of each, in call order.
- `codesys.task.set`: set a task's `kind` (cyclic, freewheeling, event,
  status, ...), its `event` variable, `interval` (IEC TIME), `priority`, and
  watchdog.
- `codesys.task.create`: create a new task (optionally with kind, event,
  interval, priority).
- `codesys.task.add_call`: have a task call a POU, at the end or at an
  `index`. Checks that the POU exists and is not already called, which CODESYS
  itself does not.
- `codesys.task.remove_call`: stop a task calling a POU. The POU stays.
- `codesys.task.delete`: delete a task. Lists the calls it dropped and the
  tasks that remain.

### System / installer
- `codesys.system.list_installations`: wraps `APInstaller.CLI
  --getInstallations`. Re-discover installs after a package add.
- `codesys.system.install_package`: install a `.package` /
  `.cdsv3pkg` via `APInstaller.CLI --install`. Restart CODESYS via
  `build.force_recompile` for new content to surface.

### Library installation + auto-remediation
- `codesys.library.repositories`: list known library repositories.
- `codesys.library.create_repository`: add an editable User repo so
  `library.install` has somewhere to write. One-time setup.
- `codesys.library.install`: install a `.library` /
  `.compiled-library` into an editable repository.
- `codesys.library.find_on_disk`: search the filesystem for matching
  `.library` files. Pure host-side; useful before invoking install.
- `codesys.library.install_missing`: end-to-end orchestrator.
  Diagnose → search disk → install matching files → auto-fix version
  pins → re-diagnose. When the project pins a version of an
  already-installed library that no longer exists on disk (the
  `IoStandard 3.1.3.1` case), it removes the broken reference and
  re-adds at the library's bare name so CODESYS resolves to the
  highest installed version. Saves the project. Classifies each
  entry as `installed` / `version_fixed` / `version_mismatch_on_disk` /
  `not_found` / `vendor_mismatch` / `install_failed` /
  `fix_failed_at_remove` / `fix_failed_at_add` /
  `fix_uncertain_after_remove`. A file from another vendor is not taken for
  a library whose vendor is known. The project is not saved when a step
  failed after a reference was removed. Pass `application` when the project
  has several applications. Set `auto_fix_version=false` to keep the legacy
  report-only behavior.
- `codesys.library.resolve_missing`: invoke IDE's "Download missing
  libraries..." workflow with prompts suppressed.
- `codesys.library.diagnose`: scan the project for unresolved
  references and surface them with name/version/vendor parsed from
  the IDE's "library not installed" errors. Auto-attached to the
  `project.open` response when missing refs are detected; call
  directly anytime to re-check after an install.

**Typical missing-library flow** (LLM perspective):
1. `project.open` returns `library_diagnostics` listing missing refs.
2. `library.install_missing` runs the whole find+install+fix loop.
3. If a library is installed but at a different version, the orchestrator
   auto-applies the fix (remove broken pin, re-add at name, save) and
   reports `version_fixed` with the now-resolving `target_version`.
4. If any entries come back `not_found`, the LLM uses
   `system.install_package` (with a vendor-supplied `.package`) or
   `library.resolve_missing` (online IDE fetch).
5. Caveat: some CODESYS device descriptors (e.g. PLCWinNT V3)
   declare specific library version dependencies in their `.devdesc`
   files. The Library Manager auto-fix does NOT touch those. They
   surface as build errors sourced from the device name, not the
   Library Manager. A device-side fix is on the roadmap.

</details>

## Version control

CODESYS Git and CODESYS SVN are paid add-ons. Each adds its own script
interface, but this server has no tools for them yet. The path that works on
every install is the mirror export plus your own VCS: `project.mirror_export`
writes one diffable `.st` per code object (folder hierarchy preserved, FB
bodies as `__self__.st`, property Get/Set as separate files), which you commit
with plain git/svn. Each export writes a list of its files to
`.codesys_mirror.json` in the folder. With `clean: true` it removes the files
the last export wrote and this one did not, and nothing else, so a `.st` file
you put there by hand, a `.git` folder or a README stays. A folder without
that list is not cleaned the first time. If part of the project tree cannot be
read, the result says `incomplete` and nothing is removed. An object whose
text cannot be read, or whose file cannot be written, is listed under
`failed`, and the file an earlier export wrote for it is kept. Two objects that would map to the same file (the same name on two
PLCs) each get their own file.

```
# after editing the project via the MCP tools:
codesys.project.set_info { version: "1.2.0" }      # stamp the version
codesys.project.mirror_export { out_dir: "<repo>/src", clean: true }
# then, externally:
git -C <repo> add -A && git -C <repo> commit -m "release 1.2.0"
```

Verified: a `mirror_export` → `git init`/`add`/`commit` round-trip tracks the
exported `.st` files as ordinary diffable source.

## What's verified

<details>
<summary><b>Expand the full end-to-end verification log</b></summary>
<br>

Every claim below has been exercised against a real CODESYS V3.5 SP22 Patch 1
install (`C:\Program Files\CODESYS 3.5.22.10`), not mocked.

**Core and offline:**

- Spine: process spawn, the `watcher.ready` handshake, MCP `initialize` +
  `tools/list`, lazy spawn (no 60 s init timeout), and staging the watcher script
  from a UNC source to a local workdir.
- `codesys.ping`: round-trips with `pong: true` in ~5 to 18 ms once spawned;
  `verbose: true` adds a diagnostic block (injected globals + enum members).
- `codesys.info`: returns the host install summary, including the patch
  number read from `Setup.Version.Patch`.
- `codesys.project.create_standard`: copies `Templates/Standard.project`,
  opens it, and returns a summary; the right starting point for anything that
  needs to compile.
- `codesys.project.tree`: walks the project to a given depth, serializing
  name/guid/type/is_folder/children per node.
- POU authoring: `pou.create` (Program/FB/Function), `create_folder`,
  `create_method`, and `create_property` all produce the correct tree nodes and
  type GUIDs, with Get/Set accessors auto-generated for properties;
  `set_text`/`get_text` round-trip the declaration and implementation.
- `codesys.build.build`: compiles and returns `{errors, warnings, messages}`,
  each message structured with `severity`, `text`, `prefix`, `number`, `source`
  (e.g. `"PLC_PRG"`), and `position` (e.g. `"Line 1, Column 1 (Impl)"`). A fresh
  Standard.project with broken ST reported 31 errors + 1 warning at the right
  positions; fixing the ST dropped that to 16 (the rest are device-package
  errors, see [Known limitations](#known-limitations)).
- `codesys.device.*`: `device.tree` lists nodes with versions; `device.add`
  built a full `PLCWinNT (x64) → Ethernet → EtherNet/IP Scanner` chain; and
  `device.update` re-pointed an outdated PLC descriptor, taking a Standard
  project's build from 16 to 17 errors to 0 (the IoStandard pin fix).
- `codesys.library.*`: `add`/`list_project` manage references, `diagnose`
  parses missing-library errors, `install_missing` auto-fixes version pins, and
  `repositories`/`create_repository`/`install` cover packaging.

**Online, against a CODESYS Control Win V3 x64 soft PLC:**

- The full `codesys.online.*` cycle is proven end-to-end: `login` with
  user-supplied credentials → `start` → `read` a live-incrementing counter →
  `write` a value that changed the PLC's behavior → `stop` → `logout`. It needs
  the comm path (gateway/target binding) set once in the IDE, because that step
  isn't scriptable in the SP22 API. After that it persists in the project and
  the tools drive everything else.

**Reliability, across repeated restart cycles and the live suite:**

- Process adoption: a restarted host attaches to the running watcher instead
  of spawning a duplicate, avoiding two-IDEs-on-one-workdir races.
- Hung-watcher recovery: a stale heartbeat is detected, and the watcher is
  killed and respawned on the next call.
- Dialog guard: the storage-format-upgrade modal that `device.update` raises
  is auto-confirmed, so the operation completes unattended.

**Shared mode and edits of one part, tested on a sandbox system with SP22
Patch 1, SP20 Patch 1 and SP19 Patch 7:**

- Switch to shared and back with the same CODESYS process, the project open
  and a simulation login kept.
- In shared mode: read and write text, build, and the online tools in
  simulation.
- Text typed into an open editor is not written over, also when it is typed
  while a command runs or after the switch back. Typing was done with key
  messages to the editor, not by a person at the keyboard.
- A dialog opened in the window makes tools wait and is not clicked.
- A diagram that is changed by hand while a write of it is held: the change
  stays.
- `codesys.pou.edit_diagram` on a ladder, an FBD and a CFC program: pins
  bound, a block added, networks added, replaced, moved and deleted. Read
  back, built, and run in simulation.
- Not run: SP17 (not installed here), SP21, a real controller in shared
  mode, and `--headless` has no shared mode.

**HMI screens, tested on a sandbox system:**

| What | SP22 Patch 1 | SP20 Patch 1 and SP19 Patch 7 |
|---|---|---|
| Build of the ten templates on 1280x800, 800x480 and 480x800: compiles, reads back equal to the plan | ran | refusal only |
| Process diagram and one faceplate for two pumps | ran | refusal only |
| Build again after a hand edit: fail, keep, overwrite | ran | refusal only |
| A build that does not compile is taken back | ran | refusal only |
| `codesys.hmi.adopt`, then built back with a waiver for N4 and `on_conflict: "overwrite"` | ran | refusal only |
| Page settings with `codesys.visu.page` and `set_page` | ran | refusal only |
| Picture drawn by CODESYS without its window, also headless | ran | refusal only |
| Editor element types placed and compiled: alarm banner, alarm table, trend, meter, bar display, label, slider | ran | refusal only |
| Simulation: a value, a state and an alarm raised and cleared | ran | not run |
| `codesys.hmi.template`, `codesys.hmi.scaffold` and a dry run | ran | answered, nothing is built |

- The other nine editor element types (Meter180, Meter90, TextField,
  Scrollbar, Checkbox, ProgressBar, SpinBox, InvisibleInput, GroupBox) were
  created and read back once in a probe on SP22 Patch 1. They are not in
  the live tests. Host tests cover them.
- "Refusal only" means: SP20 Patch 1 and SP19 Patch 7 answer that they have
  no scripting interface for visualizations, and I checked that they answer
  so.
- The check of a description and the symbols need no CODESYS at all.
- Headless was run for the picture and the visualization tools only. The
  other rows ran with the CODESYS window.
- The pictures CODESYS draws show the design. The test pictures with live
  values are the host's model of the page drawn by a browser, not CODESYS.
- Not run: acknowledging an alarm inside the alarm manager, trend recording
  in simulation, SP21, a real controller, TargetVisu and WebVisu.
- Please verify on your own setup before you rely on it.

</details>

## Known limitations

- The Standard template ships an outdated device descriptor. CODESYS's
  `Standard.project` instantiates `PLCWinNT` (Control Win V3) at an old version
  that pins an uninstalled `IoStandard 3.1.3.1`, so a fresh build reports
  `"Device not installed to the system"` and a cascade of `"Unknown type:
  'IoConfigTaskMap'"` errors (~16 in total). The fix is in-session:
  `codesys.device.update` bumps the PLC to the installed version, re-points it at
  the current IoStandard, and the build goes to 0. (The legacy PLCWinNT, device id
  `0000 0001`, has no fieldbus slots; the x64 variant `0000 0004` accepts the
  EtherNet/IP chain.)
- The comm path to real hardware is only partly tested.
  `device.set_communication` stores the gateway and address in the project, and
  the whole online cycle is tested in simulation mode. A login to a real PLC
  through a path set this way has not been tested: if it fails, set the path
  once in the IDE (double-click the PLC → Communication Settings → Scan
  Network) and save.
- A device package that is not installed at all needs a manual install. The
  same errors then appear when opening the project in the GUI on a clean
  machine. Install it with `codesys.system.install_package`
  via APInstaller. (For the Standard-template case above, `device.update` is the
  simpler fix.)
- `pou.create_folder` doesn't always return a handle. On SP22,
  `parent.create_folder(name)` returns `None` instead of the new folder, so the
  handler re-queries the parent's children to recover it. If even that fails, the
  response is `{created: true, name, note: "handle not recoverable"}`. The folder
  is created either way.
- The workdir is redirected under the Store-app Claude Desktop. Because the assistant
  Desktop is a Microsoft Store (packaged) app, a `MCPTOOLKIT_WORKDIR` you set is
  app-container-redirected to
  `%LOCALAPPDATA%\Packages\Claude_pzs8sxrjxfjjc\LocalCache\Local\mcptoolkit-for-codesys\`
  rather than the literal path. It works, because both the server and CODESYS see
  the same redirected folder, but the `commands/`/`results/` files won't be where you
  typed. Launching outside the Store app (for example over SSH) avoids the redirect.
- An install without the CODESYS Scripting package cannot be driven. The
  Script Engine ships as a separate package. Without it CODESYS cannot run
  `--runscript`, so the watcher never comes up: with `--headless` CODESYS
  exits with code 0, and with the IDE visible it stays open and the call fails
  at the startup timeout. Seen on a fresh CODESYS 3.5.22.60 install. The
  server detects this and names it in the error instead of blaming the watcher
  path. Fix it by installing CODESYS Scripting into that installation with
  the CODESYS Installer, or point `--sp` / `CODESYS_PROFILE` at one that has
  it.
- With two patches of the same service pack, the newest one that has the
  Scripting package wins. `--sp 22` picks SP22 Patch 1 over a Patch 6 that
  lacks the package. To drive one particular patch regardless, pass
  `CODESYS_EXE`/`CODESYS_PROFILE`.
- A soft PLC with user management shows a modal login dialog. The first
  login of an IDE session pops a *Login* dialog asking for device credentials.
  Nothing answers it, so `codesys.online.login` times out and the host respawns
  CODESYS, which looks like a crash. Log in once by hand in the IDE for that
  session, or store the device credentials in the project.
- Project paths with non-ASCII characters cannot be opened. The watcher runs
  on IronPython 2.7 inside CODESYS and cannot open a path containing non-ASCII
  characters. Text inside a project (comments, declarations) round-trips
  correctly. That was a separate bug and is fixed. Keep project paths ASCII.
- Tool names are advertised with underscores, not dots. The Anthropic
  Messages API only accepts `^[a-zA-Z0-9_-]{1,64}$`, so `codesys.project.open`
  goes on the wire as `codesys_project_open`. This document spells the dotted
  form throughout because that is the internal name; the server accepts either
  when a call comes in, so both work.
- Shared mode does not see every change a person makes. It sees what they
  do in an editor. It does not see a replace in the whole project, edits in
  dialogs and edits in the tree. Device parameters, I/O mappings, libraries
  and visualization settings are not checked. Two people and the tools on
  one object at the same moment is not something I tested. See
  [docs/shared-ide.md](docs/shared-ide.md).
- In shared mode a build or an import still keeps the window busy while it
  runs, because CODESYS does that work on the thread of its window.
- `codesys.pou.edit_diagram` refuses programs with parts that CODESYS leaves
  out of its PLCopenXML export, such as a network that is commented out or a
  comment at a variable. SFC is not changed in parts. A write gives the
  elements new ids, so read the diagram again before the next edit by id.
- SP17 is not installed here, so nothing was tested on it.
- The HMI tools need CODESYS V3.5 SP22. SP20 Patch 1 and SP19 Patch 7
  answer that they have no scripting interface for visualizations. SP21 was
  not tried. The check of a description, the symbols, the templates and a
  dry run work without CODESYS.
- A dry run of `codesys.hmi.build` does not ask CODESYS. Variables and
  types are not looked up, and conflicts with what is in the project are
  not found. The real build does both before it changes anything.
- After a build, three things are not compared with the plan, because
  CODESYS does not give them to a script: what an input action does, the
  settings of a trend, an alarm table, an alarm banner, a meter and a
  slider and which page a Frame shows with its parameters, and the access
  of user groups. When such an element is made again on a page that was
  there before, a change made to it by hand is gone. The result lists these
  elements.
- `codesys.hmi.adopt` cannot read what an input action does, nor the
  configuration of alarm tables, trends and frames. It names each one. Put
  them back by hand. The description it returns builds only after a waiver
  for N4 (the page has no alarm banner) and with `on_conflict:
  "overwrite"`. A dialog is not built back as it is, and the page
  background becomes the background of the palette.
- An SVG of your own is checked and drawn by `codesys.hmi.symbols`, not
  stored. A `line` or `process` widget takes only the 56 symbols.
- Trend axes keep the CODESYS defaults. `seconds` of a trend widget is not
  applied. `access` of a widget is not applied either. A note says so in
  both cases.
- The alarm marks in the banner and on the navigation follow the alarm
  conditions, not the alarm manager. They go when the condition goes,
  acknowledged or not. They also come at once, without the pending time and
  the hysteresis of the alarm. The alarm list shows the alarm manager's
  state.
- A script cannot set the drawing order. A widget that is made again lies on
  top of what was added by hand at that place. The result names what is now
  under it.
- The record of a build must stay beside the project. For `Plant.project`
  it is `Plant.hmi.json`. A project that was never saved gets none. A copy
  made with save as does not take it along. A new project saved over an old
  one of the same name finds the old record, and the build is refused until
  you move it away. A record that cannot be read, or a project folder the
  server may not write to, stops the build as well. Save the project after
  a build, so project and record agree.
- After a build is taken back, alarm classes, the alarm configuration, new
  trend recordings and the objects CODESYS adds with the first page stay in
  the project. The result says so in `left_in_place`.
- A simulated application with trend recordings stopped at start in several
  of my runs, inside the CODESYS trend storage, with a dialog that nobody
  answers. I did not find the cause.
- The design check takes the common greens and reds for state colours. A
  light red such as `#E57373` is not taken for red. A command without
  confirmation is a warning, not an error. No rule compares the limit marks
  of an analog indicator with the alarm limits.
- A navigation word must fit beside the alarm mark of its button and, on a
  rail, beside the bar that marks the current page. A word that does not is
  refused with the number of characters that fit.
- The process example of `codesys.hmi.template` has no room on 480x272 and
  272x480.
- `_eval` / `_introspect` are off by default. These development-only watcher
  ops run arbitrary IronPython inside the IDE process, so they are never exposed as
  MCP tools and register only when `MCPTOOLKIT_DEV=1` or a `<workdir>/dev.flag`
  exists. Leave them off outside development (see
  [Security model](#security-model)).

## Roadmap

Done: device add/update + parameters, symbol configuration, task configuration
(list/set/create), variable-level POU editing, library manager +
auto-remediation + `library.update`, structured `project.diff`, `build.validate`
lint, PLCopenXML import/export, the full online surface incl. monitoring
snapshots and `dry_run` previews, task POU calls and task type, symbol export
editing, the communication path and simulation mode, reliability (adoption/recovery/dialog guard), host fake-watcher
tests, the live integration suite, and the mirror-export → VCS workflow.
Remaining / wishlist:

- Online against a real PLC in the live suite: the online cycle is tested
  in simulation mode; a run against a soft PLC, with login credentials, is not
  automated.

Possible through the script API but not built yet: trace objects and the
Git/SVN add-on interfaces.

Not available in the script API, as far as probing and the API stubs show:
online method calls, whole-struct/array online reads (read members) and task
cycle times. Alarm tables and trend elements are not in the script API
either. They are placed through the editor's toolbox on SP22.

## Security model

This server drives an industrial PLC IDE and can command a live runtime, so
treat it accordingly:

- Real controllers are off by default. The server starts at
  `--plc-access simulation`: the tools work on the project and in CODESYS's
  simulation, and a call that would reach a device that is not in simulation
  is refused with `PlcAccessDenied`. `--plc-access monitor` allows connecting
  and reading. `--plc-access control` allows start, stop, write, force and
  download, only on controllers named with `--allow-plc`, and only after an
  operator typed the operator passphrase into a window on the computer that
  runs the server. No tool changes the level. Decisions are logged in
  `plc_audit.log` in the workdir. Details and limits:
  [docs/security.md](docs/security.md).

- The `<workdir>` is the trust boundary. The host↔watcher channel is
  file-based JSON IPC with no authentication by design. Anything that can
  write a file into `<workdir>/commands/` can invoke any registered op and
  thereby drive CODESYS. The control that protects this is filesystem ACLs:
  keep the workdir on a per-user, non-shared path (the packaged Claude Desktop
  default under `LocalCache` is already user-ACL'd). Never point the workdir at
  a world-writable or network-shared directory.
- `_eval` / `_introspect` are arbitrary-code dev gates, OFF by default.
  They execute arbitrary IronPython inside the IDE process and are enabled only
  when `MCPTOOLKIT_DEV=1` or a `dev.flag` file exists in the workdir
  (evaluated once at startup). Don't ship `dev.flag`; leave them off in any
  shared or production context.
- Credentials are user-supplied, never invented. `online.login` /
  `online.set_credentials` take `username`/`password` from the caller. The
  server never generates, defaults, or hardcodes them, and `setup_initial_user`
  (creating a device account) is opt-in. Prefer `username_env`/`password_env`
  (names of host environment variables the server reads) so the raw secret
  never appears in the tool-call arguments (which are logged in the transcript).
  Note the password still transits `<workdir>/commands/<id>.json` transiently
  (deleted before use), which is another reason to ACL the workdir.
- Physical-impact online ops require `confirm: true`. `online.start`,
  `reset`, `write`, and `force` actuate real equipment, so they're gated at the
  MCP boundary and return `ConfirmationRequired` unless explicitly confirmed.
  `online.login` is gated the same way unless it only attaches
  (`mode: "keep"`), because every other mode can download the program. Each of
  them has a `dry_run`.
- Login no longer removes other applications by default.
  `delete_foreign_apps` now defaults to false and needs `confirm: true`.
- A name that fits two controllers is refused. In a project with more
  than one PLC, `application` must name one of them, as `Device/Application`
  or by the device name. The result of login, write and force names the
  controller that was used.
- `write` and `force` commit only what the call named. If values are
  already prepared (by an earlier failed call or by hand in the IDE), the call
  stops and lists them. `discard_prepared: true` drops them first.
- Closing a project with unsaved changes is refused (`project.close`,
  `project.create_standard`) unless the call says `discard_changes: true`.
- The dialog guard won't auto-confirm destructive prompts. It clicks
  Yes/OK on the watcher's own benign modals (storage-format upgrade, save) but
  skips any dialog whose text looks destructive (delete/overwrite/erase/…) or
  that mentions a download, an online change, a login or the controller,
  surfacing those via `codesys.diagnose` instead.
- The workspace page listens on `127.0.0.1` by default. Its actions are
  POST requests with a token header, a checked Host and Origin, and JSON
  only. The token is printed in the terminal where the page was started. It
  is kept in memory, in no file and in no tool result, so the assistant
  never sees it. The page cannot change the PLC access level and never
  handles the passphrase. Started without a terminal it shows status only.
- Pause and review state are files in the workdir. No tool writes them, and
  the file tools refuse those paths under any spelling. A program running
  as the same Windows user can still write them, so protect the workdir.
- Command ids are filename-validated before becoming result filenames, so
  a crafted command can't path-traverse out of `results/`.

Subprocess calls (CODESYS spawn, APInstaller, package install) use argument
lists, never `shell=True`. Path/POU/template inputs go through `_validation.py`
(absolute-path, extension, null-byte, `..` rejection) on the host before
reaching the watcher.

## Architecture notes & gotchas

- `KeyboardInterrupt` is NOT an `Exception` subclass in IronPython 2.7, so
  catch it separately. The watcher already does.
- Do not call `system.execute_on_primary_thread`. It was removed in SP21 P5.
- Do not start threads for background work; the watcher must stay on the UI
  thread. Shared mode uses a Windows Forms timer, which fires on that thread.
- A timer also fires inside the person's own commands, for example in the
  middle of their build. So it only notes that a command is due, and the
  command runs when the window is idle.
- After the script returned, CODESYS answers "Stack empty" to a request for an
  online application. Shared mode gets that object from a short script run
  and keeps it while it says it is logged in.
- Each MCP tool call is serialized through the watcher. Concurrent tool calls
  from the assistant will be processed in order. This is intentional: the CODESYS
  model is not thread-safe.

## Acknowledgements

- CODESYS GmbH, for the CODESYS Development System and its Python
  ScriptEngine, which this server drives. CODESYS® is a registered trademark of
  CODESYS GmbH; this project is independent and not affiliated with or endorsed
  by CODESYS GmbH.
- Anthropic, for the [Model Context Protocol](https://modelcontextprotocol.io)
  and the `mcp` Python SDK.
- Prior CODESYS MCP projects that inspired this work (no code reused):
  [`johannesPettersson80/codesys-mcp-toolkit`](https://github.com/johannesPettersson80/codesys-mcp-toolkit)
  and [`phobicdotno/Codesys-MCP-SP21-plus`](https://github.com/phobicdotno/Codesys-MCP-SP21-plus).
- [`johannesPettersson80/codesys-mcp-toolkit`](https://github.com/johannesPettersson80/codesys-mcp-toolkit)
  (MIT licence) again, for working out the PLCopenXML that CODESYS accepts
  for a continuous function chart, its pages and marks, and for SFC branches
  and step actions. Collecting the import messages and measuring text
  widths to place CFC elements are their ideas too. A
  CFC keeps its wires only when each one runs through a connector of its
  own, and I had given up on writing CFC before reading that there. The
  code here is my own; the knowledge of the file layout is theirs.
- The same project again for the idea of a live panel next to the chat, with
  a review list, accept and revert per change, and a pause. The workspace
  page here is built separately and works differently, but I saw it there
  first.
- [MoonSigh99](https://github.com/MoonSigh99), for the idea of the shared
  IDE mode, the switch between the modes, and the edit of one part of a
  diagram ([#8](https://github.com/zbest1000/mcptoolkit-for-codesys/issues/8)).
  The timer that works after the script returned, the "Stack empty" finding
  and `bind` and `add_block` on a diagram are theirs. I wrote the code here
  from that description.
- And once more for the HMI work. I followed these ideas and methods from
  [`johannesPettersson80/codesys-mcp-toolkit`](https://github.com/johannesPettersson80/codesys-mcp-toolkit)
  (MIT licence), and copied no code: painting a visualization to a bitmap,
  the `VisualProperty` size, usage and background members, the radius
  members, access right objects, user group creation, the user management
  action factory, describing a page as a grid of cards, scaling a page from
  one reference size to the panel, a generated helper program, card
  components and a line of stations, right-angle pipe routing, plausibility
  checks for process diagrams, and an allow-list check for a custom SVG.
  Every symbol in
  `codesys.hmi.symbols` is drawn by this project. None is taken from a
  symbol library.

## License

MIT. See [`LICENSE`](https://github.com/zbest1000/mcptoolkit-for-codesys/blob/main/LICENSE). Declared in `pyproject.toml` via
`license = { file = "LICENSE" }`.

# Configuration

Every setting, in plain language, and when you'd use it. Most people need none of
these because the defaults work. You set them either as command-line arguments in
your Claude Desktop config, or as environment variables.

## Command-line arguments

These go in the `args` list of your Claude Desktop config (see the
[main README](../README.md#configure-claude-desktop)).

| Argument | What it does | When you'd use it |
|---|---|---|
| `--workdir <folder>` | Sets the shared folder the server and CODESYS use to exchange messages (the "mailbox"). | To pin a specific location, or to make a remote setup match (see [../REMOTE.md](../REMOTE.md)). Default: a folder under your temp directory. |
| `--sp <number>` | Picks which CODESYS service pack to drive, e.g. `--sp 22`. With several patches of it installed, the newest one that has the CODESYS Scripting package is used. | When you have more than one CODESYS version installed and want a specific one. |
| `--headless` | Starts CODESYS with no visible window. | When you don't need to see the IDE (e.g. a server with no screen). Otherwise CODESYS opens visibly. |
| `--ide-mode <mode>` | `online` (default): the tools have CODESYS to themselves and its window is locked. `shared`: you can work in the CODESYS window while tools run. See [shared-ide.md](shared-ide.md). | When you want to edit beside the assistant. Needs the window, so not with `--headless`. |
| `--startup-timeout <seconds>` | How long to wait for CODESYS to bring the watcher up. | Raise it on a cold start, especially in `--headless` mode, where the IDE rebuilds its device repository before the script engine starts. Default: 90, or 180 with `--headless`. |
| `--timeout-scale <factor>` | Multiplies every per-tool timeout. | On a slow machine. The defaults assume a local workstation; CODESYS in a VM or driving a soft PLC is routinely 2 to 3 times slower, and `project.open` timing out at 120 s is usually the first sign. Try `2.5`. Default: 1.0. |
| `--allow-dir <folder>` | Limits the files and folders the tools may open or write to this folder and what is below it. Repeat it for more folders. | When the assistant should only reach your project folder. Without it there is no limit. |
| `--plc-access <level>` | What the tools may do to a real controller: `simulation` (default, nothing), `monitor` (connect and read) or `control` (also start, stop, write, force, download). See [security.md](security.md). | Leave it at the default unless the assistant has to work with a real controller. |
| `--allow-plc <name>` | Names a controller the tools may reach, by its device name in the project or its address. Repeat it for more. | Needed for `--plc-access control`. Optional for `monitor`. |
| `--unlock-minutes <minutes>` | How long an operator approval lasts. Default 15. `0` asks for every call. | To shorten or lengthen the time between passphrase prompts. |
| `--log-level <level>` | How much detail the server logs: `DEBUG`, `INFO`, `WARNING`, or `ERROR`. | `DEBUG` when troubleshooting; `INFO` is the default. |

## Environment variables

Set these in the `env` block of your Claude Desktop config, or in your shell.
The `MCPTOOLKIT_*` variables do not duplicate the flags above. The two are
layered:

```
command-line flag   >   environment variable   >   built-in default
```

Use a flag for an explicit, per-launch setting. Use an
environment variable for one you set once (for example, export
`MCPTOOLKIT_SP=22` in your shell, then override it for a single run with
`--sp 20`). Some settings are env-only on purpose: the CODESYS install
paths below are per-machine config you set once, the dev gate is a machine-level
debug switch, and credential *references* keep secrets out of the logged `args`.

| Variable | What it does |
|---|---|
| `MCPTOOLKIT_WORKDIR` | Same as `--workdir`. The mailbox folder. |
| `MCPTOOLKIT_SP` | Same as `--sp`. Prefer this CODESYS service pack. |
| `MCPTOOLKIT_HEADLESS` | Set to `1` for the same effect as `--headless`. |
| `MCPTOOLKIT_IDE_MODE` | Same as `--ide-mode`: `online` or `shared`. Another value is reported in the log and means `online`. |
| `MCPTOOLKIT_STARTUP_TIMEOUT` | Same as `--startup-timeout`, in seconds. Raise it if the first CODESYS start after a reboot times out. |
| `MCPTOOLKIT_TIMEOUT_SCALE` | Same as `--timeout-scale`. Multiplies every per-tool timeout, for slow machines. |
| `MCPTOOLKIT_ALLOWED_DIRS` | Same as `--allow-dir`. Several folders are separated with `;`. |
| `MCPTOOLKIT_PLC_ACCESS` | Same as `--plc-access`. |
| `MCPTOOLKIT_ALLOWED_PLCS` | Same as `--allow-plc`. Several names are separated with `,`. |
| `MCPTOOLKIT_UNLOCK_MINUTES` | Same as `--unlock-minutes`. |
| `MCPTOOLKIT_LOG` | Default log level (`DEBUG`/`INFO`/`WARNING`/`ERROR`). |
| `MCPTOOLKIT_BROWSER` | Path of Edge, Chrome or Chromium. `codesys.hmi.symbols` uses a browser to write the symbol sheet as PNG. Set this only when the browser is not found by itself. Without a browser the sheet is written as SVG. |
| `MCPTOOLKIT_DEV` | Set to `1` to turn on developer-only diagnostics inside CODESYS. Leave this off in normal use, because it enables running arbitrary code inside the IDE. See [security.md](security.md). |

## Telling the server where CODESYS is

Normally the server finds CODESYS automatically (it asks the CODESYS
installer which versions are present). You only need these if auto-detection
doesn't find your install, or you want to force a specific one:

| Variable | What it does |
|---|---|
| `CODESYS_EXE` | Full path to `CODESYS.exe`. Overrides auto-detection. |
| `CODESYS_PROFILE` | Required when `CODESYS_EXE` is set: the full path to the matching `.profile.xml`. |

> **Why a profile path is also required:** CODESYS is launched with a "profile"
> that tells it which version/configuration to run as. When you let the server
> auto-detect, it learns both the program path *and* its profile together. If you
> override the program path by hand, the server can no longer infer the matching
> profile (it lives in a different sub-folder and varies by version), so you must
> supply it too.

## A note for developers

When running the test suite, a few extra `MCPTOOLKIT_*` variables control the
live tests (which drive a real CODESYS): `MCPTOOLKIT_LIVE=1` turns them on,
and `MCPTOOLKIT_TEMPLATES` tunes them. `MCPTOOLKIT_STARTUP_TIMEOUT` applies
there too (it is the same knob the server uses). See the
[main README](../README.md).

# Setup Guide

A step-by-step walkthrough to get the CODESYS MCP server running with Claude
Desktop. You need no programming experience. Follow the steps in order. It
takes about 15 minutes.

When you're done, you'll be able to ask the assistant things like *"open my CODESYS
project and build it"* and watch it happen in CODESYS.

---

## Before you start

You need three things installed on the same Windows PC:

1. **CODESYS V3.5 SP22**: the PLC programming software this server controls.
   Install it from the [CODESYS Installer](https://store.codesys.com/). (SP19
   and SP20 have been tested too. SP22 is the one tested most.) Keep the
   **CODESYS Scripting** package selected when you install it. It is part of
   the standard setup, and the server cannot drive CODESYS without it.
2. **Python 3.11 or newer**: the language the server is written in.
   Download it from [python.org/downloads](https://www.python.org/downloads/).
   **Important:** on the first installer screen, tick the box that says
   *"Add Python to PATH"* before clicking Install.
3. **Claude Desktop**: download it from [claude.ai/download](https://claude.ai/download).

> **Terminal:** a few steps below use one. To open it: press the
> Windows key, type **PowerShell**, and press Enter. A blue/black window opens
> where you can paste commands. To paste, right-click in the window.

---

## Step 1: Install it

Open PowerShell and paste this line, then press Enter:

```
irm https://raw.githubusercontent.com/zbest1000/mcptoolkit-for-codesys/main/install.ps1 | iex
```

It downloads the server, puts it in its own folder
(`%LOCALAPPDATA%\mcptoolkit-for-codesys`), and adds it to Claude Desktop for
you. You do not need Git, and you do not need to download or unpack anything
yourself. It takes a minute or two.

When it is done you should see lines like these:

```
Installed: C:\Users\YourName\AppData\Local\mcptoolkit-for-codesys\venv\Scripts\mcptoolkit-for-codesys.exe
CODESYS found: V3.5 SP22 Patch 1 (...)
Claude Desktop: added (...\claude_desktop_config.json)
Done. Quit the client fully and open it again, then ask it to use the codesys ping tool.
```

If you have more than one CODESYS version and want a specific one, run this
before the line above (22 is the service pack number):

```
$env:MCPTOOLKIT_SP = "22"
```

---

## Step 2: Check the connection to Claude Desktop

Step 1 already added the server to Claude Desktop. Your old settings file was
copied to `claude_desktop_config.json.bak` first, and any other servers in it
were kept.

If the install said "No MCP client was found", Claude Desktop was not
installed yet. Install it, then run this in PowerShell:

```
& "$env:LOCALAPPDATA\mcptoolkit-for-codesys\venv\Scripts\mcptoolkit-for-codesys.exe" setup
```

To see what was written, or to add it by hand, the same command with
`--print` at the end shows the entry. Inside Claude Desktop,
**Settings → Developer → Edit Config** opens the settings file.

---

## Step 3: Other clients

The same install also sets up Claude Code and Cursor when it finds them. For
another MCP client, run the `setup --print` command from Step 2 and paste the
entry into that client's MCP settings.

---

## Step 4: Restart and test

1. Fully quit Claude Desktop (right-click its icon in the system tray near the
   clock → Quit), then open it again.
2. In a new chat, ask: "Use the codesys ping tool."
3. The first request opens CODESYS and can take a minute or two. That is
   normal and happens once per session. After that it's quick.

If the assistant replies with a successful "pong" and a CODESYS version, everything
works. You can now ask it to open projects, create program blocks, build, and
(carefully) control a live PLC.

---

## If something goes wrong

| Problem | Fix |
|---|---|
| `py` or `python` "not recognized" | Python isn't on PATH. Re-run the Python installer, choose **Modify**, and enable *"Add Python to PATH"*. |
| The assistant doesn't show a codesys tool | Fully quit and reopen Claude Desktop. If it is still missing, run the `setup` command from Step 2 again and read what it prints. |
| First request seems stuck | CODESYS is starting. Give it up to two minutes. If a pop-up window appeared in CODESYS, the server usually answers it automatically. If not, click it. |
| `py -3` says no Python was found | Python is not installed, or only for another user. Install it from python.org, then open a new PowerShell window. |
| "running scripts is disabled on this system" | You started a downloaded `.ps1` file. Use the line from Step 1 as it is written. It does not need that setting changed. |
| The server says the Scripting package is missing | That CODESYS install has no script engine. Open the CODESYS Installer, choose **Change** on that install and add **CODESYS Scripting**, or pick another install with `--sp`. |
| A tool answers "ConfirmationRequired" | That is on purpose. Starting, resetting, writing, forcing and a login that can download ask for `confirm: true`. Tell the assistant you confirm, after checking which controller it named. |
| "The project has unsaved changes" | Closing would throw them away. Ask the assistant to save first, or to discard them if that is what you want. |
| "No CODESYS installations found" | CODESYS SP22 isn't installed where the server can find it. Install it via the CODESYS Installer, or see `CODESYS_EXE`/`CODESYS_PROFILE` in the [README](README.md#environment-variables). |

For the full list of tools, settings, and the security model, see the
[README](README.md).

---

## Updating later

To get the newest version, run the line from Step 1 again. It replaces the
server and leaves your settings as they are.

## Removing it

```
& "$env:LOCALAPPDATA\mcptoolkit-for-codesys\venv\Scripts\mcptoolkit-for-codesys.exe" setup --remove
Remove-Item -Recurse "$env:LOCALAPPDATA\mcptoolkit-for-codesys"
```

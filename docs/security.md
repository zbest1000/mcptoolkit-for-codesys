# Safety and security

This server can command an industrial controller: start and stop a PLC, change
live values, move real equipment. That part is switched off until you turn it
on. This page explains the switch, the other guard rails, and the few things
you need to keep right.

## Real controllers are off by default

Out of the box the server reaches no real controller. Every tool works on the
project and in CODESYS's simulation, which runs the application inside
CODESYS with no hardware. A call that would go to a device that is not in
simulation is refused with `PlcAccessDenied` before CODESYS tries to connect.

The person who starts the server chooses the level with `--plc-access`:

| Level | What the tools may do to a real controller |
|---|---|
| `simulation` (default) | Nothing. |
| `monitor` | Connect with `login` in `keep` mode, read values, read the log, scan the network. Nothing is changed and nothing is downloaded. |
| `control` | Also start, stop, reset, write, force, single cycle, breakpoints and a login that downloads. |

Asking for the state of a controller that is not connected reaches nothing
and is always answered.

The level is fixed when the server starts. No tool changes it, and a level
written into a tool call is dropped.

`control` has two more conditions:

1. The controller is named when the server starts, with `--allow-plc`. The
   name is the device name in the project or its address. Other controllers
   stay out of reach. `--allow-plc` also limits `monitor` when it is given.
2. An operator approves on the computer that runs the server. The first call
   that would change the controller opens a window there. It names the tool,
   the controller and the application, and asks for the operator passphrase.
   The approval lasts 15 minutes (`--unlock-minutes`, 0 asks for every call).
   Three wrong passphrases block approval for five minutes. If nobody answers
   within two minutes the call is refused.

Set the operator passphrase once, yourself, in a terminal:

```
mcptoolkit-for-codesys operator set-passphrase
```

It asks at the keyboard and does not accept input from a program. Only a
salted hash is stored, under `%APPDATA%\mcptoolkit-for-codesys`. Do not type
the passphrase into a chat with the assistant. `operator status` and
`operator clear` show and remove it.

Every decision about a real controller is written to `plc_audit.log` in the
workdir: the time, the tool, the controller, and whether it was allowed,
refused, approved or declined.

The `confirm: true` rule below still applies on top of this.

What this does not stop: a program that runs as your Windows user can start
CODESYS and use its scripting without this server, or write into the workdir.
That includes an assistant that has a shell on the same account. Against that,
use the controller's own user management, so that a download or a start needs
a device login the assistant does not have, and keep the passphrase and the
device password out of chats and files it can read.

## The most important rule: protect the workdir

The server and CODESYS talk through a shared folder (the workdir, see
[concepts.md](concepts.md)). That channel has no password by design:
anything that can write a file into `workdir/commands/` can make CODESYS do
anything the tools allow.

What protects it is ordinary folder permissions. So:

- Keep the workdir on a private, per-user folder on a local drive.
- Never put it on a shared drive, a network folder, or any location other
  people (or other machines) can write to.

The default location (a per-user temp folder) is already private. If you change
it, keep that property.

## The developer gate (`_eval` / `_introspect`): off by default

There are two hidden developer operations that can run arbitrary code inside
CODESYS. They exist for debugging the integration, and they are off unless
you deliberately turn them on (by setting `MCPTOOLKIT_DEV=1` or placing a file
named `dev.flag` in the workdir).

- They are not exposed as normal tools, so the assistant can't call them.
- Leave them off in any shared or production setting. Don't ship a `dev.flag`.

*Why they exist at all:* when adapting to a new CODESYS version, a developer
sometimes needs to poke at the live scripting API. That's the only use.

## Confirmation for anything that moves equipment

These operations can have a physical effect on a running machine:
**start**, **reset**, **write** (a live value), **force** (override a value),
and a **login** that can download the program (every mode except `keep`, which
only attaches). They refuse to run unless the call explicitly includes
`confirm: true`. Each has a `dry_run` that reports what would happen, and on
which controller, without doing it.

*Why:* it stops an AI from starting a motor or changing an output "helpfully" by
accident. A human-meant action has to be unmistakably intended.

Other operations matter to a running machine too, and are not behind
`confirm`: **stop** halts the program and **unforce_all** releases every forced
value. They are marked as destructive for the client, so a client that asks
before destructive tools will ask.

A few more rules keep an action on the controller you meant:

- In a project with **more than one PLC**, a name that fits two of them is
  refused. Name one as `Device/Application`. The result says which controller
  was used.
- **write** and **force** send only the values the call named. If other values
  are already prepared, the call stops and lists them.
- **login** does not remove other applications from the controller unless you
  ask for that and confirm it.

## Limiting which folders the tools may use

By default a tool opens or writes any path it is given. Start the server with
`--allow-dir C:\Projects` (repeat it for more folders) and every tool
argument that names a file or folder has to be inside one of them: projects,
exports, archives, library and device description files, CSV files. A call
outside them is refused with `FileAccessDenied` before CODESYS sees it.

With or without that setting, the tools that create files do not write into
the Windows folder or the CODESYS installation.

This covers the paths the tools are given. It is not a sandbox for CODESYS
itself, which still reads its own repositories and settings.

## Unsaved work

Closing a project throws away what was not saved. `project.close` and
`project.create_standard` refuse while the open project has unsaved changes,
unless the call says `discard_changes: true`.

In [shared mode](shared-ide.md) a tool does not write over text, a diagram or a
page that you changed in an editor, and does not delete it, until the change
was read. This guards your work against a mistake. It is not a lock: some ways
of changing a project are not seen, and the page names them.

## Shared mode changes no permission

Working in the same window gives the assistant nothing more. Real controllers
stay off unless you turned them on, `confirm`, the operator passphrase and the
pause work the same, and the switch between the modes is held by a pause. One
thing to know: when you log in to a controller yourself in that window, the
tools see that login. What they may do with it is still decided by
`--plc-access`.

## Operator screens: no users, no passwords

The visualization tools can add user groups to the visualization user
management and say which group may operate or see an element. They create
no user and handle no password. Users and passwords are set in CODESYS.
`codesys.hmi.build` does not apply `access` of a widget yet.

`codesys.hmi.build` writes one file of its own accord: the record of the
build beside the project file, `Plant.hmi.json` for `Plant.project`. It goes
through the same folder limits as every other file a tool writes. When the
server may not write to the folder of the project, the build is refused
before anything is changed. A pause holds the build back.

With `render_dir`, and `codesys.hmi.symbols` with `path`, pictures are
written where you say, inside the same folder limits. The symbol sheet as
PNG starts Edge, Chrome or the program named in `MCPTOOLKIT_BROWSER` on this
machine, without a window, to draw one local file that the server wrote. A
pause holds `codesys.hmi.symbols` back whole, because it can write a file.

An SVG of your own is held against an allow-list of shapes by
`codesys.hmi.symbols` with `action: "check_svg"`. One with a script, a link
or an entity is refused with the reasons. It is never cleaned and passed on.
An SVG that passes is not stored and not added to the symbol set.

An emergency stop does not belong on a screen. The design check names one
when it finds it (rule A7).

See [hmi.md](hmi.md).

## Credentials are yours, and kept out of the chat log

Logging into a controller needs a username and password. The server never
invents or stores them. You supply them. You can also pass the
*names* of environment variables that hold them (`username_env` / `password_env`)
instead of the secrets themselves, so the actual password never appears in the
conversation transcript.

(The password does pass through a command file in the workdir for a moment before
use, then is removed. This is another reason the workdir must be private.)

## The dialog guard won't make risky choices

The automatic pop-up handler (see [reliability.md](reliability.md)) only clicks
safe, routine buttons (Yes/OK on things like "save?" or "upgrade format?"). It
refuses to touch any dialog whose wording looks destructive (words like delete, overwrite,
erase, reset) or that mentions a download, an online change, a login or the
controller, and any dialog whose text it cannot read. Those are left for a
human to decide. It only acts while CODESYS is starting or a tool call is
waiting: a dialog you opened yourself in a visible CODESYS is not touched.

## The workspace page: local, and actions need a token

The [workspace page](dashboard.md) listens only on your own machine
(127.0.0.1) unless you give `--host`. With `--host` you must also name the
address the page may be opened under with `--host-name`. Requests for any
other name are refused.

Reading the project and every action (accept, revert, undo, pause, resume)
need a token. The token is printed in the terminal where you started the
page. It is kept in memory only. It is in no file and in no tool result, so
the assistant never sees it. A reload of the page asks for it again.

Actions are POST requests with the token in a header, a checked Host and
Origin, and a JSON body. Another web site open in your browser cannot send
them. All text on the page is written as text, never as HTML.

The page cannot change the PLC access level and never handles the
passphrase. It serves at most 32 requests at one time, and stopping it waits
for a running action to end.

Started without a terminal (for example by `pythonw`), no token is shown and
the page shows status only. `--look-only` gives a page that shows and reads
again, and decides nothing.

## Pause and review belong to you

`mcptoolkit-for-codesys pause on` holds the assistant back. Every tool that
changes the project, the controller or files is refused. Reading tools keep
working. The list of reading tools comes from the tool registry, so a new
tool is held back until it is marked as read-only. The pause survives a
restart, and no tool ends it. `pause off` needs a real console. A pause file
that cannot be read counts as a pause.

The pause is asked once more just before the first command of a tool call is
sent to CODESYS. A command that was already sent may still run.

Pause and review state are in the workdir. No tool writes them, and the file
tools refuse those paths under any spelling (links, short names, shares). A
program running as the same Windows user can still write them. This is one
more reason for the rule above: protect the workdir.

## Running over SSH (remote)

If you drive CODESYS on another machine, do it over SSH (see
[../REMOTE.md](../REMOTE.md)). SSH provides the encryption and login the local
file channel deliberately lacks, and keeps PLC control off the open network. Use
key-based login and keep it on a private network or VPN.

## Under the hood (for the curious)

- The server never hands a string to a shell. The installer is launched with
  an explicit argument list. CODESYS reads its raw command line, so that one
  line is built by the server itself, from the install's own paths and the
  workdir, with each value quoted. Nothing from a tool call goes into it.
- A command file records which server wrote it. Commands left behind by a
  server that has exited are deleted before CODESYS starts, and a command that
  is older than its own deadline is not run.
- File names for results are validated, so a crafted request can't write outside
  the results folder.
- Project paths and similar inputs are checked (no `..`, no null bytes, correct
  extension) before they reach CODESYS.

# Working safely with these tools

Read this before acting on a controller, deleting something, or changing a
project someone else is working in.

## Real controllers are off unless the person turned them on

The server starts with access to simulation only. `codesys.info` shows the
level under `plc_access`:

- `simulation`: nothing reaches a real controller. Work in simulation.
- `monitor`: you may connect with `online.login` in `keep` mode and read.
- `control`: you may also change the controller, on the controllers that
  are named, after the operator approved it in a window on their computer.

A call beyond the level comes back as `PlcAccessDenied`. Tell the person what
was refused and why. Only they can change the level, by restarting the server
with other options. Do not look for another way to reach the controller, do
not ask for the operator passphrase, and do not type one anywhere.

## Before anything that reaches a controller

1. **Know which controller.** `online.state` and every `dry_run` name the
   target: the application, its device, its address, and whether it is in
   simulation mode. A project can hold several PLCs. If it does, pass
   `application` as `Device/Application` on every online, build and task call.
2. **Preview first.** `online.login`, `start`, `reset`, `write` and `force`
   take `dry_run: true`. It reports what would happen and changes nothing.
3. **Ask the person.** A login that can download, a start, a reset, a write,
   a force and a single cycle need `confirm: true`. Set it only after the
   person has agreed to that action on that controller. Never set it on your
   own judgement.
4. **Prefer simulation** for trying things: `device.set_communication` with
   `simulation: true` runs the application inside CODESYS with no hardware.

## What each login mode does

| `mode` | Effect |
|---|---|
| `keep` | Attaches to what is running. Nothing is downloaded. No confirm needed. |
| `try` | Online change if possible, so the program keeps running. |
| `download` (default) | Full download. The application is stopped and replaced. |
| `force` | Online change even where CODESYS would ask. |

`delete_foreign_apps: true` removes every other application from the
controller. Leave it off unless the person asked for exactly that.

## Writing and forcing

- A written value can be overwritten by the program in the next cycle. A
  forced value stays until it is unforced, also after you log out.
- `online.forced` lists what is forced. Unforce what you forced before you
  leave.
- If the call says values are already prepared, someone prepared them in the
  IDE or an earlier call failed. Ask before using `discard_prepared`.

## Resets

| Kind | Clears |
|---|---|
| warm | Normal variables. RETAIN and PERSISTENT are kept. |
| cold | Also RETAIN. |
| origin | Everything, and the application is removed from the controller. |

## Projects and files

- `project.close` and `project.create_standard` refuse while there are
  unsaved changes. Save, or ask before passing `discard_changes`.
- `pou.delete`, `task.delete`, `device.unplug` and `library.remove` cannot be
  undone except by not saving. Save before a risky change, or use
  `project.save_archive` for a copy.
- `pou.rename` with `update_references` is a text rename. Run it with
  `dry_run` first and build afterwards.
- `device.uninstall_description` changes the device repository for every
  project on the computer.

## When something looks stuck

Call `codesys.diagnose`. It answers without going through CODESYS and names
the dialog that is blocking, if there is one. A CODESYS the person started
themselves is never closed by the server: ask them to look at its window.

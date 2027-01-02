# Working in the same CODESYS window

By default the tools have CODESYS to themselves. You can watch, but the window
does not take your clicks. In shared mode you can work in the window while the
assistant works in the same project.

The idea for this mode, for the switch and for the diagram edits below is by
[MoonSigh99](https://github.com/MoonSigh99)
([#8](https://github.com/zbest1000/mcptoolkit-for-codesys/issues/8)).

## The two modes

| | `online` (default) | `shared` |
|---|---|---|
| CODESYS window | locked for you | free for you |
| Tools | all | all, the online ones too |
| Without a window (`--headless`) | yes | no |
| The server may stop a CODESYS it started | yes | never |

Why the window is locked: CODESYS locks it for as long as a script runs, and the
part of this server that lives inside CODESYS is a script. In shared mode that
script has ended. A timer it left behind takes the commands instead.

## Start in shared mode

Add it to the arguments of the server:

```json
"args": ["--sp", "22", "--ide-mode", "shared"]
```

or set `MCPTOOLKIT_IDE_MODE=shared`.

## Switch while you work

Ask the assistant: "switch CODESYS to shared mode" or "take CODESYS back to
online mode". The tool is `codesys.bridge.set_mode`. CODESYS is not restarted,
the project stays open and a login is kept. `codesys.bridge.get_mode` tells
which mode runs.

- Going to `online` locks the window, and you could not save there any more. So
  it is refused while you type, and when there are unsaved changes. With
  `save: true` they are saved first. That saves your changes too, so the
  assistant should ask you.
- When the new mode does not start, the old one goes on and `get_mode` says why.
- When the server stops in the middle of a switch, CODESYS finishes it alone.
  The next server reads the mode from CODESYS.
- When CODESYS is not running, only the choice is noted.

## What happens to your work

- Something you changed in an editor is not written over. The tool answers
  `ChangedByPerson`, and the assistant has to read the object first. This is for
  text, diagrams and visualization pages, and for deleting them. It still holds
  after the switch back to `online`.
- A command waits until you stopped typing for a moment, because the editor of
  CODESYS hands over what you typed up to a second later. When you type on for
  more than about ten seconds, commands run, and the object you are in counts as
  changed by you.
- A command waits while you hold a mouse button or have a dialog open. After
  about 20 seconds the call answers `PersonBusy`. Your dialogs are not clicked.
- A write of a diagram or a page is checked before the old one is given up. When
  you change the object in that moment, your change stays and the result says
  so.

What it does not see or check:

- A replace in the whole project, edits in dialogs and edits in the project
  tree are not seen.
- Device parameters, I/O mappings, libraries and visualization settings are not
  checked.
- A build, an import or a download keeps the window busy until it is done.
- A text that a tool writes has no entry in the undo list of CODESYS. Use the
  review list on the [workspace page](dashboard.md) to take it back.

If something matters to you, save before the assistant starts, and
[pause](security.md#pause-and-review-belong-to-you) it when you want to be
alone.

## Change one part of a diagram

`codesys.pou.edit_diagram` changes a ladder, FBD or CFC program without writing
it anew. Read the program first with `codesys.pou.read_diagram`, which gives the
number of each network, the ids of the elements and a `fingerprint`.

```json
{"target": "PLC_PRG",
 "fingerprint": "...",
 "operations": [
   {"op": "bind", "block": "tonStart", "pin": "PT", "to": "T#5S"},
   {"op": "set_title", "network": 2, "title": "Start delay"}]}
```

| Operation | Ladder, FBD | CFC |
|---|---|---|
| `bind`: a variable or value on a pin, or another variable in a contact, a coil or an element | yes | yes |
| `add_block`: a function block call, with its instance declared | in a network of its own | yes |
| `add_network`, `replace_network`, `delete_network`, `move_network` | yes | |
| `set_title`, `set_comment` | yes | |
| `add`, `remove`, `connect` | | yes |

All operations of a call are one change. When one of them cannot be done,
nothing is written. `dry_run: true` returns the plan.

After the import the program is compared with what was there. When anything that
no operation names is different, the change is taken back and the call fails
with `DiagramNotKept`.

Refused before anything is written:

- A program with parts that CODESYS leaves out of its PLCopenXML export, such as
  a network that is commented out, a network shown as instruction list, or a
  comment at a variable (`DiagramNotCarried`). Deleting such a network works.
- A diagram that changed since it was read, when `fingerprint` is given
  (`DiagramChanged`).
- In a chart: removing a label that a jump still goes to, a mark that others
  still read, or the variable of an in-out pin. Name both in one call.
- A negation, a value or nothing on an in-out pin.

SFC is not changed in parts. Use `codesys.pou.write_sfc`. A write gives the
elements new ids, so read the diagram again before you name one by id.

## What was tested

I tested this on a sandbox system with SP22 Patch 1, SP20 Patch 1 and SP19
Patch 7. The person in the tests is a script that sends keys to the editor and
opens a dialog. The online tools ran in simulation. SP17, which MoonSigh99 uses,
is not installed here and was not tested. A real controller was not used. Please
check on your own setup.

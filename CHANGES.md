# Changes

## [Unreleased]

### One CODESYS window for a person and the tools

- New mode `shared`: a person can use the CODESYS window while tools run.
  Start with `--ide-mode shared` or `MCPTOOLKIT_IDE_MODE=shared`. The
  default is still `online`, where the tools have CODESYS to themselves.
- New tool `codesys.bridge.set_mode` changes the mode without a restart. The
  project stays open and a login is kept. Going to `online` is refused while
  the person types, and with unsaved changes unless `save: true`. New tool
  `codesys.bridge.get_mode` tells the mode, also when CODESYS is stuck.
- All tools work in both modes, the online ones too.
- A write over text, a diagram or a page that the person changed in an
  editor, and its deletion, is refused with `ChangedByPerson` until it was
  read again. This also holds after the switch to `online`. A change they
  make while a diagram or a page is held for its check is kept.
- A command waits while the person types, holds a mouse button or has a
  dialog open. After about 20 seconds the call answers `PersonBusy`. The
  dialog guard does not click their dialogs.
- A CODESYS in shared mode is never stopped by the server.

Not seen: a replace in the whole project, edits in dialogs and in the tree.
Not checked: device parameters, I/O mappings, libraries and visualization
settings. Shared mode needs the window, so not with `--headless`. A build or
an import still keeps the window busy while it runs. The guide is
[docs/shared-ide.md](docs/shared-ide.md).

### Change one part of a diagram

- New tool `codesys.pou.edit_diagram` changes parts of a ladder, FBD or CFC
  program: bind a pin, a contact or a coil, add a block with its instance,
  add, replace, delete and move networks, set a title or a comment, and in a
  chart add, remove and connect elements. All operations of a call are one
  change, or nothing is written. `dry_run` returns the plan.
- Networks, elements, comments and declaration text that no operation names
  stay. After the import that is compared, also with the native export of
  CODESYS, which holds more than PLCopenXML. If anything else differs, the
  change is taken back (`DiagramNotKept`).
- Parts that CODESYS leaves out of its PLCopenXML export, such as a network
  that is commented out or a comment at a variable, are refused before
  anything is written (`DiagramNotCarried`).
- `codesys.pou.read_diagram` returns a `fingerprint` and the `number` of each
  network. With the fingerprint an edit fails with `DiagramChanged` when the
  program is another one by now.

I tested both on a sandbox system with SP22 Patch 1, SP20 Patch 1 and SP19
Patch 7, online tools in simulation only. The person in those tests is a
script that sends keys to the editor and opens a dialog. SP17, which
MoonSigh99 uses, is not installed here and was not tested. Please check on
your own setup.

Credit: the idea for all three parts, the shared mode, the switch and the
edit of one part of a diagram, is by
[MoonSigh99](https://github.com/MoonSigh99) in #8. That includes the timer
that keeps working after the script returned and the finding that online
calls answer "Stack empty" there. The code here is written separately.

### Fixes from a review of the last two merges

- `codesys.online.test` refuses a case without any `expect`, which passed
  without checking anything, and `until` in a step that has no `expect` of its
  own. `until: false` and an empty `set` beside `steps` are no longer refused.
  A failure of the final check carries `final: true`.
- `codesys.hmi.build` keeps to the project it started with, also when another
  one becomes active, and takes a build back when the call is cancelled. A
  page that a person changes while it is held is kept and named in the
  result.
- A file path with a variable such as `%TEMP%`, or a relative one, is written
  out before the limits of `--allow-dir` are checked, and the tool gets the
  path that was checked.
- A pause is asked before the first command that changes something, also when
  reading commands of the same tool went before it.
- `codesys.visu.add_elements` and `codesys.visu.set_properties` refuse an
  element name that is already used on the page. Two elements can swap their
  names in one call.

### Operator screens from a description

- New tool `codesys.hmi.build` builds the pages of an HMI from a screen
  description: panel, palette, machine, pages with widgets on a grid, and
  alarms. It validates the description, runs the design check, looks every
  variable up in the project, writes a helper program `PRG_HMI` and its task
  call, an image pool, dialogs, pages, alarms and trend recordings, sets the
  start page, compiles, and reads every element back to compare it with the
  plan. An error of the design check stops the build before anything is
  changed. A failed step takes the build back. `dry_run` returns the plan
  and changes nothing. It does not ask CODESYS, so variables, types and
  conflicts with what is in the project are found only by the real build.
  `render_dir` gets a PNG of every page.
- Widgets: value, analog indicator, status list, interlocks, buttons,
  switch, mode, setpoint, trend, alarm list, text, frame, a line of stations
  and a process diagram. Stop and mode changes can ask for confirmation.
- Process diagram: items are symbols with ports, and pipes route themselves
  at right angles around the equipment. Instruments have a tap, a vessel
  shows its level on a bar.
- Faceplates by type: a dialog page with `faceplate: {type}` is one dialog
  for every instance of a function block.
- Building again keeps hand edits. A record beside the project
  (`Plant.hmi.json` for `Plant.project`) holds a hash of every built
  element. A record that cannot be read or that belongs to another
  application stops the build. Only widgets
  whose description changed are made again. `on_conflict` is `fail`
  (default), `keep` or `overwrite`. A page, a helper program or an alarm
  that no build made is replaced only with `overwrite`, and the result says
  so. Nothing is deleted by its name.
- New tool `codesys.hmi.template`: ten page templates (overview, unit,
  detail, alarms, alarm history, trends, parameters, service, diagnostics,
  user) for 20 panel sizes, and `template: "process"` as a worked example.
- New tool `codesys.hmi.scaffold` proposes pages from the variables the
  project declares, with every guess and its reason.
- New tool `codesys.hmi.check` checks a description or a visualization
  against ISA-101 practice: 52 rules with stable ids, a score, a fix for
  each finding, waivers with a reason, and for a visualization a greyscale
  picture.
- New tool `codesys.hmi.symbols`: 56 process symbols with ports, as SVG, as
  native elements or on a contact sheet. It also checks an SVG of your own
  against an allow-list and refuses what does not pass. An SVG that passes
  is not added to the symbol set.
- New tool `codesys.hmi.adopt` reads a page drawn by hand into a
  description, and names what it could not read. `codesys.hmi.build` can
  build that description back after a waiver for N4 and with
  `on_conflict: "overwrite"`.
- New tools `codesys.visu.page` and `codesys.visu.set_page` read and set
  page size, usage (visualization, dialog, numpad, login), background and
  interface. The change is one step and is read back.
- Palettes `isa101`, `isa101_dark`, `isa101_contrast` and a brand accent.
  Four alarm priorities, each with its own colour, shape and number.

Changed:

- `codesys.visu.screenshot` is drawn by CODESYS itself without the window.
  It shows the whole page at its own size and works headless. `scale` sets
  the picture size.
- Elements take `radius`, `wrap`, `access` and `parameters`. A Frame and an
  `open_dialog` action pass `parameters`, so one dialog page serves every
  instance of a block. New action kind `user_management`.
- 16 element types from the editor's toolbox can be placed: AlarmTable,
  AlarmBanner, Trend, Meter, Meter180, Meter90, BarDisplay, Label,
  TextField, Slider, Scrollbar, Checkbox, ProgressBar, SpinBox,
  InvisibleInput and GroupBox.
- A new Polygon or Polyline takes any number of points.
- `codesys.visu.settings` lists the user groups, and
  `codesys.visu.set_settings` with `user_groups` adds groups. No user is
  created and no password is handled. Users and passwords are set in
  CODESYS.
- `codesys.visu.elements` with detail also returns the alarm colours and
  the disable and rotation variables. `codesys.alarm.read` returns the
  hysteresis. The notes of `codesys.visu.preview` carry a rule id.
- Font sizes in the design guide are pixels: 10 pt is 14 px.
- `codesys.visu.add_elements` refuses a Line with more or fewer than two
  points. Use a Polyline for more.
- `codesys.visu.elements` with detail also returns the vertical alignment,
  the radius, wrapping, access, the image and the actions of an element.

Fixed:

- The first build after closing and reopening a project could fail with
  "The project handle 0 is invalid".

Tested on a sandbox system with CODESYS V3.5 SP22 Patch 1: the ten
templates built on three panel sizes, compiled and read back equal to the
plan. The process example, a faceplate for two pumps, a build after hand
edits, adopt and build back, and a failed build taken back also ran there.
In simulation a value, a state and an alarm were raised and cleared. SP20
Patch 1 and SP19 Patch 7 answer that they have no scripting interface for
visualizations, and I checked that they answer so. Template, scaffold and a
dry run answer there, and nothing is built. Please check on your own setup.

Not included, and not run: acknowledging an alarm in the alarm manager,
trend recording in simulation, SP21, a real controller, TargetVisu and
WebVisu. Trend axes and `seconds` are not written. `access` of a widget is
not applied. There is no control of the drawing order. After a build, what
an input action does, the settings of a trend, an alarm table, an alarm
banner, a meter and a slider, which page a Frame shows with its parameters,
and the access of user groups are not compared. A simulated
application with trend recordings can stop at start in the CODESYS trend
storage. The guide is [docs/hmi.md](docs/hmi.md).

Credit: I followed ideas and methods from
[`johannesPettersson80/codesys-mcp-toolkit`](https://github.com/johannesPettersson80/codesys-mcp-toolkit)
(MIT licence) and copied no code: painting a visualization to a bitmap,
the `VisualProperty` size, usage and background members, the radius
members, access right objects, user group creation, the user management
action factory, describing a page as a grid of cards, scaling a page from
one reference size to the panel, a generated helper program, card
components and a line of stations, right-angle pipe routing, plausibility
checks for process diagrams, and an allow-list check for a custom SVG.
Every symbol is drawn by this project and none is taken from a symbol
library.

### All five IEC 61131-3 languages, written, read back and checked

- New tool `codesys.pou.write_cfc` writes a program in continuous function
  chart: boxes and wires, pages, connection marks between pages, comments,
  positions, a run order, EN and ENO, negated pins, set and reset outputs,
  in-out pins, jumps, labels and returns. Standard blocks get all their
  pins, and a pin that does not exist is refused with the valid names.
  Pins of project and library types are read from the project.
- `codesys.pou.write_sfc` takes alternative and parallel branches nested to
  any depth, `entry` and `exit` code, actions with the qualifiers N, S, R,
  P, L, D, SD, DS and SL, a minimum and maximum step time, and the SFC
  flags. A sequence without these is written as before.
- `codesys.pou.write_ladder` takes `jump`, `label`, `return`, operators on
  EN and ENO and other outputs of a box. `codesys.pou.write_fbd` takes
  several variables for one result, set and reset, an edge at an input,
  in-out pins, `jump`, `label` and `return`.
- `codesys.pou.read_diagram` returns each language in the form its write
  tool takes, with `editable: true`. When writing it back would not give
  the same program it returns `editable: false` and the reasons.
- Every graphical write goes through one checked import. All input
  problems are reported at once with their place. The import messages of
  CODESYS are returned. The program is read back and compared with what was
  sent. On an error or a loss during import the old program stays.
  Methods, properties and unused actions survive an overwrite.
- A write that would change a function block into a program, or the
  reverse, is refused unless `declaration` is given.

Fixed in what was there before:

- The SFC initial flag was written on every step.
- A named action used on two steps became two actions, so a reset on a
  later step did not stop it.
- Reading a plain SFC left out step code, and writing it back removed it.
- The closing of a branch listed only its first path.
- An FBD box with two outputs and no `assign` hung CODESYS on import.
- `NOT` in front of something that is not one variable was written as a
  variable of that name.
- An overwrite removed the methods and properties under the program.

Tested on a sandbox system with CODESYS V3.5 SP22, SP20 and SP19: the
programs import, read back the same, build and run in simulation with
values checked. Please check on your own setup.

Not included: EN and ENO in FBD and on a function in CFC, a coil in the
middle of a rung, and CFC composers, selectors and macros.

Credit: the file layout that CODESYS accepts for CFC wires, pages and
marks and for SFC branches and step actions, the idea of collecting the
import messages, and the text width measurements used for placing CFC
elements come from
[`johannesPettersson80/codesys-mcp-toolkit`](https://github.com/johannesPettersson80/codesys-mcp-toolkit)
(MIT licence). The code here is written separately.

### A graphical write that CODESYS kept differently is taken back

- A write of ladder, FBD, SFC or CFC that CODESYS kept differently from
  what was sent is no longer a warning. The write is held, compared, and
  taken back. The old program stays, with everything under it. The call
  fails with `DiagramNotKept` and names the first differences.
- `keep_if_different: true` keeps the result and reports
  `same_as_sent: false`.
- A held write whose server goes away is taken back by CODESYS before its
  next command or within a minute. The next result says so in
  `unfinished_writes`.
- An object named `<name>_mcp_old` that a write finds is reported in
  `warnings`.

I tested this on a sandbox system with SP22, SP20 and SP19. I found no case
where CODESYS itself changes a chart, so the live test changes one name in
the export on its way back. The hold and the take-back in CODESYS are real.
The path after a restart of the watcher is tested with stand-in objects
only. Please check on your own setup.

### Workspace page, review and pause

- The watch page is now a workspace. Run `mcptoolkit-for-codesys-dashboard`
  in a terminal and open the link it prints. It shows status, the project
  tree, the object the assistant works on, text with a before and after
  diff, ladder, FBD, SFC and CFC drawings, build problems, and the review
  list with Accept, Revert, Undo, Accept all, Pause and Resume.
- Review: a baseline is taken when a project is opened, or before the
  assistant's first change. It is kept across restarts and moves only on
  accept. Reading never takes one. Save as carries the review state to the
  new path. A revert is refused when the object changed since it was shown,
  and can be undone. A diagram is put back only over the diagram that was
  looked at.
- Pause: `mcptoolkit-for-codesys pause on` holds the assistant back. Tools
  that change the project, the controller or files are refused with
  `PausedByUser`. Reading tools work. The pause survives a restart and no
  tool ends it. It is asked again just before a command is sent. One that
  was already sent may still run.
- Two read-only tools: `codesys.review.changes` and `codesys.review.status`.
  Accept, revert and pause have no tool. They belong to the person.
- New server switches `--pause` and `--no-review`. New page switches
  `--look-only`, `--host-name`, `--refresh-s`, `--max-connections`,
  `--timeout-scale`, `--fixture` and `--fixture-pace`.
- The actions of the page need a token that is printed in the terminal. It
  is kept in memory, in no file and in no tool result. Host and Origin are
  checked, and all text is written as text. The page cannot change the PLC
  access level.
- File tools cannot reach the pause file or the review store under any
  spelling.
- Changed: the page started without a terminal shows status only. Project
  content needs the token.
- The page fills the window, shows one pane at a time on narrow screens,
  has a dark scheme, and works with arrow keys on tabs and tree. CFC
  drawings lead wires around boxes, mark a connection with a dot, and say
  when a wire could not be led.

Not included: revert of added, removed or only renamed objects, undo of an
accept, the card inside the chat, and live push (the page asks every two
seconds). The project is known by its path, so the same project under a
drive letter and under a share name counts as two.

I tested this on a sandbox system with SP22, SP20 and SP19, and looked at
the page with a recorded project. Please check on your own setup.

The ideas of a live panel, a review baseline and a pause on the tool side
come from
[`johannesPettersson80/codesys-mcp-toolkit`](https://github.com/johannesPettersson80/codesys-mcp-toolkit)
(MIT licence). The second click for Revert and Accept all follows theirs.
The code here is written separately.

### Listing in MCP directories

- `server.json` describes the server for the MCP registry, and the README
  opening says what the server does in the words people search for.

### A failed read is no longer taken for empty, clean or saved

- `codesys.project.checkpoint` stops when part of the project tree cannot be
  listed, and keeps the earlier checkpoint. Before, it stored a checkpoint
  with no objects in its place (#35).
- `codesys.project.revert_object` reads both parts before it writes either.
  If the second write fails, the first is put back, or the error says that
  it could not be (#36).
- `codesys.project.mirror_export` keeps the file of an earlier export when
  its replacement cannot be written or the object's text cannot be read. The
  object is listed under `failed` with the part, and the result is marked
  `incomplete`. Before, `clean` removed the last good file, and unreadable
  text was exported as an empty implementation (#37, #40).
- The record in `.codesys_mirror.json` now keeps the files of earlier exports
  that are still on disk, so an export without `clean` in between does not
  hide them from a later one with it (#61).
- `codesys.build.validate` reports `unverified` when CODESYS gives no build
  messages at all because every way of asking for them failed. Before, it
  reported `clean` (#38).
- `codesys.project.close` and `codesys.project.create_standard` refuse when
  they cannot read whether the open project has unsaved changes, unless
  `discard_changes` is set (#44).
- `codesys.project.set_info` stops when the current Project Information
  cannot be read. Before, it wrote the given field and blanked the others
  (#62).
- `codesys.online.write` and `codesys.online.force` refuse when CODESYS does
  not say which values are already prepared, because the commit would take
  those along. `codesys.online.forced` reports such a list as `null` with
  the reason, not as empty (#52).
- `codesys.pou.rename` with `update_references` changes nothing when a text
  that may hold uses of the name cannot be read. A dry run lists those
  texts under `unread` (#48).
- `codesys.library.install_missing` reports `unverified` and no count when
  the diagnosis after the changes fails. Before, it reported zero missing
  libraries (#55).
- `codesys.task.set` reports an error when the watchdog could not be
  changed, and names what the call had already changed. A batch stops there
  (#51).

### What is replaced stays until its replacement is in place

- `codesys.project.create` with `overwrite` moves the old project file aside
  and puts it back if CODESYS cannot create the new one (#43).
- `codesys.pou.write_ladder`, `codesys.pou.write_fbd` and
  `codesys.pou.write_sfc` with `overwrite` put the old object back when the
  import raises an error. If that fails too, the exported copy of the old
  object is kept and the error names the file (#42).
- `codesys.library.install_missing` does not save the project when a call
  failed without an answer after a reference was removed. It reports
  `fix_uncertain_after_remove` and whether the reference is still there
  (#53).
- `codesys.device.map_io` names the channel that was rejected, and lists the
  channels that could not be put back. It says that nothing was changed only
  when that is checked (#58).
- `codesys.build.force_recompile` refuses to restart CODESYS while another
  open project has unsaved changes, and names that project (#57).

### The object that is named is the one that is changed

- `codesys.textlist.read`, `codesys.textlist.write`, `codesys.imagepool.read`,
  `codesys.imagepool.set_image` and `codesys.imagepool.remove_image` look
  only in the application that is given. Before, a list or pool of the same
  name in another application was used (#46, #59).
- The library tools take `application` to choose the Library Manager in a
  project with several applications. The error for several managers names
  that argument (#56).
- `codesys.library.install_missing` does not take a file from another vendor
  for a library whose vendor is known. It reports `vendor_mismatch`. A
  replaced reference is added back with its vendor (#54).
- `codesys.device.set_parameter` refuses a name that exists on several
  connectors and lists them. Pass `connector` (#65).
- `codesys.device.map_io` checks that a variable written as
  `Application.Object.variable` is in that application. A name written as
  `Object.instance.member` is checked by its instance (#49).
- `codesys.task.add_call` refuses a folder, a function block or any other
  object that is not a PROGRAM (#47).
- `codesys.symbol.set` refuses an empty `name`. Leave `name` and `names` out
  to mark the whole object (#39).
- A rename uses the column the compiler gives for a declaration, so
  `A.x + B.x` on one line changes only the one that is meant. Without a
  column the rename stops and says so (#63).

### Other fixes

- `codesys.online.test` compares `STRING#'001'` and `WSTRING#"..."` as text,
  with case, leading zeros and `#` kept (#41).
- The ladder writer refuses an empty branch also when it is nested, such as
  `{"or": ["x", {"and": []}]}` (#45).
- Two titled FBD networks written by this server are read back as two
  (#60).
- `codesys.batch` is marked as possibly destructive and as reaching outside
  the computer, because the calls in it can be (#64).

### Fixes to edits, simulation tests and exports

- `codesys.online.test` checks a case's final `expect` also when the case
  has `steps`, after the last step. Before, those checks were skipped. `set`,
  `cycles` and `until` beside `steps` are refused before anything runs (#50,
  fixed by [chengjl111](https://github.com/chengjl111) in #66).
- An edit stops when the text it would change cannot be read.
  `codesys.pou.add_variable`, `codesys.pou.replace_text`, `codesys.symbol.set`
  and the rename tools used to carry on with an empty text and could write
  the new piece over the whole declaration (#19).
- `codesys.pou.set_text` checks both parts before it writes either. If the
  implementation write fails after the declaration was written, the
  declaration is put back, or the error says that it could not be (#30).
- `codesys.pou.replace_text` needs `new_text`. Pass an empty string to delete.
  `codesys.batch` now checks the arguments of every call against the tool's
  schema before it runs any of them (#29).
- `codesys.pou.add_variable` sees a second declaration on the same line and a
  declaration that is spread over two lines, and refuses the duplicate (#24).
- `codesys.symbol.set` refuses to mark one variable of a shared line such as
  `a, b : BOOL;`, because the pragma would mark the others too. Name every
  variable of the line, or give each a line of its own. An empty `names`
  list is refused and no longer marks the whole object (#22, #23).
- `codesys.online.test` compares whole numbers exactly, so large LINT values
  that differ by one no longer pass. A tolerance of 0 means equal. Text in
  quotes keeps its `#` and compares with its case (#20, #21, #25).
- `codesys.online.watch` samples a repeated expression once (#26).
- A rename with a declaration line such as `x : INT := GVL.x;` changes only
  the variable that is meant (#27).
- `codesys.project.find_references` reports a write when the `:=` or the
  `=>` is on another line than the variable (#33).
- `codesys.project.mirror_export` with `clean` removes only files that an
  earlier export wrote. It keeps a list of them in `.codesys_mirror.json`.
  Files put in the folder by hand stay. A folder without that list is not
  cleaned the first time (#28).
- `codesys.project.mirror_export` reports an error when the project tree
  cannot be read, and `incomplete` with the place when part of it cannot.
  Nothing is removed in either case (#31).
- `codesys.library.contents` no longer answers with another vendor's library
  when the vendor that was asked for is not installed, and reports the same
  library from two vendors as ambiguous also when a version is given (#32).
- `codesys.project.diff` reports an error when a file is given where a
  folder is expected (#34).

## 0.3.0

### Fixes to checkpoints and build validation

- A checkpoint no longer stores an empty text for code it could not read.
  `codesys.project.checkpoint` and `codesys.project.changes` now stop with an
  error that names the object, and `codesys.project.revert_object` does not
  write when the current text cannot be read. Before, a failed read was kept
  as an empty implementation and a later revert wrote that over the real
  code (#16).
- A checkpoint is written to a new file and swapped in when it is complete.
  A write that fails leaves the earlier checkpoint as it was (#18).
- Build messages that CODESYS gives as plain text are now read for their
  severity, and the closing count of the build is used when it is there.
  `codesys.build.validate` reports `errors` for them. When the severity
  cannot be confirmed it reports `unverified` with the messages, not `clean`
  (#17).

### Install without cloning the repository

- One line in PowerShell installs the server and connects it to the MCP
  clients on the PC: `irm https://raw.githubusercontent.com/zbest1000/mcptoolkit-for-codesys/main/install.ps1 | iex`.
  It needs Python 3.11 or newer. It does not need Git or administrator
  rights. Running it again updates the install.
- `mcptoolkit-for-codesys setup` adds the server to Claude Desktop (both
  places its config can be), Claude Code and Cursor. `--print` shows the
  entry, `--remove` takes it out, `--client` picks one client, and options
  after `--` go to the server.
- A config file is copied to `<name>.bak` before a change. Other servers in
  it are kept. A file that is not valid JSON is left alone.
- Setup never raises the access level for real controllers.
- Tested on a sandbox system with Windows PowerShell 5 and PowerShell 7:
  a first install, an update, and setup against Claude Desktop, Claude Code
  and Cursor config files in a test folder. Please check on your own setup.

### Real controllers are off by default

This changes what the server does when it is started the way it was before.
If you use it with a real controller, read this first.

- The server now starts at `--plc-access simulation`. The tools work on the
  project and in simulation. A call that would reach a device that is not in
  simulation is refused with `PlcAccessDenied`, before CODESYS connects.
- `--plc-access monitor` allows a login in `keep` mode, reading values,
  reading the log and scanning the network.
- `--plc-access control` allows start, stop, reset, write, force, single
  cycle, breakpoints and a login that downloads. It needs the controller
  named with `--allow-plc`, and an operator who types the operator passphrase
  into a window on the computer that runs the server. The approval lasts 15
  minutes (`--unlock-minutes`).
- `mcptoolkit-for-codesys operator set-passphrase` sets the passphrase. It
  asks at the keyboard and stores a salted hash.
- The level is fixed when the server starts. No tool changes it.
- Decisions about a real controller are written to `plc_audit.log` in the
  workdir.
- `codesys.info` shows the level.
- Tested on a sandbox system with CODESYS V3.5 SP22, SP20 and SP19: the
  refusals, and that simulation still works. I have no real controller on
  that system, so the `monitor` and `control` levels were not run against
  one, and the approval window was tested with a stand-in for the operator.
  Please check on your own setup.
- Limit: a program that runs as the same Windows user can use CODESYS
  without this server. The controller's own user management is the barrier
  against that.

### I/O mapping, code search and edit, library browsing

New tools, tested on a sandbox system with CODESYS V3.5 SP22 in simulation.
Please check them on your own setup before relying on them.

I/O and devices:

- `device.io_channels` lists a device's I/O channels with address and mapped
  variable. `device.map_io` maps variables to channels or clears mappings. It
  checks every entry first, including that a qualified variable is declared,
  and changes nothing if one is rejected.
- `device.io_export_csv` and `device.io_import_csv` use the device editor's
  CSV format.
- `device.set_enabled`, `device.plug`, `device.unplug`.
- `device.install_description` and `device.uninstall_description` for the
  device repository. Uninstall needs `confirm: true`.

Code:

- `project.search` is a regular-expression search over all code.
  `project.find_objects` finds objects by a glob on their path.
- `pou.replace_text` changes one piece of a body without resending the whole
  text. It refuses when the text occurs more or less often than expected.
- `pou.get_text` reads a line range.
- `pou.rename` can update the uses of the old name with
  `update_references: true`. It is a text rename, not the compiler's
  refactoring. It has a `dry_run`.

Libraries:

- `library.contents` shows what a library contains, with its documentation.
  `library.search` finds the library that provides a block or type. Both read
  the library repository on disk, work for compiled libraries and do not
  start CODESYS.
- `library.declaration` returns declarations for libraries that ship as
  source.

Online:

- `online.single_cycle` runs a stopped application for one cycle. It needs
  `confirm: true`.

Server:

- `--allow-dir` (or `MCPTOOLKIT_ALLOWED_DIRS`) limits the folders the tools
  may open and write. Off by default.
- Two MCP resources: a CODESYS Structured Text reference and a guide to
  working safely with a controller.

Visualization:

- `visu.create`, `visu.add_elements`, `visu.set_properties`,
  `visu.remove_elements`, `visu.list`, `visu.elements`,
  `visu.element_properties`, `visu.preview` and `visu.info` build operator
  screens: elements with position, text, colours and font, variables bound
  for values, alarm colours and visibility, and input actions.
- They use CODESYS's own scripting interface for visualizations. CODESYS
  V3.5 SP22 has it. SP20 and SP19 do not, and the tools say so there.
- `visu.preview` draws a sketch from the element list. It is not CODESYS's
  own rendering. It also returns design notes.
- `visu.screenshot` saves the screen as the CODESYS editor draws it. It
  needs CODESYS running with its window.
- A design guide for operator screens, after high-performance HMI practice
  (ISA-101), as the resource `codesys://guide/hmi-design` and as a skill in
  `skills/hmi-scada-design`.
- `visu.settings` and `visu.set_settings` read and change the
  Visualization Manager and its WebVisu and TargetVisu objects.
- `textlist.list`, `textlist.read` and `textlist.write` handle text lists
  with translations. `imagepool.read`, `imagepool.set_image` and
  `imagepool.remove_image` handle image pools.
- `alarm.read` and `alarm.write` handle the alarm configuration: classes,
  groups and alarms. `trend.read` and `trend.write` handle trend recordings.
  These two and the manager settings use the objects behind the CODESYS
  editors, which CODESYS does not document for scripting.
- Not included: placing an alarm table or a trend element on a screen. The
  scripting interface of CODESYS has no such element types.

Graphical languages:

- `pou.write_ladder`, `pou.write_fbd` and `pou.write_sfc` write programs in
  ladder diagram, function block diagram and sequential function chart.
  `pou.read_diagram` reads them, and CFC, as elements and wiring.
- CODESYS has no scripting calls for this. The tools write PLCopenXML and
  let CODESYS import it.
- Not included: writing CFC (CODESYS drops the wires of an imported CFC),
  SFC branches and SFC step actions.

Batch, checkpoints and simulation tests:

- `codesys.batch` runs up to 50 tool calls in one request. Every call is
  checked as if it were made on its own.
- `project.checkpoint` remembers the code of every object. `project.changes`
  shows what changed since, with line diffs. `project.revert_object` puts
  one object's text back.
- `online.test` runs test cases in simulation: write inputs, run exact
  cycles, compare values. It is refused unless the device is in simulation
  mode. With more than one task a single cycle runs the task that is due,
  so the count is not exact for one task. The result says so, and a step
  can use `until: true` to cycle until its expectations hold.

Debugging, exact rename, library signatures, device log and selection:

These tools use components of the IDE that CODESYS does not document for
scripting: the language model, the breakpoint manager, the refactoring
service and the online manager. I tested them on a sandbox system with SP22,
SP20 and SP19 in simulation. A later CODESYS version may change these
components. A tool then answers that it is not available.

- `online.set_breakpoint`, `online.clear_breakpoint`, `online.breakpoints`,
  `online.where` and `online.step` (over, into, out). Setting a breakpoint
  and stepping need `confirm: true`.
- `online.device_log` reads the controller's log.
- `pou.rename_variable` renames a variable and exactly the uses the compiler
  resolves to it. `pou.rename` with `update_references` now uses the
  compiler's references too when the project compiles, and says so in
  `resolved_by`.
- `library.signature` returns the inputs and outputs of a library element
  with types, for compiled libraries too. The library has to be referenced
  by the open project.
- `project.selection` returns what is selected in the IDE.

Still not here: fieldbus scan, and acknowledging device diagnosis. The IDE
has components for both, but they need real fieldbus hardware to test, and
I do not have any on the sandbox.

### Safety review

A review of the whole code base found places where a call could act on the
wrong controller, lose work, or report success for something that did not
happen. These are fixed. Some defaults changed, see "Changed behaviour".

Online:

- **A name that fits two controllers is refused.** In a project with more than
  one PLC, each usually holds an application called `Application`. The name
  resolved to the first one found, so a login, write, force or reset could go
  to a controller nobody named. `application` now has to pick one, as
  `Device/Application` or by the device name. This holds for the online,
  build, task and symbol tools. Results name the controller that was used.
- **`online.login` needs `confirm: true`** unless `mode` is `keep`, which only
  attaches. Every other mode can download the program. It has a `dry_run`
  that reports what the login would do and where.
- **`online.login` no longer removes other applications by default.**
  `delete_foreign_apps` defaulted to true. It is now false and needs confirm.
- **`online.login` reports whether it is really logged in.** It always said
  `logged_in: true`.
- **`online.write` and `online.force` send only the values the call named.**
  CODESYS commits every prepared value. A value left prepared by a failed
  call, or prepared by hand in the IDE, was sent along. The call now stops and
  lists them, or drops them first with `discard_prepared: true`. All
  expressions are checked before anything is sent, a failed call takes back
  what it prepared, and the result carries the values read back.

Commands and the CODESYS process:

- **Calls run in the order they were made.** Command files had random names
  and the watcher runs them in name order.
- **A cancelled call is withdrawn.** It stayed queued and ran later.
- **Commands of a server that has exited are deleted** before CODESYS starts,
  and a command older than its own deadline is not run.
- **A stale ready marker no longer gets a stranger killed.** After a reboot or
  a crash the recorded PID can belong to another program. It was adopted as
  the watcher and then killed for sending no heartbeat. The server now checks
  that the PID is that CODESYS.
- **A CODESYS you started by hand is never killed.** A hung one is reported
  and left running.
- **Two servers on one workdir no longer both start CODESYS.**
- **A call ends at once when CODESYS exits**, instead of waiting out its
  timeout.
- **The dialog guard only acts while CODESYS is starting or a call is
  waiting**, so it leaves dialogs you opened yourself. It never confirms a
  dialog about a download, an online change, a login or the controller, or one
  whose text it cannot read.
- `codesys.diagnose`, `codesys.info`, `project.diff`, `library.find_on_disk`,
  `system.list_installations` and `system.install_package` no longer start
  CODESYS. `diagnose` used to restart the hung CODESYS it was asked about.

Projects:

- **`project.close` and `project.create_standard` refuse to throw away unsaved
  changes** unless the call says `discard_changes: true`.
- **`project.create_standard` keeps the old file until the new one exists.**
- **`project.open` with a password** passed it in the wrong position, and on
  failure retried without it.
- **`project.set_info`** reported `updated: true` when it had changed nothing.
- **`project.mirror_export`**: two objects with the same name (one per PLC)
  wrote to the same file. `clean: true` deleted the whole folder, a `.git`
  included, and now removes only the `.st` files of the last export. Files
  are written as UTF-8.
- **`library.install_missing`** acted on names that only looked similar. It
  now acts on exact matches and reports the rest.

Building and editing:

- **Building a named application never worked.** The lookup used the task
  configuration's type and then called a method the script API does not have.
  The application that was active before is made active again afterwards.
- **`build.force_recompile`** reported success over a failed build, and over a
  restart that did not happen (a CODESYS started by hand). It now reports the
  build's own status, refuses for a CODESYS it may not close, and works with
  no project open.
- **`task.delete` and the other task tools** took the first task with the
  name. With two PLCs that was the wrong `MainTask`.
- **`pou.add_variable`** could put a plain variable into a `VAR CONSTANT` or
  `VAR RETAIN` block and declare a name twice. **`pou.list_variables`** left
  out `a, b : INT;` and `x AT %IX0.0 : BOOL;`.
- **`symbol.set`** put the pragma inside a comment when the comment held the
  word PROGRAM, and added a second pragma when the first had a trailing
  comment.
- **`project.find_references`** missed `GVL.x`, and took `=>`, `REF=` and
  `a[i].b :=` for reads. A count of 0 could look like "safe to rename".
- A dry run no longer says "no change" for `'Start'` to `'START'`.

Changed behaviour, in short: `online.login` asks for confirm unless
`mode: "keep"`; `delete_foreign_apps` defaults to false; an ambiguous
`application` or task name is an error; `project.close` and
`project.create_standard` refuse with unsaved changes; `mirror_export` with
`clean` keeps files it did not write.

Tests and packaging:

- The watcher's handler logic now runs in the host tests against stand-in
  objects, and its source is checked for Python 3 only syntax.
- CI also runs on Windows, and builds the wheel, installs it into a clean
  environment and starts it.
- Workflow actions are pinned to a commit. Write permissions are given per
  job.

Corrections to earlier notes in this file:

- Text lists, image pools and trace objects can be created through the script
  API. The note below that says otherwise is wrong. I/O mapping is scriptable
  too. No tools for these yet.
- `system.prompt_handling` was described the wrong way round. The flags the
  watcher sets make CODESYS show a prompt and log it. They do not answer it.
  The dialog guard does that, for the dialogs it knows to be safe.

- **`--headless` works on Windows.** CODESYS parses the raw command line, not
  the CRT argv, so the old argv-list launch wrapped the whole
  `--profile=CODESYS V3.5 SP22 Patch 4` token in quotes. CODESYS could not
  resolve the profile and, in `--noUI` mode, aborted with "it must specify a
  profile" (exit 1). The command line is now built by hand, quoting only the
  value (`--profile="..."`). The old quoting also broke a visible start on
  SP19, where CODESYS stopped at its Select Profile window and never ran the
  watcher. SP22 tolerated it there.
- **Non-ASCII characters no longer break the IPC.** In IronPython 2.7 `str` and
  `unicode` are the same type and `json.dumps` decodes every string as UTF-8
  before escaping it, so the first non-ASCII character (a Spanish device
  description, say) raised `UnicodeDecodeError`. The "last-ditch" error
  envelope embedded the same bytes, so it failed too and the caller hung for
  the full timeout with no result. Both directions of the host/watcher file
  exchange are UTF-8 now. The watcher reads command files as UTF-8. It used to
  decode them with the ANSI code page, which corrupted every accented
  character in the arguments. It writes results, `watcher.ready`, the
  heartbeat and the log as UTF-8.
- **`--startup-timeout` / `MCPTOOLKIT_STARTUP_TIMEOUT`.** How long to wait for
  CODESYS to bring the watcher up. The default is 90 s, or 180 s with
  `--headless`. A cold headless start was measured at ~110 s, because the IDE
  rebuilds the profile's device repository before the script engine runs.
- **Tool names are accepted by the Anthropic API** (#2). The API validates tool
  names against `^[a-zA-Z0-9_-]{1,64}$`, which excludes the dot, so every
  `codesys.<area>.<verb>` name was rejected, and a client forwarding MCP names
  straight through (claude.ai's remote connector) had the whole request
  refused before any tool ran. Tools now go on the wire with underscores
  (`codesys_project_open`). The dotted form is still the internal name and is
  still accepted on the way in, so existing clients and docs keep working.
- **The server stays up when it cannot find CODESYS** (#1). A failure to resolve
  an install used to raise during startup. The MCP client read the exit as
  "no tools" and showed an empty list with nothing to explain it. The server now
  serves the full tool list regardless and answers every call with the
  resolution failure and what to set. Stderr from an MCP server is usually
  invisible in the client, so a tool result is the only place a user reads it.
- **Installs whose profile lives under `AdditionalFolders`** (#1). When
  APInstaller reports an `InstallationPath` of `<root>/AdditionalFolders/Default`
  while the binaries sit under `RootDirectory` (seen on SP19 Patch 7), discovery
  skipped the install entirely. It now falls back to `RootDirectory` for the
  executable, and passes `--additionalfolder` to name that instance, the way
  the CODESYS Installer's own shortcuts do for these installs. Derived for the
  `CODESYS_EXE`/`CODESYS_PROFILE` path too, and omitted for ordinary installs
  so their command line is unchanged.
- **`--timeout-scale` / `MCPTOOLKIT_TIMEOUT_SCALE`** (#4). Multiplies every
  per-tool timeout. The defaults assume a local workstation. CODESYS in a VM or
  driving a soft PLC is routinely 2 to 3 times slower, and `project.open`
  giving up at its 120 s default is the first limit such a user hits. The
  factor applies to
  the host's wait and to the deadline the watcher records in its heartbeat,
  which is what the host uses to tell a long operation from a hung watcher.
- Documented three findings from the field (#8): the modal device-login dialog
  on a soft PLC with user management, non-ASCII project paths (as opposed to
  project content, fixed above), and the wire-name change.
- **A missing Script Engine is now named instead of guessed at.** An
  installation without the CODESYS Scripting package cannot run `--runscript`,
  so the watcher never signals ready: with `--headless` CODESYS exits with
  code 0, and with the IDE visible it stays open with no watcher. The error
  said "check that watcher.py path and --profile are correct", which are the
  two things most likely to be right. The startup failure and timeout paths
  now check whether the Script Engine plugin is present for that installation
  and, when it is absent, say so and name the package to install.
  A check that cannot run reports nothing rather than guessing. With the IDE
  visible, the calls after the first report the same startup problem rather
  than an op timeout.
- **`--sp` picks the newest install that can run the watcher.** With two
  patches of one service pack installed and the Scripting package only in the
  older one (seen: SP22 Patch 6 beside Patch 1), newest-first chose the one
  install that could never work. An install known to lack the Script Engine is
  now passed over while another candidate has it.
- **The dialog guard confirms the storage-format upgrade prompt on SP19 and
  SP20.** The guard leaves alone any dialog whose text contains a destructive
  word, and "format" is one of them, so it skipped the "upgrade the storage
  format" prompt it exists to answer. With the IDE visible,
  `project.create_standard` on SP19 and `symbol.create_config` on SP20 blocked
  on it until they timed out.
- **The MCP SDK dependency is capped: `mcp>=1.22,<2`.** SDK 2.x dropped the
  decorator API this server is built on. With no upper bound a fresh install
  pulled 2.x and the server crashed while starting, which a client shows as
  zero tools. 1.22 is the oldest 1.x release that still imports alongside
  current pydantic.

- **`library.add` takes a short name on every version** (#10). `add_library`
  only resolves a full reference name such as `Util, * (System)`. A bare
  `Util` was refused on SP19 and SP20 ("The placeholder library 'Util' could
  not be resolved") and on SP22 it added a reference that resolved to nothing.
  A short name is now looked up among the installed libraries, by title and
  then by namespace, and added as its newest version. `version` pins one,
  which the tool always advertised and never did. `library.update` resolves
  the same way and puts the old reference back if the new one cannot be
  added.
- **The library listings report real fields** (#10). They read attributes the
  scripting API does not have, so `library.list_installed` returned empty rows
  and its `pattern` matched nothing, and `library.list_project` showed "None"
  for most fields. Installed libraries now carry `title`, `version`, `company`
  and `namespace`; project references carry `resolution`, the installed
  library they resolve to, and `resolved`.

- **CODESYS closes cleanly when the server stops.** With the IDE visible, a
  watcher script that ends leaves CODESYS open, so every shutdown waited out
  the 15 s grace period and then killed the process. The host now asks the
  watcher to close CODESYS (`STOP` sentinel content `quit`, then
  `system.exit`). A sentinel dropped by hand still only ends the loop. An
  adopted IDE is left running, as before.
- **A timed-out call no longer runs later.** The command file stayed in the
  queue after the caller had been told it failed, so it ran whenever the
  watcher got to it and a retry ran the op twice. A command still queued at
  the timeout is withdrawn, and the error says a retry is safe. One the
  watcher already started cannot be interrupted: the error says so, and its
  late result is discarded instead of piling up in `results/`.
- **Startup errors quote CODESYS.** What CODESYS prints to stderr was thrown
  away. It is kept in `<workdir>/codesys.stderr.log` and appended to the
  startup error and to `codesys_diagnose` ("CODESYS said: ... there is no
  script engine implementation available").
- **The server reports its own version.** `serverInfo.version` was the MCP
  SDK's version.

- **Tasks can be given POUs, and a task type.** `task.add_call` and
  `task.remove_call` are new; `task.set` and `task.create` take `kind`
  (cyclic, freewheeling, event, status, external_event, parent_synchron) and
  `event`. The docs said the script API could do neither. It can, on SP19,
  SP20 and SP22, with two traps the tools cover: CODESYS accepts a call to a
  POU that does not exist or is already in the list, and the list's own
  `remove()` does nothing.
- **`dry_run` on `online.start` / `reset` / `write` / `force`.** Shows what
  the call would do (current value next to new, application state, forced
  variables, unreadable expressions) and changes nothing. Served by a separate
  read-only watcher op, `online.preview`, so the actuating op never sees a
  preview request.
- **The communication path and simulation mode are tools.**
  `device.communication`, `device.set_communication` (gateway + address or ip,
  and `simulation`) and `device.scan_network`. Simulation mode runs the
  application inside CODESYS, so the online tools can be tried with no PLC.
  Not yet tested: a login to a real PLC through a path set by the tool.
- **Symbol export can be read and edited.** `symbol.exported` lists the
  variables marked for export and their access; `symbol.set` sets, changes or
  removes it for one variable, several, or a whole object.
  `pou.add_symbol_pragma` now replaces an existing pragma instead of stacking
  a second one.
- **The live suite runs the online cycle.** Login, start, read a running
  counter, write a value that stops it, force, the dry runs, reset and logout,
  in simulation mode, so it needs no PLC.

- **Build errors carry their line of code.** A message that points into a POU
  now has `line`, `column`, `part` and `code`, so the offending line does not
  need a second call to fetch.
- **`project.find_references`.** Where a name is declared, written and read
  across the project. A text search that skips comments and strings and
  matches whole names; it is not the compiler's cross reference.
- **`online.watch`.** Samples expressions for up to 60 s and returns the
  series with first, last, min, max and number of changes per expression.
- **`task.delete` and `pou.move`.**
- **`device.add_gateway` / `device.remove_gateway`.** A fresh CODESYS
  installation has no gateway, and without one no device address can be set.
- **A project website**, built from the code by `site/build.py` and published
  to GitHub Pages by the `website` workflow.
- **PyPI publishing** is wired into the release workflow by trusted
  publishing. It stays off until the one-time setup in RELEASING.md is done.
- Not possible through the script API, as far as probing could tell:
  creating visualizations and alarm configurations. The application object
  has no call for them. `project.import_xml` can still bring such objects in
  from an export. (An earlier version of this note also listed traces and
  text lists. Those can be created, see "Corrections" above.)

### Credits

This release is built on other people's reports and patches:

- ahegde-crossmsi reported the install that discovery skipped and the silent
  zero-tools startup (#1). Their SP19 Patch 7 layout is the one the live
  checks were run against.
- lishan148 reported the tool names the API rejects and predicted the fix
  (#2). webbrain-one wrote the first patch for it (#3).
- CasperBPA reported the timeouts that are too tight on a slow machine (#4).
- Zhgong found the `RootDirectory` fallback and added `--additionalfolder`
  (#5).
- DADANINIELEL diagnosed the `--profile` quoting and rewrote the IPC encoding
  (#6).
- MoonSigh99 found the root cause of the non-ASCII mojibake (#7) and
  contributed the field findings now in the docs (#8).

## 0.2.2

Documentation, release tooling and CI. No runtime or behavior change.

- Docs: a plain-English `docs/` set (concepts, the dashboard watch page,
  reliability, configuration, security), a remote-over-SSH guide (`REMOTE.md`)
  with launcher templates under `examples/remote-ssh/`, and a `RELEASING.md`
  release-process guide.
- CI: a `release.yml` workflow that builds and publishes the wheel + sdist when a
  `v*` tag is pushed.
- Fixed host tests that were coupled to Windows (hardcoded `\` path
  separators and a `C:\` root) so the Linux CI matrix (3.11/3.12/3.13) is green.

## 0.2.1

- **MCP tool annotations.** Every tool now reports `readOnlyHint` /
  `destructiveHint` / `openWorldHint` so a client can badge read-only tools and
  flag or confirm the destructive ones. Classification lives in one reviewable
  place (`tools/__init__.py`) and is guarded by tests: 28 read-only, 5
  destructive (the four `confirm:true` PLC ops + `pou.delete`), 17 open-world.
- **Adopted watchers are no longer stopped on disconnect.** `WatcherManager.stop`
  now detaches from a watcher it didn't spawn (one left running, or started in
  the user's desktop) instead of killing it, so a second client disconnecting
  never closes an IDE someone else is using. Watchers this server spawned are
  still stopped normally.
- 199 host unit tests (added `test_tool_annotations.py`).

## 0.2.0, Phase 17: richer surface (task config, variable editing, diff/lint, online depth)

Eleven new tools (71 → 82, across 10 areas). The API for each was discovered
by reflection and verified live on SP22.

### Tier 1: authoring + config depth
- **Task configuration** (`task.list` / `task.set` / `task.create`): interval
  (IEC TIME), priority, watchdog, and the POU calls per task. Verified live
  (set MainTask 50→20ms/pri 5, created BackgroundTask). Not scriptable on SP22
  (documented): assigning a POU to a task, the execution type.
- **Variable-level POU editing** (`pou.list_variables` / `pou.add_variable` /
  `pou.add_symbol_pragma`): parse a declaration into structured variables and
  insert a single variable or symbol pragma without rewriting the whole text.
- **`library.update`**: bump a referenced library to the latest installed
  version (or pin via `to`).

### Tier 2: host-side quality tools (zero API risk)
- **`project.diff`**: diff two `mirror_export` snapshots into added/removed/
  changed with per-file line deltas (and optional unified-diff text).
- **`build.validate`**: build + lint report with a verdict, errors grouped by
  source/number, detected missing libraries, and `flags` for common root causes
  (device_not_installed / missing_library / task_limit) each naming the fix.
  Verified live (flagged the IoStandard device pin correctly).

### Tier 3: online depth
- **`online.snapshot`**: timestamped batch read for monitoring; reads struct
  members + array elements + scalars in one call (verified live reading
  `stPos.x/y`, `aData[1..3]`, `iCounter`).
- **`online.forced`**: list forced/prepared expressions (read-only safety check).
- Confirmed limits (documented): whole-struct/array online reads error
  (read members), and there's no online method-call API.

### Tests
- 190 host unit tests (added `test_quality_tools.py` for project.diff +
  build.validate; registry coverage for all 11 new tools) + **6 live
  integration tests** (added a Tier-1 task/variable/library test).

---

## 0.2.0, Phase 16: symbol config, device parameters/I/O, VCS workflow + acknowledgements

### Symbol configuration (2 tools)
- `symbol.create_config`: add a Symbol Configuration under the application
  (`export_comments`, `support_opc_ua`); idempotent. `symbol.list` enumerates
  configs. SP22 has no per-symbol scripting API, so symbol selection is via
  the `{attribute 'symbol' := ...}` declaration pragma (written through
  `pou.set_text`), collected at build. Verified live (create + idempotent
  re-create + pragma-marked build = 0 errors).

### Device parameters / I/O (2 tools)
- `device.parameters`: list a device's parameters across its connectors:
  configuration (IPAddress, SubnetMask, DeviceName, …) and I/O channels
  (`is_mappable_io`, `channel_type`, `mapped`). `device.set_parameter` sets a
  value by name. Verified live: set `IPAddress` → `[192,168,0,42]` and
  `DeviceName` → `'mcpPlc'`, build clean. The device-parameter model
  (device → connectors → host_parameters, each with `.value`/`.io_mapping`/
  `.is_mappable_io`) was discovered via reflection. Per-channel variable binding
  needs a device with configured process-data (not exposed by the script API);
  the channels are at least discoverable via `device.parameters`.

### Version control
- Confirmed no native VCS scripting in SP22 (0 git/svn commands among 912).
  Documented the supported path: `mirror_export` → external git/svn. Verified a
  `mirror_export` → `git init/add/commit` round-trip.

### Docs
- Acknowledgements (CODESYS GmbH + trademark note, Anthropic/MCP, referenced
  community projects). README refresh: feature highlights, all 71
  tools, accurate test counts, Version control + Security model sections,
  corrected stale notes, refreshed roadmap. Light deslop of performative
  comments. Fixed the stale "MIT planned" license note.

### Tests
- 174 host unit tests (registry coverage for the 4 new tools) + the live
  integration suite.

---

## 0.2.0, Phase 15: online verified live + credential & security hardening

### Online surface verified end-to-end
Drove the full cycle against the soft PLC (CODESYS Control Win V3 x64):
`login` → `start` → `read` a live-incrementing counter → `write` a variable
that changed PLC behavior → `stop` → `logout`. The one prerequisite is a
one-time interactive comm-path setup in the IDE (gateway/target binding isn't
exposed by the SP22 script API); it persists in the project afterward.

### Credentials: user-supplied only, never invented
- `online.login` / `online.set_credentials` take `username`/`password` from the
  caller. The server never generates, defaults, or hardcodes them.
- New `username_env` / `password_env`: name a host env var the server reads, so
  the raw secret never appears in tool-call arguments (which are logged in the
  transcript).
- `setup_initial_user` now defaults to false. Creating a device user is an
  explicit opt-in, not a login side effect.
- Login auth/policy failures return an "ask the user for credentials"
  envelope instead of silently provisioning anything.

### Physical-impact ops are confirm-gated
`online.start` / `reset` / `write` / `force` require `confirm: true`, enforced
host-side before anything reaches the live PLC; otherwise they return a
`ConfirmationRequired` envelope.

### Security review fixes
- **Path traversal (F1, fixed):** result filenames are derived from the command
  `id`; the watcher now validates it (`[A-Za-z0-9_-]{1,128}`, no separators) so
  a crafted command can't write JSON outside `results/`.
- **Dialog guard denylist (F5):** the auto-confirm guard skips any modal whose
  text looks destructive (delete/overwrite/erase/format/discard/wipe/…). It
  only confirms benign prompts (storage-format upgrade, save).
- **Dashboard exposure (F4):** warns when bound to a non-localhost
  interface (it serves logs/paths/dialog text unauthenticated).
- **Security model** documented in the README (trust boundary = workdir ACLs,
  `_eval` dev-gate, credential handling, confirm-gate).

### Tests
- 170 host unit tests (added `test_online_safety.py`: confirm-gate + env
  credentials) + the live integration suite.

---

## 0.2.0, Phase 14: reliability, modal defense, device tools, online fixes, harness, DX, dashboard

A reliability and capability pass, so that an agent can drive the server
unattended. Seven workstreams:

### 1. Watcher reliability & auto-recovery
- **Heartbeat**: the watcher writes `<workdir>/watcher.heartbeat` every loop
  tick (idle) and at each op boundary (busy + op + deadline). A single-
  threaded watcher can't update anything while wedged, so a stale heartbeat
  is the hang signal.
- **Liveness classification** (`WatcherProcess.liveness()` → healthy/hung/
  dead): dead = PID gone; hung = idle-stale past 30s OR busy past the op's
  own deadline + grace; else healthy.
- **PID adoption**: a restarted host adopts an already-running watcher
  (`_find_existing_watcher`) instead of spawning a duplicate. Invariant: never
  two watchers on one workdir (they race for command files). `start()` adopts
  a healthy existing watcher or kills a hung one before spawning.
- **Script staging**: kill+respawn used to fail because the dying
  process held a lock on `<workdir>/_scripts`, and the old code fell back to
  the flaky UNC path (watcher silently never ran). Now: retry → stage to a
  fresh `_scripts_<ts>` dir (always current code) → reuse existing → UNC last.
- **PID liveness/kill** via ctypes (no psutil dependency).

### 2. Modal-dialog defense
- **Prevention**: watcher sets `system.prompt_handling =
  ForwardSimplePrompts | LogSimplePrompts | LogMessageKeys` at startup, so
  simple prompts are auto-answered instead of shown as loop-freezing modals.
- **Detection**: host-side Win32 window enumeration (`describe_dialogs`)
  reads any `#32770` modal's title, message text, and button labels.
- **Auto-dismiss**: a background **dialog guard** (`start_dialog_guard`)
  auto-confirms the watcher's own safe dialogs (storage-format upgrade, save
  prompts) by clicking Yes/OK/Continue. These are raised by the server's own
  scripted ops, with no human to click them. It never clicks No/Cancel.
  Unknown dialogs are reported, not guessed.
- **`codesys.diagnose`** tool: hang-proof health check that reads only host-
  side state (PID, heartbeat, windows). It answers at once even when every
  other tool is timing out, and names the blocking dialog.
- Server `IpcTimeout` path returns a structured envelope with the hang
  diagnosis instead of a bare "no result".

### 3. Device-tree tools
The old code wrongly claimed there's no device-add API (the methods don't
show under `dir()` because ScriptObject is a CLR proxy). Discovered the real
surface and added:
- **`device.tree`**: list device nodes with type/id/version.
- **`device.add`**: add a device by `device_name` (repo lookup, highest
  version) or explicit `type`+`id`(+`version`); `parent` selects the node
  (use `/` for a top-level PLC). Verified live: built a full
  PLC → Ethernet → EtherNet/IP Scanner chain.
- **`device.update`**: change a device's version. This is the fix for
  the IoStandard build failure: the legacy PLCWinNT descriptor (3.1.3.0)
  pins an uninstalled IoStandard 3.1.3.1; updating the device to 3.5.22.10
  re-points it at the current library → build goes 16 errors → 0.
- Fixed a latent `device.list_installed` bug: it read PascalCase `.Id`/
  `.Version` (which raise). DeviceId attributes are lowercase `.id`/
  `.version`/`.type`.

### 4. Online/runtime surface: three real bugs fixed
- `_resolve_app` matched `"application" in <type>` but `type` is a GUID, so it
  never found the app → now matches the Application type GUID
  `639b491f-5557-464c-af91-1471bac9f549`.
- `_login_mode` mapped to non-existent lowercase `OnlineChangeOption` members
  → real members are `Never`/`Try`/`Force`/`Keep`; `login(mode, delete_foreign)`.
- `op_reset` called `reset(opt)` but the signature is `reset(opt, force_kill)`.
- Verified live to the connection boundary: `online.state` works,
  `online.login` reaches "Gateway not configured properly" (past app
  resolution + enum). Full download needs the soft PLC service started
  (elevation) + comm path. That is a matter of the environment, not the code.

### 5. Automated pytest integration harness
- `tests/integration/`: live end-to-end suite (the pytest port of
  build_full_project.ps1). Spawns/adopts the watcher, runs the full tool
  surface, asserts `device.update` takes the build 17 → 0. Gated by
  `MCPTOOLKIT_LIVE=1` (default `pytest` stays CODESYS-free via
  `collect_ignore_glob`). Runs the dialog guard so device.update doesn't wedge.

### 6. LLM DX: structured error envelopes
- `error_envelope()` helper: every host-side failure is a parseable JSON
  object (`status`/`error_kind`/`error`/…extra), never a bare string. Server
  catch-all + IpcTimeout path use it.
- `format_result` adds a concise `error_summary` (last traceback line) to
  error Results while keeping the full trace.

### 7. Read-only observability dashboard (optional)
- `mcptoolkit-for-codesys-dashboard`: stdlib-only (no new deps) localhost web page that
  tails the workdir: liveness, heartbeat (idle/busy + op), command/result
  queue depth, log tail, and any blocking modal. Strictly read-only.

### Tests
- 160 unit tests (up from 130) + 3 live integration tests passing.

---

## 0.2.0, Phase 13: install_missing auto-fixes version pins

Built on Phase 12. When the project pins a specific version of an
already-installed library (the IoStandard 3.1.3.1 case: installed, but
only as 3.5.17.0 / 3.5.22.0 on disk), `library.install_missing` now
fixes the pin in place instead of only reporting it. New args:

- `auto_fix_version` (default `true`): on a `version_mismatch_on_disk`
  outcome, the handler calls `library.remove` on the broken pinned
  reference (using the full display name `"Name, X.Y.Z (Vendor)"`) and
  `library.add` with the bare library name. CODESYS resolves the bare
  name to the highest installed version automatically, so the library
  reference moves from `IoStandard, 3.1.3.1 (System)` to `IoStandard`
  (wildcard).
- `save_after_fix` (default `true`): calls `project.save` after the
  remove+add round-trip so the change persists on disk.

New outcome values in `actions[].outcome`:

- `version_fixed`: pin replaced with wildcard; `target_version` field
  shows the now-resolving version.
- `fix_failed_at_remove`, `fix_failed_at_add`: name the step at which
  the round-trip failed.

### Live verification

Against a project with `IoStandard, 3.1.3.1 (System)` pinned but only
`3.5.17.0` / `3.5.22.0` on disk:

```
=== install_missing(auto_fix_version=true) ===
before_missing: 1
fixes_applied : 1
saved_after_fix: True
actions:
  - IoStandard v3.1.3.1 -> version_fixed (target=3.5.22.0)
      rm : ok
      add: ok / IoStandard
```

After close + reopen the references list shows the fix persisted:

```
Refs:
  Standard, * (System) | ns: Standard
  IoStandard           | ns: IoStandard          (was: IoStandard, 3.1.3.1 (System))
```

### Known caveat: device-level pins

Some CODESYS device descriptors (e.g. `PLCWinNT V3` in the Standard
template) declare specific library version dependencies directly in
their `.devdesc` file. These pins are independent of the Library Manager
and are not addressed by `install_missing`. A build of such a project
still fails with `PLCWinNT | Failed to insert library IoStandard,
3.1.3.1 (System)` even after the Library Manager fix. That is a
device-side issue. It shows up as a build error sourced from the device
name, not the Library Manager. Future work: a `device.change_version`
or `device.update` tool.

---

## 0.2.0, Phase 12: install-missing orchestrator + filesystem search + user repos

`library.diagnose` identifies what is missing. These tools fix it.

### New tools

- **`codesys.library.find_on_disk`** (host-side): scans known library
  locations (`C:\ProgramData\CODESYS\Managed Libraries` + the driven
  install's `Library` subdir, or user-supplied paths) for `.library` /
  `.compiled-library` / `.compiled-library-v3` files matching a name
  pattern (normalized: spaces, underscores and case ignored) and/or exact
  version. Parses each match's `{vendor, name, version}` from the
  standard `<Repo>/<Vendor>/<Name>/<Version>/<Name>.<ext>` layout.
  Returns matches plus a `by_name` rollup of available versions per
  library.
- **`codesys.library.install_missing`** (host-side orchestrator) runs the
  whole remediation:
    1. Calls `library.diagnose` for the missing list.
    2. For each missing entry, walks the filesystem search paths.
    3. If an exact-version match is found and it's not already in a
       managed location, calls `library.install`.
    4. If only different versions are on disk, reports
       `version_mismatch_on_disk` with the available versions and
       advice to update the project's reference pin.
    5. Re-runs `library.diagnose` to verify.
  Each entry's action is one of: `installed`,
  `version_mismatch_on_disk`, `candidate_found_not_installed`
  (dry-run mode), `install_failed`, `not_found`.
- **`codesys.library.create_repository`** (watcher op): programmatically
  add an editable User repo via `lm.insert_repository(folder, name,
  index)`. Required pre-step on installs where only the read-only
  `System` repo exists. Live verified: creating a `User-Test` repo
  at `C:\Users\<you>\Documents\codesys-user-libs` showed up
  immediately as `editable: True`.

### What this teaches about the IoStandard case

The user's screenshot showed `IoStandard, 3.1.3.1 (System) has not
been installed`. Live test of `install_missing` against that exact
scenario produced:

```
actions: [{
  missing_entry: { name: "IoStandard", version: "3.1.3.1", vendor: "System", ... },
  matches_on_disk: 2,
  outcome: "version_mismatch_on_disk",
  available_versions: ["3.5.17.0", "3.5.22.0"],
  advice: "Library 'IoStandard' is installed but not at the pinned
           version '3.1.3.1'. Available: ['3.5.17.0', '3.5.22.0'].
           Update the project's reference (remove + re-add) to use one
           of the available versions, or modify the source project to
           use a wildcard version."
}]
```

The "library not installed" error was misleading. IoStandard is
installed, but not at the version the Standard.project template pins.
The orchestrator detects this and says how to fix it.

### Complete missing-library workflow

1. **One-time setup (if no editable repo)**: `library.create_repository
   { name: "User", folder: "..." }`.
2. **Open a project**: `project.open` auto-attaches `library_diagnostics`
   if any refs are unresolved (Phase 11).
3. **Auto-remediate**: `library.install_missing` installs matching
   files and reports version mismatches with advice.
4. **If a library is missing entirely** (not on disk at any searched
   location): use `system.install_package` (with a `.package` file from
   the CODESYS Store), `library.install` (with a `.library` file you
   have separately), or `library.resolve_missing` (online fetch via
   IDE).

### Tests

- 130 tests passing in 3.3s (up from 127).
- Registry presence for the 3 new tools.

---

## 0.2.0, Phase 11: auto-diagnose missing libraries

User report: opening a project surfaces a CODESYS error like

> Could not open library 'IoStandard, 3.1.3.1 (System)'. (Reason: The
> library 'IoStandard, 3.1.3.1 (System)' has not been installed to the
> system.)

The MCP server should turn that into structured data, so the user does
not have to search the IDE Messages window.

### New tool: `codesys.library.diagnose`

Scans the IDE's Library Manager message category (GUID
`56a60174-4139-411b-86c7-df0da1cfc088`, verified at runtime) for the
canonical "library has not been installed" error, parses each
`Name, version (Vendor)` display string into structured pieces, and
cross-references against the project's `lm.references` list. Returns:

```
{
  "total_references": N,
  "total_missing": M,
  "references": [...],
  "missing": [
    {
      "name": "IoStandard",
      "version": "3.1.3.1",
      "vendor": "System",
      "raw": "IoStandard, 3.1.3.1 (System)",
      "message": "Could not open library '...'. (Reason: ...)",
      "in_references": true,
      "matched_namespace": "IoStandard"
    }
  ],
  "advice": "For each entry in 'missing': install via `codesys.library.install` ..."
}
```

The watcher reads the IDE's own error messages. `ref.managed_library`
was probed but is unreliable: it returns stub objects with `<err>` attrs
even for bogus refs, so an unresolved reference cannot be detected from
reference metadata alone.

### `project.open` auto-runs the diagnostic

When the response would otherwise be clean (`opened: true`), the
handler now scans for the library errors and adds a
`library_diagnostics` block only if missing libraries are
detected. This is the default. Pass `diagnose_libraries: false` to
suppress it. Adds ~25ms to `project.open` on healthy projects (the scan
returns empty fast).

Live verification on SP22: opened a project with an unresolved
`IoStandard, 3.1.3.1 (System)` reference; the open response included
the diagnostics block with name/version/vendor parsed and a
remediation advice string pointing at the right next tool to call.

### Remediation paths (existing tools)

The `advice` string in the diagnostic points the caller at:

1. `codesys.library.install`: if you have the `.library` /
   `.compiled-library` file on disk.
2. `codesys.system.install_package`: if you have a `.package` /
   `.cdsv3pkg` containing the library (typical CODESYS Store download).
3. `codesys.library.resolve_missing`: invokes the IDE's "Download
   missing libraries..." workflow (online fetch, prompts suppressed,
   best-effort).

After any of these, call `library.diagnose` again to confirm the
missing list is empty.

### Caveat

The diagnostic relies on CODESYS having attempted to load
the library and emitted the "not installed" error. For refs added
mid-session that haven't been touched yet (no build, no compile),
CODESYS may not have emitted the error yet, and the diagnostic won't see
them. Trigger a `build.build` or `build.generate_code` to force the
load attempts, then re-diagnose.

### Tests + final state

- 127 tests (up from 126), ~3.2s.
- `codesys.library.diagnose` added to the registry-presence checks.

---

## 0.2.0, Phase 10: system discovery + package install + PLCopenXML round-trip

System and device inventory tools, so the LLM can tell what is installed
on this machine and act on it: install a missing package, find a Modbus
device, add an EtherNet/IP scanner.

### New tools: device repository

- **`codesys.device.list_installed`**: search the system device
  repository (3018 devices on this install). Filter by `name` /
  `vendor` / `description` / `family` (case-insensitive substring),
  `category` (integer id), or `keywords` (list, all must match). Each
  result includes the DeviceID (type/id/version) needed to build a
  PLCopenXML import. Returns up to 50 by default; cap is 500.
  - Live test on SP22: `name="modbus"` returned 10 devices including
    `ModbusTCP Slave Device`, `Modbus TCP Master`, `Modbus TCP Slave`,
    `Modbus Master/Slave COM Port` variants.
  - `keywords=["modbus","tcp","master"]` narrows to 2 (Master + Slave
    that mentions Master in its description).
  - `name="ethernet/ip scanner"` returned 3 EtherNet/IP scanners
    (DeviceID type=100).
  - `category=100` returns all EtherNet/IP Scanner-category devices.
- **`codesys.device.categories`**: enumerate the 50 device categories
  the repo knows about (CANbus, CANopenManager, ModbusTCP Server,
  EtherNet/IP Scanner, etc.). Resolved via `get_device_category(id)`.

### New tools: system / installer

- **`codesys.system.list_installations`**: wraps
  `APInstaller.CLI --getInstallations`. Returns the parsed JSON list
  of installed CODESYS Development System instances on this machine.
  Useful for verifying which install the server is driving + spotting
  older instances that may have stale device packages.
- **`codesys.system.install_package`**: installs a `.package` /
  `.cdsv3pkg` file via `APInstaller.CLI --install <path>` (falls
  back to legacy `--installpackage`). The CODESYS Store ships
  device packages and add-ons in this format. After install, the
  watcher needs a fresh CODESYS to see new content, so run
  `build.force_recompile` or restart Claude Desktop.

### New tools: library repositories

- **`codesys.library.repositories`**: list library repositories
  visible to `librarymanager`. Each entry has `name`, `root_folder`,
  `editable`. Most fresh installs only ship the read-only `System` repo;
  installing into an editable User repo is a separate setup step.
- **`codesys.library.install`**: install a `.library` /
  `.compiled-library` file into a library repository. Requires at least
  one editable repo, and returns an error if none is configured.
- **`codesys.library.resolve_missing`**: invokes the IDE's "Download
  missing libraries..." command with prompts suppressed. Best-effort:
  if libraries can't be auto-located, it falls back silently. Query
  `library.list_project` after calling to see what changed.

### New tools: PLCopenXML round-trip

- **`codesys.project.export_xml`**: export tree objects to PLCopenXML
  (TC6 v2.0.0 schema). Pass `objects` list of names/paths to scope;
  empty = whole project. Pairs with `project.import_xml`:
  - Live test on SP22: exported one FB → 1571-byte XML file with
    PLCopen schema; imported into a fresh project; the FB
    appears in the tree with declaration + implementation intact.
- **`codesys.project.import_xml`**: fixed the call signature.
  Previously used invalid `(path, True, True)` shape; the correct SP22
  overload is `(String dataOrPath, Boolean bImportFolderStructure)`.
  Discovered via CLR reflection on `proj.import_xml`. Also adds a
  `ConflictResolve.Copy` fallback for projects with name collisions.

### Programmatic device-add: status

`device_repository` has `get_all_devices` / `get_device` but no
`add_device` / `create_device` / `insert_device`. Neither does
ScriptProject, ScriptApplication, or any tree node (verified via
`hasattr` probes across all candidates). The IDE's
`system.commands["Add Device..."]` (three variants) all open
interactive wizard dialogs.

The workflow is therefore:
1. `device.list_installed`: find the device's DeviceID + name
2. Build a PLCopenXML snippet containing the device addition
   (export from a working project via `project.export_xml`, save
    to your CI repo)
3. `project.import_xml`: replay the snippet into target projects

Live-verified end-to-end: exported FB from project A → re-imported
into fresh project B → FB present with correct content.

### Tests + final state

- 126 tests (up from 118), ~3.3s.
- Registry presence checks for all 8 new tools.
- All Phase 10 work end-to-end smoke tested against live SP22.

---

## 0.2.0, Phase 9: library API rewritten + PLCopenXML import

### Library API rewritten against verified SP22 surface

Smoke-tested the existing `library.*` handlers and found the API I'd
defended against in Phase 6 was a different shape than I'd guessed.
Re-probed the real surface and rewrote:

- **`library.add`** now calls `lm.add_library(name)` (the canonical SP22
  method, which takes exactly 1 string arg and no version). With
  `placeholder=<name>`, calls `lm.add_placeholder(placeholder, name)`
  instead. Verified end-to-end against a Standard.project: adding
  `Util` produces a reference (128ms); adding `3SLicense` as
  placeholder `MyLic` produces a placeholder ref pointing at 3SLicense
  (77ms).
- **`library.remove`** now calls `lm.remove_library(name_string)`.
  SP22's method takes a string, not the reference object. The handler
  first checks the project's `lm.references` and returns a "not
  found" error with the list of actual ref names if the name is not
  there. Otherwise it removes the reference (84ms).
- The Phase 6 `allow_unresolved` arg is kept for back-compat but is
  now a no-op: the IDE's `add_library` doesn't validate existence
  pre-add (matching IDE behavior: you can add unresolved refs with a
  warning icon). The Phase 6 `find_library(name)` pre-check turned
  out to expect a full display name like
  `"Util, 3.5.17.0 (3S - Smart Software Solutions GmbH)"`, not the
  short name users want to pass; it raised `SystemError: stDisplayName`
  every call. The real check happens at compile time.

### New: `codesys.project.import_xml`

A way to add devices and other complex tree
structures without invoking interactive IDE wizards: feed a
PLCopenXML file through `proj.import_xml(path)`. Typical workflow:

1. Build a small library of pre-baked PLCopenXML snippets (export from
   the IDE once, save next to your CI pipeline).
2. `codesys.project.import_xml { path: "snippets/control-rte.xml", parent: "Application" }`
   adds the snippet under the named tree object.

Validates path is absolute, exists, and ends in `.xml`. Parent path
goes through the same `validate_object_path` rules as POU targets.
Tries multiple `import_xml` argument shapes for SP version tolerance.

This is the API that replaces the would-be `device.add` /
`device.replace` tools, which cannot be invoked cleanly from
the script API, because the relevant `system.commands["Add Device..."]`
open interactive wizard dialogs that require `script_prompt_handling`
configuration. PLCopenXML import avoids that.

### Tests

- 5 new tests for the import_xml validation (path missing/relative/
  wrong extension/parent traversal) + presence check for the new tool.
- 118 tests total, ~3.3s.

---

## 0.2.0, Phase 8: mirror export, project metadata, lifecycle fixes

### `codesys.project.mirror_export`: git-friendly source dump

Walks the project tree and writes one source file per code-bearing
object to a filesystem mirror. Each POU/DUT/GVL becomes a `<name>.st`
file with the declaration and implementation joined by
`(* === DECLARATION === *)` / `(* === IMPLEMENTATION === *)` separators
(diffable by git, readable as-is).

Function Block children (methods, properties) get a nested directory
structure:

```
PLC_PRG.st
POUs/
  FB_Worker/
    __self__.st            <- the FB's own body
    Reset.st               <- method
    Count/                 <- property
      __self__.st            (property body if any)
      Get.st                 (Get accessor)
      Set.st                 (Set accessor)
```

Args: `out_dir` (absolute, required), `clean` (wipe before writing,
default false), `dryrun` (returns the file list without writing,
default false). Path is validated host-side with the same rules as
project paths (absolute, no null bytes). Tested end-to-end on SP22:
6 files emitted for a Standard.project with one Function Block + a
method + a property.

### `codesys.project.set_info`: project metadata update

Update Project Information fields (title, version, author, company,
description). Supplied fields overwrite; omitted fields are
preserved by merging against the current values via
`get_project_info()`. Tries `set_project_info` / `update_project_info`
on the project first; falls back to direct attribute assignment on
the ScriptProjectInfo object (which is what SP22 requires, because
the dedicated setter method isn't exposed).

Useful for CI bump-version workflows: after building, call
`project.set_info { version: "1.2.3" }` then `project.save`.

### Bug fixes

- **`project.open` no longer fails on the `update_storage_format`
  keyword arg.** On SP22 the API rejects keyword args for both
  `update_storage_format` and `password` (the IronPython proxy maps to
  a CLR overload that only accepts positional). The handler now tries
  positional first, with multiple fallback shapes. Was breaking every
  open-after-close workflow.
- **`project.list_open` filters compiled libraries by default.** They
  show up in `projects.all` because the IDE treats compiled-libraries
  as Project instances too (e.g. `c:\programdata\codesys\managed
  libraries\system\standard\3.5.22.0\standard.compiled-library-v3`).
  These aren't user projects and were noise in the response. Pass
  `include_libraries=true` to see everything; result includes a
  `filtered_libraries` flag indicating which mode was used.

### Tests

- 6 new tests (113 total, 3.1s runtime): mirror_export validation
  (missing/relative/null-byte/valid out_dir) and registry presence for
  the two new tools.

### End-to-end verification

Live smoke on SP22 covered: create_standard → create_folder + FB +
method + property + property accessor → set_info → info → mirror_export
dryrun → mirror_export real → directory listing → list_open with/
without libraries → save → close → open (the kwarg fix). All green.

---

## 0.2.0, Phase 7: validation plumbing, CI, structured logs

### Host-side input validation now in front of every path-bearing handler

The Phase 6 `_validation` helpers are now wired into the actual tool
handlers. Bad paths produce a `ValidationError`-tagged response on the
host side without spending a watcher round-trip on them, and the LLM
client gets the validation message in the same `{status, error,
error_kind, data}` envelope the watcher uses for its own errors.

Plumbed:

- `codesys.project.open`: path absolute + `.project` ext + file exists
- `codesys.project.create`: path absolute + `.project` ext + parent dir
  exists
- `codesys.project.create_standard`: same path rules + template name
  passes `validate_template_name` (no `/`, no `\`, no `..`, restricted
  charset)
- `codesys.project.save_as`: `new_path` absolute + `.project` ext +
  parent dir
- `codesys.project.save_archive`: `path` absolute + `.projectarchive`
  ext + parent dir
- `codesys.pou.create` / `create_dut` / `create_gvl` / `create_folder` /
  `create_method` / `create_property`: `parent` path rejects `..` /
  `.` segments and null bytes (when supplied; the field is optional)
- `codesys.pou.set_text` / `get_text` / `delete` / `rename` / `find`:
  `target` path rejects `..` / `.` segments, null bytes, empty strings
  even though the field is required by JSON schema (defense in depth)

Empty strings now reach the validator (previously the wrapper treated
them as "not supplied" and let them through). `target=""` no longer
silently produces a "found nothing" error on the watcher side.
It fails fast on the host.

### Tests

- **`tests/test_handler_validation.py`** (14 new tests): drives the
  real handler functions through a stub `ToolContext` whose `IpcClient`
  raises if called. If validation works, IPC is never reached. If a
  handler regresses, the test fails with an "IPC should not have
  been called" message.
- Total 107 tests passing in ~3.4s.

### CI

- **`.github/workflows/test.yml`**: runs the host-side pytest suite
  against Python 3.11 / 3.12 / 3.13 on push/PR. Also AST-parses every
  file under `scripts/` so obvious syntax mistakes in watcher code get
  caught even though it runs on IronPython 2.7.

### Structured watcher logging

Every `log_info` / `log_warn` / `log_error` now writes one JSON line to
`<workdir>/log/watcher.log` in addition to the IDE Messages window:

```json
{"ts": 1778626574.12, "level": "info", "pid": 11272, "msg": "watcher starting; workdir=...", "extra": null}
{"ts": 1778626604.91, "level": "info", "pid": 11272, "msg": "op build.build ok in 1689ms",
 "extra": {"op": "build.build", "id": "abc...", "elapsed_ms": 1689, "status": "ok"}}
```

- Log rotates at ~5MB by simple `watcher.log` → `watcher.log.1` rename.
- Each dispatched op emits one entry with `op`, `id`, `elapsed_ms`,
  `status`, for analysing slow or failing tools after the fact.
  Success entries are not written to the IDE Messages window (too
  chatty). They only go to the structured file.
- Failure entries go to both, so they're also visible in the IDE.
- Tail with `Get-Content $workdir\log\watcher.log -Wait | ConvertFrom-Json`
  if you want a live structured view in PowerShell.

---

## 0.2.0, Phase 6: tests, validation, health probe, library tools

This phase adds tests, a license, validation, a health probe and four
library-management tools.

### New tools (4)

- **`codesys.library.list_installed`**: enumerate libraries in the
  system-wide repositories (`librarymanager.get_all_libraries`).
  Supports `pattern` filter and `limit`.
- **`codesys.library.list_project`**: list references on the current
  project. Walks the tree to find the Library Manager object by its
  stable type GUID (`adb5cb65-8e1d-4a00-b70a-375ea27582f3`) so it works
  regardless of localization.
- **`codesys.library.add`**: add a library reference, with safety check
  against the system repos (override with `allow_unresolved=true`).
  Tries multiple SP-version-tolerant call shapes.
- **`codesys.library.remove`**: remove a reference by name. Looks up
  the ref then tries `ref.remove()` / `lm.remove_reference(ref)` /
  `lm.remove(ref)` in order.

### New tool (1)

- **`codesys.health`**: host+watcher liveness snapshot. Host side
  reports CODESYS PID, watcher.ready file age, command/result queue
  depth. Watcher side reports uptime, primary project, open project
  count, current build message count, and the count of CODESYS-injected
  globals visible to helpers (sanity for the `register_injected`
  bridge). Watcher view returns `status: "unreachable"` if the IPC is
  wedged. Use it as the first diagnostic call.

### Validation

- **`mcptoolkit_for_codesys/_validation.py`**: host-side input validators:
  `validate_project_path`, `validate_object_path`,
  `validate_template_name`, `validate_workdir`. Raise `ValidationError`
  with messages that name the problem. Not yet plumbed into tool handlers (next
  phase) but the helpers + 23 tests are in place.

### Tests

- **`tests/`**: pytest suite, 93 tests covering:
  - Pydantic schemas (`Command` / `Result` round-trip, error shapes,
    watcher-emitted dict parsing).
  - `WatcherManager._parse_installations` against synthetic APInstaller
    JSON, including the Phase 2 patch-parsing fix (was always 0 before
    we started reading `Setup.Version.Patch`).
  - Full tool registry: no duplicate names, every tool has a valid JSON
    schema with `additionalProperties: false`, every `required` field
    is in `properties`, every handler is callable with `(ctx, args)`.
    Parametrized presence check for 29 known tool names.
  - End-to-end IPC against a Python "fake watcher" thread: roundtrip,
    timeout, result-file cleanup, error shape parsing, concurrent calls
    don't cross responses.
  - Validation helpers: 23 cases across project-path, object-path,
    template-name, workdir.
- `pyproject.toml` adds `[project.optional-dependencies] dev = [pytest,
  pytest-asyncio]`. Install with `pip install -e .[dev]`, run with
  `pytest`.

### Other

- **LICENSE** added (MIT). Was placeholder in README.
- **`pyproject.toml`** bumped to 0.2.0 and adds the license field.

---

## 0.2.0, Phase 1 + Phase 2 + Phase 3 + Phase 4 + Phase 5

### Phase 5: build pipeline root cause and fix

The "build no-op after first call" was a misdiagnosis. Builds were
running correctly on every call, but the messages they emit were not
captured. Found during a deeper probe round (`MCPTOOLKIT_DEV=1` +
`_eval`) of the message-service API.

What happens:

- `system.get_message_categories()` returns `System.Guid` instances, not
  category objects with `.get_messages()` methods. Calling
  `cat.get_messages()` on a Guid throws `'Guid' object has no
  attribute 'get_messages'`, which the previous `_drain_messages`
  silently swallowed in a try/except. So every build returned
  empty messages and hid the compiler output.
- The correct API is `system.get_message_objects(category_guid)` or
  `system.get_messages(category_guid)`. Both take a Guid.
- The Build category GUID on SP22 is
  `97f48d64-a2a3-4856-b640-75c046e37ea9`. Categories the watcher needs
  to know about, with their descriptions (discovered at runtime):
    - `97f48d64-…` Build
    - `194b48a9-…` Script Messages
    - `d4129827-…` Model Context Protocol Server (our own [mcp] log)
    - `56a60174-…` Library Manager
    - `40f0865b-…` Devices
    - `936e1a33-…` Application Composer
    - `220493a1-…` Additional code checks

Fix:

- **`_drain_messages` now queries `system.get_message_objects(build_guid)`.**
  Returns the full message list including compile errors, warnings,
  status/section markers, and the "Compile complete -- N errors, M
  warnings" trailer.
- **`_clear_build_messages` clears only the Build category** (was
  `Guid.Empty` which would have wiped the Library / Devices / MCP-log
  categories too).
- **`_classify_severity` recognizes `Severity.Text`**: used for build-
  log section headers like `"------ Build started: ... -------"` and
  `"Typify code..."`. These are mapped to severity `"status"` so they
  don't inflate the info-message counts. Also handles
  `SuppressedInformation` / `SuppressedWarning`.
- **`_summarize_message` reads `position_text`** for the structured
  position field (e.g., `"Line 1, Column 1 (Impl)"`).

End-to-end verification on a Standard.project with broken ST in
`PLC_PRG`:

- `build.build` returns `{errors: 31, warnings: 1}` with 35 structured
  messages including:
    - `"Unexpected token '@' found"` at `Line 1, Column 1 (Impl)` in
      `PLC_PRG` (one for each `@` in the broken impl)
    - `"';' expected instead of 'INVALID'"`
    - `"The code 'INVALID;' has no effect. Is this the intent?"` (the
      warning)
    - `"Compile complete -- 31 errors, 1 warnings"` (status trailer)
- After fixing the ST: `build.build` drops to `{errors: 16, warnings: 0}`.
  The 15 parse errors are gone and only the device-not-installed cascade
  remains.

The 16 leftover errors come from the environment, not from a server bug. The
Standard.project template instantiates a `PLCWinNT` device, and this
machine doesn't have the `CODESYS Control Win V3` device package
installed. CODESYS reports `"Device not installed to the system. No
code generation possible."` plus a cascade of `"Unknown type:
'IoConfigTaskMap'"` / `"Unknown type: 'IoConfigConnector'"` etc. End
users will see these errors only on environments where the matching
device package is missing. Install the relevant device package via
APInstaller to make them go away.

`codesys.build.force_recompile` (added in Phase 4) is now mostly
redundant, because `build.build` works correctly on every call. The
tool stays for cases where the in-memory state is suspect (it forces a
fresh CODESYS session), but it shouldn't be needed in normal use.

### Other Phase 5 changes

- **Dev-ops gate** also accepts a `<workdir>/dev.flag` sentinel file
  (in addition to the `MCPTOOLKIT_DEV=1` env var). Either mechanism
  enables `_introspect` and `_eval`. Useful when you can't restart
  Claude Desktop to set an env var: run `touch <workdir>/dev.flag`.

---

## 0.2.0, Phase 1 + Phase 2 + Phase 3 + Phase 4

### Phase 3 additions

**New tools (4, total now 41 registered ops):**

- **`codesys.pou.create_folder`**: create a folder under a parent or at
  the project root. Use to organize POUs/DUTs/GVLs into a tree. Uses
  positional `create_folder(name)` to dodge phobicdotno's `name=`-kwarg
  bug.
- **`codesys.pou.create_method`**: create a method on a Function Block
  parent. Pass `return_type` (e.g. `"BOOL"`) or omit for a void method.
  Optionally sets declaration + implementation in the same call.
- **`codesys.pou.create_property`**: create a property on a Function
  Block parent. Returns the property container; the Get/Set accessors are
  auto-created as children (set their bodies via `pou.set_text` with
  paths like `FB_Counter/Current/Get`).

**`pou.find_object` disambiguation.** A Standard.project has two
`PLC_PRG` entries (the POU object + the MainTask task-reference). The
helper now filters those candidates by type GUID (task-reference =
`413e2a7d-adb1-4d2c-be29-6ae6e4fab820`) and falls back to "objects that
expose `textual_declaration`" when needed. `pou.set_text target="PLC_PRG"`
now works without forcing a full path.

**Path resolution.** `_find_by_path` now resolves the first path
component via recursive search (`proj.find`), then walks subsequent
components as direct children. Three usable syntaxes:

- `"PLC_PRG"`: bare name, recursive lookup (preferred for short paths).
- `"FB_Counter/Current/Get"`: first component anywhere in tree, rest
  relative to that match. Lets you reference deeply-nested objects
  without spelling out the device/PlcLogic/Application chain.
- `"/POUs/FB_Counter"`: leading `/` forces root-relative semantics
  (direct children of project root only). Use this when the first
  component has multiple matches in the tree and you specifically want
  one at the top.

**Lean ping.** The diagnostic `injected_globals` + `enum_members` fields
(~10KB per response) now only emit when the caller passes
`verbose=true`. Default response is small enough for an LLM to reread
each call without bloating context.

**`codesys.build.force_recompile`.** A host-side workaround for the SP22
build-no-op-after-first-call limitation. Saves the current project,
kills CODESYS, respawns it, reopens the project, and runs the build.
The first build of a fresh CODESYS session is real, so this
gives a working recompile at the cost of ~30 to 60 s wall-clock. Not for
interactive editing; for CI-style verification after a batch of source
edits. Implemented host-side using the existing `manager.stop()`
and `ensure_started()` machinery, with no new watcher op.

**`pou.create_folder` summary fix.** `parent.create_folder(name)` on SP22
returns None (void method), not the folder ScriptObject. The handler now
re-queries the parent's children to find the freshly created folder so
the response payload has the correct name/guid/type instead of empty
strings.

**Dev ops gating.** `_introspect` and `_eval` (the diagnostic ops used
heavily during Phase 1 to 3) now register only when `MCPTOOLKIT_DEV=1` is
set in the environment. Default registry is 39 production ops; with
dev=1 it's 41. `_eval` can evaluate arbitrary
IronPython in the watcher's namespace. That is fine for local development
on your own machine, but it should not be exposed by default in a
deployed setting.

### Phase 3 deferred to Phase 4

- **`build.build` no-op investigation.** Confirmed: first build per
  CODESYS session takes ~1.3s (real compile, fresh project), subsequent
  builds return in 17 to 60 ms with no errors or messages even when
  `pou.set_text` writes broken ST. `app.build`/`rebuild`/`generate_code`/
  `clean`+`build`/`system.commands['Build'].execute()` all no-op the
  same way. `app.get_signature_crc()` reports "No compile context found
  for application PLCWinNT.Plc Logic.Application" on the non-fresh path.
  `proj.dirty` does flip to True after `pou.set_text` (so the dirty mark
  works) but builds skip anyway. Close+reopen the project mid-session
  produced 234ms, which is neither a full no-op nor a full compile, so
  something is happening, but not error generation. Likely needs a different API
  entry point that explicitly establishes the compile context, or the
  build is async-queued onto a UI dispatcher that requires a message-
  loop pump we can't issue from inside the watcher's UI-thread script.
- **`OnlineChangeOption` mapping in `online_h.py`**: still misaligned
  for online tools. Defer with online (needs PLC).
- **`codesys_version` cosmetic**: still reports `"0.0"`.
- **`pou.create_folder` summary** returns `{name: "<unnamed>", guid: ""}`
  even though the folder is correctly created and visible in
  `project.tree`. Looks like the wrapper returned from `create_folder`
  is different from the wrapper returned by `proj.find`. Minor.

---

## 0.2.0, Phase 1 + Phase 2 (complete)

Worked end-to-end against a live CODESYS V3.5 SP22 Patch 1 install. The
inherited 0.1.0 scaffold parsed clean but had never been run; this version
turns it into a working server.

### Headline new capability

- **`codesys.project.create_standard`**: creates a project from CODESYS's
  built-in `Templates/Standard.project` (Device + Plc Logic + Application +
  MainTask + PLC_PRG). Replaces the previous empty-shell `project.create`
  as the right starting point for anything that needs to compile or run.
  Optional `template` argument lets you pick `Empty` or any other template
  that ships with the install.

### Architecture fixes (host)

- **Lazy CODESYS spawn.** `_serve()` no longer awaits `manager.start()`
  during `initialize`. The first MCP `initialize` request has a 60s client
  timeout; CODESYS takes 30 to 90 s to load, so init was always timing out.
  Spawn now runs lazily inside `call_tool` via a new
  `WatcherManager.ensure_started()` (async-locked, idempotent).
  `mcptoolkit_for_codesys/server.py`, `mcptoolkit_for_codesys/watcher_manager.py`,
  `mcptoolkit_for_codesys/tools/__init__.py`.
- **Script staging.** `WatcherManager._stage_scripts()` copies the
  `scripts/` tree to `<workdir>/_scripts/` before each spawn. CODESYS
  scripting is flaky reading `--runscript` from a UNC path; the local
  staged copy avoids it.
- **Install discovery: patch field.** `_parse_installations` now reads the
  patch number from `Setup.Version.Patch` in the APInstaller JSON. The
  previous code parsed it from the 4th segment of `ProductId.Generation`
  ("3.5.22.0"), which is always 0 regardless of installed patch.

### Architecture fixes (watcher)

- **`register_injected(globals())` bridge**: the biggest bug. CODESYS
  injects scripting globals (`projects`, `system`, `online`,
  `device_repository`, `librarymanager`, all the enums) into the runscript
  module's globals, not into `__builtin__`. Imported helper modules
  couldn't see them, so every handler going through `_codesys_helpers._g`
  failed with "CODESYS global 'X' not found". `watcher.py` now calls
  `_codesys_helpers.register_injected(globals())` at startup so the bridge
  works. `scripts/watcher.py`, `scripts/_codesys_helpers.py`.
- **`_coerce_for_json` helper** in `_codesys_helpers.py`. Walks
  dict/list/tuple trees coercing IronPython 2.7 `long`, `System.Int64`,
  and other CLR/COM values into json-serializable Python. Applied to every
  result before `json.dumps` in the watcher's `_process_one`. Preempts
  phobicdotno's known `compile_messages` long-serialization bug.
- **`_introspect` op**: diagnostic only. Returns `dir()` and type info for
  a list of named globals. Used during the smoke test to discover the
  actual API surface SP22 exposes (vs. what the 0.1.0 code assumed).
  Callable via direct file IPC (not via MCP) to avoid Claude Desktop
  registration churn during development.
- **`_eval` op**: diagnostic only. Evaluates a Python expression or runs
  a script inside the watcher's namespace with all injected globals
  available. The most useful tool for working out the Script API
  during development.

### Enum drift fixes (watcher)

Verified at runtime via the diagnostic ping's `enum_members` field.

- `pou_type_from_string`: `PouType.program` → `PouType.Program` (and
  `.FunctionBlock`, `.Function`). SP22 uses PascalCase.
- `dut_type` mapping in `pou_h.py`: same PascalCase fix
  (`Structure`/`Enumeration`/`EnumerationWithTextList`/`Union`/`Alias`);
  added the `EnumerationWithTextList` variant.
- `language_from_string`: enum name `ScriptImplementationLanguage` →
  `ImplementationLanguages` (members `st`/`ladder`/`fbd`/... are
  lowercase and unchanged; only the enum class name was wrong).
- `online.reset` mapping: `warm`/`cold`/`origin` →
  `Warm`/`Cold`/`Original`. Friendly string `"origin"` still accepted as
  an alias for `Original`.

### Build pipeline fixes

- **`_find_application`** rewritten. The previous version walked
  `proj.get_children` looking for `"application"` substring in `ch.type`,
  but `type` returns a GUID string, not a name. Also, the walked
  ScriptObject doesn't have the build extension methods on it (only the
  generic IScriptObject interface). The fix uses `proj.active_application`,
  which returns the same application but with the build extensions
  resolvable via dynamic dispatch. For multi-application projects,
  `proj.set_active_application(target)` then return `active_application`.
- **Message service drift.** `_drain_messages` was calling
  `system.get_message_service().get_message_categories()`, but
  `system.get_message_service()` doesn't exist on SP22. The message
  accessors are direct methods on `system`: `get_message_objects()`,
  `get_messages()`, `get_message_categories()`, `clear_messages()`.
  The handler now uses `get_message_objects()` (structured) with a
  category-walk fallback and a string-list last-resort fallback.
- **Structured message parsing.** `_summarize_message` extracts
  `text`/`severity`/`prefix`/`position_text`/`number`/`source` from the
  `IScriptMessage` objects SP22 returns. Severity is classified against
  the injected `Severity` enum (`Information`/`Warning`/`Error`/
  `FatalError`).
- **Clean before build.** Each `build.build`/`rebuild`/`generate_code`
  calls `system.clear_messages(System.Guid.Empty)` first, so the drained
  messages reflect only the last operation.

### Known limitations (deferred to Phase 3)

- **`build.build` is a no-op after the first compile per CODESYS session.**
  Real first build takes ~1.5s; subsequent calls return immediately with
  no errors and no messages, even after `pou.set_text` injects broken ST
  that should fail compilation. Investigated mechanisms: `app.build()`
  returns None, `app.rebuild()` same, `app.clean()` + `app.build()` same,
  `system.commands['Build'].execute()` same, `app.generate_code()` same.
  The clue: probing `app.get_signature_crc()` directly returns
  *"No compile context found for application PLCWinNT.Plc Logic.Application"*,
  so the compile context isn't being established. Likely root cause is one
  of: (a) the application needs to be opened via a different API path that
  initializes the compile context, (b) builds are queued onto a UI thread
  dispatcher that requires a `process_messageloop()` pump after, but
  pumping from inside the watcher's UI-thread runscript deadlocks. Need a
  fresh look in Phase 3.
- **`pou.find_object` ambiguity.** A Standard.project contains two
  `PLC_PRG` entries (the POU under Application and a task-reference under
  MainTask). `pou.set_text target="PLC_PRG"` fails ambiguous; you have to
  use the full path `PLCWinNT/Plc Logic/Application/PLC_PRG`. Want a
  type-aware disambiguator that prefers POU objects when both POU and
  task-reference share a name.
- **`OnlineChangeOption` mapping in `online_h.py` is misaligned.** The
  handler expected members like `login_on_download_no_change_no_oc` but
  the real enum is `Force`/`Keep`/`Never`/`Try`, a different
  shape (login modes vs. online-change behavior). Won't matter until
  online tools are exercised against a PLC; defer.
- **Pou ring-1 gaps.** `pou.create_property`, `pou.create_method`,
  `pou.create_folder` still aren't implemented. `proj.create_folder`
  exists (verified) and works positional-args-only on SP22; the others
  need a probe round to find the right API.
- **`codesys_version` reports `"0.0"` instead of `"3.5.22.1"`.** The
  improved `_safe_codesys_version` finds *something* (probably a
  zero-initialized Version struct) but not the real version. Cosmetic.
- **Ping response is bloated** with `injected_globals` (~85 entries) and
  `enum_members` (~12 enums × ~30 names) diagnostics. Useful during
  development; should move behind an opt-in arg before 0.2.0 ships.

### Things that turned out NOT to be drift

The handoff brief flagged these as risks; verified at runtime they're fine
on SP22:

- `text_obj.replace(text)` on `textual_declaration` / `textual_implementation`
  is exactly the right method. No fallback needed.
- `Severity` enum has the expected `Information`/`Warning`/`Error` members
  (plus extras: `FatalError`, `SuppressedInformation`, `SuppressedWarning`,
  `Text`). The fallback `_Sev` class in `scripts/watcher.py` is never
  exercised, because `Severity` is always injected.
- `DutType`, `OnlineChangeOption`, `ResetOption` all exist as injected
  globals; only the member-name casing was wrong (now fixed for the first
  three; OnlineChangeOption is more involved, deferred).
- SP21 P5 supposedly removed `system.execute_on_primary_thread`, but SP22
  still has it listed on `system`. We don't use it (the threading model
  forbids it), but the absence-of-method assumption in the README is no
  longer accurate.

### How to pick up these changes

The Python MCP server reloads its modules when Claude Desktop spawns a
fresh server process. To pick up host-side changes (lazy spawn, patch
parsing fix, the `project.create_standard` tool registration):

1. Quit Claude Desktop fully (system tray → Quit).
2. Re-launch. The new MCP server process loads the updated code.
3. The new tool `codesys.project.create_standard` appears in the tool list.

Watcher-side changes are picked up automatically on the next CODESYS
spawn, because `_stage_scripts` re-copies the source on every `start()`.

The diagnostic `_eval` and `_introspect` ops registered in the watcher are
not exposed as MCP tools (they don't have host-side `ToolSpec`s). They
remain callable via direct file IPC (write a command JSON into
`<workdir>/commands/`). That is intentional: they are useful for
development but not for LLM clients.

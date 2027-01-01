# Operator screens from a description

This page explains the HMI tools: how I describe a screen as data, how the
server builds it in CODESYS, how it is checked, and what stays in your hands.

The pages that come out are ordinary CODESYS visualizations with named
elements. You can open them in the editor and change them like any page you
drew yourself.

Building and reading a visualization needs CODESYS V3.5 SP22. On SP20
Patch 1 and SP19 Patch 7 the tools answer that this CODESYS has no scripting
interface for visualizations. The parts that do not touch CODESYS work
everywhere: the check of a description, the symbols, the templates and a dry
run.

No passwords are handled. The visualization tools can add user groups and
set the access of an element for a group. The build does not apply `access`
of a widget yet. Users and passwords are set in CODESYS.

## The tools

| Tool | What it does | Changes the project |
|---|---|---|
| `codesys.hmi.scaffold` | Proposes pages from the variables your project declares. | no |
| `codesys.hmi.template` | Gives a page template as a description for your panel. | no |
| `codesys.hmi.check` | Checks a description or a visualization against ISA-101 practice. | no |
| `codesys.hmi.build` | Builds the pages, compiles, reads them back and compares. | yes |
| `codesys.hmi.adopt` | Reads a page drawn by hand into a description. | no |
| `codesys.hmi.symbols` | The symbol set: list, ports, pictures, a contact sheet. | no, but `path` writes a file. During a pause the whole tool is held |
| `codesys.visu.page` / `codesys.visu.set_page` | Read and set page size, usage, background and interface. | `set_page` does |
| `codesys.visu.screenshot` | A picture of a page, drawn by CODESYS. | no, it writes the PNG |

## From nothing to a built screen

1. Have a project that compiles. On a new standard project run
   `codesys.device.update` first.
2. Get a description. `codesys.hmi.scaffold` reads your programs and
   variable lists and proposes pages, with every guess and its reason.
   `codesys.hmi.template` gives pages for a demo plant when you want to see
   one first. Its answer carries the demo program in `demo_program` (for
   `process`: `code`). Create it with `codesys.pou.create` and call it from
   a task before you build, or the variables are not found.
3. Change the description until it says what you want.
4. Run `codesys.hmi.check` with `screen`. It needs no CODESYS.
5. Run `codesys.hmi.build` with `dry_run: true`. It returns the plan and
   changes nothing. A dry run does not ask CODESYS: variables and types are
   not looked up, and conflicts with what is in the project are not found.
   The real build does both before it changes anything.
6. Save the project, log out, and run `codesys.hmi.build`. Give `render_dir`
   to get a PNG of every page. An error of the design check stops the build
   before anything is changed. See [The design check](#the-design-check).
7. Save the project again, so the project and the record of the build agree.
8. Look at the pictures.

## A screen description

A description holds the panel, the palette, the machine, the pages and the
alarms. A page is a grid. Each widget has an `id`, a `type` and a place
`at: [column, row, columns, rows]`, counted from 1.

This example is cut down from what `codesys.hmi.template` returns for
`template: "overview"` and `panel: "800x480"`. It passes the schema and the
check as it stands.

```json
{
  "name": "TankStation",
  "title": "Tank station",
  "panel": "800x480",
  "start": "Overview",
  "machine": {
    "states": [
      {"on": "PLC_PRG.xFaulted", "text": "Fault"},
      {"on": "PLC_PRG.xRunning", "text": "Running"}
    ],
    "idle": "Stopped",
    "start": "PLC_PRG.xStart",
    "stop": "PLC_PRG.xStop",
    "reset": "PLC_PRG.xReset"
  },
  "pages": [
    {
      "name": "Overview",
      "title": "Overview",
      "nav": "Home",
      "level": 1,
      "grid": [10, 4],
      "widgets": [
        {
          "id": "line",
          "type": "line",
          "title": "Product path",
          "at": [1, 1, 10, 2],
          "stations": [
            {
              "name": "Tank",
              "symbol": "tank_vertical",
              "tag": "T-100",
              "value": {
                "var": "PLC_PRG.rLevel", "label": "Level", "unit": "%",
                "decimals": 1, "min": 0, "max": 100,
                "lo": 20, "hi": 80, "lolo": 10, "hihi": 90
              }
            },
            {
              "name": "Pump 1",
              "symbol": "pump_centrifugal",
              "on": "PLC_PRG.xPump1Run",
              "fault": "PLC_PRG.xPump1Fault"
            }
          ]
        },
        {
          "id": "ai1",
          "type": "analog",
          "at": [1, 3, 3, 2],
          "value": {
            "var": "PLC_PRG.rLevel", "label": "Level", "unit": "%",
            "decimals": 1, "min": 0, "max": 100,
            "lo": 20, "hi": 80, "lolo": 10, "hihi": 90
          }
        }
      ]
    }
  ],
  "alarms": [
    {
      "id": 1, "tag": "T-100", "text": "T-100 level very high",
      "priority": 1, "var": "PLC_PRG.rLevel", "kind": "upper",
      "limit": 90, "min_pending_time": "T#1S"
    },
    {
      "id": 4, "tag": "P-101", "text": "P-101 motor fault",
      "priority": 2, "var": "PLC_PRG.xPump1Fault"
    }
  ]
}
```

What the keys mean:

- `panel`: a name from the panel table, or `{"width": .., "height": ..}`.
  Without it the panel is 1280x720.
- `palette`: `isa101` when not given. See below.
- `machine`: the state texts in the top bar and the Start, Stop and Reset
  commands in the command bar. `mode` adds a mode selector. `confirm` lists
  which of start, stop, reset and mode ask first. Without `confirm`, Stop
  and the mode change ask first.
- `user: false` leaves the logged-in user out of the top bar.
- `pages`: each with `name`, `title`, a display `level` (1 overview, 2 unit,
  3 detail, 4 support), an optional `parent`, a `grid` of columns and rows,
  and `widgets`. A page can also carry plain `elements` in the form
  `codesys.visu.add_elements` takes.
- `nav` of a page is the short word on its navigation button, 16 characters
  at most. Without it the title is used. A word that does not fit on the
  button of the panel is refused, and the answer says how many characters
  fit.
- `in_navigation` of a page says whether it gets a navigation button.
  Without it, pages of level 1 and 2 get one.
- `frame` of a page turns parts of the frame off: `title`, `banner`,
  `navigation` and `commands`, each `true` or `false`.
- `alarms`: `text`, `priority` 1 to 4 and `var` are required. `kind` is
  digital, upper, lower or change. A limit alarm takes `limit` and should
  have a `hysteresis` or a `min_pending_time`.
- Give every alarm an `id`. Without one it is numbered by its place in the
  list, and a later build knows its alarms by their id. An alarm that moved
  in the list is then taken for another one.
- `group` of an alarm puts it in another alarm group than `HMI`. `page`
  names the page whose navigation button carries its mark.
- A variable is its full path as text, or an object with `var` and what is
  known about the value: `label`, `unit`, `decimals`, `min`, `max`, `lo`,
  `hi`, `lolo`, `hihi`, `quality`.
- `waive`: rules set aside with a reason, for the screen or for one page.

The full contract is `SCHEMA` in `mcptoolkit_for_codesys/hmi/screen.py`. A
key the schema does not have is refused with its place and what is accepted.

Some names are taken:

- A widget `id` cannot be `frame` or `dlg`, and it cannot hold `__`.
- A page cannot be named `Dlg_Confirm` when a command asks first, or `Menu`
  when the navigation needs a menu page.
- A faceplate by type whose commands ask first gets a dialog of its own,
  `<page>_Confirm`. No page of yours can have that name.

### Widgets

| Type | What it shows |
|---|---|
| `value` | A number with label and unit. With `quality` it shows when the value is bad. |
| `analog` | A moving pointer on a bar with the normal band and the limits. Optional `setpoint`. |
| `status` | A list of on and off states as words. |
| `interlocks` | The conditions that hold a command back. `summary` adds a line that says whether it is blocked. |
| `buttons` | Commands: tap, toggle, set or reset a variable, open a page, log in or out. `confirm` asks first. |
| `switch` | One BOOL the operator turns on and off. |
| `mode` | Two to four options written to one variable. |
| `setpoint` | A value the operator enters on the CODESYS keypad, inside `min` and `max`. |
| `trend` | Up to six values over time. The build adds the trend recording. |
| `alarms` | The alarm list. `history: true` shows the alarms that were. |
| `text` | A line of text. |
| `frame` | Another visualization shown inside the page. |
| `line` | Two to twelve stations in a row, each with a symbol, a state and an optional value. |
| `process` | A process diagram. See below. |

Every widget may have a `title`. `consequential: true` on a command of a
`buttons` widget says that it stops, bypasses or cannot be undone. The check
then asks for `confirm` (rule A5), whatever the label says.

A widget also takes `access`, such as `{"min": "Operator"}`, with `below`
as `see` or `hide`. The build does not apply it yet. A note says so.
The user groups belong to the user management of the project, which is set
up in CODESYS. Set the access of the elements there, or with
`codesys.visu.set_properties` and `access` once the groups exist.

### What the build adds by itself

- A frame on every page: top bar with title, machine state, clock and user,
  the alarm banner, the navigation with Home, Up and Back, and the command
  bar.
- A page `Menu` when the navigation of the panel cannot hold every page.
- A dialog `Dlg_Confirm` for commands that ask first. The example above
  gets one, because Stop asks first when `confirm` is not given.
- A helper program `PRG_HMI` and one call of it in a task. It only reads
  the plant. It is written again on every build, so change the description
  and not that program. `helper` gives it another name, `task` names the
  task when the application has several.
- An image pool `IP_HMI` with the symbol pictures.
- The alarms, in the alarm group `HMI` or the `group` an alarm names, and
  the trend recordings.
- The start page.

Every element is named `<widget id>__<part>`, for example `ai1__pointer`.
Frame elements start with `frame__`.

## Panels and palettes

The panel table has ten sizes, each upright and on its side:

| Landscape | Portrait |
|---|---|
| 480x272 | 272x480 |
| 800x480 | 480x800 |
| 800x600 | 600x800 |
| 1024x600 | 600x1024 |
| 1024x768 | 768x1024 |
| 1280x720 | 720x1280 |
| 1280x800 | 800x1280 |
| 1366x768 | 768x1366 |
| 1920x1080 | 1080x1920 |
| 1920x1200 | 1200x1920 |

Any other size can be given as `{"width": .., "height": ..}`, from 320x240
up to 8192x8192.

Sizes are designed for 1280x720 and scaled by the panel. The factor stays
between 0.75 and 2. Two floors hold on every panel: a touch target is 48 px
or more, and text is 14 px or more. Font sizes are pixels. Landscape panels
get a navigation rail at the side. Portrait panels and 480x272 get a bar at
the bottom. A small panel has room for less: a template names what it left
out in `left_out`.

Palettes:

| Name | What it is |
|---|---|
| `isa101` | Light grey background, dark text. The default. |
| `isa101_dark` | Dark background, light text. |
| `isa101_contrast` | Black background, white text, for poor light. |
| `{"brand": {"accent": "#RRGGBB"}}` | One of the above with your colour for selection. `base` names which one. |

A brand accent is refused when it reads as an alarm colour or as green, or
when it lacks contrast. The answer says what to pick instead.

Equipment is grey. A state is shown by brightness and a word, never by green
or red. Each of the four alarm priorities has its own colour, its own shape
and its number:

| Priority | Name | Shape | Colour in `isa101` |
|---|---|---|---|
| 1 | Critical | square | red `#D32F2F` |
| 2 | High | triangle | orange `#F57C00` |
| 3 | Medium | inverted triangle | yellow `#FBC02D` |
| 4 | Low | diamond | magenta `#7B1FA2` |

`codesys.hmi.check` with `list: "panels"` or `list: "palettes"` returns the
tables with every value.

## The symbol set

`codesys.hmi.symbols` holds 56 symbols. I drew every one of them for this
project, as plain shapes in a box of 100 units, after the public conventions
of ISA-5.1 and common P&ID practice. None is taken from a symbol library.

| Group | Symbols |
|---|---|
| `rotating` | pump_centrifugal, pump_positive_displacement, fan, compressor, motor, agitator, conveyor_belt, conveyor_screw, rotary_feeder |
| `valves` | valve, valve_three_way, valve_control, valve_ball, valve_butterfly, valve_check, valve_relief, valve_solenoid, valve_hand, actuator_pneumatic, actuator_electric, actuator_manual |
| `vessels` | tank_vertical, tank_horizontal, tank_open, silo, reactor_jacketed, pressure_vessel, column |
| `heat` | heat_exchanger_shell_tube, heat_exchanger_plate, heater_electric, cooler, burner |
| `separation` | filter, strainer, cyclone, centrifuge |
| `lines` | pipe, signal_line, electrical_line, flow_arrow, tee, off_page_connector, line_break |
| `instruments` | instrument_field, instrument_panel, instrument_shared |
| `discrete` | cylinder, gripper, sensor_proximity, light_barrier, stack_light |
| `electrical` | breaker, contactor, drive_vfd, transformer |

Actions:

- `list`: names, kind and states. `group` filters.
- `ports`: where pipes connect, for a symbol at `x`, `y` with `size` and
  `rotation` (quarter turns clockwise).
- `svg`: one symbol as a picture for an image pool, with `state`, `tag`,
  `show_state`, `manual` and an `alarm` badge of priority 1 to 4.
- `elements`: a symbol without curves as native elements for
  `codesys.visu.add_elements`, with a `state_variable`.
- `sheet`: all symbols on one page.
- `check_svg`: is an SVG of your own safe to use as a picture. It is held
  against an allow-list of shapes. A script, a link or an entity is refused
  with the reasons. The SVG is never cleaned and passed on. With `name` the
  answer also carries the SVG drawn in the colours of the palette.

An accepted SVG is not added to the symbol set. A `line` or `process`
widget takes only the 56 symbols. Put your SVG into an image pool with
`codesys.imagepool.set_image` and show it with an Image element, in the
plain `elements` of a page.

`path` writes the result of `svg` or `sheet` to a file. It must end in
`.svg` or `.png`. One symbol is written as `.svg` only. The sheet as PNG
needs Edge, Chrome or Chromium on the machine. `MCPTOOLKIT_BROWSER` names the
program when it is not found. Without a browser the SVG is written beside
the name you gave, and the answer says so. If a file of that name is there
already it is left alone, and the SVG comes back in `svg`.

During a pause the whole tool is held, also `list`, `ports` and
`check_svg`, because it can write a file.

## The design check

`codesys.hmi.check` takes `screen`, a description that is not built yet, or
`visu`, the name of a visualization in the project. The second also works on
a page drawn by hand. It changes nothing.

With `visu` the check looks the variables up in the project, for at most 40
objects. A note says when more are named. With `greyscale: true` it adds the
sketch of the page in grey as `greyscale_svg`. `greyscale` does nothing with
`screen`.

`codesys.hmi.build` runs the same check, on the description and then on the
planned elements. An error stops the build before anything is sent to
CODESYS (kind `DesignCheckFailed`). Warnings are listed in `warnings` and do
not stop it. A waiver with a reason is the way to build with a rule set
aside.

The answer has a `score` out of 100 and `findings`. Each finding has a `rule`
id that does not change, a `severity` (error, warning, info), the element or
widget, a `message` and a `fix`. The score is 100 less 10 for an error, 3 for
a warning and 1 for an info.

There are 52 rules:

| Ids | Area | Examples |
|---|---|---|
| S1, W1 | description | The description fits its schema. A waiver names a rule and gives a reason. |
| C1 to C7 | colour | No green fill for a state. Alarm colours for alarms only. At most six fill colours. No gradient or 3D look. |
| L1 to L6 | legibility | Text of 14 px or more. Contrast of 4.5 to 1. A value has a unit. Text fits its element. |
| T1 to T7 | touch and layout | Targets of 48 px, 8 px apart. Edges line up. No overlap by accident. On the grid, inside the canvas. Not too much on one page. |
| N1 to N5 | navigation | Every page can be reached and has a way back, at most three steps from the start. Same frame everywhere. |
| A1 to A8 | alarms and commands | An alarm never by colour alone. A limit alarm has a hysteresis or a pending time. A command that stops or bypasses is confirmed. No emergency stop on a screen. |
| B1 to B4 | bindings | Every variable exists and its type fits. A written variable can be written. |
| P1 to P12 | process diagram | Equipment is connected. A vessel has a feed and an outlet. No pipe through equipment. |
| G1 | greyscale | Two states can be told apart without colour. |

`list: "rules"` returns the whole table.

`not_run` names the rules that could not look at the input, and why. A
description without plain elements has no pixels to measure, so the colour
and text rules run on the built page. A page read back from CODESYS does not
give what an input action does, so some command rules see less there.

### Waivers

A rule can be set aside with a reason:

```json
{"waive": [{"rule": "T7", "reason": "Commissioning page, engineers only.", "page": "Service"}]}
```

`page`, `widget` and `element` narrow a waiver. It can stand in the
description, for the screen or for one page, or in the call. Waived findings
are listed apart, so they stay visible. A waiver without a reason, or for a
rule that does not exist, is itself a finding (W1).

`codesys.visu.preview` still returns its design notes. Each note now carries
the rule id.

## Templates

`codesys.hmi.template` has ten templates:

| Template | Level | What it is |
|---|---|---|
| `overview` | 1 | The whole plant on one page: the stations, the key values, the alarms. |
| `unit` | 2 | One unit: equipment, values, setpoints and commands. |
| `detail` | 3 | One piece of equipment: state, commands, interlocks and a trend. |
| `alarms` | 2 | The active alarms, with acknowledgement. |
| `alarm_history` | 3 | The alarms that were. |
| `trends` | 2 | The key values over time. |
| `parameters` | 3 | Setpoints and parameters. |
| `service` | 4 | Mode, bypass and service commands. |
| `diagnostics` | 4 | Inputs and outputs, communication and task times. |
| `user` | 4 | Log in, log out and change the password. |

`template: "all"` gives the ten as one HMI with its navigation. Each
template is a function of the panel. Without `model` the pages show a demo
plant with a tank, two pumps and two valves. The answer then carries the
demo program in `demo_program`, with its name, declaration and
implementation. The pages compile only after you created that program and
called it from a task. `list: true` lists templates and panels.

`template: "process"` is a worked example of a process diagram and a
faceplate by type. The function block and the program it reads come in
`code`. It fits from 800x480 and 480x800 up.

The answer of a template has `screen`, `left_out`, `check` with the errors
and warnings of the design check, and a `note`.

`codesys.hmi.scaffold` does the same for your own project. It reads the
programs and global variable lists, guesses from names and types what each
variable is, and lays the templates out. The guesses are guesses. Read them
before you build.

Scaffold reads the first 40 programs and variable lists and says so when
there are more. Name the ones that matter with `objects`. When it finds no
variables it answers with kind `NothingToShow`. Its answer has `screen`,
`model`, `guesses`, `not_used`, `left_out`, `problems`, `check`, `read` and
`notes`.

The log in, log out and password buttons of the `user` page need user
management in the Visualization Manager. `codesys.visu.set_settings` with
`user_groups` adds the groups. Users and passwords are set in CODESYS.

## Process diagrams

A `process` widget has `items` and `pipes`.

- An item is a symbol with an `id` and a place `x`, `y` in diagram units.
  `span` is the size of the diagram in those units, `[100, 100]` when not
  given. `size`, `rotation`, `tag` and the state variables `on`, `fault`
  and `manual` are optional.
- An item can also be a `label` or a `value` in place of a symbol.
- `grid` is the step items snap to and pipes run on, 2 units when not
  given.
- A pipe runs `from` a port `to` a port, written `ITEM.port`, such as
  `P101.out` to `T100.top`. `codesys.hmi.symbols` with `action: "ports"`
  names the ports of a symbol.
- Pipes run at right angles and find their own way. The router takes a free
  way first, then the fewest bends, then the shortest way. When there is no
  free way it says what the pipe crosses.
- `via` gives points a pipe must pass. `path` gives the whole way. Use them
  only where the way matters.
- `signal: true` draws a dashed signal line. `flow` names a BOOL that shows
  flow. An arrow head is drawn where a pipe meets equipment.
- An item with `tap` is an instrument. The tap is a port or a point, drawn
  as a signal line.
- A vessel with `level` shows the level as a pointer on a bar with the
  normal band.
- An item with `page` opens that page. With a faceplate it also gives
  `instance`.
- Labels are placed where no pipe, no item and no other label is.

The rules P1 to P12 look at the diagram as it was routed. They name a pipe
that runs through equipment, an item without a feed and a pump without an
outlet.

## Faceplates and dialogs

A page with `usage: "dialog"` is a dialog. A dialog with `faceplate` is the
faceplate of a kind of equipment:

```json
{"name": "Pump", "title": "Pump", "usage": "dialog",
 "faceplate": {"type": "FB_Pump"}, "widgets": []}
```

- With `type`, one dialog serves every instance of that function block or
  structure. Its widgets name the equipment as `inst`, such as `inst.xRun`.
  `param` changes that name.
- Whatever opens the faceplate names the equipment with `instance`, such as
  `PLC_PRG.fbPump1`. An instance of another type is refused.
- Without `type`, one dialog is made for each instance, and a note says so.
- A `type` the project does not have is refused before anything is changed.
  Name the function block or the structure, or leave `type` out. A dry run
  does not look the type up.
- A command of a function block must be a `VAR_INPUT`. A page cannot write a
  plain `VAR` of an instance.
- A faceplate by type cannot hold an `alarms` or a `trend` widget.
- A command with `confirm` opens the confirmation dialog first. `question`
  is what it asks.

Below these tools, `codesys.visu.set_page` sets `usage` and the `interface`
of a page, and an `open_dialog` action or a Frame passes `parameters`. You
can build a dialog by hand the same way.

## Building again without losing hand edits

After a build you may move an element, change a colour or add something in
the CODESYS editor. The next build must not throw that away.

`codesys.hmi.build` writes a record beside the project file. The record of
`Plant.project` is `Plant.hmi.json`. It holds what each build made: the
pages, a hash of every element as CODESYS gave it back, the helper program
and the alarms. Keep this file with the project.

The record is written to disk at once. The built pages are only in the open
project until you save it. Save the project after a build, so the project
and the record agree.

At the next build each page is read and held against the record:

- Only the widgets whose description changed are made again. A widget that
  did not change is drawn again all the same when a rebuilt widget would
  cover it. The result names it in `drawn_again`. When every widget of a
  page changed and nothing on it is by hand, the page is made new.
- An element that is not in the record was added by hand. It is never
  removed, and it is reported in `hand_added`.
- An element whose hash differs was changed by hand. So was an element of a
  build that is no longer on the page. Its widget is a conflict.

`on_conflict` says what happens to a conflict:

| Value | What happens |
|---|---|
| `fail` | The default. The build stops before anything is changed and lists the elements. |
| `keep` | The widget stays as it is on the page, also where the description changed. It is listed in `not_rebuilt`. |
| `overwrite` | The widget is made again from the description. |

A page that no build recorded is yours. It is replaced only with
`overwrite`. The same holds for a program with the name of the helper
program that no build made, or that was changed by hand, and for an alarm in
the group `HMI` that no build wrote. The build stops, and `overwrite`
replaces them and says so.

Nothing is deleted by its name. When the description drops a page or an
alarm that an earlier build made, the result names it in `not_described` or
`alarms_not_described` and leaves it in the project.

The result says for each page what was done: made, updated, made again,
replaced whole or none.

A project that was never saved has no place for the record. The build says
so, and the next build then takes the pages for yours. Save the project
before you build.

Three things about the record stop a build before anything is changed:

- The record cannot be read (kind `RecordUnreadable`). Repair the file or
  move it away. The pages that are there then count as yours.
- The record was written for an application with another identity (also
  `RecordUnreadable`). This happens when a new project is saved over an old
  one of the same name, or when the record was copied. Move it away.
- The server may not write to the folder of the project (kind
  `FileAccessDenied`). Save the project to a folder of your own with
  `codesys.project.save_as`, then build.

## Adopting a page drawn by hand

`codesys.hmi.adopt` reads a visualization into a description. Every element
comes back at its place with its type, text, bindings, colours and font, as
the plain `elements` of one page.

- `not_represented` says, element by element, what could not be read: what
  an input action does, and the configuration of alarm tables, trends,
  meters and frames. CODESYS shows a script only that an action is there,
  not its contents. An interface of the page is listed here too, and so are
  elements that share one name.
- `suggestions` name elements that have the form of a widget. They are
  proposals. A widget sits on the grid in a card, so it would not stand
  where the element stands now.
- `check` holds the errors and warnings of the design check for the
  description, and `notes` say what a build would change.

It changes nothing.

The description does not build as it stands. To build the page back with
`codesys.hmi.build`:

1. The description turns the frame off, so the page keeps its own layout.
   The design check then gives N4 as an error, because the page has no
   alarm banner, and the build stops. Waive N4 on the page with a reason,
   or turn the frame on.
2. Put back what `not_represented` names: add the actions to the elements
   as `actions`, and the settings as `properties`. Without them the built
   page does less than the page you drew.
3. Pass `on_conflict: "overwrite"`. The page is yours, not a build's, so
   the build stops with kind `HandMade` without it.

What a build changes on an adopted page:

- A dialog is not built back as it is. A built dialog gets a box, a title
  and a Close button of its own, and the size the panel gives it.
- The page background becomes the background of the palette.
- A page without a fixed size gets the extent of its elements as its size.
- A description with one page makes that page the start page of the
  project. The result names the old one in `start_was`.

## Pictures

- `codesys.visu.screenshot` has CODESYS paint the page into a PNG. It needs
  no window, so it works headless, and nothing is cut off. `scale` goes
  from 0.1 to 4. A page without elements and without a fixed size has
  nothing to draw, and the tool says so.
- `codesys.hmi.build` with `render_dir` writes such a PNG for every page.
- The picture shows the design, not live values. Placeholders such as
  `%2.1f` appear as written, and an element with two states shows both on
  top of each other.
- `codesys.visu.preview` is a sketch as SVG made by the server. It is not
  how CODESYS draws the page.
- `codesys.hmi.check` with `visu` and `greyscale: true` adds the sketch in
  grey as `greyscale_svg`, to see whether the states still differ. It does
  nothing with `screen`.

## What is not compared after a build

The build reads every element back and compares it with the plan: place,
size, text, font, colours, variables, alignment and the kind of each action.
The alarms are read back too. A difference fails the build.

Three things CODESYS does not give a script, so they are not compared:

- what an input action does,
- the settings of a trend, an alarm table, an alarm banner, a meter and a
  slider, and which page a Frame shows with its parameters,
- the access of user groups.

When such an element is made again on a page that was there before, a change
made to it by hand cannot be seen and is gone. The result lists these
elements in `remade_without_comparing`: every trend, alarm table, alarm
banner, meter, slider and Frame, and every element with an action.

## When a build fails

A failed step takes the build back. The pages that were there before stand
again, and the result says in `left_in_place` what could not be undone.
These stay in the project after a build is taken back:

- alarm classes, the alarm group and the alarm configuration,
- new trend recordings,
- the objects CODESYS adds by itself with the first page,
- alarms that were there before, when their old definition could not be
  read back in full. They keep the new definition.

Compiler messages are led back to the widget they belong to.

Every refusal and every failure has a `kind`:

| Kind | What it means |
|---|---|
| `ValidationError` | The description or an argument does not fit. `problems` lists every place. Nothing was sent to CODESYS. |
| `DesignCheckFailed` | The design check found an error, on the description or on the planned elements. Nothing was changed. |
| `LayoutFailed` | The description cannot be laid out on this panel. Nothing was changed. |
| `VariablesNotResolved` | The project does not have a variable or a faceplate type, or a type does not fit (rules B3 and B4). Nothing was changed. |
| `NotAvailable` | This CODESYS has no scripting interface for visualizations, or the project could not be read. |
| `FileAccessDenied` | The server may not write the record beside the project. Nothing was changed. |
| `RecordUnreadable` | The record cannot be read, or it belongs to another application. Nothing was changed. |
| `HandMade` | The build would change something made by hand. `conflicts` lists it and `fix` says what to do. Nothing was changed. |
| `BuildFailed` | A step failed in CODESYS. The build was taken back. |
| `CompileFailed` | The project does not compile with the new pages. The build was taken back. |
| `CompileUnknown` | The compiler messages could not be read. The build was taken back. |
| `ReadBackDiffers` | The pages or the alarms CODESYS holds differ from the plan. The build was taken back. |
| `BuildInterrupted` | CODESYS stopped answering in the middle. The build was taken back as far as it could be. With `built: true` the pages were already kept: compile and look at the helper program. |
| `HelperNotTidy` | The pages are built, and the helper program could not be written back with the variables an older page reads. Delete that page or declare the variables. |

## Limits

- CODESYS V3.5 SP22 only. SP20 Patch 1 and SP19 Patch 7 refuse with one
  message. SP21 was not tried.
- The project must be logged out for a build.
- Trend axes keep the CODESYS defaults. `seconds` is not applied, and a
  note says so. Set the axes in the editor.
- `access` of a widget is not applied. A note says so.
- `codesys.hmi.adopt` cannot read what an input action does.
- The alarm marks in the banner and on the navigation follow the alarm
  conditions of the description, not the alarm manager. They go when the
  condition goes, acknowledged or not. They also come at once, without the
  pending time and the hysteresis of the alarm. The alarm list shows the
  alarm manager's state.
- The alarm list has no column for the priority, so every message starts
  with the number of its priority.
- A script cannot set the drawing order. A widget that is made again lies
  on top. Hand-added elements now under it are named in `now_under`. Bring
  them to the front in CODESYS.
- The record follows the application it was written for. A copy of the
  project made with save as does not take the record along. A new project
  saved over an old one of the same name finds the old record, and the
  build is refused until you move that record away.
- A dry run does not ask CODESYS. It does not look up variables or types
  and does not find conflicts with what is in the project.
- An SVG of your own is checked and drawn, not stored. A description takes
  only the 56 symbols.
- A `Menu` page from an earlier build stays in the project when a later
  build no longer needs it.
- The old start page is named in the result. Set it back with
  `codesys.visu.set_settings` if you want it.
- The check takes the common greens and reds for state colours. A light red
  such as `#E57373` is not taken for red.
- No rule compares the limit marks of an analog indicator with the alarm
  limits.
- A command that acts without confirmation is a warning (A5), not an error.
- A navigation word must fit beside the alarm mark of its button and, on a
  rail, beside the bar that marks the current page. A word that does not is
  refused with the number of characters that fit. Give the page a shorter
  `nav`.
- A simulated application with trend recordings stopped at start in
  several of my runs, in the CODESYS trend storage, with a dialog nobody
  answers. I did not find the cause.

## What I tested

I tested this on a sandbox system with CODESYS V3.5 SP22 Patch 1. The ten
templates were built on 1280x800, 800x480 and 480x800, compiled without
errors and read back equal to the plan. The process example was built on
800x480 and 1280x800 with one faceplate for two pumps. A hand edit and a
hand-added element went through fail, keep and overwrite. A page was adopted
and built back, with a waiver for N4, the action put back by hand and
`on_conflict: "overwrite"`. A build that does not compile was taken back. In
simulation a value, a state and an alarm were raised and cleared and seen
through the read path.

Headless I ran the picture and the visualization tools only. Everything
else ran with the CODESYS window.

On SP20 Patch 1 and SP19 Patch 7 I checked only that the tools refuse with
the message above, and that template, scaffold and a dry run answer. Nothing
is built there.

Not run: acknowledging an alarm inside the alarm manager, trend recording in
simulation, SP21, a real controller, TargetVisu and WebVisu.

Please check on your own setup before you rely on it.

## Credit

Several ideas and methods here follow
[`johannesPettersson80/codesys-mcp-toolkit`](https://github.com/johannesPettersson80/codesys-mcp-toolkit)
(MIT licence): painting a visualization to a bitmap, the `VisualProperty`
size, usage and background members, the radius members, access right
objects, user group creation, the user management action factory,
describing a page as a grid of cards, scaling a page from one reference
size to the panel, a generated helper program, card components and a line of
stations, right-angle pipe routing, plausibility checks for process
diagrams, and an allow-list check for a custom SVG. No code is copied. Every
symbol is drawn by this project and none is taken from a symbol library.

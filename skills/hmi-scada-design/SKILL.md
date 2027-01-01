---
name: hmi-scada-design
description: Design operator screens for HMI and SCADA that are readable at a glance and safe to operate, following high-performance HMI practice (ISA-101). Use before creating or changing a CODESYS visualization, an HMI screen, a SCADA display, a faceplate or an alarm display, and when reviewing one. Covers screen hierarchy, layout, colour palette, alarm priorities, text sizes, touch targets and the build steps with the codesys visu tools.
---

# Designing operator screens (HMI and SCADA)

Read this before you design or change a visualization. It is the practice
known as high-performance HMI, as described in ISA-101 and the books it grew
from. The aim is a screen an operator can read in two seconds and act on
without mistakes. A screen that looks impressive and one that is safe to
operate are often opposites.

## The rules that matter most

1. **Grey is normal. Colour means something is wrong or needs action.**
   A plant that runs well looks dull. Use a light grey background and
   mid-grey equipment. Do not colour by state: no green for running, no red
   for stopped. Save saturated colour for alarms.
2. **An alarm is shown three ways: colour, shape or symbol, and text.**
   About one man in twelve cannot tell red from green. Never let colour be
   the only signal. Give each priority its own colour and its own shape.
3. **Show information, not raw data.** A number alone says little. Show a
   value with its unit, its normal range and its limits, so "is this OK?"
   is answered without thinking. A bar with a marked normal band beats a
   bare number. A trend beats both.
4. **Nothing moves, blinks or glows**, except an alarm that is not yet
   acknowledged. No spinning pumps, no flowing pipes, no gradients, no 3D,
   no shadows.
5. **Be consistent.** The same thing looks the same and sits in the same
   place on every screen: title, navigation, alarm line, start and stop.
6. **Make wrong actions hard.** Commands that start, stop or change the
   process are deliberate: a clear button, a confirmation for the dangerous
   ones, and a visible result.

## Screen hierarchy

Design the set of screens before the first one. Four levels are usual:

| Level | Shows | Used for |
| --- | --- | --- |
| 1 Overview | The whole plant or line: key figures, states, alarms | Is everything all right? |
| 2 Unit | One unit or station with its controls | Normal operation |
| 3 Detail | One piece of equipment, a controller, a sequence | Diagnosis |
| 4 Support | Help, interlock lists, settings, service data | Maintenance |

Level 2 is where operators work. Every screen is reachable in at most three
steps, and every screen has a way back and a way to the overview.

## Layout

- **Frame.** Keep the same frame on every screen: a title bar at the top
  with the screen name, the machine state and the time; an alarm line that
  is always visible; navigation along the left or the bottom; commands in a
  fixed place.
- **Reading order.** The process runs left to right and top to bottom.
  Put the most important figure top left or in the centre.
- **Grid.** Place everything on a grid of 8 or 10 pixels. Align edges
  exactly: a button that is 2 pixels off looks broken. `visu.preview`
  and `hmi.check` report near misses.
- **Symbols.** `hmi.symbols` has pumps, valves, vessels, instruments and
  more, drawn grey with ports for the pipes. Use them, not pictures of the
  real thing.
- **White space.** Group what belongs together and leave space between
  groups. Do not box everything; a box is for a group, not for one value.
- **Density.** A level 2 screen has no more than about 20 live values and
  about 10 commands. If you need more, split it.

Common panel sizes: 800x480, 1024x600, 1024x768, 1280x800, 1920x1080. Ask
which panel the screen is for. Do not rely on scaling.

## Colour

Start from this palette. It is quiet on purpose.

| Use | Colour |
| --- | --- |
| Screen background | `#D9D9D9` |
| Panel or group background | `#E6E6E6` |
| Equipment outline, lines, pipes | `#5A5A5A` |
| Equipment fill, not running or inactive | `#BFBFBF` |
| Equipment fill, running or active | `#FFFFFF` |
| Normal text and values | `#1A1A1A` |
| Labels and units | `#4D4D4D` |
| Button | `#F2F2F2` (set `color`: the CODESYS default is dark grey) |
| Entry field (operator can change it) | `#FFFFFF` with outline `#1A1A1A` |
| Selected or in manual mode | `#2F6DB5` |

Alarm colours are used for nothing else:

| Priority | Colour | Shape | Means |
| --- | --- | --- | --- |
| 1 Critical | `#D32F2F` red | square | Act now |
| 2 High | `#F57C00` orange | triangle | Act soon |
| 3 Medium | `#FBC02D` yellow | inverted triangle | Act this shift |
| 4 Low or diagnostic | `#7B1FA2` magenta | diamond | Tell maintenance |

- Running and stopped differ in brightness and by a word ("Run", "Stop"),
  not by green and red.
- Text needs a contrast of at least 4.5 to 1 against what is behind it.
  Dark text on light grey; white text only on a dark fill.
- A live value and a static label must look different: values darker and
  heavier, labels lighter.
- Use no more than about six fill colours on one screen, the alarm colours
  included.

## Text and numbers

- One sans-serif font everywhere. Arial is safe on every target.
- A font size in CODESYS is in pixels. Sizes for a panel read at arm's
  length: title 24, values 18 to 24, labels 14 to 16, nothing below 14
  (that is 10 pt).
- Write the unit after every value. Use the precision the process needs:
  `72.5 °C`, not `72.4983`.
- Right-align numbers in a column so the digits line up.
- Mixed case, not capitals. Short plant words, no abbreviations the
  operator has not seen on the equipment.
- Label the equipment with its tag (`P-101`, `TIC-204`).

## Controls

- A finger needs 48 by 48 pixels or more, and 8 pixels between targets.
  Never below 40.
- A button says what it does: "Start pump", not "OK".
- Show the state next to the command, and show that a command was taken.
- Start and stop are separate buttons in a fixed order. Do not use one
  button that changes its text.
- Things that cannot be operated now look disabled and say why near them.
  Use `disable_variable`.
- Confirm before anything that stops production, discards a batch, changes
  a mode or bypasses an interlock. Do not confirm routine actions: people
  learn to press OK without reading.
- An entry field shows its limits and its unit in the dialog. Give
  `min`, `max` and `title` to the `write_variable` action.
- Emergency stop is hardware. Never put it on a screen.

## Alarms

- An alarm needs an operator action. If nothing has to be done, it is a
  message, not an alarm.
- The alarm line is visible on every screen and shows the newest
  unacknowledged alarm of the highest priority.
- Next to the equipment, show the alarm with its priority colour, its shape
  and a short text. Use `alarm_variable` with the alarm colours.
- Only an unacknowledged alarm blinks, and slowly.
- Text says what is wrong and where: "P-101 discharge pressure high".
- Define the alarms themselves with `alarm.write`: one group per plant
  area, the condition, the class (priority) and the message. Give a limit
  alarm a `hysteresis` or a `min_pending_time`, so a value at the limit
  does not chatter.
- Keep the classes few and distinct. CODESYS starts with Error, Warning
  and Info.
- Record the values an operator will ask about afterwards with
  `trend.write`.
- The alarm banner, the alarm table and the trend are elements like any
  other: add them with `visu.add_elements`.

## Building it with these tools

1. Read the program first (`project.search`, `pou.get_text`) and list the
   variables the screen needs. Ask for the panel size and who operates it.
2. Sketch the frame and the groups as a list of elements with positions on
   the grid. One `visu.create` call with `elements`.
3. Name every element that is bound or operated (`name`), so it can be
   changed later.
4. Bind values with `text` and `text_variable`:
   `{"text": "%2.1f °C", "text_variable": "PLC_PRG.rTemp"}`.
5. Bind alarms with `alarm_variable`, `alarm_fill_color` and a text or
   shape beside it.
6. Run `hmi.check` on the visualization. It gives a score and findings
   with a rule id and a fix each: colour without meaning, weak contrast,
   small targets, text that does not fit, an alarm shown by colour alone,
   a variable the project does not declare. Fix them, or waive a rule with
   a reason. `visu.preview` draws the page and gives the layout notes. Then
   look at the real thing with `visu.screenshot`. CODESYS paints the page
   without its window, so this also works headless.
7. Texts that change at runtime or need translating go in a text list
   (`textlist.write`), pictures in an image pool (`imagepool.set_image`).
   Set the start screen and the client size with `visu.set_settings`.
8. `build.build`. The compiler checks every variable and expression.
9. Test in simulation with `online.test` that the bound logic does what
   the screen promises.

A value with label and unit, in the palette:

```json
[
  {"type": "Rectangle", "x": 20, "y": 80, "width": 120, "height": 24,
   "text": "Temperature", "h_align": "left", "fill_color": "transparent",
   "frame_color": "transparent", "font": {"size": 12, "color": "#4D4D4D"}},
  {"type": "Rectangle", "name": "TempValue", "x": 150, "y": 80, "width": 100,
   "height": 24, "text": "%2.1f °C", "text_variable": "PLC_PRG.rTemp",
   "h_align": "right", "fill_color": "#E6E6E6", "frame_color": "#5A5A5A",
   "alarm_variable": "PLC_PRG.xTempHigh", "alarm_fill_color": "#F57C00",
   "font": {"size": 14, "bold": true, "color": "#1A1A1A"}}
]
```

A command button:

```json
{"type": "Button", "name": "StartPump", "x": 20, "y": 400, "width": 140,
 "height": 48, "text": "Start pump", "color": "#F2F2F2",
 "tap_variable": "PLC_PRG.xStartCmd",
 "disable_variable": "PLC_PRG.xInterlock",
 "font": {"size": 14, "color": "#1A1A1A"}}
```

## A whole screen from a description

`hmi.build` takes a description of the screen (panel, pages, widgets on a
grid) and makes the pages, the helper program, the alarms and the start
settings in one step. It checks the description and the variables first,
compiles, reads every page back and takes the whole build back when a step
fails. `hmi.template` gives a description to start from. `dry_run` shows
the plan and changes nothing.

- **Process diagram.** A `process` widget has `items` (symbols with a
  position in diagram units, `span` wide and high) and `pipes` from a port
  to a port, such as `P101.out` to `T100.top`. Pipes run at right angles
  and find their own way around the equipment. Give `via` or `path` only
  where the way matters. An item with `tap` is an instrument with a dashed
  signal line. A vessel with `level` shows a pointer on a bar with the
  normal band. Labels are placed where no pipe and no item is. The check
  names a pipe that runs through equipment, an item without a feed and a
  pump without an outlet. `hmi.template` with `template: "process"` gives
  a station with two pumps and the code it reads.
- **Faceplate by type.** A dialog page with `faceplate: {"type":
  "FB_Pump"}` is one dialog for every instance of that block. Its widgets
  read `inst.xRun`, `inst.iMode` and so on. Whatever opens it names the
  equipment with `instance`. Commands with `confirm` ask first. An
  `interlocks` widget with `summary` answers why the equipment cannot
  start. Commands must be inputs of the block: a page cannot write a
  plain `VAR` of an instance. Without `type` one dialog is made for each
  instance, and a note says so.
- **Building again.** A record beside the project file, `<project>.hmi.json`,
  holds what each build made. The next build replaces only the widgets
  whose description changed. An element changed by hand and an element
  added by hand are reported. `on_conflict` says what happens to a widget
  that was changed by hand: `fail` (the default) changes nothing, `keep`
  leaves that widget as it is, `overwrite` makes it again. An element
  added by hand is never removed. A page the record does not have is
  taken for yours and is replaced only with `overwrite`. Keep the record
  with the project.
- **A page made by hand.** `hmi.adopt` reads a visualization into a
  description with every element at its place, and lists what it could
  not read, such as the code of an input action. It changes nothing.

## Before you call it done

- Can someone tell in two seconds whether the unit is all right?
- With the screen in grey scale, can you still find every alarm?
- Does every value have a unit, and every command a visible result?
- Is every target at least 48 pixels and on the grid?
- Is anything coloured that is not an alarm or a selection?
- Is the frame the same as on the other screens?
- Did it build without errors, and did the logic pass in simulation?

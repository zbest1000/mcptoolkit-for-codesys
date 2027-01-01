"""The HMI layer: design tokens, layout, symbols and the design check.

Pure Python. Nothing here talks to CODESYS, so all of it runs and is tested
on any system. The layer compiles to the element descriptions the
`codesys.visu.*` tools take, so a page it builds stays ordinary named
elements that can be read and edited one at a time.

Modules:

- `tokens`: palettes (ISA-101 light, dark, high contrast, brand), the type
  and spacing scales, panel scaling and the panel table.
- `layout`: the canvas, the frame regions and the grid of tiles.
- `symbols`: the symbol set, drawn here as data, and its renderers.
- `svgcheck`: the allow-list check for a custom SVG symbol.
- `sheet`: the contact sheet of the symbol set.
- `screen`: the screen description and its validation.
- `check`: the design check with stable rule ids.

Credit. The idea of one declarative screen description on a grid of cards,
of panel scaling from one reference size, of an allow-list check for a
custom SVG, and the list of process plausibility checks follow
johannesPettersson80/codesys-mcp-toolkit (MIT licence). No code and no
symbol geometry of that project is used: every
symbol here is drawn by us against the public conventions of ISA-5.1 and
common P&ID practice.
"""

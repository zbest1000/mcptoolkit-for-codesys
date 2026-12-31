# Diagram exports

PLCopenXML files that CODESYS itself exported, for the tests that read
diagrams and compare what was sent with what CODESYS kept. `sp22`, `sp20`
and `sp19` name the install: CODESYS V3.5 SP22 Patch 1, SP20 Patch 1 and
SP19 Patch 7.

Each program was written by this project (the inputs are in
`tests/test_safe_diagram_import.py`, `tests/test_sfc_actions_and_readback.py`,
`tests/test_sfc_read_and_write.py` and
`tests/test_cfc_pages_marks_and_readback.py`), imported by CODESYS and exported
again, except:

- `sfc_native`: the chart CODESYS makes for a new SFC program.
- `sfc_station_with_children`: a function block with a method, a property
  and an action that no step uses.
- `sfc_partly_imported`: a chart whose second path does not reach the
  closing of its branch. CODESYS imported it without that path.
- `sfc_transition_object`: the chart was written by this project and a
  transition object `T_Go` was added to the file by hand before the import.
- `sfc_ladder_action`: the same, with the action of the first step replaced
  by one in ladder.
- `cfc_cross_page`: a chart of two pages whose output was moved to the
  second page in the file before the import, so that a wire runs from one
  page to the other without a connection mark. CODESYS imports and builds
  it.

The continuous charts:

- `cfc`: a chart without pages.
- `cfc_pages`: three pages joined by connection marks in both directions,
  a function block and a function of the project, an in-out pin, EN and
  ENO on an operator, a negated pin, a set output and a comment.
- `cfc_jump`: a jump, a label, a return, set and reset outputs, a negated
  input and a run order given by the caller.
- `cfc_kin`: a function block of the project that extends another, with
  the pins of its base in front of its own, and a standard counter with EN
  and ENO.
- `cfc_targets`: wires that write to an indexed variable, a dereferenced
  pointer and an output address.

The other sequential charts:

- `sfc_nested`: a parallel branch that holds an alternative branch of three
  paths that holds a parallel branch, an entry action two steps share, and
  an alternative branch whose paths all jump.
- `sfc_timed`: actions with the qualifiers L, D, SD, DS and SL and a time.
- `sfc_limits`: a step with a shortest and one with a longest time, and
  five SFC flags switched on.
- `sfc_initial_second`: the initial step is the second step.
- `sfc_pulse`: an action with the qualifier P beside one with N. CODESYS
  runs the P action twice each time the step becomes active.

To make them again, run the live test
`test_sfc_reads_back_and_runs_nested_branches_timed_actions_and_step_times`
with `MCPTOOLKIT_SAVE_EXPORTS` set to a folder.

The continuous charts come from the live test
`test_cfc_pages_marks_pins_and_exact_read_back`, run the same way.

The ladder and function block diagrams:

- `ladder`, `fbd`: the first diagrams, written by the writer as it was
  before the read-back (their inputs are `OLD_LADDER` and `OLD_FBD` in
  `tests/test_ladder_fbd_read_back.py`).
- `ladder_full`: nested branches, two branches in a row, edge and negated
  contacts, all kinds of coil, a function block in a rung with a second
  output written on its pin, an operator with EN and ENO, a negated box
  input, a jump, a label and a return.
- `fbd_full`: nested boxes, negated inputs and results, one result to two
  variables, a counter with both outputs written on its pins, a box with a
  pin that is shown and not used, set and reset, an edge at a box input, an
  in-out pin, a function of the project, a jump, a label and a return.
- `ladder_wide`: negated contacts on an indexed variable, a dereferenced
  pointer and an input address.
- `ladder_coil_mid_rung`: a coil in the middle of a rung, sent as a file.
  CODESYS takes and builds it; the write form does not hold it.
- `fbd_en_operator` (SP22 only): an ADD sent with the pins EN, In1, In2 and
  ENO, Out1. CODESYS made EN, In2, In3 of it and the build failed. This is
  why EN and ENO are not written in a function block diagram.

They come from the live test
`test_ladder_and_fbd_read_back_in_the_form_they_are_written_in`, run with
`MCPTOOLKIT_SAVE_EXPORTS` set to a folder.

`review_ladder_with_method` (SP22 only): a ladder program with a method
under it, as the review keeps it. It comes from the live test
`test_review_lists_what_changed_reverts_one_object_and_accepts_the_other`,
run with `MCPTOOLKIT_REVIEW_DUMP` set to a folder.

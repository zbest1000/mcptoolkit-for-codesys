# CODESYS Structured Text: a working reference

For writing and checking Structured Text (ST) for CODESYS V3.5. It covers the
IEC 61131-3 language and the CODESYS extensions that matter in practice.
Identifiers and keywords are case-insensitive.

## Where the text of an object goes

A POU has two texts: the **declaration** (header and VAR blocks) and the
**implementation** (the statements). They are set separately.

```
FUNCTION_BLOCK FB_Motor            // declaration
VAR_INPUT
    xStart : BOOL;
END_VAR
VAR_OUTPUT
    xRunning : BOOL;
END_VAR
VAR
    tonDelay : TON;
END_VAR
```
```
tonDelay(IN := xStart, PT := T#2S);   // implementation
xRunning := tonDelay.Q;
```

The implementation has no `END_FUNCTION_BLOCK`, `END_PROGRAM` or
`END_FUNCTION`: CODESYS stores POUs as objects, not as one file.

Headers:

| Object | Header |
|---|---|
| Program | `PROGRAM PLC_PRG` |
| Function block | `FUNCTION_BLOCK FB_Name [EXTENDS FB_Base] [IMPLEMENTS I_A, I_B]` |
| Function | `FUNCTION F_Name : RETURN_TYPE` |
| Method | `METHOD [PUBLIC\|PRIVATE\|PROTECTED\|INTERNAL] Name : RETURN_TYPE` |
| Property | `PROPERTY Name : TYPE` (code is in its Get and Set accessors) |
| Interface | `INTERFACE I_Name [EXTENDS I_Base]` |
| Structure | `TYPE ST_Name : STRUCT ... END_STRUCT END_TYPE` |
| Enumeration | `TYPE E_Name : (Idle := 0, Running, Faulted) [INT]; END_TYPE` |
| Alias | `TYPE T_Name : INT; END_TYPE` |
| Union | `TYPE U_Name : UNION ... END_UNION END_TYPE` |
| Global variable list | `VAR_GLOBAL ... END_VAR` (no header line) |

A function returns its value by assigning to its own name: `F_Name := x;`.
A method does the same with the method's name.

## Variable sections

`VAR`, `VAR_INPUT`, `VAR_OUTPUT`, `VAR_IN_OUT`, `VAR_TEMP`, `VAR_STAT`,
`VAR_GLOBAL`, `VAR_EXTERNAL`, `VAR_INST` (in methods: kept in the instance).

Qualifiers follow the keyword: `VAR CONSTANT`, `VAR RETAIN`,
`VAR PERSISTENT`, `VAR RETAIN PERSISTENT`, `VAR_GLOBAL CONSTANT`,
`VAR_IN_OUT CONSTANT` (a reference that may not be written).

```
VAR
    iCount   : INT := 0;
    rSpeed   : REAL := 1.5;
    a, b     : BOOL;                       // several names, one type
    xIn  AT %IX0.0 : BOOL;                 // located variable
    wOut AT %QW2   : WORD;
    aValues  : ARRAY[0..9] OF INT := [10(0)];
    aMatrix  : ARRAY[1..3, 1..3] OF REAL;
    sName    : STRING(40) := 'pump';
    wsName   : WSTRING := "pump";
    stData   : ST_Reading := (value := 1.0, valid := TRUE);
    pValue   : POINTER TO INT;
    refValue : REFERENCE TO INT;
    fbMotor  : FB_Motor;
    itfDrive : I_Drive;
END_VAR
```

- `VAR_IN_OUT` passes by reference and must be given a variable.
- A function block instance keeps its `VAR` values between calls. A
  function's `VAR` values are initialised at every call.
- `RETAIN` survives a warm reset. `PERSISTENT` also survives a cold reset and
  a download. Persistent variables are listed in a persistent variable list.

## Data types

`BOOL`, `BYTE`, `WORD`, `DWORD`, `LWORD`, `SINT`, `USINT`, `INT`, `UINT`,
`DINT`, `UDINT`, `LINT`, `ULINT`, `REAL`, `LREAL`, `STRING`, `WSTRING`,
`TIME`, `LTIME`, `DATE`, `TIME_OF_DAY` (`TOD`), `DATE_AND_TIME` (`DT`), and
their long forms `LDATE`, `LTOD`, `LDT`. `BIT` only inside structures.
Subrange: `INT(0..100)`.

## Literals

| Kind | Examples |
|---|---|
| Boolean | `TRUE`, `FALSE` |
| Integer | `42`, `-7`, `1_000_000`, `16#FF`, `2#1010_0001`, `8#17` |
| Typed | `INT#5`, `UDINT#16#FFFF`, `REAL#1.0` |
| Real | `3.14`, `1.0E-3` |
| String | `'text'` (STRING), `"text"` (WSTRING). In a STRING, `$'` is a quote, `$$` a dollar, `$N` a line feed, `$R` a carriage return, `$T` a tab |
| Time | `T#1S`, `T#1H30M`, `T#250MS`, `LTIME#1US` |
| Date and time | `D#2026-01-31`, `TOD#12:30:00`, `DT#2026-01-31-12:30:00` |
| Enumeration | `E_State.Running` (qualify it; required with `{attribute 'qualified_only'}`) |

## Operators, by precedence (highest first)

1. `( )`
2. function call, `^` (dereference), `.` (member), `[ ]` (index)
3. `EXPT`
4. `-` (negation), `NOT`
5. `*`, `/`, `MOD`
6. `+`, `-`
7. `<`, `>`, `<=`, `>=`
8. `=`, `<>`
9. `AND`, `AND_THEN`
10. `XOR`
11. `OR`, `OR_ELSE`

`AND`, `OR`, `XOR`, `NOT` work on bits for integer types and logically for
`BOOL`. `AND_THEN` and `OR_ELSE` stop evaluating as soon as the result is
known. Also: `SHL`, `SHR`, `ROL`, `ROR`, `SEL`, `MUX`, `MIN`, `MAX`, `LIMIT`,
`ABS`, `SQRT`, `SIZEOF`, `ADR`, `BITADR`.

Equality is `=`, never `==`. Not-equal is `<>`, never `!=`. Assignment is `:=`.

## Assignment forms

```
a := b;
a := b := 0;             // chained
xLatch S= xSet;          // set if xSet is TRUE, otherwise unchanged
xLatch R= xReset;        // reset if xReset is TRUE
refValue REF= iCount;    // bind a reference
pValue := ADR(iCount);   // take an address
pValue^ := 5;            // write through a pointer
wFlags.3 := TRUE;        // bit access on an integer
```

## Statements

```
IF a > b THEN
    x := 1;
ELSIF a = b THEN
    x := 0;
ELSE
    x := -1;
END_IF

CASE iState OF
    0:        x := 1;
    1, 2:     x := 2;
    3..9:     x := 3;
    E_State.Faulted: x := 4;
ELSE
    x := 0;
END_CASE

FOR i := 0 TO 9 BY 1 DO
    aValues[i] := i;
END_FOR

WHILE i < 10 DO
    i := i + 1;
END_WHILE

REPEAT
    i := i - 1;
UNTIL i <= 0
END_REPEAT

EXIT;       // leave the innermost loop
CONTINUE;   // next iteration
RETURN;     // leave the POU
```

Every statement ends with `;`. `CASE` has no fall-through and no `break`.
A loop that waits for an input never ends: a PLC program runs once per cycle,
so use a state variable and return instead of waiting.

## Calls

```
fbMotor(xStart := TRUE, xRunning => xIsRunning);  // inputs with :=, outputs with =>
fbMotor();                                         // inputs keep their last values
xIsRunning := fbMotor.xRunning;                    // read an output afterwards
r := F_Scale(rIn := 5.0, rFactor := 2.0);          // named
r := F_Scale(5.0, 2.0);                            // positional, in declaration order
fbMotor.Reset();                                   // method
fbMotor.Speed := 10;                               // property
SUPER^.Start();                                    // the base block's method
THIS^.iCount := 0;                                 // this instance
```

Do not mix named and positional arguments in one call. A function block
must be instantiated; it cannot be called by its type name.

## Standard function blocks (library `Standard`)

| Block | Inputs | Outputs |
|---|---|---|
| `TON`, `TOF`, `TP` | `IN : BOOL`, `PT : TIME` | `Q : BOOL`, `ET : TIME` |
| `R_TRIG`, `F_TRIG` | `CLK : BOOL` | `Q : BOOL` |
| `CTU` | `CU`, `RESET : BOOL`, `PV : WORD` | `Q : BOOL`, `CV : WORD` |
| `CTD` | `CD`, `LOAD : BOOL`, `PV : WORD` | `Q : BOOL`, `CV : WORD` |
| `CTUD` | `CU`, `CD`, `RESET`, `LOAD : BOOL`, `PV : WORD` | `QU`, `QD : BOOL`, `CV : WORD` |
| `SR`, `RS` | `SET1`/`RESET`, `SET`/`RESET1` | `Q1 : BOOL` |

String functions: `LEN`, `LEFT`, `RIGHT`, `MID`, `CONCAT`, `INSERT`,
`DELETE`, `REPLACE`, `FIND`. Positions start at 1.

## Conversions

Explicit conversions are `<FROM>_TO_<TO>`: `INT_TO_REAL(i)`,
`REAL_TO_INT(r)` (rounds), `TRUNC(r)` (cuts), `WORD_TO_INT`, `BOOL_TO_INT`,
`INT_TO_STRING`, `STRING_TO_INT`, `TIME_TO_DINT` (milliseconds),
`TO_INT(x)` (overloaded). Assigning a larger type to a smaller one without
a conversion is a warning or an error.

## Comments and pragmas

```
// to the end of the line
(* a block, may span lines *)
/* also a block */
{attribute 'qualified_only'}          // above a GVL or enumeration
{attribute 'strict'}                  // above an enumeration
{attribute 'symbol' := 'readwrite'}   // export to the symbol configuration
{attribute 'hide'}
{warning disable C0195}
```

A pragma belongs to the declaration that follows it.

## Interfaces and inheritance

```
INTERFACE I_Drive
METHOD Start : BOOL
END_METHOD        // only in an export; in the IDE a method is its own object

FUNCTION_BLOCK FB_Servo EXTENDS FB_Motor IMPLEMENTS I_Drive
```

- A block that `IMPLEMENTS` an interface must have every method and property
  of it.
- `EXTENDS` gives single inheritance. A method of the same name overrides.
  `ABSTRACT` and `FINAL` are available on blocks and methods.
- An interface variable holds a reference to an instance: `itfDrive := fbServo;`
  Test it with `itfDrive <> 0` before use. `__QUERYINTERFACE` casts.
- `__NEW` and `__DELETE` need dynamic memory to be enabled for the application.

## Mistakes the compiler reports most

| Written | Should be |
|---|---|
| `x = 5;` as an assignment | `x := 5;` |
| `IF x == 5` | `IF x = 5` |
| `x != 5` | `x <> 5` |
| `IF x THEN ... END IF` | `END_IF` (one word; also `END_CASE`, `END_FOR`, `END_WHILE`, `END_REPEAT`, `END_VAR`) |
| `ELSE IF` | `ELSIF` |
| `"text"` for a STRING | `'text'` |
| `x++`, `x += 1` | `x := x + 1;` |
| `array[0]` on `ARRAY[1..10]` | index within the declared bounds |
| `TON(IN := x)` | declare an instance: `t : TON;` then `t(IN := x);` |
| `fb.Out := 1` on a `VAR_OUTPUT` | outputs are read-only from outside |
| a missing `;` after `END_IF` | allowed either way, but every simple statement needs `;` |
| `5 / 2` expecting 2.5 | integer division gives 2; use `5.0 / 2.0` |
| a variable used but not declared | declare it in a VAR block of the POU |
| `T#5` | a unit is required: `T#5S` |

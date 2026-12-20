# Calibration order

Your printer arrives calibrated: the factory numbers are imported on the first
boot (see [Read first](calibration-overview.md)). You do not need this page to
start printing.

Run the whole list, in this order, when:

* the motor (board) firmware has been flashed or rolled back. The motor tables
  and the shaper were measured on the old firmware and do not carry over.
* print quality has dropped noticeably after a change and you want to find
  out what slipped. Write down the old value of each one before you run it, so
  you can compare.

If quality keeps getting better after a change, leave the calibration alone.

## The easy way: three buttons

After a USB install the touchscreen offers these same three steps by itself,
before HelixScreen starts (see
[The three steps on the touchscreen](installing.md#the-three-steps-on-the-touchscreen)).
Any other time, open the printer's address in your browser (Mainsail). The
first three macros in the list, AA, AB and AC, are the steps in order, no
commands and no config files:

1. **AA_UPDATE_MOTOR_FIRMWARE** (optional, for quiet motors with no 198 Hz
   whistle). Press it, then switch the printer off and on. The motor firmware
   is installed while it starts up.
2. **AB_CHECK_MOTOR_FIRMWARE**, straight after that power-on. With the bed
   clear, press it: the printer homes, moves X and Y and runs a short motor
   test, and the install is finished. Skip it if you skipped AA.
3. **AC_CALIBRATE_ALL**. Filament loaded in every head, then press it.
   **The plate comes off first and goes back on second.** A dialog asks you
   to take the build plate off and waits: nothing moves until you press
   **Continue** (**Cancel** closes it and runs nothing). The plate-off steps
   run (belt check, motor tables, input shaper, nozzle offsets), then a
   second dialog asks you to put the plate back on and press **Continue**
   for the rest (heater PID, the hot bed mesh, pressure advance). At
   the end it shows each old value next to the new one, with two buttons:
   **Save all** keeps the new values (the printer restarts), **Discard**
   puts back what you had.

The motor firmware comes first because new motor firmware means calibrating
again. Calibrate all takes about 1 hour 35 minutes in all (measured on our
printer), the longest being the heater PID (bed alone 17 to 20 minutes) and
the motor tables.

## By hand

Send the commands from the Mainsail console, one at a time, and wait for each
to finish. No print may be running.

---

## On the printer

The order matters: how the head moves comes first, then heat, then where each
nozzle is, then the bed under it, and pressure advance last, because it is
measured by printing and needs everything before it right.

| # | What | Plate | Commands | Saved by |
|---|---|---|---|---|
| 1 | Belt check | either | `TEST_RESONANCES AXIS=1,1` then `TEST_RESONANCES AXIS=1,-1` | nothing to save |
| 2 | Motor tables (VFA) | off | `STEPPER_RESONANCE_FACTORY_CALIBRATE` | `SAVE_CONFIG` |
| 3 | Motor tables, fine pass (optional) | off | `STEPPER_RESONANCE_REFINE_CALIBRATE STEPPER=stepper_x`, then `STEPPER=stepper_y` | `SAVE_CONFIG` |
| 4 | Input shaper | either | `SHAPER_CALIBRATE` | `SAVE_CONFIG` |
| 5 | Heater PID | on | `PID_CALIBRATE HEATER=heater_bed TARGET=60`, then each hotend: `PID_CALIBRATE HEATER=extruder TARGET=230`, `extruder1`, `extruder2`, `extruder3` | `SAVE_CONFIG` |
| 6 | Nozzle offsets | **off** | `CALIBRATE_TOOL_OFFSETS` | `SAVE_CONFIG` |
| 7 | Bed mesh, hot | **on** | `M190 S60`, `G28`, `BED_MESH_CALIBRATE`, `BED_MESH_PROFILE SAVE=MESH_DATA` | `SAVE_CONFIG` |
| 8 | Pressure advance, each head | either | `FF_PA_CALIBRATE TOOL=0 TEMP=230`, then `TOOL=1`, `2`, `3` | you, in `printer.cfg` |

Use the temperatures you print at: 60 °C bed and 230 °C nozzle are the
PLA values used here.

Notes on each step:

1. **Belt check.** Each diagonal move on this printer is driven by one motor
   and one belt, so the two runs compare the two belts. Their main peaks should
   sit at the same frequency and at about the same height. If one diagonal
   prints rough and the other clean, check here first. Klipper writes the
   results as CSV files in `/tmp` on the printer.
2. **Motor tables.** Measures the X and Y motors' ripple. The printer moves
   fast and buzzes while it searches. See [VFA calibration](vfa-calibration.md).
3. **Fine pass.** Starts from the tables step 2 saved and keeps a new table
   only if it measures better in both directions. If nothing improves, it
   leaves the tables as they were and there is nothing to save.
4. **Input shaper.** The command homes and picks up a head by itself, so it
   measures the carriage with a head on, as it prints.
5. **PID.** The bed takes the longest, 17 to 20 minutes.
6. **Nozzle offsets.** Build plate off, carriage empty. See
   [XYZ tool calibration](calibration.md).
7. **Bed mesh.** Always with the bed hot, plate on: a hot plate is a
   different shape from a cold one. See [Bed mesh](bed-mesh.md).
8. **Pressure advance.** Each head needs filament loaded. The command only
   reports a number. Put each head's number in `printer.cfg`, see
   [Pressure advance](pressure-advance.md), and turn pressure advance off in
   the slicer (below).

Save only results that are better than what you had. A calibration that
measured worse than the old value is not saved.

---

## In the slicer

These are the slicer's own tests (Kobra Slicer: **Calibration** menu). Run
them per filament, after the printer list above.

| Test | What it sets |
|---|---|
| Temperature | the nozzle temperature for this filament |
| Flow rate | the filament's flow ratio |
| Max volumetric speed | the fastest this filament can be melted |
| Retraction | the normal retraction length. With the prime tower off, a toolchange uses this same length to park and to prime |

Skip the slicer's **Pressure advance** test. The printer measures pressure
advance itself (step 8).

---

## Slicer settings to turn off

The printer already does these. Leaving them on in the slicer makes the
slicer override the printer.

| Setting | Where | Set to | Why |
|---|---|---|---|
| Enable pressure advance | filament, Advanced | off | each head's value lives in `printer.cfg` (step 8). The slicer would send its own value at every toolchange and replace it |
| Adaptive pressure advance | filament, Advanced | off | same reason |
| Use firmware retraction | printer, Extruder | off | the printer has no firmware retraction set up, so the slicer's retract commands would do nothing |
| Auxiliary part cooling fan | printer, Basic information | off | the printer runs the chamber fans itself (intake, filtered exhaust, mainboard); the slicer's `M106 P2` is ignored |
| Support air filtration | printer, Basic information | off | same reason: the slicer's `M106 P3` is ignored |

### Lines to delete from the machine start G-code

FlashForge's Creator 5 start G-code sets fans the printer now runs itself.
Delete these lines (Printer settings, Machine G-code, Machine start G-code):

| Line | Why it can go |
|---|---|
| `M106 P101 S0` | does nothing on this printer (FlashForge's own macro has that fan commented out) |
| `M106 P2 S0` | intake and filtered exhaust are automatic; ignored |
| `M106 P3 S0` | mainboard fan is automatic; ignored |

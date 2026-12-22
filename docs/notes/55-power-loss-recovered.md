# Power-loss recovery: recovered from stock 2.0.2

Recovered from the stock Creator 5 Pro touchscreen app `firmwareExe`, version 2.0.2
(md5 `540ea0b62024062fed301a632cebd5ab`), by plain disassembly of the -O0 MIPS code.
Addresses are 2.0.2 addresses (they do not match the 1.9.7 addresses in 49/50; the print
engine `CommMgr::serialPrint` is at @0x7dbd40 here). All of it lives in the app. Klipper
contributes only `virtual_sdcard`, `gcode_move` status and the fork's
`virtual_sdcard.doingChangeEx` field. The 1.9.7 strings already hold the core sequence
(`G1 Z-1.0 F300`, `SET_KINEMATIC_POSITION Z=0.0`, `find2 pos`). The consistency check and
the "refuse recovery" log lines are new in 2.0.2.

## Files

`RecoveryFunc::load` @0x67c300 is called from `initManagers` @0x413e0c with
`/usr/data/firmwareRes/config`:

* `/usr/data/firmwareRes/config/recovery.json`: the record
* `/usr/data/firmwareRes/config/recovery_flag.json`: `{"isRecovery": bool}`
* `/usr/data/firmwareRes/config/exclude.ini`: excluded object names, one per line
  (`writeExcludeToFile` @0x682584, `readExcludeFile` @0x682730, `removeExcludeFile` @0x6829ac)

`saveJsonValue` @0x67eeb0 writes the file with mutex, `open(O_WRONLY|O_CREAT|O_TRUNC|O_SYNC, 0644)`,
StyledWriter, `write`, `fsync`, `close`, `sync`. Both files start with the comment
`/* Printer Recovery Config */`. On load, a missing file is created from the defaults.

## recovery.json: layout, defaults, writers

Field map from `syncRecoveryConfig` @0x67e100. Defaults are from `initRecoveryConfig` @0x67df10,
which `resetRecoveryConfig` @0x67e0b8 runs before it syncs.

| key | struct off | type | default | written by |
|---|---|---|---|---|
| fileName | 0x00 | string | "" | `BuildPage::initWidgetInfo` @0xa43200 (print path) |
| printSpeed | 0x18 | int | 100 | `resetPrintSpeed` @0xa4e1dc, `doPrinterModeSet` @0xa66998.. |
| tempEx0..3 | 0x1c..0x28 | int | 0 | status poll, see below |
| tempBed | 0x2c | int | 0 | status poll: `heater_bed.target` |
| tempChamber | 0x30 | int | 0 | status poll: `heater_generic chamber_heater.target` (0 if it reports `error`) |
| chamberFan | 0x34 | int | 0 | status poll: `fan_generic chamber_cool_fan.speed`×100; `resetChamberFan` @0xa4f388 |
| coolFan | 0x38 | int | 0 | status poll: `fan_generic fanM106.speed`×100; `resetCoolFan` @0xa4ed48 |
| gcode_size_pos | 0x3c | int | 0 | status poll: `virtual_sdcard.file_position` |
| printEx | 0x40 | int | -1 | serialPrint @0x7de31c (= channel at print start); `changeExtruderChannel` @0x7d4ad0 (new channel) |
| platerId | 0x44 | int | -1 | `BuildPage` ctor @0xa30dfc |
| levelBeforePrint | 0x48 | bool | false | `prepareForEddy` @0xa55d08 / @0xa56ad0 |
| isPaTest | 0x49 | bool | false | `BuildPage` ctor @0xa30e20 |
| isTimelapse | 0x4a | bool | false | `BuildPage` ctor @0xa30e44 |
| absoluteExtrude | 0x4b | bool | false | status poll: `gcode_move.absolute_extrude` |
| isPause | 0x4c | bool | false | pause @0x7df984 = 1; cleared @0x7de334 (print start), @0x7e0b5c (resume) |
| isChangeExtruder | 0x4d | bool | false | status poll: `virtual_sdcard.doingChangeEx` (sync only when it changes, @0x7b5764) |
| pauseZ | 0x50 | float→double | 0 | pause @0x7df9b0 (= the park Z, see Pause) |
| printTime | 0x54 | int | 0 | writer not traced; read back by the `BuildPage` ctor @0xa30818 |
| velocity_limit | 0x58 | string | "" | status poll: `virtual_sdcard.velocity_limit`. Read only by the normal pause/resume path (@0x7e0828), never by recovery |
| appJobId | 0x70 | string | "" | writer not traced |
| printUsedIndex | 0x88 | string | "-1,-1,-1,-1" | `compareExtruderFromMf` @0xa38344 |
| gcode_pos1 | 0xa0 | string | "" | status poll: `"x,y,z"` from `gcode_move.gcode_position`, x/y to 3 decimals, z to 2 |
| gcode_pos2 | 0xb8 | string | "" | status poll: the previous gcode_pos1 (shifted before pos1 is overwritten) |

### The status-poll write (the "every N" answer)

There is no layer or line counter. `pthreadTemperature` @0x7969ac loops `doTemperature`
@0x7969e8 (sends the `objects/query` status request, APIType 3, which is the
`queryStateString` built in the CommMgr ctor @0x791dbc), then `sleep(1)`. In
`CommMgr::doQueryResponse` @0x7b4458, the block @0x7b6858..0x7b6f04 rewrites recovery.json
**on every status response** (about 1 per second, plus every extra query the UI sends), if:

* `CommMgr::getRecordToRecovery()` (CommMgr+0x5fc) is true, and
* `webhooks.state` is `ready` or `startup` (@0x7b6878 / @0x7b6898), and
* `gcode_move.gcode_position` is an array of 4 (@0x7b6208).

I did not follow the reply's route from `sendGcodeCmd` to `doQueryResponse`. The callers of
`doQueryResponse` are `MainWindow::slotQueryResponse` @0xa86680 and two test pages.

Hotend temperatures (@0x7b6964..0x7b6c74): for the **mounted** tool (`extruder.json`
`now_extruder`, Config+0x5c), `tempExN` is overwritten only if the new target is ≥ the stored
one, so it keeps the highest target seen. For the other three tools the current target is
copied every time.

`setRecordToRecovery` (CommMgr+0x5fc):

| where | value |
|---|---|
| serialPrint @0x7dea68 (after M24 and the exclude restore) | 1 |
| serialPrint @0x7deee0 (user pause, once sd state is `paused`) | 0 |
| serialPrint @0x7e0b40 (resume, once sd state leaves `paused`) | 1 |
| serialPrint @0x7e3228 (exit block) | 0 |
| `changeExtruderChannel` @0x7d39e0 / @0x7d608c | 0 during the swap, then 1 |
| `BuildPage::doPopupCancelPrint` @0xa4f884 | 0 |

## recovery_flag.json

The file holds only `{"isRecovery": bool}` (`syncRecoveryFlagConfig` @0x67c7bc; flag at
RecoveryFunc+0xe8). `initRecoveryFlagConfig` @0x67c778 sets it false and syncs.

* **Set true** at the start of every print, fresh or recovered, in serialPrint @0x7de2e8,
  before `M21/M23/M26/M24`. It is set true again on resume @0x7e0bb8.
* **Cleared**:
  * **at user pause**, serialPrint @0x7deef4, right after M25 reaches `paused`. So a power
    loss while paused is **not** offered for recovery.
  * by the exit block @0x7e3d54 (cancel, completion and recovery refusal all share it),
    together with `resetRecoveryConfig` @0x7e3d68 and `removeLevelData`.
  * `BuildPage::doPopupCancelPrint` @0xa4f8ac, `showCompleteDialog` @0xa51af4, `~BuildPage` @0xa31da4.
  * `BuildPage::doPopupPaused` @0xa52d3c, only for a general pause whose Klipper error
    text maps to a known error index (`errorMessageIndex` @0xa52b80 non-zero). That path
    also resets recovery.json.
  * `FactoryReset::resetThread` @0xb1337c.
  * the recovery flow itself: `doRecoveryHeatTimer` @0xa92fb0 clears it before the print restarts.

## Power-on: `MainWindow::checkRecoveryPrint` @0xa91e60 (from `initOtherProgram` @0xa8f954)

1. Sends a status query and sets `doRecovery` (MainWindow+0x2e4) = false.
2. If `isRecovery` is true: shows the TwoBtnDialog MainWindow+0x568 (`hide(false)`) and calls
   `readRecoveryMessage` @0x67f13c, which only logs the file. The dialog is built in `initDialog`
   @0xa83910 with text LANG 0x4c = **"Continue printing?"** and button enums 0/1. I did not
   resolve the button captions. Yes → `doRecoveryPrint` @0xa920c0. No →
   `doCancelRecoveryPrint` @0xa9222c (`main_button_cb` @0xa7dc38 / @0xa7dc7c).
3. If false: `resetRecoveryConfig`, `syncRecoveryConfig`, `initRecoveryFlagConfig`, `removeExcludeFile`.

Before the dialog it checks **only the flag**: no file-exists, age or position check. The
file and position checks happen much later, in serialPrint, after heating and homing.

## Resume sequence

### 1. `doRecoveryPrint` @0xa920c0

Hides the dialog, sets `doRecovery` = 1, then runs `recoveryHeat`.

### 2. `recoveryHeat` @0xa923cc

* Shows a MovieDialog with LANG 0x4e "Heating, please wait...", then sends a status query.
* If the grab sensor confirms a mounted tool (`getGrabSensorStatus` @0xa925d8):
  `heatManager(tool, tempEx<tool>)` = `M104 S<t> T<n>`. **Only the mounted hotend is heated.**
  Bed and chamber are not heated here.
* If continuing and `levelBeforePrint` is false: `onlyDeleteLevelDataFromPrintcfg`.
* Starts `lv_timer_create(mainwindow_heat_Timeout, 2000 ms)`, which calls
  `doRecoveryHeatTimer` @0xa929cc.

### 3. `doRecoveryHeatTimer` @0xa929cc (every 2 s)

* If a tool is mounted, the dialog background shows "Heating, <real>/<target> ℃" (LANG 0xb0).
  It waits until |real − target| < 4 or target < 11, then runs `heatManager(tool, 0)`: **the
  hotend is switched off again**. This heat exists to soften the nozzle out of the part.
  Nothing documents the reason; that is my reading.
* Closes the dialog, deletes the timer, runs `initRecoveryFlagConfig` (flag false).
* Continue (`doRecovery`):
  ```
  ; isPause = 1:
  SET_KINEMATIC_POSITION Z=<pauseZ %.4f>
  ; otherwise:
  SET_KINEMATIC_POSITION Z=0.0
  G1 Z5 F300
  ; both:
  M400
  ```
  then `slotPreBuild(fileName, levelBeforePrint, isPaTest, isTimelapse, 1, 1, platerId)`
  @0xa9337c restarts the normal print UI flow with `BuildPage+0x5ec` (recovery) = true.

**Homing with the part on the bed: Z is never homed.** The current physical height is
declared Z=0 (or Z=pauseZ, the park height, after a pause) and lifted 5 mm. Every later
Z move is relative to that frame.

### 4. `BuildPage::doPreparetion` @0xa53ff0

When recovering it calls `prepareRecovery` @0xa5d33c instead of `prepareForEddy`/`prepareForGeneral`:

```
; stopAllExtruderHeat
; only if no tool is mounted (now_extruder < 0):
MOTOR_RELEASE
; sleep 1 s
MOTOR_STOP
; up to 3 tries (runHomeCommand @0xa5d56c, getHomeCompleted @0xa5d650):
G28 X Y
; all 3 failed -> return 0x33 (E0159 "Homing error.")
SET_IDLE_TIMEOUT TIMEOUT=1800000
M400
```

Only X and Y are homed. In the stock config, `[safe_z_home]` has `z_hop: 10` and
`move_to_previous: False` (pkgs/klipper-config/.../printer.base.cfg). By the fork's
`safe_z_home.py`, Z already counts as homed after SET_KINEMATIC_POSITION, and Z is 5 < 10, so
`G28 X Y` first lifts to Z10 in this frame, i.e. 10 mm above the part. This step is inferred
from config and source, not seen in the app. `MOTOR_RELEASE`/`MOTOR_STOP` are fork
commands whose effect I did not trace.

If cancelled while preparing (BuildPage+0x534): `G1 Z50 F600`, release the tool if held,
`BED_MESH_PROFILE REMOVE=default`, `BED_MESH_CLEAR`, heaters off, return 0xbb "Print canceled".

### 5. `BuildPage::startPrint` @0xa60334

Same as a fresh print: absolute `SET_GCODE_OFFSET X=0 Y=0 Z=<z offset>` (@0xa60970,
see 40-offsets.md), then `startPrintPthread(path, isRecovery=1, ...)` @0xa61154.
The log line "recovery can set z-adjust" @0xa60530 only precedes building the z-offset
label. There is **no separate babystep restore** in recovery.

### 6. `CommMgr::serialPrint(path, isRecovery=1)` @0x7dbd40, in order

1. `checkRecoveryConsistency` @0x7d9fd0 must pass: path non-empty; unless the path contains
   `/usr/data/gcodes/unzip`, it must equal `fileName`; `stat()` must succeed; and
   0 ≤ `gcode_size_pos` < file size. On failure: E0166 "Print file error. Please check."
   (lambda #1 @0x7db514), then the exit block.
2. `RecoveryFunc::recoverySeekTheLine` @0x680598 fills `RecoveryPrintInfo {x,y,z,e,int F}` and
   returns the byte offset. A negative result gives E0166 (lambda #2 @0x7db608) and the exit block.
3. Fans and mode:
   ```
   M106 S<coolFan/100*255>
   SET_FAN_SPEED FAN=chamber_cool_fan SPEED=<chamberFan/100>
   SET_FAN_SPEED FAN=chamber_loop_fan SPEED=<chamberFan/100>
   M82                                ; absoluteExtrude, else M83
   BED_MESH_PROFILE LOAD=default      ; levelBeforePrint, else BED_MESH_PROFILE LOAD=MESH_DATA
   M400
   ```
4. Tool: if none is mounted or the grab sensor disagrees,
   `doGrabExtruderMgr(printEx, 1, 1)` @0x7dc840 (grabs **cold**, before any heating).
   Otherwise `setGrabGcodeOffsetMgr(now_extruder, 0)` @0x7dc890, which sends
   `SET_GCODE_OFFSET X= Y= MOVE=1 MOVE_SPEED=100` and `SET_GCODE_OFFSET Z= MOVE=1 MOVE_SPEED=40`.
5. Move to the chute:
   ```
   SET_VELOCITY_LIMIT ACCEL=100
   ; moveLoadLocation(1) @0x7d7530:
   G1 X250 F4800
   G1 Y<254+dy> F24000
   G1 X<275+dx> F2400
   M400
   ```
   (dx,dy) is T0 (0,0), T1 (-2,0), T2 (-2,1.5), T3 (-2,-8).
6. Heating (`heatManager`: `M104 S<t> T<n>` / `M140 S<t>` /
   `SET_HEATER_TEMPERATURE HEATER=chamber_heater TARGET=<t>`):
   * chamber = tempChamber and bed = tempBed, `sleep 3`, then poll each second until bed and
     chamber are within ±3 °C or their target is 0;
   * T0 = tempEx0 and T1 = tempEx1, `sleep 2`, poll until both are within ±3 or target 0 ("e1 & e2 Resume temperature arrive");
   * T2 = tempEx2 and T3 = tempEx3, `sleep 2`, poll ("Resume temperature arrive , will recovery print").
   * Every loop aborts to the exit block if the stop flag (CommMgr+0x5b2) is set.
7. Resume moves, verbatim, with the formatting each command uses:
   ```
   M220 S<printSpeed>
   G92 E0
   G1 E15 F240                 ; 15 mm prime over the chute
   M400
   G92 E<info.e %.4f>          ; last E found in the file
   SET_VELOCITY_LIMIT ACCEL=100
   G1 X250 F2400
   G1 X<info.x %.4f> Y<info.y %.4f> F3000
   M400
   ; Z, in the step-3 frame:
   G1 Z<info.z %.4f> F300      ; if isPause
   G1 Z-1.0 F300               ; else if isChangeExtruder
   G1 Z0 F300                  ; else
   M400
   G92 Z<info.z %.4f>
   M400
   G1 F<info.F>
   ```
   then `setActiveExtruder(<now_extruder name>)`, `setGrabGcodeOffsetMgr(tool, 0)` (offsets
   again, MOVE=1), `SET_VELOCITY_LIMIT ACCEL=1000`, `M400`, `sleep 1`.
   The "recovery e cmd" log @0x7ddc34 prints the `G92 Z…` string; the label is the app's.
   For a pause, the frame holds the true park height, so `G1 Z<z>` lands on the layer. For
   `isChangeExtruder`, the head was 1 mm above the layer at power loss (my reading: the
   fork's toolchange lift), so it goes to -1.0 in that frame.
8. Restart the file:
   ```
   SDCARD_SET_CHANNEL CHANNEL=<now_extruder>
   ; setFirstChannel; sleep 2
   ; flag isRecovery=1; printEx=<channel>; isPause=0; pauseZ=0; isChangeExtruder=0; sync
   M21
   M23 /<path without /usr/data/gcodes/>
   M26 S<seek offset from recoverySeekTheLine>
   M24
   ```
   then `sleep 3` and `setFilamentWheelManager(channel, 1)` (clog sensor, 49-runout).
   Each name in exclude.ini is replayed as `EXCLUDE_OBJECT NAME=<name>` @0x7de71c.
   Then `setRecordToRecovery(1)` @0x7dea68.
   A fresh print uses the same tail with `M26 S0`, or for a `.gx` file the header's 32-bit
   value at offset 0x18 (@0x7de080), after `G1 X250 F2400`.

No XY re-home, Z probe, nozzle wipe or purge-line happens at the part. The prime happens
over the chute, at Z10 above the part (frame +10), before the XY travel.

## Choosing the restart line: `RecoveryFunc::recoverySeekTheLine` @0x680598

* Window: from `max(gcode_size_pos − 8192, 0)` to `gcode_size_pos`.
* `c_gcode1` = `"X<x1> Y<y1>"` and `z1` come from gcode_pos1; `c_gcode2`/`z2` from gcode_pos2.
* Line by line (`getline`):
  * `;Z:` sets `zSeen` and `fileZ` (that is the only Z source in the file);
  * other lines starting with `;` are skipped;
  * on a G0/G1/G2/G3/G92 line it updates the running X, Y, E (float) and F (`stoi`), then
    formats `"X%.3f Y%.3f"` from the running X/Y and compares it as a string:
    * equal to `c_gcode2`: match2, pos2 = pos, info = x,y,e,F (+fileZ if zSeen);
    * equal to `c_gcode1`: match1, pos1 = pos, same fill;
  * if zSeen and z1 < fileZ: stop (the scan passed the saved layer).
* Result: match1 wins over match2 ("find1 pos" / "find2 pos"). Without a `;Z:` the z comes
  from z1 or z2. With no match at all, info = the last parsed values and the position =
  `gcode_size_pos` ("no find pos").
* `getCurrentOrNextLineStartPos` @0x68228c then aligns the position: -1 if it is outside the
  file, 0 stays 0, otherwise the position if the byte before it is `\n`, or else the start of
  the next line.
* **Position counting**: the position advances by `line.length()` without the stripped
  `\n` (@0x680d34..0x680d60), so it falls one byte behind per line read. The restart lands
  some lines before the matched line, by an amount that depends on line count and length.
  My reading; not tested.
* The 2.0.2 lines "xy not found and no ;Z: in window, refuse recovery" @0x681ae4 and "xy not
  found and z mismatch (>1 mm), refuse recovery" @0x681b9c **are logged only**: both fall
  through to the no-match fallback. The function returns negative only when the file fails
  to open or the line alignment returns -1.

`MainWindow::recoverySeekTheLine` @0xa948fc is an older copy that only the uncalled
`MainWindow::testRecovery` @0xa93a70 reaches.

## Pause (bonus: the park formula 50 left open)

serialPrint @0x7df47c..0x7df9c0, after `M25`, `paused`, `SAVE_GCODE_STATE`, hotends off:
`z0` = the last layer Z (CommMgr+0x5b8, from `gcode_position` z).
```
G1 Z<min(z0+1.5, 256.8 if z0+1.5 > 256.3)> F500
; doMoveClearLocation
G1 Z<park> F500    ; park = 100 if z0<=50; 150 if z0<=100; 200 if z0<=150; else 256.8
M400
```
then `isPause = 1`, `pauseZ = park`, sync. Because the flag was already cleared at pause
(see above), the isPause branches of the recovery only run if the flag is set again with
isPause still 1. I found no path in serialPrint that does that.

## `doCancelRecoveryPrint` @0xa9222c

Hides the dialog, sets MainWindow+0x2e8 = 5.0f (purpose not recovered), then runs
`recoveryHeat` with `doRecovery` = 0:

* same dialog, and heats the mounted hotend to its saved temperature;
* `resetRecoveryConfig`, `syncRecoveryConfig`, `initRecoveryFlagConfig`, `removeExcludeFile`,
  `removeLevelData`, `onlyDeleteLevelDataFromPrintcfg`;
* timer: once the hotend reaches temperature (or has no target), heater off, flag cleared, then
  ```
  SET_KINEMATIC_POSITION Z=0
  G1 Z5 F300
  M400
  M18
  ```
  and MainWindow+0x2e8 = 5.0f again.

So declining also frees a stuck nozzle and lifts 5 mm before the motors are released.

## Not recovered

* The TwoBtnDialog button captions (enums 0/1), and what MainWindow+0x2e8 = 5.0 does.
* What fills `appJobId` and `printTime`.
* `MOTOR_RELEASE` / `MOTOR_STOP` semantics, and `doGrabExtruderMgr`'s G-code (see 30-toolchange).
* The meaning of `doingChangeEx` and the 1 mm in `G1 Z-1.0`: Klipper fork side, not traced.
* The response path from `sendGcodeCmd(APIType 3)` to `doQueryResponse`.
* Nothing in the app compensates for bed sag or Z drift between power loss and power-on.
  The Z frame assumes the bed did not move while unpowered.

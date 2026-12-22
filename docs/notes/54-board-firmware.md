# Board firmware (v2, opt-in)

Status: built by the Strata build, statically checked, tested with stubs, and
wired in. The release installs `strata-board-firmware`; nothing flashes until a
person runs `BOARD_FIRMWARE_INSTALL`. Then the `board-fw` boot service (which
`mcu-bringup` depends on) flashes at the next power-on, and `ff-startup` runs
the checks, detached, once Klipper is up.

Strata's board firmware is FlashForge's own, from control 1.3.3 (FlashForge
2.0.2): the eBoard, heaterBoard and levelBoard exactly as FlashForge ships
them, and the mainboard with one patch of ours that removes the 198 Hz X/Y
motor hum.

On a printer (18/12/2026): the patched mainboard, flashed by hand with
FlashForge's own `ISPCommand`, verified, came up, and Klipper connected to all
four boards. `MOTOR_TONE_TEST` said NO (0 of 6 round speeds; 198 Hz at
50 mm/s 6.2 dB on X and 8.5 dB on Y, where stock measured 12 to 16.5 dB on 5
of 6). A full print on it was clean. The installer's own power-on flash and
power-on rollback have run on a printer with an earlier board set; the strata
set has not yet been flashed through the installer.

The flash commands are FlashForge's own, from
`/usr/prog/PROGRAM/control/<v>/run.sh`: `ISPCommand <hex>` for the mainboard,
`IAPCommand <hex> <tty>` for the heaterBoard and levelBoard, and
`IAPCommand <hex> /dev/ttyS5 115200 460800` for the eBoard. Success is read
the way their own logs show it: `STM32isp finished successfully` and
`sendFileSuccessful`.

## Why: the 198 Hz hum

Stock FlashForge mainboard firmware makes a steady 198 Hz tone on X and Y:
`MOTOR_TONE_TEST` on a printer found it on 5 of 6 round speeds and on none of
the in-between ones (17/12/2026).

The cause is in FlashForge's X/Y control update (`FUN_08000c30` in
`mainBoardGD.hex`, control 1.3.3). It works out the time since the last step
at the top of the update (0x08000c52), but reads the step period and phase
much later (0x08000e12 to 0x08000e1a). The step interrupt can land in
between. The update then interpolates half from the old step and half from
the new one, about a whole step ahead for one 50 us period. At 40.4 mm
rotation distance and 16 microsteps that repeats every 101 control periods: a
198 Hz tone.

## The patch

`tools/mainboard-patch`, applied to FlashForge's file by `make_patched.py`:

- A branch at 0x08000e04 (`hook.S`, 26 bytes) into a 62-byte routine at
  0x0800b200 (`cave.S`), in flash FlashForge leaves empty. The routine reads
  the step period, phase, increment and direction together with interrupts
  masked, for a few instructions. If the last step is still the one stock
  measured from, everything is passed on exactly as stock had it. If a step
  has landed since, the time since the step is 0: the motor is on the new
  step. Everything after it is FlashForge's code.
- The version string in the firmware's data dictionary,
  `?-20260529_142047-ubuntu` becomes `?-20260529_142047-strata`, re-packed to
  the same compressed length. That is how the checks tell the patched
  mainboard from stock.
- The 16 bytes between FlashForge's image and the routine are filled with
  0xFF, so the file stays one unbroken block like FlashForge's, with CRLF
  line ends like FlashForge's.

`make_patched.py` checks every stock byte before replacing it, and the
dictionary must re-compress to FlashForge's exact bytes first, so a different
input file stops the build. The recipe then checks the result is byte for
byte the file proven on the printer (sha256 `d05feaa4...`).

Checked before it went on a printer, in an emulator running FlashForge's real
code against the patched code:

- 30,000 random states, including long motor idles: identical in all RAM and
  peripherals.
- 10,000 updates with a step landing mid-update: stock up to 1.75 steps off,
  the patch at most 0.75 and always on the new step, never past it.
- 1,500 runs of 60 updates on a steady step beat: stock jumped backwards
  2,548 times, the patch never; identical on every update before the first
  mid-update step.
- Motor enable landing mid-update (2,076 cases): identical before the run-mode
  check; on the enable phase every time after it.

Also: the firmware has no self-checksum and does not touch the flash
controller, and FlashForge's Klipper only uses the version string in an error
hint. An independent review found no bug and rebuilt the file byte for byte.

Left as stock: a step landing in the one instruction between 0x08000c52 and
0x08000c54 is not caught.

## What is in the tree

| Piece | Where | Default |
| --- | --- | --- |
| The strata set: FlashForge 1.3.3's eBoard, heaterBoard, levelBoard, and its mainboard patched | `pkgs/board-firmware/build.sh` from the pinned 1.3.3 stock package and `tools/mainboard-patch`, ARM binutils pinned in `docker/Dockerfile.build` | recipe only exists with `BUILD_BOARD_FW=1` |
| `strata-board-fw`, flash / check / roll back | `pkgs/board-firmware/` | recipe only exists with `BUILD_BOARD_FW=1` |
| FlashForge's stock board firmware, every set, with its flash tools | `board-firmware/stock/<set>/` in the same package, taken out of the stock packages `STOCK_BOARD_SETS` (versions.env) pins, each file pinned in `pkgs/board-firmware/build.sh` | only used when the boards need stock back |

The strata set needs no change to `printer.cfg`: the boards take the same
commands, at the same bauds, as stock.

## Stock, on every printer, without a USB stick

Every Creator 5 and 5 Pro release found (1.7.8 to 2.0.2, checked 18/12/2026,
both models, on ghzserg/FF, FlashForge's own download page and Parallel-7's
files.flashforge.dev) carries one of six board sets. C5 and Pro are identical
in every release:

| Set | FlashForge releases (control versions) | Taken from |
| --- | --- | --- |
| `1.1.7` | 1.7.8 (1.1.7) | Parallel-7 |
| `1.2.3` | 1.9.2 (1.2.3) | Parallel-7 |
| `1.2.5` | 1.9.3 (1.2.5) | Parallel-7 |
| `1.2.6` | 1.9.4, 1.9.5 (1.2.6) | FlashForge's own page |
| `1.2.9` | 1.9.6, 1.9.7, 1.9.8, 1.9.9, 2.0.0 (1.2.9, 1.3.0, 1.3.1) | ghzserg/FF |
| `1.3.3` | 2.0.2 (1.3.3) | ghzserg/FF |

Parallel-7's files are not FlashForge's USB packages: they are plain tar,
rebuilt from FlashForge's online-update pieces, with their own
`runFirmwareExe.sh`. Only the board files are taken out of them. Their
control piece, which holds those files, is byte for byte FlashForge's in every
release where both exist (1.9.4, 1.9.7, 1.9.8 checked). 1.2.5 and 1.2.6 report
the same versions from different files, so the versions alone cannot tell
them apart; the checksums can.

All six ship, each with the `IAPCommand` and `ISPCommand` from its own release
and a `COVERS` file listing its control versions. Stock is kept in three
places, and every copy is checked against this printer's stock checksums
before anything is flashed from it:

1. the saved copy, `/usr/data/strata-data/board-firmware/stock`, made at install
2. FlashForge's own `/usr/prog/PROGRAM/control/<version>/`
3. the built-in set

The first copy that matches is used, and a damaged or missing saved copy is
rewritten from it. Which set is this printer's stock is decided, in order, by
the built-in set whose `COVERS` names the printer's control version (so a
damaged FlashForge folder cannot change it), then what an earlier install
recorded, then the FlashForge folder as it is (a release newer than any
built-in set), then the saved copy.

The flash tools fall back the same way: the printer's own first, then the
built-in ones, the set being flashed first. A board that refuses one tool gets
3 tries with the next.

The versions the boards must report, on stock and on the strata set, are read
out of the `.hex` files themselves: Klipper-based firmware, FlashForge's
included, carries its data dictionary as zlib-compressed JSON, and that holds
the version. The strings read from 2.0.2's files are exactly what Jason's
boards reported on stock. So a rollback can be confirmed even when the boards
were never on stock under this flasher, or the marker is lost.

## The flow

`strata-board-fw` keeps its state in one marker file, written atomically
before and after every step. Every flash, either way, runs at power-on: the
eBoard, heaterBoard and levelBoard only take `IAPCommand` while their boot
stage is resident, which is right after power-on. `BOARD_FIRMWARE_INSTALL`
and `BOARD_FIRMWARE_ROLLBACK` only queue; the power cycle runs them.

1. `install`: refuses while printing. Checks the strata set against
   `SHA256SUMS` and reads the versions it will report out of its `.hex`. Works
   out this printer's stock set and records its checksums, saves a good copy
   of it (above), records the versions read out of its `.hex` as the stock
   versions, and queues `flash`. The boards are not asked: on the strata set
   the mainboard reports the patched version, and a rollback compared with
   that would end `stuck` after putting stock back correctly. It refuses if no
   copy of stock matches anywhere.
2. `boot`: must run before `ff_mcu_bringup` releases the boards. Flashes the
   levelBoard, heaterBoard and eBoard with `IAPCommand`, and the mainboard last
   with `ISPCommand`, up to 3 tries each with each set of tools, then moves to
   `verify`.
3. `verify`: every board reports the version read from the strata set, and
   Klipper reaches `ready`.
4. `verify --motion`: runs only when a person asks. Homes, makes out-and-back
   moves on X and Y, homes again, and runs `STEPPER_RESONANCE_TEST
   STEPPER=stepper_x` (stock VFA).
5. If any check fails, stock is queued and a touchscreen dialog says which
   check failed and asks for a power cycle (the checks run detached, so
   nothing else would reach the person). At the next power-on the stock set
   (a copy that matches, see above) goes on, and the boards must then report
   their recorded stock versions.

If the power is cut at any point:

- A board that was being written is redone, and the others are not touched
  again.
- Each phase counts its boots. After 3, `flash` and `verify` roll back.
- After 3 boots in `rollback` (every copy and every set of tools refused) or
  in `verify_stock` (stock went on but its check failed), it stops as `stuck`
  instead of looping through hour-long boots. A person has to look at it then
  (Jason, 18/12/2026: "after the first 2 or 3... I've done something wrong").
- `stuck` says why and what to do. It records the board and the flash tool's
  last line (or "printed nothing", or the time-out), or the stock check that
  failed and Klipper's own message, such as
  `mcu 'levelboard': Unable to connect`. The advice: run
  `BOARD_FIRMWARE_ROLLBACK` once more and switch the printer off and on, then
  FlashForge's stock firmware from a USB stick, whose installer flashes all
  four boards again.
- While stuck, nothing is flashed. At every power-on the reason shows as a
  touchscreen dialog (`_BOARD_FW_PROMPT`, Klipper's action:prompt). The dialog
  waits for HelixScreen's process and 20 s more, because the screen starts
  after ff-startup and only shows prompts that arrive while it is connected.
  `BOARD_FIRMWARE_STATUS` puts the same text first, and so does the log.
  `BOARD_FIRMWARE_ROLLBACK` starts it again.
- Waiting for the motion checks is never counted as a failure.

There is no live flash. An earlier version paused Klipper and flashed while
it ran; on the printer (18/12/2026) that path called `pkill`, which the
printer's busybox does not have, so Klipper was never paused and the level
board could not be reached. A power cycle is the only way the IAP boards are
reliably in their boot stage anyway.

Tests: `qa/static/test_board_firmware.py`.

## Only a printer can show

- The strata set through the installer: `BOARD_FIRMWARE_INSTALL`, power
  cycle, the automatic and motion checks, and a rollback after it.
- Whether a soft reboot, rather than a power cycle, gives the IAP boards their
  boot stage. The flow assumes a power cycle.
- Whether the motion checks catch a wrong distance. They catch a mismatch
  that breaks re-homing, not one only a ruler would see.
- How a board left half-written by a power cut recovers in practice. The
  mainboard's ROM bootloader cannot be overwritten, and the IAP boards' boot
  stage is not touched by a flash, so a retry should always be possible.
- The 190.5 Hz peak at 51.3 mm/s (about 15 dB, both axes) that
  `MOTOR_TONE_TEST` still shows. It was there on the earlier board set too,
  so it does not come from this patch. Not explained yet.

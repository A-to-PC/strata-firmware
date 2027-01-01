# Changelog

All notable Strata Firmware (formerly No Purge Firmware) changes are recorded here. The project is in beta: a
feature can be implemented and replica-tested without yet being validated on
both printer models or through every real-world workflow.

## [Unreleased] - feed-only

Fixes published to the OTA feed but not yet in a tagged `.tgz` release. Each
bullet is one feed push; when this list reaches **five**, cut a release, fold
these into its versioned entry, and clear this section (see `docs/building.md`,
"Feed-only fixes and the every-fifth release").

- **R18: Strata Dashboard, and a choice of page on the plain printer address.**
  - **Strata Dashboard** on `http://<printer-ip>:82/`: our own web page for
    the printer. Every panel (print job, temperatures and graph, camera, move,
    filament, fans, macros, files, console, bed mesh, skip objects, history,
    speed limits, system, G-code preview layer by layer) can be shown, hidden,
    moved and resized, and the layout is kept on the printer. Macros are in
    one A-Z list with plain names and a search.
  - **Updates in Strata Dashboard's Settings** (added to R18 on 31/12/2026):
    Check for updates, Update (with a progress bar) and Power cycle (through
    a network power switch, see the network power guide). Check and Update
    wait while the printer is printing. Not yet pressed on a printer: shown
    on a Creator 5 Pro mid-print, where Check and Update stayed locked.
  - **Pick what `http://<printer-ip>/` opens**: Mainsail (as before), Fluidd
    or Strata Dashboard, in Strata Dashboard's Settings. Each page keeps its
    own port too: Fluidd 81, Strata Dashboard 82, and Mainsail now also on 83.
  - **Dryer and light in Strata Dashboard** (added to R18 on 01/01/2027):
    the Filament lanes panel shows each VDS drying chamber (A and B) with its
    temperature, humidity and time left, and starts or stops it with your own
    heat (45-85 C) and time (1-48 hours), one chamber or both at once. A light
    button in the top bar (and a Lights panel) turns the chamber light on and
    off. Tested on a Creator 5 Pro: the light switched on and off from the
    dashboard, and the dryer controls were used by the owner.
  - **Check for updates and Install updates in the System panel** (added to
    R18 on 01/01/2027), next to Restart and Shut down, with the same status
    line as Settings > Updates. Tested on a Creator 5 Pro: Check for updates
    polled the feed and reported up to date (the printer's update log shows
    each check).
  - **Time elapsed in the Print job panel** (added to R18 on 01/01/2027):
    clock time since the print started, heat-up and pauses included, next
    to Printing for (time spent printing). Seen working by the owner on the
    same dashboard against a Kobra 3 Max; not yet watched during a print on
    a Creator 5 Pro.
  - **Restart and Shut down from the web pages really work now** (added to
    R18 on 01/01/2027). Moonraker took the printer for an LXC container,
    because the first program the printer starts is called `linuxrc`, and
    refused both with "Cannot reboot from within a lxc container" (seen from
    Strata Dashboard's System panel on a Creator 5 Pro). Moonraker now
    accepts `linuxrc`, and the build stops if that line of Moonraker ever
    changes. Tested on a Creator 5 Pro: after the fix and a power cycle,
    Moonraker no longer reports a container.
  - Tested: static tests for the port choice (what the printer writes, what
    nginx serves, the start-up fallback to Mainsail); the dashboard itself was
    used on a Kobra 3 Max and is installed on a Creator 5 Pro.
- **R17: the first-start wizard survives a power cut, a restart stand-in for
  the web pages (it did not make Restart work on its own, see R18), and dryer
  buttons for Fluidd and Mainsail.**
  - **The first-start wizard keeps its place.** It asks you to switch the
    printer off and on part way through; if the power went off within about
    30 seconds of that screen, the step it had reached was never written to
    the disk and it started again from the beginning. The step is now forced
    to the disk before that screen appears. Found on a Kobra 3 Max install
    test, which runs the same wizard; a new test fails on the old one.
  - **Restart and Shut down from Fluidd and Mainsail.** Moonraker runs these
    through `sudo`, which the printer does not have, so the buttons did
    nothing. A small stand-in now passes the reboot or shutdown straight on.
    **Correction (01/01/2027): this alone did not make the buttons work.**
    Moonraker refused both before it reached the stand-in, with "Cannot
    reboot from within a lxc container". Fixed in R18, see above.
  - **Dryer buttons.** `VDS_DRY_START` (both chambers and the PLA preset
    unless you say otherwise: `CHAMBER=`, `MATERIAL=`, `TEMP=`, `HOURS=`) and
    `VDS_DRY_STOP` (both chambers unless `CHAMBER=`) show up as buttons in
    Fluidd and Mainsail, so the drying box can be started and stopped from
    another room. They call the existing `VDS_DRY` and `VDS_STOP` commands.
  - Tested: the dryer buttons load on a Creator 5 Pro and their commands were
    checked; the wizard fix on a Kobra 3 Max; the restart stand-in by its own
    tests.
- **R16: steadier heaters, tool changes that stay clear of the print, SFTP,
  restart through a network power switch, deleting unprinted files, a hot
  nozzle at the start, and an AI print check.**
  - **Heaters no longer switch off for a second in every six.** FlashForge's
    Klipper renewed each heater's safety deadline every 6 seconds while the
    deadline was 5, so every heater (hotends, bed, chamber) dropped to zero
    power for about a second, all the time. On a Creator 5 Pro the hotends
    now settle within 0.5 °C in about 45 seconds; before, they never did.
  - **Heater tuning by heat model (MPC), optional.** The four hotends, the
    bed and the Creator 5 Pro's chamber heater can run on a heat model
    instead of PID once calibrated with `MPC_CALIBRATE_TOOL` and `FF_MPC_CALIBRATE`. Until you calibrate, nothing
    changes ([how](docs/heater-tuning.md)). The hotend wattage, 52 W, is
    measured from a spare heater, and the filament setting was checked by
    purging on two heads: the temperature held within 0.2 °C.
  - **Creator 5 Pro chamber heater.** It now runs at full power (FlashForge
    caps it at 80%), the chamber filter fan stays off while the chamber heats
    (as FlashForge does; running, it halved the heating rate), the printer
    does not go idle while the chamber heats, and the heater board's 24 V supply stays
    on with the chamber heater. With the door and lid shut it heated from
    32 °C to 50 °C in 7 min 36 s on the heat model and overshot by 0.23 °C.
  - **The bed reaches its full temperature before levelling.** FlashForge's
    Klipper let the print carry on 5 °C below the bed target. The bed now
    heats aiming 2 °C over the print temperature while it rises and homes, so
    it does not slow for the last degree, levelling waits until it reads the
    print temperature, then the target goes back to the print temperature.
  - **The head stays lifted from the end of one layer to the start of the
    next across a tool change.** The new head came back from its dock to
    where the old head had stopped, dropped to print height there, and then
    crossed to the prime tower or the next part at that height, knocking
    parts and the tower off the bed. Now the old head lifts 2 mm before it
    leaves, and the new head stays 2 mm up until it is over where it prints
    next, model or prime tower, where the slicer's own move lowers it. To
    change the lift, put `[AFC]` and `z_hop: <mm>` at the end of your
    `printer.cfg` (0 turns it off). Pause and resume still go back to where
    the print stopped.
  - **A button to recover a head that will not pick up.** After a crash, or
    a blob pulled off a head, that head could fail every pickup
    (E0051-E0054) because its lock gear had lost its open position, and the
    firmware's own retry cannot fix that. **RECOVER_TOOL** in the
    touchscreen's Macros panel (or `RECOVER_TOOL TOOL=<n>`) seats on the
    head slowly, resets the lock and proves it with one pickup and dock
    ([how](docs/known-issues.md#tool-pickup-fails-at-some-docks-e0051-e0054)).
    Proven on the printer, from the console and the touchscreen.
  - **SFTP.** WinSCP, FileZilla, `scp` and `sftp` now connect with the SSH
    login ([how](docs/sftp.md)).
  - **Restart through a network power switch.** With a switch set up
    ([how](docs/network-power.md)), the touchscreen shows Restart Printer on
    the Power Devices and Updates screens, with a warning if a print is
    running.
  - **Delete unprinted files.** Settings, System, Storage: once a day, deletes
    files you uploaded and never printed once they are 30 days old. Off until
    you turn it on.
  - **The first head warms to its first-layer temperature in the dock**, not
    60 °C below it. If a filament oozes in the dock, put
    `[gcode_macro START_PRINT]` and `variable_dock_warm_delta: 60` at the end
    of your `printer.cfg` to go back ([details](docs/print-pipeline.md)).
  - **AI print check, optional.** The printer watches the print through its
    camera and pauses, or only warns, after three bad checks in a row
    (spaghetti, warping, a loose first layer). It runs on the printer, no
    server needed, and is off until `AI_CHECK ENABLE=1`
    ([how](docs/ai-check.md)). Not yet used on a real failed print. AI model
    provided by Printer Buddy (https://github.com/printer-buddy/printer-buddy).
  *(Tested on a Creator 5 Pro, 23/12/2026: heater fix and MPC calibration on
  all five heaters and the chamber heater, the chamber 32 to 50 °C on the heat
  model, SFTP upload and download, Restart from both screens
  through an iBoot-G2, the delete switch on and off, a print start with
  the first head warming to 210 C in its dock, and the bed wait on two print
  starts of a single-colour Benchy. 24/12/2026: the new head holding its
  2 mm lift after an in-print tool change of a two-colour Benchy with a
  prime tower.)*

- **R15: filament sync with OrcaSlicer and slicers built on it.** The
  slicer's sync button (top right of the Filament box) now reads each head's
  filament type and colour from the printer. In the slicer's printer
  connection settings, set **Printer Agent** to **Moonraker** and paste the
  printer's API key, which you can see by opening
  `http://<printer-ip>:7125/access/api_key` in a browser. Add the key before
  you press the sync button for the first time (step by step:
  [Filament sync with your slicer](docs/slicer-filament-sync.md)). To sync
  colours only and keep your own filament profiles, set the slicer's
  **Preferences**, **Filament sync mode** to **Color only**. Strata now has Moonraker's
  API keys switched on so the slicer's key is accepted; anything on your own
  network still connects without a key, so Mainsail, Fluidd, the
  touchscreen and uploads work as before. *(Tested on a Creator 5 Pro with
  Kobra Slicer: colour and type of all four heads synced.)*

## [3.0.0] - 2026-12-22

**If you installed 2.0.0 or older, do a full USB install of this version. New
users start here.** 3.0.0 gives the firmware's folders and packages the
Strata name in place of its old working name, and a network update cannot
carry a printer across that. A printer left on 2.0.0 or older keeps working
as it is, but gets no more updates. The USB install moves your printer.cfg,
calibration and settings across by itself.

3.0.0 also carries everything below, including the feed releases since 2.0.0
(R11 to R14), so a USB install starts fully up to date.

- **The firmware's folders and packages are now named Strata.** On the
  printer the firmware lives in `/usr/data/strata` and your own files in
  `/usr/data/strata-data` (the password file on the USB stick is now
  `strata-password.txt`). The packages are `strata-core`, `strata-klipper` and
  so on. The installer moves your old settings folder to the new name once;
  the old program folder is left on the printer and nothing uses it. Your
  SSH password stays the same. The touchscreen's own settings (time zone,
  sleep, home screen, maintenance hours and so on) come across too.
  *(USB-installed on a Creator 5 Pro, 22/12/2026: printer.cfg, calibration
  and settings moved across and every file checked. That install showed two
  faults, both fixed in this release: the About screen said 2.0.0, and the
  touchscreen's own settings were left behind. The fixes were checked on the
  release files and the settings fix tested on its own; this exact release
  has not been through a USB install.)*

- **The FlashForge drying box (VDS) works with Strata.** When the VDS is
  plugged in, Klipper finds it and keeps reading both chambers every 2
  seconds: humidity, temperature, time left and any fault. From Mainsail or
  Fluidd you can start drying on chamber A, B or both
  (`VDS_DRY CHAMBER=A MATERIAL=PETG`), with your own temperature and time if
  you want them, and pause, resume, stop, or turn keep dry on and off. Every
  start is checked a few seconds later, and if the chamber did not start the
  console says why. FlashForge's 25 drying presets come built in (PLA 50 °C
  for 8 hours, PETG 65 °C, TPU 70 °C for 12 hours and so on). A temperature
  above a material's safe maximum is refused. You can change a preset or add
  your own in `printer.cfg`. `VDS_STATUS` and `VDS_PRESETS` show what it is
  doing and the preset list. `VDS_SOUND ENABLE=0` turns off the tune the VDS
  plays when drying finishes (`ENABLE=1` turns it back on); the VDS keeps
  the setting itself. The touchscreen gets a VDS button on the left, shown
  only while a VDS is plugged in. It shows each chamber's state, humidity,
  temperature, time left and any fault, with Start (pick a material, then
  change its temperature and time if you want), Dry both, Pause, Resume, Stop, Keep dry, the VDS
  firmware version with Update, and a Sound switch for the end-of-drying
  tune. `VDS_FIRMWARE_UPDATE` puts FlashForge's VDS
  firmware (V1.0.5) on a dryer running an older version, using FlashForge's
  own update steps. It refuses while a print is running or a chamber is
  drying. The firmware file comes in the board firmware package, so it needs
  the USB install. *(Tested with a VDS on a Creator 5 Pro, 22/12/2026: start
  with the start check, pause, resume, stop and keep dry on chamber A,
  chamber B and both together, and a VDS updated from V1.0.3 to V1.0.5 with
  the same update steps, then `VDS_FIRMWARE_UPDATE FORCE=1` put V1.0.5 back
  on it from Klipper in about 20 seconds with no faults. The VDS screen shown
  on the printer with the VDS plugged in; the sound turned off from the
  Sound switch, and no tune played when a drying run was stopped.)*

- **R14: power-loss recovery.** While a print runs, the printer saves where
  it has got to about once a second. When the power comes back, the printer
  first locks the head that is on the carriage and heats the bed back to the
  print temperature to hold the part, then the touchscreen (and Mainsail or
  Fluidd) asks "Continue printing?". If the head cannot be locked, it says the
  head is not seated: push it in and press Try again, or Cancel. **Resume**
  sets the bed height from the saved position without homing it into the
  print, heats the nozzle to free it from the part, lifts clear and homes X
  and Y. From how far X and Y travelled to home it works out where the nozzle
  really stopped and finds that spot in the file, up to a few seconds on from
  the save, instead of starting at the saved point, which is always a little
  behind. It heats and primes at the purge
  chute, goes back over the part and carries on from there, with the print
  time, filament used and layer count put back. **Discard** frees the nozzle
  the same way, turns the bed off and drops the job. Known limits: a power cut
  during a Z hop leaves Z off by the hop, and a cut in the middle of a tool
  change cannot be resumed. *(Two real power cuts on Benchies, both resumed
  with no layer shift; on the second the print time, filament used and layer
  count carried on from where they were.)*

- **R14: faster tool changes.** A tool change used to stop the head at every
  sensor check. Now it stops only to unlock the old head and to lock the new
  one. Every check is still made, read while the head moves, and a failed
  check still stops the change. The second lock stage tightens while the head
  travels out instead of holding it at the dock, the pull-off speeds up
  gradually to travel speed, and the lock, unlock and seat moves are quicker.
  Print to print, from one head stopping to the next head printing, measured
  3.3 to 3.85 s (about 3.5 s) on a two-colour print on our printer; it was
  7.3 s.

- **R13: print time and filament used stay right on multi-colour prints.**
  Each tool change knocked the new head's filament off the running total, and
  while that total sat at or under zero Klipper counted the time as "not
  started yet". On a 4-colour print that showed in Fluidd or Mainsail as a
  96 hour estimate and 6 minutes printed after 46 minutes. Klipper now picks
  up from the new head at a tool change instead of subtracting (Klipper's own
  fix, 2dd73d043, taken into our Klipper). *(Static tests run on Klipper's own
  print_stats code; not yet seen on a print.)*

- **R12: a print taller than 180 mm no longer ends with the head running
  through it.** The Creator 5 Pro profile ends a print by moving to Z180; on a
  taller print that raised the bed back up into the head, and the head then
  docked straight across the top of the print. Now, when the top of the print
  is at 180 mm or above, the bed goes down to 10 mm below it before the head
  docks (never past the bottom park at 256.8 mm). A print by object that is
  cancelled clears its tallest finished object the same way. Under 180 mm the
  bed drops as before. *(Static tests; loaded on a Creator 5 Pro 20/12/2026,
  not yet seen at the end of a tall print.)*

- **R11: Load on the Filament page is always usable, with a typed load
  length.** A Creator 5 head has no unload: cut the filament, feed the new one
  in and press Load. Load is no longer greyed out after a filament change, and
  feeds the head whatever the screen thinks is loaded. A "Load length (mm)" box
  under Load sets how far it feeds (1-500 mm, 130 by default, the same as
  before); the screen keeps it. *(Tested on a Creator 5 Pro, 20/12/2026.)*
  R11 is the first feed release carrying v2: a printer on 1.1.0 or later that
  updates gets v2's screen, Klipper and configuration. The board firmware
  package and the first-start steps still come with the USB install only.

## [2.0.0] - 2026-12-20

The v2 USB release. Install it from a USB stick; it is not on the OTA feed.

### Added

- **Automatic chamber and mainboard fans.** The mainboard fan runs at 30% the
  whole time the printer is on (25% once the board is down to 45 °C, back to
  30% at 46 °C) and from 50 °C rises in even
  steps to full at 100 °C with the mainboard chip's own temperature, which Klipper now reads (new `[temperature_sensor mainboard]`;
  needs the Klipper fork's GD32H7 support). The intake fan and the filtered
  exhaust only run to hold the chamber at the file's chamber temperature
  (`M141`/`M191`), or 35 °C when the file sets none, and are off below it. On
  the Creator 5 Pro the intake still runs with the chamber heater as before.
  These four fans no longer follow the file's `M106 P2`/`P3` or the screen's
  fan sliders; `FF_FANS` reports what they are doing and `FF_FANS ENABLE=0`
  hands them back. In the slicer, turn off the auxiliary fan and air
  filtration and delete `M106 P101 S0`, `M106 P2 S0` and `M106 P3 S0` from
  the start G-code ([Calibration order](docs/calibration-order.md#lines-to-delete-from-the-machine-start-g-code)).
  *(Running on a Creator 5 Pro since 19/12/2026. Over two four-colour prints
  the mainboard fan (then on a 40% base) went to 45% as the board reached 54 °C, and the
  chamber stayed under 32 °C, so the intake and exhaust stayed off.)*
- **Print options from the slicer.** Kobra Slicer's send-to-printer box now
  shows Leveling before print, Time-lapse and the head mapping for a Creator 5
  on Strata, and sends them just before the print starts, for that print only:
  `STRATA_JOB_OPTIONS LEVEL=0|1 TIMELAPSE=0|1` plus one AFC `SET_MAP` line per
  colour. A `LEVEL=` in the file's own `START_PRINT` line still wins. When the
  print ends, the leveling choice is cleared and the time-lapse switch goes
  back to what it was. A reprint from the screen or Mainsail uses the printer's
  own settings. *(The macro run on a printer from the console: the choices are
  kept and cleared again as expected. Not yet used from the slicer or through a
  whole print.)*
- **Three "start here" steps at the top of the macro list, in order.**
  `AA_UPDATE_MOTOR_FIRMWARE` queues Strata's motor firmware (flashed at the
  next power-on). `AB_CHECK_MOTOR_FIRMWARE`, after that power-on, runs the
  checks that move the printer and finishes the install. `AC_CALIBRATE_ALL` runs the whole calibration order (belt
  check, motor tables and their fine pass, input shaper, nozzle offsets with
  the plate off; heater PID, the hot bed mesh and pressure advance per head
  with it on). Plate off first, then on: a dialog first asks for the build
  plate to come off and waits for Continue (Cancel runs nothing), a second
  asks for it back on. Then a table of old against new
  values with Save all / Discard. Save all applies each head's pressure
  advance and writes it into `printer.cfg` above the SAVE_CONFIG block
  (`bin/strata-set-pa`), then runs SAVE_CONFIG; Discard restarts Klipper to
  put back the saved values. A head with no filament is skipped. New page:
  [Calibration order](docs/calibration-order.md), with the slicer's own tests
  and the slicer settings to turn off (pressure advance, adaptive pressure
  advance, firmware retraction). The whole order takes about 1 hour 35
  minutes (measured on a printer). *(The same calibrations ran end to end on a
  printer through the touchscreen's three steps, below. Save all there lost
  the pressure advance: the shell command that writes it returned before the
  write, so SAVE_CONFIG saved the old values back. Fixed: Save all now waits
  for it (`RUN_SHELL_COMMAND ... WAIT=1`). The fix is tested statically and
  ships in this release; AC_CALIBRATE_ALL started from Mainsail has not yet
  been run from start to finish.)*
- **The three steps on the touchscreen, at the first power-ons after a USB
  install.** The installer arms `/usr/data/anvil-data/first-start.json`; the
  screen service runs `bin/strata-first-start.py` before HelixScreen when it is
  there. Step 1, quiet motor firmware: what it does and its risks, Run or
  Skip. Run queues `strata-board-fw install` and asks for a power cycle; on
  the power-on after the flash, step 2 asks for a clear bed (Confirm /
  Cancel) and runs `strata-board-fw verify --motion` with a progress bar.
  Skip skips step 2. Step 3, calibrate all: a description and Continue, then
  plate off (Confirm / Cancel), each calibration with its own title and bar,
  plate on (Confirm / Cancel), the rest, and old against new with Save all /
  Discard. The calibrations are AC_CALIBRATE_ALL's own commands, sent one at a
  time (the tests hold the two lists together); the table comes from
  `_CAL_REPORT QUIET=1`, which writes the table without the Mainsail dialog.
  Cancel saves nothing and the wizard comes back at the next power-on, for
  the first 3 power-ons after the install (the flash-only power-on after Run
  does not count); then the file is removed and every boot is normal. Drawn
  with the boot screen's own code (`ffscreen.py`, new dialog with touch
  buttons); taps read from the touch panel. Any error of its own is logged to
  `/usr/data/logs/first-start.log` and HelixScreen starts. *(Run on a
  printer, end to end: step 1 flashed the boards and its checks passed, step 2
  passed, and step 3 ran all 18 calibrations, the plate dialogs, the table and
  Save all, then HelixScreen started and the file was removed. Found there:
  the touch panel reports its taps in the screen's portrait pixels, not the
  800 x 480 it says, so step 2's buttons did nothing. Taps are now turned with
  the screen's own rotation.)*
- **A rescue stick.** A zip for an empty FAT32 USB stick that works even when
  Strata will not start: one word in `rescue.txt` chooses between saving the
  printer's logs onto the stick, putting FlashForge's own screen back, or
  installing Strata again. The logs are always saved first, and the printer
  restarts by itself after a repair. It refuses to change anything while a
  FlashForge board update is waiting, or on a FlashForge version it does not
  know (it knows 1.9.7, 2.0.0 and 2.0.2). See
  [The rescue stick](docs/rescue-stick.md). Built with `make rescue`.
  *(Tested on a fake printer and in the printer replica on the real 1.9.7
  files; not yet run on a printer.)*
- **A motor-noise test.** `MOTOR_TONE_TEST` runs steady X and Y moves at
  chosen speeds, records the toolhead accelerometer and says whether the
  motors make a fixed 198 Hz tone. About two minutes, no heat, no filament.
  *(Run on a printer on FlashForge's own board firmware: the tone is real, at
  198 Hz on 5 of 6 round speeds and on none of the in-between ones.)*
- **Quieter motors: Strata's board firmware, optional.** FlashForge's own
  board firmware from 2.0.2 for all four boards, with one fix of ours on the
  mainboard: it no longer makes the 198 Hz hum. FlashForge's X/Y motor update
  could read the step it was moving from half before and half after a step
  landed, about a step ahead for one moment, 198 times a second. Installed
  with Strata but flashed only when you ask: `AA_UPDATE_MOTOR_FIRMWARE` (or
  `BOARD_FIRMWARE_INSTALL`) queues it, and the boards are flashed at the next power-on with FlashForge's own
  tools, before anything wakes them. Once Klipper is up the printer checks
  that every board reports the expected firmware and that Klipper connects.
  If either fails, FlashForge's own firmware is queued and the screen asks
  for a power cycle, which puts it back; a power cut mid-flash picks up where
  it stopped. `AB_CHECK_MOTOR_FIRMWARE` (`BOARD_FIRMWARE_CHECK_MOTION`) runs the checks that move the
  printer, `BOARD_FIRMWARE_STATUS` shows where it is up to and
  `BOARD_FIRMWARE_ROLLBACK` queues stock for the next power-on. See
  [Board firmware](docs/notes/54-board-firmware.md). *(The patched mainboard,
  flashed by hand on a printer: the motor noise test says no 198 Hz tone (0
  of 6 speeds, where FlashForge's measured 5 of 6), and a full print on it
  was clean. Installed through Strata on a printer with
  AA_UPDATE_MOTOR_FIRMWARE and a power cycle: all four boards flashed, and
  every check, the moving ones included, passed.)*
- **FlashForge's board firmware is built in, so stock can always go back
  without a USB stick.** Every set in every FlashForge release found for the Creator 5
  and 5 Pro (FlashForge 1.7.8 to 2.0.2: six different sets) comes with
  Strata, with FlashForge's flash tools. Before putting stock back, the
  printer checks its saved copy, FlashForge's own copy and the built-in one
  against the stock files' checksums, uses the first good one and repairs
  a damaged saved copy from it. If FlashForge's flash tools are missing or a
  board refuses them, it tries the built-in ones. Works on boards already on
  the new firmware too, and when the printer has no record of its stock
  firmware. *(Tested with stand-ins for the boards and tools; the built
  files are checked byte for byte against FlashForge's. Not yet run on a
  printer.)*
- **If stock board firmware cannot go back, the printer says why and what to
  do.** It tries at three power-ons, then stops trying instead of re-flashing
  at every start. It names the board and what went wrong (the board did not
  answer, or Klipper cannot reach it after the flash) and shows that on the
  touchscreen at each power-on, with the next steps: BOARD_FIRMWARE_ROLLBACK
  once more, then FlashForge's stock firmware from a USB stick.
  BOARD_FIRMWARE_STATUS shows the same. *(Tested with stand-ins for the
  boards; the dialog is not yet seen on a printer.)*

### Changed

- **Pause is a park.** A pause pulls the filament back 3 mm, lowers the bed
  10 mm clear of the print (in a print by object, clear of the tallest
  object) and moves the head to the purge chute when that is safe; otherwise
  it pauses in place and says why. Resume gives back exactly the 3 mm: with no
  prime tower, as one push at the part after the bed is back up to the
  nozzle, the way the slicer primes a parked head; with a tower, as before. No
  purge. *(Tested statically; not yet run on a printer.)*
- **Resume heats one head at a time.** Only the head on the carriage is
  heated and waited for; the print carries on and the parked heads come back
  one after another, each starting when the last is at temperature. A head
  the print needs sooner is heated before it is picked up. The power supply
  never has all four heaters at full power at once. *(Tested statically; not
  yet run on a printer.)*
- **Faster tool changes.** Three changes take time out of the dock and
  pick-up:
  - Klipper's pause before each restart of motion is 0.1 s instead of 0.25 s,
    during a change only.
  - The head pulls the new tool back between the two lock stages at the
    stock firmware's speed, F4800 at accel 8000.
  - Once the lock has finished, the head leaves the dock at travel speed.

  Seating, unlocking, both lock stages and the depth check are unchanged.
  Each speed-up can be switched off in `[ff_toolchange]`; `fast_change: False`
  turns all three off. Every change now logs its time to klippy.log and the
  console, with the trips to and from the print shown separately. *(Run on a
  printer, 1757 timed changes: median 7.3 s print to print, from one head
  stopping to the next printing.)*
- **Home is the back left corner.** Homing from the screen, Mainsail or a
  `G28` you type now ends with the head parked at the back left (X0 Y256),
  the same place a finished print parks, instead of out front where it is easy
  to knock. Outside a print, homing also drops the bed to Z180 so the plate can
  be cleaned. Homing inside the firmware's own sequences (print start, tool
  calibration, filament load) passes `NOPARK=1` and is unchanged. *(Run on a
  printer.)*
- **A faster, simpler print start.** The bed heats while the first head warms
  in its dock to 60 degrees below its first-layer temperature, then one home
  (no second Z home once the bed is hot), the head is picked up once, and the
  slicer's own prime line runs. It is the same start with Prime on or off:
  the touchscreen's Settings → Printing → Prime switch (off out of the box)
  only adds one purge of the Prime length with the head just picked up, which
  then stays on for the line and the print. After the purge the head goes to
  the front-right start of the slicer's prime line, and the slicer takes over
  from there. No wipe, no cool-down, no trip back to the dock. A file's
  `CLEAN=1` or `CLEAN=0` overrides the switch for that print. A printer that
  already had Prime saved on keeps it on. *(Run on a printer, Prime off and
  on: first layer unchanged; with Prime on, a four-colour print went through
  its first tool change cleanly.)*
- **The chamber light comes on when a print starts.** Every print now turns
  the chamber light on as it begins and cancels any light-off left waiting from
  the last job, so the camera and timelapse always see a lit chamber. It stays
  on through the whole print and goes off ten minutes after the job ends, as
  before. *(Run on a printer: the light came on at the start of a print.)*
- **Klipper and Moonraker show their versions.** The screen's Printer Manager
  and Mainsail showed both as unknown, because the packaged copies carried no
  version. They now report Klipper's version and `v0.11.0`. *(Run on a
  printer with the first v2 test build. This build's Klipper reports
  `v0.13.0-ga1ea1e92`, the version of our own copy.)*
- **Klipper and the touchscreen are built from our own copies.** Klipper comes
  from github.com/A-to-PC/klipper, so fixes to Klipper's own files are made
  there instead of being laid over a download. The touchscreen program is
  built whole from our HelixScreen source with HelixScreen's own release
  steps, instead of being patched into a downloaded copy. It behaves as in
  1.3.0, and still sends no crash reports anywhere. *(Built and compared file
  by file with the 1.3.0 screen package: the same files, the same settings
  page; not yet run on a printer.)*

### Fixed

- **The print start with Prime on no longer loses steps.** After its purge the
  head was left at the purge chute, at the back of the bed, so the slicer's
  first move swung it the whole way to the front in one reversal. On a
  four-colour print that knocked the head out of position, and the first tool
  change could not seat the head in its dock. The head now hands over at the
  start of the slicer's prime line instead. *(Run on a printer.)*
- **The updater no longer offers an older Klipper as an update.** Klipper's
  package number ended in its commit code, and the package manager compared
  those codes to decide which was newer. 1.3.0's code happened to sort higher,
  so a printer on v2 was offered 1.3.0's Klipper as an "update", which would
  have undone v2's Klipper fixes. The number now carries the commit's date, so
  newer always means newer. *(Found on a printer after the v2 install; the new
  number checked against 1.3.0's with the package manager itself.)*
- **Skipping an object no longer shuts the printer down.** Cancelling an
  object from the screen or Mainsail could stop the printer with "Timer too
  close" about 37 seconds later. While skipping, Klipper read the rest of the
  file with nothing to slow it down, and the toolhead board missed a deadline.
  It now pauses briefly at least every 20 ms while it skips. Normal printing
  is unchanged. *(Run on a printer: two skips, no shutdown, 13 clean tool
  changes in the four minutes after the second.)*
- **Tool changes work while an object is skipped.** The skip filter also threw
  away the firmware's own moves when they passed over the skipped object, so a
  head could fail to dock, and pause, park and cancel could not move the head.
  Only the print file's moves are skipped now; tool changes, pauses and a
  cancelled print move normally. *(Run on a printer: a head docks and picks up
  normally after an object is skipped.)*
- **The level board no longer drops out after Klipper stops on an error.**
  When Klipper stopped before it had reset the boards (a typo in a config
  file, for example), FlashForge's level-board wake-up program waited forever
  and then sat on the board's line, so the next Klipper could not reach the
  level board until the printer was switched off and on. It now runs only
  when Klipper really did reset the level board, gives up after 10 seconds and
  never outlives Klipper. This happened on FlashForge's own board firmware
  too. *(Tested against Klipper's own reset code and in a real Klipper load
  test; not yet run on a printer.)*
- **Tuning the motors can no longer hang the mainboard.** When the motor
  resonance refine step worked out a negative phase for a ripple correction,
  the firmware sent it to the mainboard as a very large positive angle, and
  the mainboard's own maths to bring that angle back into range stalled the
  motor-control loop long enough to lose contact with the board in the middle
  of a move. Phases are now always sent inside the normal range. *(Found on a
  printer during calibration; fixed in our Klipper and the refine step then
  ran clean on the printer.)*
- **Motor resonance refine only keeps a result that is actually better.** The
  refine step started from fixed guesses instead of the values already on the
  board, searched too narrow a window around them, and could save a correction
  that was worse than no correction at all. It now starts from the board's
  current values, measures in both directions, and keeps a new correction only
  when it beats the old one both ways; otherwise it leaves the existing values
  alone. *(Fixed in our Klipper; run on a printer, where it saved two
  improvements and left the rest untouched.)*
## [Unreleased] — feed-only

Fixes published to the OTA feed but not yet in a tagged `.tgz` release. Each
bullet is one feed push; when this list reaches **five**, cut a release, fold
these into its versioned entry, and clear this section (see `docs/building.md`
→ "Feed-only fixes and the every-fifth release").

Nothing yet.

## [1.3.0] - 2026-12-16

No Purge Firmware is now **Strata Firmware**. The printer can report to an
Obico server for remote viewing and spaghetti detection, About splits into
HelixScreen and Firmware, a heated print pauses when the lid or door opens,
and a damaged USB package no longer costs you the firmware you have. Also
folded in: the feed-only fix since 1.2.0, already live on the OTA feed.
**1.3.0 is a USB install**; it is not offered as a network update.

### Changed

- **No Purge Firmware is now Strata Firmware.** The new name is on the
  startup screen, the USB install screens, Help & About → About Firmware, and
  the package file names (`Creator5Pro-strata-A-to-PC-...tgz`). The project
  moves to github.com/A-to-PC/strata-firmware; the old address forwards there.
  Nothing else changes, and an update installs over the old name as usual.
  *(Seen on the printer: install screen, startup screen and About Firmware.)*
- **The camera in Mainsail is the smooth live stream.** The firmware's camera
  was set up to refresh by taking snapshots 15 times a second, which looks
  choppier than the camera's own stream. It now plays the live stream. A
  printer that also kept a second camera entry from an older install showed
  the same camera twice; that entry is removed by hand (Mainsail → Settings →
  Webcams) or left alone, as you like. *(The printer serves the live stream;
  not yet watched in Mainsail.)*

### Added

- **Obico runs on the printer.** The Obico agent now ships with the firmware,
  so the printer can report to your own Obico server (or obico.io): remote
  viewing, notifications and failure detection. Nothing extra to install. To
  link it, choose **Link New Printer** on your Obico server, then on the
  touchscreen open Settings → Connection → Obico, type the server's address
  and the 6-digit code, and press **Link**. **Unlink** stops it again. Until
  it is linked, the agent does not run. The camera goes to Obico as snapshots.
  Crash reports to obico.io are switched off. From Mainsail or the console,
  `OBICO_LINK SERVER=<address> CODE=<6 digits>` does the same as the screen.
  Needs the matching HelixScreen build for the touchscreen screen. On the
  Obico server's Manual Linking page, click **6-digit verification code** to
  get the code (the box asking for a One-time Passcode is not this one).
  The printer only needs to reach the server, not the other way round, so a
  server on another subnet or in a DMZ works. The link survives a USB update.
  The agent uses about 28 MB of memory and under 2% of one core. *(Linked and
  online with a real self-hosted Obico server.)*
- **About is now two entries: About HelixScreen and About Firmware.**
  Settings → Help & About keeps HelixScreen's own About screen unchanged and
  adds **About Firmware**, which shows this firmware's name, version, build,
  maker and website. Needs the matching HelixScreen build; an older one
  ignores the new firmware file and shows the single About entry as before.
  *(Seen on the printer.)*
- **Opening the lid or the front door pauses a heated print** (Creator 5 Pro).
  While the chamber heater is on during a print, opening either one pauses the
  print and the touchscreen says so: "The lid was opened while the chamber is
  heated, so the print was paused. Close it, then press Resume." Nothing
  resumes on its own. An unheated print, or the plain Creator 5, carries on
  as before. Stock firmware had this; it is back. To turn it off, add
  `[gcode_macro _FF_DOOR_CFG]` with `variable_door_pause: 0` at the end of
  `printer.cfg`. *(Tested in the config tests; not yet tried on the printer.)*

### Fixed

- **Klipper runs at real-time priority again, as it does on stock**. Stock firmware puts Klipper's main
  thread at real-time priority so nothing else on the printer can hold it up.
  The helper that does it looks for Klipper where stock keeps it, not where
  this firmware runs it, so it never found it and Klipper ran at normal
  priority. Klipper's start script now raises its own priority, the same
  thread and the same level as stock. *(Seen on the printer.)*
- **HelixScreen's AFC settings read this firmware's own AFC file.** HelixScreen
  looked for AFC's settings in the files AFC's own installer writes, which this
  firmware does not use, so every setting on its AFC screen sat at "Loading
  configuration...". It now finds
  whichever file holds the `[AFC]` section. A setting this firmware does not
  configure says "Configuration not available" instead of waiting forever.
  A change saved there is replaced by the next firmware update. Needs the
  matching HelixScreen build. *(Seen on the printer: HelixScreen's log shows
  it finding and reading the settings.)*
- **A damaged USB package no longer costs you the firmware you have.** The USB
  installer removed the old install before unpacking the new one, so a file
  that was cut short or damaged left the printer with half a firmware, and the
  log still said "installed". It now unpacks beside the old install and swaps
  it in only once the unpack has worked. If it fails, the printer keeps what
  it had, the screen says NOT INSTALLED, a note on the stick says what to do,
  and the printer boots as before. USB installs only; an update over the
  network is unchanged. *(Tested in the printer replica; not yet tried on the
  printer.)*

## [1.2.0] - 2026-12-16

The touchscreen now says when an update is waiting, both kinds of install
show a progress bar, and starting a big print no longer shuts the printer
down. Also folded in: the four feed-only fixes since 1.1.2, already live on
the OTA feed.

### Added

- **The touchscreen tells you when an update is waiting.** When the update
  check finds something (the twice-daily one, or **Check for Updates**), a
  notification lands on the bell: "2 updates are waiting. Tap to install."
  Tapping it opens Settings → Updates with the install question already up;
  nothing installs until you say yes. An update found while the screen was
  still starting up is picked up too, and Settings → Updates shows the
  waiting count without anyone pressing Check.
- **A progress bar for updates over the network.** While **Install Update**
  runs, a bar under the row fills one step per package, and the line under it
  names the package: "Installing 3 of 6: anvil-klipper".
- **A progress bar for USB installs.** While the stick installs, the screen
  shows "Installing..." and "DO NOT POWER OFF" with a bar that fills as the
  new firmware's files are unpacked. Before, one still picture stayed up for
  the whole install. The bar is drawn when the package is built, so the
  printer only copies pictures to the screen and the install takes no longer.

### Changed

- **Every park ends 3 mm back, no exceptions.** One
  setting, `park_retract` (3) in `ff-filament.cfg`, now sets how far back the
  filament is left at every stop, matching the slicer's 3 mm toolchange
  park, so whenever a head next prints the slicer's give-back lands it
  exactly at the tip. Without the tower that matters at every stop: miss one
  and that head starts its first line a little short or a little blobby.
  Changed: the start prime and the Purge button pulled back 5 (now 3);
  **pause** pulled back nothing, and Resume gave nothing back (now 3 out and
  the same 3 back, which also covers a filament change during a pause);
  a **cancel** left it 1 mm back, because the slicer's end G-code never runs
  (now 3; a finished print still gets the slicer's 2 plus 1 from END_PRINT);
  the **pressure-advance calibration** left the melt at the nozzle (now 3).
  Loads end 3 mm back too (see Fixed). END_PRINT no longer tries to move
  filament on a cold head, which used to stop a cancel-after-a-long-pause
  before it docked. The slicer's start G-code has to push back 3, not 5
  (`G1 E5` → `G1 E3`) to match.
- **"Initial purge" is now "Prime".** A four-head printer never needs a
  colour purge; the start-of-print step only primes each nozzle and wipes it
  so the first line flows. The touchscreen rows now read **Prime** and
  **Prime length (mm)**, and the macro description and console replies say
  "prime". Wording only: the `SET_INITIAL_PURGE` command and its saved
  variables keep their names, so saved settings and any app or slicer that
  sends it carry on unchanged. This release's touchscreen build also changes
  the out-of-range warning, which still said "Purge length" on the feed.

### Fixed

- **Starting a big print no longer shuts the printer down.** A large file
  sliced without a prime tower could stop the printer with "MCU 'mcu'
  shutdown: Timer too close" right as the print began. We saw it using Upload
  and Print from Kobra Slicer with a 28 MB single-colour file.
  The cause was the print-start check, which read the whole file looking for
  a prime tower the slicer had switched off. On the printer that took over 7
  seconds, long enough for Klipper to lose count of the board's clock. It now
  skips the search when the tower is off, and never reads more than 8 MB when
  it is on. The same file now takes 0.2 s instead of 7.4 s, and the settings
  read from it are unchanged. Confirmed on the printer: the same file, sent
  with Upload and Print, now starts without a fault. `anvil-klipper` only.
- **`CLEAN=0` works again.** A file whose start gcode says
  `START_PRINT ... CLEAN=0` skips the prime and wipe for that print only;
  otherwise the Prime setting decides, as before. v1.0.0 had dropped it while
  the docs and tests still promised it. klipper-config only.
- **Filament load ends 3 mm back, not 5.** Both loads, idle and paused
  mid-print, pulled the filament back 5 mm, but the slicer only pushes 3 mm
  back when that head next prints (its toolchange park). The 2 mm gap starved
  the first bead after every filament change for a split second. The load
  retract (`variable_print_retract`) is now 3, matching the slicer's park and
  the end-of-print retract. klipper-config only.

## [1.1.2] - 2026-12-15

Three HelixScreen fixes (false filament warning, dead accelerometer-calibration
buttons, a too-small light bulb), plus the four feed-only firmware fixes since
1.1.1 folded into a tagged `.tgz`. The screen fixes ride in the HelixScreen
binary; the firmware fixes were already live on the OTA feed.

### Added

- **Persistent SSH host keys.** dropbear no longer regenerates its host key on
  every boot. The key is kept in `anvil-data` (surviving both an OTA upgrade
  and a USB reflash), so `ssh`/`plink`/Mainsail tooling stops greeting you with
  a "host key changed" warning after every power cycle. `anvil-core` only.
- **Chamber light turns off 10 min after a print.** The light stays on through
  the whole job (the camera and timelapse need it), then goes dark ten minutes
  after the job finishes or is cancelled, so it isn't left burning for hours.
  Boot-on and the home-screen light switch are unchanged — tap it back on any
  time and it stays on until the next job ends. `anvil-klipper-config` only.

### Changed

- **The toolhead parks at the back-left corner after a print.** When a job
  ends or is cancelled, the head docks its tool and then travels to the back-left
  corner (X0, Y256 — just short of the Y max) instead of stopping on the safe
  line directly in front of the tool docks — so it is out of the way of the bed
  and the docks when you reach in to clean. Only runs when the axes are homed, so
  an error-path cancel is unaffected. `anvil-klipper-config` only.
- **The home-screen light-bulb icon is larger.** The bulb is the tile's primary
  glyph and read too small at the shared icon size; it is now one size step
  bigger. HelixScreen only.

### Fixed

- **Accelerometer calibrations run from the touchscreen again.** Settings →
  Printer → Accelerometer → Calibrate X / Y / All now actually start the
  resonance run, and Save on the results writes the new shaper into
  `printer.cfg` and restarts Klipper to apply it. Before, the buttons
  responded to the tap and did nothing: the
  calibrator was never wired up when the screen was opened from there, so every
  run failed silently. Both the Accelerometer chip and the Advanced row now go
  through one shared opener, so neither door can drift again. HelixScreen only.
- **No false filament warning at print start.** A lane that has never been
  weighed or linked to Spoolman no longer trips the print-start weight check —
  an un-measured lane now reads as "unknown" instead of "empty". A metered lane
  still warns correctly when it is genuinely low. HelixScreen only.
- **Chamber light-off now actually arms, and its delay is adjustable.** The
  first build of the auto-off above shipped without the line in `END_PRINT`
  that starts the countdown, so the light never went off; this restores it. The
  delay is now a setting — `variable_off_delay` on `[gcode_macro _FF_LIGHT]`, in
  seconds — that you can restate in `printer.cfg`: raise it, lower it, or set it
  to `0` to keep the light on after a job (boot-on and the home-screen switch
  stay as they were). Default is still 10 minutes. `anvil-klipper-config` only.

## [1.1.1] - 2026-12-15

### Added

- **Update buttons on the touchscreen.** Settings → Updates now has a
  **Check for Updates** row and an **Install Update** row, so updating no
  longer requires typing a command. Check shows what's waiting right under
  the row ("2 package(s) waiting", "up to date"); Install asks for
  confirmation first, shows the firmware's progress as it goes, refuses
  mid-print, and tells you when to power cycle. The console macros still
  work exactly as before — the buttons send the same ones.
- **"Check for Updates Automatically" toggle**, right under those rows. Off
  means the twice-daily automatic check goes quiet — for people who prefer
  to read the release notes and decide for themselves. Checking by hand
  always works, and nothing ever installs on its own either way. The choice
  survives updates and even a USB reflash.
- A firmware update check now mentions where the release notes are.

### Fixed

- Pressing Install when the printer is already up to date now says
  "nothing to install" instead of claiming an install happened and asking
  for a needless power cycle.

## [1.1.0] - 2026-12-15

### Added

- **Over-the-air updates.** The printer now checks the package feed twice a
  day (it never installs on its own) and says in the console when something
  is waiting. `UPDATE_FIRMWARE` — from the touchscreen's macro list or the
  Mainsail console — installs it: refuses mid-print, downloads only the
  packages that changed instead of the whole 58 MB image, keeps the owner's
  files (HelixScreen settings included, which a bare `apk upgrade` would have
  clobbered), and asks for one power cycle to finish. `CHECK_FIRMWARE_UPDATES`
  asks without changing anything. Under the hood this turns on the apk feed
  machinery the firmware always shipped: the feed is served from GitHub Pages
  (`https://a-to-pc.github.io/apk`), every package and the index are now
  **signed** and a printer refuses what its key cannot verify, and apk gets
  working HTTPS by pointing OpenSSL at the CA bundle HelixScreen already
  carries. Installing this release by USB stick is what delivers the key and
  the feed URL; updates after it can arrive over the network.

### Fixed

- Moonraker's shipped configuration now reaches the live config directory on
  a network update, the same way the USB installer has always applied it
  (`moonraker.conf` is the package's and follows the release;
  `moonraker-custom.conf` stays yours and is never rewritten).
- **The two error messages at every boot are gone.** "1 new hardware
  available" fired because the screen's expected-hardware list for both
  Creator 5 models was missing `heater_fan dc24v_ctl` (and, on the plain
  Creator 5, most of the machine's real fans and sensors — the lists now
  match what the config actually declares, cross-checked against stock
  firmware); telling the screen to ignore the fan never silenced it, because
  ignored items are not consulted when deciding what is "new". "Could not
  analyze PRINT_START macro" fired because the shipped configs sat in
  Moonraker's config directory as symlinks, which Moonraker refuses to serve
  (HTTP 403), and one refused file aborted the screen's whole analysis. They
  are real files now; as a bonus the touchscreen can finally read the start
  sequence and offer its print options. Confirmed on hardware: hardware
  validation reports no issues, and the analysis completes on the first try.
- The firmware packages now ship the `gcode_shell_command` Klipper module the
  update macros are built on. A 14 Dec pre-release build carried the config
  that uses it without the module itself, which halted Klipper at boot —
  caught on our own printer, never released.

## [1.0.1] - 2026-12-15

### Fixed

- The touchscreen clock, again -- with an apology. 1.0.0 claimed this fixed,
  and it was not: that fix was verified over ssh against the wrong C library
  and the screen stayed on UTC. The screen app turns out to be a fully
  static binary whose C library (musl) never reads the TZDIR variable the
  1.0.0 fix relied on -- it searches only three fixed paths for a timezone
  database, and the printer has none of them. The UI service now links
  `/etc/zoneinfo` (one of those three paths, on the printer's writable
  `/etc` partition) to the timezone database HelixScreen already ships.
  Verified live on a Creator 5 Pro: the screen process began stamping its
  log in Sydney time the moment it restarted under the link.

## [1.0.0] - 2026-12-14

First public release of No Purge Firmware (by A to PC), built for both the
Creator 5 and the Creator 5 Pro. It brings the Creator 5 Pro toolchanger to
reliable multi-colour printing -- the far-dock pickup, lock-stage and recovery
fixes below, torture-tested past a thousand toolchanges -- on top of the
initial-purge setting, the `RESUME`-after-load fix, AFC filament management and
the current upstream feature set. The touchscreen clock and the end-of-print
bed drop are fixed here too. Nothing in the 1.x line was published before this:
earlier bench builds labelled 1.0.0 and 1.1.0 never left the workshop, so this
release gathers all of that work under one version.

### Validated on hardware

- The toolchanger was torture-tested on a Creator 5 Pro before this release.
  First a miniature four-colour figure at 0.12 mm -- a swap every 15-25
  seconds, a dot of colour here and a dot of colour there, 78 toolchanges
  observed with every dock latching first try (the part itself was abandoned
  to deliberately wrong temperatures; the machine never put a foot wrong).
  Then the real exam: four Benchies printed by layer, one head per boat, four
  colours, 1,197 toolchanges in a single 6.5 hour job. That print was still
  on the bed and printing cleanly at the time of this release, past 600
  consecutive toolchanges with zero pickup, dock or verification failures --
  none of the far-dock (T2/T3), lock-stage or dock-position faults fixed below
  recurred, and all four Benchies came out clean.

### Fixed

- The touchscreen clock now shows local time. The timezone dropdown always
  worked -- its choice was saved and re-applied on every boot -- but the
  rootfs gives glibc nothing to resolve a zone name against, so every choice
  fell back silently to UTC. On a 12-hour face, 11 hours slow reads as "an
  hour fast", which is how it was misdiagnosed for weeks. HelixScreen ships
  its own zoneinfo bundle for exactly this; the UI service now points TZDIR
  at it, so the dropdown means what it says, daylight saving included. The
  system clock stays UTC (no RTC; ntp each boot) -- Mainsail and the logs
  are unchanged.
- Toolchanger now reliably picks up the far docks (T2 and T3). The grab
  sequence had dropped the stock 20 mm pull-back between the two lock stages,
  so both stages ran with the tool fully seated and the ball sitting too deep
  for the cam to catch: the near docks (T0/T1) latched anyway, but the far ones
  failed verification (`in_dock=True grab_sensor=False`, firmware errors
  E0052/E0054) and paused the print. A bed-in pull-back (`lock_bed_distance`,
  default 20 mm) now draws the ball up into the cam's catch before the second
  stage tightens, then lets that stage finish during a gentle retreat — the
  same trajectory the simulator already modelled. Confirmed on the machine
  for T2. `lock_bed_distance: 0` restores the old fully-seated locking.
- T3's dock position corrected. The factory calibration stores T3's dock_x
  0.39 mm short of the other docks (296.643 vs 297.034), and at that X the
  head never seats far enough to latch, bed-in or not. A new per-dock
  `dock_x_offset` option (ships as `0, 0, 0, 0.391388`) adds the correction
  on top of the imported factory value, which stays untouched in printer.cfg.
  The corrected position was proven by hand on the machine.
- The second lock stage now completes before the carriage leaves the dock.
  `FF_MOTOR_GRAB2`'s 1.5 s gear tighten was fired asynchronously and
  overlapped with the withdraw, so the head was dragged out while the cam was
  still closing — stock waits this stage out, and the overlap gave away the
  margin that let a slightly fouled head still be captured. Now `SYNC=1`:
  the tighten finishes at the bed-in stop, exactly as stock supervises it.
- PA calibration no longer poisons the next toolchange. The sweep parks over
  the chute and hard-latches the X/Y drivers so the ladder goes nowhere -- but
  the extruder's hammering drifts the dead carriage (3.25 mm measured via the
  grab-sensor fire point, 2026-12-13), and the exit path only *replayed* the
  parked position with SET_KINEMATIC_POSITION: dead reckoning. Every dock was
  then 3 mm off until the next G28, so the pickup after a PA run seated
  shallow and failed E0053 with the clamp closing on air. ff_pa now re-homes
  X and Y the moment the sweep releases the drivers.
- The lock can no longer fire at a fake depth. The grab sensor is a contact
  plate that is pressed 6.3-7.3 mm before full seat on every dock (measured),
  so the grab now checks it at the contact boundary (5 mm out): not pressed
  there means the commanded position is a lie or the dock is obstructed. The
  carriage backs off, re-homes X/Y once and retries; a second failure is a
  refusal (E0051+tool), not a blind clamp.
- Lock motor accelerations restored to stock (1.5 / 1.0 / 1.5; the fork ran
  them 25% harder to shave time off toolchanges). On the release's
  STOP_ON_ENDSTOP stroke a harder brake stops shorter past the trigger,
  parking the cam closer to the spring side of its open detent — warmed up by
  a couple of cal prints, the clamp could creep back shut in the seconds
  between docking one head and picking up the next, and the pickup then
  pushed the head against the dock wall with the balls locked (no click, no
  seat). Watched happening live on T2 on 2026-12-13 and gone at stock values:
  validated cold with full manual cycles and a 21-move carried bed tour on
  all four docks, then SELECT_TOOL T0→T3 end to end on the shipped build.
- Release failures are now caught and retried instead of silently corrupting
  the lock. `FF_MOTOR_RELEASE`'s unlock stroke was fired with `SYNC=0`
  (fire-and-forget), so when the gear missed its endstop the error surfaced
  asynchronously where nothing was listening: the module's 3-send retry — the
  port of the app's supervised `MOTOR_RELEASE` — was dead code, the carriage
  withdrew while the gear was still turning, and the gear parked at an
  arbitrary angle. From there every stage-1 grab started from a wrong
  reference and pickups failed on every dock (E0051–E0054, with the audible
  clamp clicking) until a successful mated release happened to re-reference
  the gear; power cycles cannot fix it because the angle is mechanical. This
  exact cascade — one missed release endstop followed by pickup failures on
  previously good docks — is on record in printer.log from 2026-12-13 and was
  reproduced and recovered by hand on the machine. Now `SYNC=1`: a missed
  endstop raises into `ff_toolchange._release`, which re-issues the release
  up to 3 times per attempt exactly as the stock app did.
- `RESUME` after a filament load no longer crashes the mounted head into the
  docked tools. After a load the head is parked at the purge chute (back
  right), and `BASE_RESUME` restored the pause point in one diagonal line
  across the dock area, skipping steps and shifting the layer. `RESUME` now
  steps out of the chute (X then Y) first, so the restore move stays clear of
  the docks. Creator 5 and Creator 5 Pro.
  ([#45](https://github.com/Klipper4FlashForge/firmware/issues/45))
- A toolchange no longer returns to the print with the new head still
  heating. AFC moved the head back over the part as soon as it had grabbed the
  new head, so the nozzle reached temperature above the model and left blobs
  on it. The head now waits at the dock exit for the temperature the file
  already set, then returns. See the upstream report,
  [AFC-Klipper-Add-On #872](https://github.com/AFCProject/AFC-Klipper-Add-On/issues/872).
- The factory XYZ calibration import marker now lives in persistent
  `/usr/data/anvil-data` state, so reinstalling firmware does not reconsider
  or repeat the stock-JSON import. Upgrading migrates the marker from its old
  location before the payload tree is wiped.
- An AFC toolchange (`T0`..`T3`) no longer shuts the printer down with
  "Timer too close" right after the grab. AFC wrote its statistics to
  Moonraker with blocking requests while the moves back to the print were
  queued; the updated AFC runs those writes on its background thread.
- HelixScreen's tool remap sent `ASSIGN_TOOL`, which this firmware refuses.
  With AFC present HelixScreen runs its AFC backend, which remaps through
  `SET_MAP` instead. Not yet confirmed on a printer.

### Added

- Initial purge on/off. `variable_initial_purge` in `ff-filament.cfg` is the
  persistent setting — `1` (default) runs the stock pre-print nozzle
  purge+clean from `START_PRINT`, `0` skips it for a towerless or slicer-primed
  workflow. `SET_INITIAL_PURGE ENABLE=0|1` flips it for the session, and
  `LENGTH=<mm>` sets how much the purge extrudes (`variable_purge_length`,
  50 mm default). The purge on/off is a printer setting, not a slicer parameter.
  Creator 5 and Creator 5 Pro. See [Filament and spools](docs/filament-and-spools.md).
- Bed-mesh probing lifts 2 mm above the previous trigger instead of back to one
  fixed height before every point, which shortens `BED_MESH_CALIBRATE`
  noticeably. The first move still goes to Z 5, and a calculated height under
  Z 1 falls back to Z 3. `FF_BED_MESH_STATUS` shows the settings; they are the
  `[ff_bed_mesh]` section of `ff-print-macros.cfg`. Contributed by
  [@nielssedat](https://github.com/nielssedat) in
  [#29](https://github.com/Klipper4FlashForge/firmware/pull/29).
- `ADAPTIVE_MESH` and `DEFINE_PRIME_TOWER_OBJECT` for a slicer profile whose
  start G-code calls them: the mesh is probed only over the objects and the
  prime tower, the first tool is grabbed and the print offset set after it.
  Set `variable_defer_mesh: 1` on `FF_BEFORE_PRINT_START` to have `START_PRINT`
  leave those steps to the file. `ADAPTIVE_MESH_TOGGLE` (a Mainsail tile) turns
  adaptive probing off to load the saved `MESH_DATA` instead. Not on by
  default; nothing changes for a profile that does not call them.
- `printer.ff_print` reports the active plate's prime tower: position, size,
  brim, rotation and measured outline.
- AFC (the AFC-Klipper-Add-On) runs over the toolchanger, one lane per head.
  `SET_MAP` prints any slicer tool number on any head and is remembered across
  restarts; `SET_RUNOUT` names a backup head that takes over when a spool runs
  out mid-print; `SET_SPOOL_ID` gives each head its own Spoolman spool, made
  active whenever that head is picked up. Mainsail's AFC panel and
  HelixScreen's AFC backend drive all three. Installs and loads in the
  replica; not yet run on a printer. See
  [Filament and spools](docs/filament-and-spools.md).
- Gentler return to the print after a tool change: `[AFC] z_hop` lifts the
  old head before it leaves the print and brings the new one back at that
  height, `[ff_toolchange] dock_retract` pulls filament back while the new head
  is still seated in its dock so it does not string, and `dock_unretract`
  gives part of it back once AFC has put the head over the print. All zero as
  shipped, which changes nothing. The Z-hop and in-dock retract came from
  [#29](https://github.com/Klipper4FlashForge/firmware/pull/29) as
  `restore_z_hop`/`restore_retract`; under AFC they keep their effect under
  these names.

### Changed

- HelixScreen is updated to v1.2.0-beta.1-creator5 (upstream 1.2.0-beta.1).
  It brings the upstream Creator 5 fixes from
  [#38](https://github.com/Klipper4FlashForge/firmware/issues/38): its own
  Creator 5 / 5 Pro printer image, correct print-history times, and no stale
  temperatures or position after a Klipper restart. Also new: a tool-offset
  step in the setup wizard and a filament panel organised by tool. A beta;
  not yet run on a printer.
- `START_PRINT` starts heating the bed before the first homing instead of after
  it, so the bed is closer to temperature when the nozzle clean ends.
- XYZ tool calibration now verifies plate removal with two non-contact
  carriage-probe readings before approaching the under-bed station, performs
  that check only once per run, and measures each nozzle at 200 C. Use
  `CALIBRATE_TOOL_OFFSETS TOOL=<n>` for a station plus one-tool run; `TEMP=`
  overrides the calibration temperature.
- AFC is updated to its 2026-09-16 DEV revision and multiple mapping is
  enabled: several slicer T-numbers can now select the same physical head.
  AFC now performs its own Moonraker writes off Klipper's reactor, replacing
  this firmware's `ff_afc` compatibility hook.
- `T0`..`T3` and `M104`/`M109 T<n>` follow AFC's map. The print-start tool
  check, calibration check and nozzle clean act on the heads the map picks.
  `SELECT_TOOL T=<n>` still selects a head by its own number.
- Filament load, unload and the pre-print nozzle clean take a head's
  temperature from AFC's record of what is in it (its own temperature, else
  the material table by its material). The fixed `tool_material` list is
  gone; with no material recorded the clean falls back to the print's
  `NOZZLE=` temperature instead of assuming PLA. AFC heats from the same
  material table.
- The presence switches' runout now belongs to AFC: a backup head, or a
  pause. Clogs still pause through the motion sensors as before.
- The end-of-print bed presentation drop is capped at Z180. The app's tiers
  (150/200/256.8 by ending height) sent any print taller than 150 mm -- or any
  slicer end-gcode that had already lowered the bed -- all the way to the
  floor, leaving no room underneath. Now a print ending below 100 presents at
  150 and everything else at 180, keeping ~77 mm of under-bed clearance. An
  end-gcode that already lowered the bed to 180 is left where it is instead of
  being doubled down to the floor.

### Removed

- `INITIALIZE_TOOLCHANGER`, `SET_TOOL_TEMPERATURE`, `VERIFY_TOOL_DETECTED`,
  `SELECT_TOOL_ERROR`, `ASSIGN_TOOL`, `TOOLCHANGE INDEX=`, the
  `RESTORE_AXIS=` parameter and `[ff_toolchange] restore_axis`/`restore_*`
  (see `z_hop` and `dock_retract` above). Nothing sends them with AFC present;
  `SELECT_TOOL T=<n>` on the mounted head replaces `INITIALIZE_TOOLCHANGER`
  as the recovery after an aborted change.

## v20260827f-melitopol — 2026-09-24

### Added

- Fluidd is available beside Mainsail at `http://<printer-ip>:81/`, using the
  same Moonraker API and webcam proxy.
- Custom `*.sh` files in `/usr/data/anvil-data/scripts` run in filename order
  during boot, survive updates, and write `/usr/data/logs/custom-scripts.log`.

### Changed

- The normal boot screen says that Reforge is starting, names Moonraker and
  Klipper while it waits, and advances its progress bar through a complete
  normal boot instead of describing every boot as printer setup.
- Mainsail is updated to 2.19.0. Both web interfaces now return their SPA
  shell for client-side routes while keeping API routes behind Moonraker.
- Filament load and unload use the selected tool's saved material and shorter,
  overridable feed lengths; loading finishes with a retract.
- The X and Y rotation distances are both 40.4.

### Fixed

- Upgrading removes FlashForge's obsolete `[output_pin DC24V_CTL]` section
  when present, before the mod configures PA3 as a heater-following 24 V
  control.
- Object cancellation keeps extrusion and retraction history separate for
  every tool instead of carrying one tool's adjustment into another.

## v20260827e-melitopol — 2026-09-11

### Added

- The installer refuses to install on a printer running FlashForge firmware
  older than 1.9.6, and says to install FlashForge's current firmware first.
  On those releases the board firmware and Klipper do not agree, the MCU never
  connects, and the printer comes up with no Klipper and no screen — which
  looks like a bad flash rather than a mismatch. Nothing is written to the
  printer when the gate refuses: it puts the reason on the panel, leaves
  `anvil-NOT-INSTALLED.txt` on the USB stick, and the printer boots as it did
  before. A version it cannot read is installed on, as before.

### Changed

- Klipper's and Moonraker's config now live in Reforge's own directory,
  `/usr/data/anvil-data/config`, seeded once on the first install with a copy
  of `printer.cfg` and the config files beside it. FlashForge's
  `/usr/data/config` is not written to at all from here on.
- Moonraker's data path moved to `/usr/data/anvil-data`, which is what puts its
  config in that directory — `moonraker.conf` and `moonraker-custom.conf` moved
  with it, and Mainsail's config editor now shows the live files. Prints and
  logs stay in `/usr/data/gcodes` and `/usr/data/logs`; the job-history
  database is moved across once, by the service, while Moonraker is stopped.

  On a printer coming from an older Reforge, whatever that release put in
  `/usr/data/config` stays there — the stock files it replaced were not kept,
  so there is nothing to restore them from. Stock's own installer force-copies
  its `printer.base.cfg` back on every flash, which is what repairs that
  directory.

### Fixed

- Flashing the stock FlashForge package back over Reforge no longer leaves the
  printer with a Klipper config it cannot resolve. `/usr/data` is the data
  partition, so a stock flash does not clean it: the symlinked
  `printer.base.cfg` and the `ff-*.cfg` beside it used to outlive the mod, and
  Klipper treats an `[include]` that points at a removed `/usr/data/anvil` as
  fatal. Calibration and config edits made under Reforge stay in Reforge's
  directory and come back with it; a stock flash returns the machine to the
  `printer.cfg` it had before.
- FlashForge's `chelper` is put back on a printer that took one of the two
  releases whose software component carried our Klipper (`v20260827` and
  `v20260827b`). Those replaced `/usr/prog/klipper/klippy`, and a stock flash
  restores `c_helper.so` but not the `chelper/__init__.py` that declares what
  is in it — ours takes a fourth argument for `extruder_set_pressure_advance`,
  so a printer flashed back to stock failed at the first extruder. The whole
  directory is restored, with `c_helper.so` left newest so their own
  `check_build_code` does not send klippy to a compiler no printer has. Only
  on machines running FlashForge 1.9.7 or older, which is the firmware this
  copy came from; a newer one is left alone.
- A printer that took an earlier release has FlashForge's `klipperDaemon` put
  back for it. That file is the one thing a stock flash cannot restore — their
  package carries no copy — so a machine whose copy was replaced could not be
  returned to stock at all. `anvil-core` now ships FlashForge's own and
  restores it on every install and every `apk upgrade`, so one update is
  enough; owners who have already rolled back are served by the package at
  [Klipper4FlashForge/stock-recovery](https://github.com/Klipper4FlashForge/stock-recovery).
- Going back to stock works again. The mod no longer replaces
  `/usr/prog/klipper/klipperDaemon` with a shim of its own. That link was the
  one thing a stock FlashForge flash could not undo — their package carries no
  `klipperDaemon` to copy over it — so stock's `start.sh`, whose last line is
  `klipperDaemon start`, ran the mod's shim, whose `start` does nothing by
  design. The printer came back from a stock flash with a working screen and
  no Klipper behind it, however many times stock was flashed. Nothing on a
  modded machine called that file: our own `start.sh` replaces stock's and
  asks s6-rc, FlashForge's `firmwareExe` execs only `start.sh`, and Moonraker
  runs with `provider: none`. Printers that already took an earlier release
  still carry the link and are repaired by the package at
  [Klipper4FlashForge/stock-recovery](https://github.com/Klipper4FlashForge/stock-recovery).

## v20260827c-melitopol — 2026-08-27

### Added

- HelixScreen’s Filament page now follows the selected tool for material,
  spool, temperatures, loading, and retracting.
- Installed packages record the Reforge APK feed location for future updates.

### Fixed

- A selected tool with no resolvable heater is logged and ignored instead of
  heating the wrong hotend.

## v20260827d-melitopol — 2026-08-27

### Added

- HelixScreen pressure-advance calibration integration and per-tool Z
  correction selection in the tune overlay.

### Fixed

- Pressure-advance calibration restores the previous heater target, including
  when a sweep fails partway through.
- Calibration documentation now explains that results belong in the slicer’s
  filament profile rather than being saved to `printer.cfg`.

## v20260827-melitopol — 2026-08-27

### Added

- s6-rc supervision for the web stack, camera, Moonraker, Wi-Fi, and related
  services, with readiness checks based on actual service readiness.
- A printer-local CPython 3.13 runtime for Moonraker with working SQLite.
- CPU priority controls that let Moonraker and the camera yield to Klipper.
- HelixScreen settings persistence across firmware updates.

### Changed

- Reforge owns and starts the camera and web stack rather than stock
  `firmwareExe`.
- Startup retries until MCU boards answer and shows boot progress.

## v20260825b-nova-kakhovka — 2026-08-25

### Fixed

- `TOOL_OFFSET_CALIBRATE` no longer shuts Klipper down on completion.

## v20260825-nova-kakhovka — 2026-08-25

### Added

- First-boot import of factory per-unit calibration into Klipper config.
- Toolchanger-aware calibration, status commands, and safe plate checks.
- An update path that preserves the root password and user configuration.

### Fixed

- Release builds can no longer silently fall back to the stock Klipper tree.

## v20260824-nova-kakhovka — 2026-08-24

### Added

- USB packages for Creator 5 and Creator 5 Pro with model guards.
- Current Klipper with Creator 5 toolchanger support, Mainsail, Moonraker,
  HelixScreen, camera streaming, Wi-Fi, and root SSH.
- Stock slicer compatibility through `[ff_print]`, `START_PRINT`, and
  `END_PRINT`, including preparation, mesh loading, nozzle cleaning, tool
  checks, and safe cancellation.
- Tool-aware filament load, unload, purge, runout, and clog handling.
- Automatic pressure-advance calibration and VFA calibration support.
- Timelapse support, signed APK packages, pinned inputs, and Docker plus
  printer-replica QA.

### Known release issue

The original packages were withdrawn because they could install a mixed
Klipper tree. Use the rebuilt release or a later release; see its release note.

## Project start — 2026-08-20

- Initial reverse-engineering notes and USB-installable firmware builder.

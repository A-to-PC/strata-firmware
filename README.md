<p align="center">
  <img src="docs/strata-logo.png" width="240" alt="Strata Firmware logo: a print head laying down filament in layers like rock strata">
</p>

# Strata Firmware

**Custom firmware for the FlashForge Creator 5 and Creator 5 Pro, by A to PC.**

Four heads with no purge added by the firmware, faster tool changes, and a printer you can drive
from your phone, your browser or the touchscreen. It installs from a USB
stick the same way a FlashForge update does: no opening the case, no
soldering, no computer skills needed to get started.

**[Download from the Releases page](https://github.com/A-to-PC/strata-firmware/releases)**
: one file for the Creator 5, one for the Creator 5 Pro.

## Every feature at a glance

**Less waste, faster prints**

- ♻️ **No colour purge from the firmware.** Four heads, four colours, nothing dumped in the bin.
- ⚡ **Tool changes in about 3.5 seconds print to print**, every one timed and logged.
- ↕️ **Tool changes stay clear of the print.** The head stays lifted until it is over where it prints next.
- 🚀 **A faster print start.** One home, one pick-up, no purge. Optional Prime if you want it.
- ✂️ **Skip a failed part, keep the rest.** Cancel one object; the others print on.

**Looks after itself**

- ⏸️ **Pause, resume and cancel** from the screen or the browser, any time.
- 🧵 **Runout and clog detection.** Pauses at the head that ran out.
- 🅿️ **Parks out of the way.** Back left after every print and every Home; the bed drops for plate cleaning.
- 💡 **Chamber light on at print start**, off by itself 10 minutes after.
- 🌬️ **Fans that look after themselves.** Mainboard fan always on and quiet; chamber fans only when the chamber needs it.
- 🎚️ **Steady heaters.** No more heaters dropping out for a second in every six; the bed is fully hot before levelling; the Pro's chamber heater runs at full power.
- 🧰 **A button to recover a head that will not pick up** (RECOVER_TOOL), in the touchscreen's Macros panel.
- 🗑️ **Delete unprinted files** after 30 days, once a day. Off until you turn it on.
- 🔌 **Power-loss recovery.** After a power cut the head is locked and the bed kept warm; Resume finds where the nozzle really stopped and carries on.
- 🌡️ **Drives the FlashForge drying box (VDS).** Dry by material, pause, resume, keep dry, and update its firmware.
- 🎨 **Filament sync with OrcaSlicer-based slicers.** The slicer's sync button reads each head's filament type and colour from the printer ([setup](docs/slicer-filament-sync.md)).

**Control it your way**

- 📱 **HelixScreen on the touchscreen**, built for Klipper and four heads.
- 🌐 **Mainsail in any web browser**, on your phone, tablet or computer.
- 🎥 **A smooth live camera**, not a picture every few seconds.
- 👁️ **Obico remote watching and failure detection**, linked from the touchscreen.
- 🤖 **An AI print check on the printer itself**, no server needed: pauses or warns when the camera sees a failure. Off until you turn it on.
- 🖨️ **Send prints from your slicer**: OrcaSlicer, Kobra Slicer and others.
- 🔁 **Restart through a network power switch**, from the touchscreen ([setup](docs/network-power.md)).

**Easy to keep up to date**

- 🔔 **Updates over the network.** A bell tells you, one tap installs, nothing installs unless you say so.
- 📐 **Your factory calibration comes with you**, and your settings survive every update.
- ↩️ **The way back is always open.** FlashForge's own package puts it back to stock.

**Calibration and quieter motors**

- 🎯 **Every stock calibration on the touchscreen**: tool offsets, bed mesh, pressure advance, input shaping, VFA.
- 🧭 **Three steps on the touchscreen after an install**: quiet motor firmware, its check, then calibrate everything.
- 🔘 **Calibrate everything with one button** (`AC_CALIBRATE_ALL`), about 1 hour 35 minutes, old against new before you save.
- 🔇 **Quieter motors.** Optional board firmware that removes FlashForge's 198 Hz motor hum, fail-safe back to stock.
- 🎵 **Motor noise test.** Two minutes to hear whether your motors have the hum.
- 📈 **Heater tuning by heat model (MPC)**, optional, for the hotends, the bed and the Pro's chamber heater ([how](docs/heater-tuning.md)).

**For tinkerers**

- 🛠️ **Full, current Klipper** with proper toolchanger support; every step of a print is a macro you can read.
- 🔑 **SSH as root**, and your own startup scripts kept across updates.
- 📂 **SFTP**: WinSCP, FileZilla, `scp` and `sftp` connect with the SSH login ([how](docs/sftp.md)).

**Previews** (built and bench-tested, not yet tried on a printer): 🛟 rescue stick ·
🅿️ pause parks clear of the print · 🔥 resume heats one head at a time ·
🚪 lid or door open pauses a heated print (Pro) · 🎛️ print options from Kobra
Slicer · 🎨 tool mapping, backup spools and Spoolman.

<img src="docs/helixscreen-print-status.webp" width="49%" alt="The touchscreen mid-print on the Creator 5 Pro: T2 mounted, layer 2 of 173"> <img src="docs/helixscreen-bed-mesh.webp" width="49%" alt="The touchscreen's bed-mesh screen showing a probed 10x10 mesh">

> **Use at your own risk.** This firmware is unofficial. It is not made,
> endorsed or supported by FlashForge, and installing it may void your
> printer's warranty. It is provided "as is", without warranty of any kind.
> To the extent the law allows, A to PC and the contributors accept no
> responsibility or liability for any damage, injury, fire, failed print,
> lost data, lost income or other loss that comes from installing, using or
> removing it. You install and run it entirely at your own risk, and you are
> responsible for your machine and for supervising it while it runs.

---

## What you get

### Less waste, faster prints

- **No colour purge from the firmware.** Every colour has its own head, so the
  firmware adds no purge of its own when it changes colour. Whether you print
  with a prime tower or none is your choice, set in your slicer.
- **Tool changes in about 3.5 seconds print to print**, from one head
  stopping to the next head printing. Every change is timed and logged, so
  you can see it for yourself.
- **Tool changes stay clear of the print.** The head lifts 2 mm at the end of
  a layer and stays up until it is over where it prints next, so the new head
  does not drag across parts or the prime tower.
- **A faster start** (below): one home, one pick-up, no purge before the job.
  The first head warms to its first-layer temperature in the dock, not 60 °C
  below it ([details](docs/print-pipeline.md)).
- **Skip a failed part, keep the rest.** If one object on the plate fails,
  cancel just that one from the screen or the browser. The others carry on,
  and tool changes keep working around the skipped part.

### A faster print start: watch the difference

Stand at the printer when a print starts and you will see it.

| | Before | Now |
|---|---|---|
| Heating | The bed heats. Each head only starts heating once it is on the carriage. | The bed heats while the first head warms up in its dock. |
| Homing | Homes, then homes Z again once the bed is hot. | Homes once. |
| Each head | Every head the print uses is picked up, heated, purged, wiped, cooled and parked again. | Nothing. Each head is heated when the print first needs it. |
| First head | Picked up a second time, then the slicer's test line. | Picked up once, then the slicer's test line. |

**Why:** the old start was FlashForge's own sequence, carried over. It picked
the first head up twice and purged filament from every head straight into
the bin. Now the bed is at temperature about two thirds of the way up, the
first layer is just as good, and nothing is wasted before the print begins.

Want each head purged and wiped before every job anyway? Turn on
**Settings → Printing → Prime** on the touchscreen, and set how much it purges
with **Prime length**. It is off out of the box.

### Looks after itself

- **Pause, resume and cancel** from the touchscreen or the browser, at any
  time.
- **Runout and clog detection.** The print pauses at the head that ran out
  and waits for you.
- **Out of your way when it is done.** After a print, and whenever you press
  Home, the head parks in the back left corner, where it is hard to knock,
  instead of out the front. When you home by hand, the bed also drops right
  down to 180 mm, so you can get the print off and clean the plate.
- **The chamber light comes on when a print starts** and turns itself off
  10 minutes after it ends, so the camera always sees a lit chamber.
- **Power-loss recovery.** If the power goes mid-print, the printer locks
  the head and keeps the bed warm as soon as the power comes back, then asks
  whether to carry on. Resume works out where the nozzle really stopped and
  prints on from there, with the print time and filament used put back.
  Tested with two real power cuts.
- **The FlashForge drying box (VDS)**, from its own touchscreen button
  (shown only while a VDS is plugged in), Mainsail or Fluidd: pick a
  material and it dries at the right temperature for the right time, on
  either chamber or both. Pause, resume, stop and keep dry work too, the
  end-of-drying tune can be turned off, and Strata can update the dryer's
  own firmware. FlashForge's 25 drying presets
  are built in, and you can change them or add your own.
- **Filament sync with OrcaSlicer and slicers built on it.** Press the
  sync button in the slicer's Filament box and it reads each head's
  filament type and colour from the printer. In the slicer's printer
  connection settings set Printer Agent to Moonraker and paste the printer's
  API key (open `http://<printer-ip>:7125/access/api_key` in a browser to
  see it) before the first press. Colour only, keeping your own filament
  profiles: Preferences, Filament sync mode, Color only. Step by step:
  [Filament sync with your slicer](docs/slicer-filament-sync.md).
- **Fans that look after themselves.** The mainboard fan is always on at a
  quiet 30% and speeds up when the board gets warm. The intake and filtered
  exhaust fans only run to hold the chamber at your filament's chamber
  temperature (35 °C if the file sets none), so they are silent the rest of
  the time.
- **Steady heaters.** FlashForge's Klipper switched every heater off for
  about a second in every six. That is fixed, so the hotends now settle within
  0.5 °C. The bed reaches its full temperature before levelling, not 5 °C
  short of it, and the Creator 5 Pro's chamber heater runs at full power
  (FlashForge capped it at 80%).
- **A button to recover a head that will not pick up.** After a crash, or a
  blob pulled off a head, a head can fail every pickup (E0051-E0054).
  **RECOVER_TOOL** in the touchscreen's Macros panel resets its lock and
  proves it with one pickup and dock
  ([how](docs/known-issues.md#tool-pickup-fails-at-some-docks-e0051-e0054)).
- **Delete unprinted files.** Settings, System, Storage: once a day it deletes
  files you uploaded and never printed once they are 30 days old. Off until
  you turn it on.

### Control it your way

- **The touchscreen**, running HelixScreen: an interface built for Klipper
  and for a four-head printer.
- **Your web browser.** Open the printer's address on any phone, tablet or
  computer on your network to start prints, watch the camera and control
  everything (Mainsail).
- **A smooth live camera** in the browser, not a picture every few seconds.
- **Remote watching and failure detection** with Obico, on obico.io or your
  own server, linked from the touchscreen.
- **An AI print check on the printer itself.** It watches the print through
  the camera and pauses, or only warns, when it sees spaghetti, warping or a
  loose first layer. No server or account. Off until you turn it on
  ([how](docs/ai-check.md)). AI model provided by Printer Buddy
  (https://github.com/printer-buddy/printer-buddy).
- **Send prints straight from your slicer.** Anything that talks to Klipper
  printers works: OrcaSlicer, Kobra Slicer and others.
- **Restart through a network power switch.** With a switch set up
  ([how](docs/network-power.md)), the touchscreen shows Restart Printer on
  the Power Devices and Updates screens, with a warning if a print is running.

### Easy to keep up to date

- **Updates over the network.** The printer checks for updates by itself. A
  bell on the touchscreen tells you when one is waiting, one tap installs it
  and a progress bar shows it working. Nothing installs unless you say so.
- **Your calibration comes with you.** The factory calibration your printer
  shipped with is carried over on the first boot, and your settings are kept
  through every update.
- **The way back is always open.** Flash FlashForge's own package and the
  printer is back to stock.

### Calibration on the touchscreen

Everything the stock screen could calibrate is still there: tool offsets,
bed mesh, pressure advance, input shaping and VFA (vertical fine artifacts).
Plus a **motor noise test** that checks whether your motors make the
FlashForge 198 Hz tone, in about two minutes.

- **The three steps on the touchscreen after an install.** At the first
  power-on after a USB install, the touchscreen asks before HelixScreen
  starts: quiet motor firmware (Run or Skip, with what it does and the risks),
  the motor check after it, then calibrate all, plate off first and back on
  second, each calibration with its own title and progress bar, ending in
  Save all or Discard. Cancel saves nothing and it asks again at the next
  power-on, for the first three power-ons. See
  [Installing](docs/installing.md#the-three-steps-on-the-touchscreen).
- **Calibrate everything, one button.** **AC_CALIBRATE_ALL**, third in
  Mainsail's macro list after the two motor firmware steps (AA and AB, see
  Quieter motors below), runs every calibration the printer has.
  **Plate off first, then back on:** it asks you to take the build plate
  off and waits for **Continue** before anything moves, runs the plate-off
  steps, asks for the plate back on, runs the rest, then shows old against new
  values with **Save all** and **Discard**. It takes about **1 hour 35
  minutes** in all (measured on our printer). Pressure advance is written into
  your own `printer.cfg` for you. See
  [Calibration order](docs/calibration-order.md).

Tried on a printer: all three touchscreen steps ran end to end, every
calibration included, and Save all kept every result except pressure
advance, which a bug of ours dropped; that is fixed in this release. The same calibrations
started from Mainsail with AC_CALIBRATE_ALL have not yet been run through
from start to finish.

### Quieter motors

Strata's board firmware is FlashForge's own, with one
fix of ours on the mainboard that removes the 198 Hz motor hum. The other
three boards are FlashForge's, unchanged. It comes with Strata but nothing is
flashed until you turn it on:

1. Run `AA_UPDATE_MOTOR_FIRMWARE` (top of Mainsail's macro list).
2. Switch the printer off and on. It flashes the boards at power-on with
   FlashForge's own tools, then checks every board and that it can talk to
   them all.
3. Run `AB_CHECK_MOTOR_FIRMWARE`: it homes and makes a few test moves, and
   the install is finished.

`BOARD_FIRMWARE_STATUS` shows how it went. `BOARD_FIRMWARE_ROLLBACK` puts
FlashForge's firmware back whenever you want it.

It is built to fail safe: if any check does not pass it puts FlashForge's own
firmware back by itself, a power cut partway through a flash picks up where it
left off, and FlashForge's stock firmware for every Creator 5 and 5 Pro
release is built into Strata, so stock always goes back without a USB stick
(a damaged copy is repaired from a good one). If stock still cannot go back
after a few tries, the printer stops and the touchscreen tells you which
board failed and what to do next. Nothing is ever flashed unless you ask.

Tried on a printer: the hum fix has been printed on, and the install
through these steps flashed all four boards and passed every check.
[Full details](docs/notes/54-board-firmware.md).

### For tinkerers

- **Full Klipper**, a current version with proper toolchanger support. Every
  part of a print, from start to finish, is a readable macro you can change.
- **SSH as root**, with a password chosen on your first install and saved to
  your USB stick.
- **Your own startup scripts**, kept across updates.
- **SFTP.** WinSCP, FileZilla, `scp` and `sftp` connect with the SSH login
  ([how](docs/sftp.md)).
- **Heater tuning by heat model (MPC), optional**, for the four hotends, the
  bed and the Creator 5 Pro's chamber heater. Nothing changes until you
  calibrate ([how](docs/heater-tuning.md)).

### Previews: not yet tried on a printer

These are built and tested on the bench but have not run on a real printer
yet:

- **A rescue stick.** A USB stick that can save the printer's logs, put
  FlashForge's screen back or reinstall Strata, even when Strata will not
  start. See [The rescue stick](docs/rescue-stick.md).
- **Pause parks safely.** The head lifts clear of the print and moves out of
  the way, and resume heats one head at a time, so the power supply never
  runs all four heaters flat out at once.
- **Open the lid or the door and a heated print pauses** (Creator 5 Pro).
- **Print options from Kobra Slicer.** Its send-to-printer box offers
  Leveling before print, Time-lapse and which head prints each colour, for
  that one print.
- **Tool mapping, backup spools and Spoolman.** Print any slicer colour on
  any head, let a backup head take over when a spool runs out, and track
  spools. See [Filament and spools](docs/filament-and-spools.md).

Every change is listed in [CHANGELOG.md](CHANGELOG.md).

---

## Is it for you?

Strata replaces FlashForge's own software on the printer, so a few things go
with it:

- FlashForge's apps (FlashPrint, FlashForge Studio, the mobile app and the
  cloud) no longer connect. You use the touchscreen, your browser or your
  slicer instead.
- FlashForge's timelapse is not included.
- FlashForge firmware updates no longer apply. You get Strata's updates
  instead.

[Is this for you](docs/is-this-for-you.md) has the full, honest list.

---

## Get it

**Installed 2.0.0 or older? Do a full USB install of 3.0.0.** A network
update cannot carry a printer across to it. Your printer.cfg, calibration and
settings come with you. New users start here too.

**Pick the file for your model.** The two are not interchangeable, and the
printer refuses the wrong one. Your model is in Settings → About.

| Your printer | The file on the [Releases page](https://github.com/A-to-PC/strata-firmware/releases) |
|---|---|
| Creator 5 | `Creator5-strata-A-to-PC-<version>-<date>.tgz` |
| Creator 5 Pro | `Creator5Pro-strata-A-to-PC-<version>-<date>.tgz` |

Before you start, also download FlashForge's own package for your model. It
is your undo button.

| Next | |
|---|---|
| [Installing](docs/installing.md) | Copy to a USB stick, plug in, power on |
| [Your first print](docs/first-print.md) | The quick checks before your first job |
| [Support](docs/support.md) | Getting help, and the way back to stock |

The full manual is in [docs/](docs/). How it all works inside is in
[How it works](docs/how-it-works.md).

---

## Credits

Strata Firmware began as a fork of
[Reforge](https://github.com/Klipper4FlashForge/firmware). Thank you to its
creator: it was the start of all of this, and the project has since grown
into its own.

Built on the work of others: [ghzserg/FF](https://github.com/ghzserg/FF)
publishes the stock packages and factory image everything here starts from;
[Mainsail](https://github.com/mainsail-crew/mainsail) and
[Moonraker](https://github.com/Arksine/moonraker) are shipped as released;
Klipper and [HelixScreen](https://github.com/Klipper4FlashForge/helixscreen)
are built from our own copies of the Klipper4FlashForge team's versions
([A-to-PC/klipper](https://github.com/A-to-PC/klipper),
[A-to-PC/helixscreen](https://github.com/A-to-PC/helixscreen)); the toolchanger status API follows
[viesturz/klipper-toolchanger](https://github.com/viesturz/klipper-toolchanger)
so tool-aware screens work unchanged.

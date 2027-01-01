# Feature list

Reforge replaces the FlashForge application layer on the Creator 5 family
with Klipper and a toolchanger-aware web and touchscreen experience.

## Printer owner features

| Area | What is included | Status |
|---|---|---|
| Installation | FlashForge-style USB installer, one package per model, model guard | ✅ Yes |
| Recovery | Matching stock package restores stock files | ✅ Yes |
| Calibration import | Factory dock, station, nozzle, and bed data imported on first boot | ✅ Yes |
| Printing | Stock slicer G-code, preparation, mesh, clean, tool checks, cancel/pause/resume | ✅ Yes |
| Toolchanger | T0–T3 selection, docking/grabbing, mounted-tool detection, safe homing | ✅ Yes |
| Tool calibration | Per-tool offsets, station calibration, bounded probes, sanity checks | ✅ Yes |
| Bed mesh | Factory mesh import, 10×10 probing, save/load through `MESH_DATA` | ✅ Yes |
| Filament | Tool-specific load, unload, purge, cold wipe, material temperatures | ✅ Yes |
| Runout and clog | Mounted-tool sensors pause prints and support load/resume recovery | ✅ Yes |
| Power-loss recovery | After a power cut the head is locked and the bed kept warm, then the screen asks to continue; Resume finds where the nozzle really stopped and carries on from there | ✅ Yes§ |
| Drying box (VDS) | Drying by material on either chamber or both, pause, resume, stop, keep dry, FlashForge's 25 presets (changeable), VDS firmware update, VDS_DRY_START / VDS_DRY_STOP buttons in Fluidd and Mainsail | ✅ Yes¶ |
| Filament sync to the slicer | OrcaSlicer and slicers built on it read each head's filament type and colour, or colour only (Printer Agent: Moonraker, plus the printer's API key; [how](slicer-filament-sync.md)) | ✅ Yes‖ |
| Tool mapping | Print any slicer tool number on any head, remembered across restarts ([how](filament-and-spools.md)) | 🧪 Not yet on hardware† |
| Infinite spool | A named backup head takes over when a spool runs out mid-print | 🧪 Not yet on hardware† |
| Spoolman | One spool per head; the head in use is the active spool | 🧪 Not yet on hardware† |
| Pressure advance | Automatic FlashForge-compatible sweep, HelixScreen integration, and slicer-oriented results | ✅ Yes* |
| VFA calibration | Klipper VFA support with required MCU library and dependency | ✅ Yes |
| Chamber | Pro heater/light configuration and heater-following fan; heater-free Creator 5 config | ✅ Yes |
| Mainsail | Mainsail over Moonraker, webcam stream, Klipper API compatibility | ✅ Yes |
| Fluidd | Fluidd on port 81, beside Mainsail, using the same Moonraker and webcam | ✅ Yes |
| Strata Dashboard | Our own dashboard on port 82: show, hide, move and resize every panel, print time elapsed and time left, macros in one A-Z list with plain names, G-code preview layer by layer, filament lanes, the VDS dryer (one chamber or both), the chamber light, Check for updates and Install updates in the System panel. Its Settings pick which page the plain printer address (port 80) opens; Mainsail is also on port 83 | 🧪 Not yet on a C5 |
| Screen | HelixScreen with tool/material-aware filament controls and persistent settings | ✅ Yes |
| Obico | Remote watching, notifications and failure detection through obico.io or your own server, linked from the touchscreen ([how](obico.md)) | 🧪 Not yet on hardware‡ |
| AI print check | Watches the print through the camera on the printer itself and pauses or warns on spaghetti, warping or a loose first layer. Off until you turn it on ([how](ai-check.md)) | 🧪 Not yet on a failed print§§ |
| SSH | Root access with per-printer first-install password on the USB stick | ✅ Yes |
| SFTP | Copy files with WinSCP, FileZilla, `scp` or `sftp`, using the SSH login ([how](sftp.md)) | ✅ Yes‡‡ |
| Custom boot scripts | Persistent, ordered `*.sh` hooks with a separate boot log | ✅ Yes |
| Updates | APK feed, signed packages, preserved user settings and password | ✅ Yes |
| Network power switch | On, off and restart through a network power switch, from the touchscreen, Mainsail, Fluidd or `POWER_RESTART` ([how](network-power.md)) | ✅ Yes** |
| Delete unprinted files | Once a day, deletes files you uploaded and never printed once they are 30 days old. Off until you turn it on: Settings, System, Storage, **Delete unprinted files** | ✅ Yes†† |

\* Pressure advance is a manual check. See the [pressure advance calibration
guide](pressure-advance.md).

† New. It installs and loads in the printer replica, but no swap or runout
has run on a real printer yet. See [Filament and spools](filament-and-spools.md).

‡ New. Linking and unlinking are tested in the printer replica against a
stand-in server; it has not yet run on a real printer with a real Obico server.

§ New in R14. Tested with two real power cuts mid-print on a Creator 5 Pro, both
resumed with no layer shift. Known limits are in the [changelog](../CHANGELOG.md).

‖ New in R15. Tested on a Creator 5 Pro with Kobra Slicer: type and colour of
all four heads synced. The key is at `http://<printer-ip>:7125/access/api_key`;
add it in the slicer before the first sync.

\*\* New. On, off and restart tested on a Creator 5 Pro with an iBoot-G2, through Moonraker and `POWER_RESTART`, and Restart from the touchscreen.

‡‡ New. Tested on a Creator 5 Pro: a file copied up and back with `sftp`
and `scp` came back identical, and SFTP was working again after each power cycle.

†† New. Tested on a Creator 5 Pro on test files only: an old never-printed file
was deleted, a new one kept, and the switch held across restarts. "Never
printed" means no job in the printer's print history names the file, so a file
printed before the history began counts as never printed. The touchscreen
switch was tested on and off.

§§ New. Tested on a Creator 5 Pro: installs, stays off until turned on,
follows its settings and shows its message on the touchscreen. Not yet used
on a real failed print. AI model provided by Printer Buddy
(https://github.com/printer-buddy/printer-buddy).

¶ New. Tested with a VDS on a Creator 5 Pro: drying start, pause, resume,
stop and keep dry on each chamber and both together, and a firmware update
from V1.0.3 to V1.0.5, then again with the update command from Klipper.

# Heater tuning (MPC)

Strata can hold the four hotends and the bed with a heat model instead of PID.
The model knows how much heat each heater's block holds and how fast it loses
heat to the air and to the part fan, so it gives the heater the power it needs
before the temperature drops, not after. The code is Strata's own,
`klippy/extras/ff_mpc.py`, set up in `ff-mpc.cfg`.

A heater stays on its PID until it has been calibrated. Nothing changes until
you run the calibration below.

## Calibrating

The printer must be idle. Each command heats one heater, holds it, measures,
and then switches that heater over to the model.

```
MPC_CALIBRATE_TOOL TOOL=0
MPC_CALIBRATE_TOOL TOOL=1
MPC_CALIBRATE_TOOL TOOL=2
MPC_CALIBRATE_TOOL TOOL=3
FF_MPC_CALIBRATE HEATER=heater_bed
SAVE_CONFIG
```

`MPC_CALIBRATE_TOOL` picks up the head, parks it over the purge chute, heats it
to 210 °C and holds it with the part fan at 0, 50 and 100 %, then docks it.
It took about 3 to 4 minutes per head on a Creator 5 Pro. `TARGET=` changes
the temperature. The bed calibrates at 70 °C, about 2 to 3 minutes.

`SAVE_CONFIG` writes the measured values into the `SAVE_CONFIG` block at the
end of your `printer.cfg` and restarts Klipper.

## Checking and switching back

```
FF_MPC HEATER=extruder            report: on or PID, and the measured values
FF_MPC HEATER=extruder ENABLE=0   back to the PID (the heater must be off)
FF_MPC HEATER=extruder ENABLE=1   back to the model
```

## Heater wattage

FlashForge publishes no heater wattage, so `ff-mpc.cfg` uses 50 W per hotend
and 300 W for the bed. These are placeholders. A wrong figure does not change
how well the temperature holds; it only scales the filament part of the
model. If you know the real figure, set it at the end of `printer.cfg` and
calibrate again:

```ini
[ff_mpc extruder]
heater_power: 48
```

## What else changed

Strata's Klipper also no longer switches every heater off for about one second
in every six. FlashForge's Klipper renewed each heater's safety deadline only
every 6 seconds while the deadline was 5 seconds. That fix applies to PID and
the model alike. On a Creator 5 Pro, still on PID, it took the hotends from
never settling within 0.5 °C in 4 minutes to settling in about 45 seconds.

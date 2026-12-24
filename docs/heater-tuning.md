# Heater tuning (MPC)

Strata can hold the four hotends, the bed and the Creator 5 Pro's chamber
heater with a heat model instead of PID.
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

On a Creator 5 Pro, calibrate the chamber heater with the door and lid shut,
from a chamber at about 32 °C or cooler:

```
SET_IDLE_TIMEOUT TIMEOUT=7200
FF_MPC_CALIBRATE HEATER=chamber_heater TARGET=50
SAVE_CONFIG
```

It heats the chamber at full power to 50 °C and fits the model, about 9 minutes
from 32 °C.
On our printer the chamber then heated from 32 °C to 50 °C in 7 min 36 s and
overshot by 0.23 °C. The heat model does not make the chamber heat
up faster: the heater runs flat out until the last degree either way.

`SAVE_CONFIG` writes the measured values into the `SAVE_CONFIG` block at the
end of your `printer.cfg` and restarts Klipper.

## Checking and switching back

```
FF_MPC HEATER=extruder            report: on or PID, and the measured values
FF_MPC HEATER=extruder ENABLE=0   back to the PID (the heater must be off)
FF_MPC HEATER=extruder ENABLE=1   back to the model
```

## Heater wattage and filament heat

FlashForge publishes no heater wattage. The hotend figure in `ff-mpc.cfg` is
measured: a spare Creator 5 Pro hotend heater reads 11.05 ohm, which is about
52 W at 24 V. The bed is set to 350 W and the chamber heater to 500 W; its label cannot be reached without
opening the printer. On a Creator 5 Pro it heats from 31.5 °C to 99.5 °C in
175 seconds.

The wattage does not change how fast a heater heats up or how well it holds.
The calibration measures the block's heat capacity and losses against the
wattage you give it, so a wrong figure scales them all the same way. On a
Creator 5 Pro, T0 calibrated at 50 W and at 100 W reached 210 °C, overshot
and held the same.

Where the wattage does matter is the filament part of the model: the heat the
filament carries away while printing. That part uses
`filament_heat_capacity`, 2.5 J/g/K in `ff-mpc.cfg`, together with the
wattage. Both were set by purging: 20 seconds at about 12 mm³/s with the
head at 210 °C, changing the values until the temperature held. With 52 W and
2.5, three purges on T0 (black PLA+) held within 0.1 °C on average and one on
T1 (green PLA+) within 0.2 °C.

To change either, set it at the end of `printer.cfg` and calibrate again:

```ini
[ff_mpc extruder]
heater_power: 52
filament_heat_capacity: 2.5
```

## What else changed

Strata's Klipper also no longer switches every heater off for about one second
in every six. FlashForge's Klipper renewed each heater's safety deadline only
every 6 seconds while the deadline was 5 seconds. That fix applies to PID and
the model alike. On a Creator 5 Pro, still on PID, it took the hotends from
never settling within 0.5 °C in 4 minutes to settling in about 45 seconds.

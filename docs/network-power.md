# Network power switch

If your printer is plugged into a network power switch, Strata can turn it
on, off, and power cycle it for you: from the touchscreen, from Mainsail or
Fluidd, or with the `POWER_RESTART` command. An update that asks for a power
cycle then no longer needs a walk to the printer.

This is optional. Without a switch nothing changes.

## What you need

A switch that Moonraker can reach over your network and that can turn its
outlet **off for a set time and back on by itself**. The printer cannot turn
itself back on, so a restart needs that. Switches that can:

- Dataprobe iBoot-G2 (a timed off, `s=0&t=<seconds>`)
- Tasmota plugs (PulseTime)
- Shelly plugs (`toggle_after`)

The steps below use an iBoot-G2. For another switch, use the URLs from its
manual.

## 1. Put the switch's password in a secrets file

Skip this if your switch needs no password.

Create `/usr/data/strata-data/moonraker.secrets` on the printer:

```ini
[iboot]
password: your-switch-password
```

The password stays in this file and out of the settings below, so the
settings can be shared or shown without giving it away.

## 2. Add the switch to moonraker-custom.conf

Open `/usr/data/strata-data/config/moonraker-custom.conf` and add the lines
below, with your switch's IP address in place of `192.168.1.50`. Leave out
`&u=admin&p={secrets.iboot.password|urlencode}` everywhere if your switch
needs no password.

```ini
[power Printer]
type: http
on_url: http://192.168.1.50/?s=1&u=admin&p={secrets.iboot.password|urlencode}
off_url: http://192.168.1.50/?s=0&u=admin&p={secrets.iboot.password|urlencode}
status_url: http://192.168.1.50/?s=2&u=admin&p={secrets.iboot.password|urlencode}
response_template:
  {% if "<status>on</status>" in http_request.last_response().text.lower() %}on{% else %}off{% endif %}

[strata_power]
device: Printer
restart_url: http://192.168.1.50/?s=0&t=30&u=admin&p={secrets.iboot.password|urlencode}
```

`t=30` is how long the printer stays off on a restart, in seconds. Give it
long enough to power down fully.

## 3. Restart Moonraker

Power cycle the printer once by hand, or restart Moonraker from Mainsail or
Fluidd. The switch then shows as **Printer** in the touchscreen's power
panel and in Mainsail's and Fluidd's power menu.

## Using it

- **On and Off**: the touchscreen's power panel, or Mainsail's and Fluidd's
  power menu. Off turns the whole printer off, the screen included, so the
  printer can only be turned back on from Mainsail, Fluidd or the switch
  itself.
- **Restart**: the **Restart** button in the touchscreen's power panel and
  on its Updates screen, or `POWER_RESTART` from the console. The printer
  turns off and comes back on by itself after the time you set.

Off and Restart work during a print. The touchscreen asks you first; if you
go ahead, the print stops, and power-loss recovery offers to resume it when
the printer is back on.

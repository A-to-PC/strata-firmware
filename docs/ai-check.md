# AI print check

Strata can watch your print through the printer's own camera and pause it
when it sees a failure: spaghetti, warping, a first layer that has come
loose, or a print that has otherwise failed. Everything runs on the printer
itself. No server, no account, no internet.

This is optional and **off until you turn it on**. It is a choice beside
[Obico](obico.md), not part of it: use whichever you prefer.

## Turning it on

Type these in the console in Mainsail or Fluidd:

| Command | What it does |
|---|---|
| `AI_CHECK ENABLE=1` | Turn it on. It pauses the print when it sees a failure. |
| `AI_CHECK PAUSE=0` | Warn only: show a message, never pause. `PAUSE=1` puts the pause back. |
| `AI_CHECK THRESHOLD=0.7` | Fewer alarms. The default is 0.6; higher means it has to be surer before it acts (0.05 to 0.99). |
| `AI_CHECK ENABLE=0` | Turn it off. |
| `AI_CHECK` | Show the current settings. |

Your settings are kept through restarts and updates.

If you want to see how it behaves on your prints first, start with
`AI_CHECK ENABLE=1` and `AI_CHECK PAUSE=0` for a few prints. It will tell
you what it would have paused for without stopping anything.

## How it decides

While a print is running, it takes a picture every 30 seconds and scores it.
It acts only after **three bad pictures in a row**, so one odd frame does not
stop a print. When it acts, the message shows on the touchscreen and in the
console, and the print pauses (unless you chose warn only). After you resume,
it starts counting again.

It needs light to see. Strata turns the chamber light on at the start of
every print; pictures that are too dark are not scored, so leave the light on
while printing.

It only runs while a print is printing. Each check takes about half a second
of the printer's processor, so it does not slow the print.

## What has been tested

On a Creator 5 Pro: the check installs, stays off until turned on, follows
the settings above, and shows its message on the touchscreen. Pictures taken
with the chamber light on scored clean; dark pictures are skipped because
they gave false alarms. **It has not yet been used on a real failed print**,
so how well it catches failures on this printer is not yet known.

AI model provided by Printer Buddy (https://github.com/printer-buddy/printer-buddy).

# The rescue stick

*Part of the v2 USB release. 1.3.0 does not have it.*

A USB stick that helps when the printer will not start properly. It works
without Strata running at all. You do not need one to use the printer; it is
worth making once and keeping in a drawer.

It does one of three things, and you choose which:

| Word | What the stick does |
|---|---|
| `logs` | Saves the printer's logs onto the stick. Changes nothing. |
| `stock` | Saves the logs, then puts FlashForge's own screen back. |
| `strata` | Saves the logs, then installs Strata again. |

Whatever you choose, the logs are saved first, so even a stick that changed
nothing brings back something to send when you ask for help.

## Making one

1. Download `strata-rescue-….zip` from the release. The `-with-strata` one
   also carries Strata itself, which is what the `strata` word needs.
2. Unzip it onto an empty USB stick formatted FAT32. The files go at the top
   of the stick, not inside a folder.
3. Keep nothing else at the top of the stick. A FlashForge or Strata `.tgz`
   there would be installed instead, and the rescue would not run.

## Using it

1. Open `rescue.txt` on the stick (Notepad is fine). The last line is one
   word: `logs`, `stock` or `strata`. Change it to what you want and save.
2. Switch the printer off, put the stick in, switch it on.
3. Wait. Saving the logs takes under a minute. Reinstalling Strata shows the
   usual install screen and takes a few minutes.

After `stock` or `strata`, the printer restarts by itself, and `rescue.txt`
goes back to `logs` so the stick does not do it again on the next start. After
`logs`, the printer simply carries on starting.

## What it tells you

On the stick there is now a `strata-rescue` folder with a `report-1` folder
in it (then `report-2`, and so on, one per start). `RESULT.txt` in there says
in one line what happened. Send the whole report folder when you ask for help.

## When it changes nothing

The stick only saves the logs, and says so in `RESULT.txt`, when:

- **A FlashForge board update is waiting to run.** Let the printer start
  without the stick so the update finishes, then use the stick again.
- **The printer runs a FlashForge version the stick does not know.** It knows
  1.9.7, 2.0.0 and 2.0.2. On anything else, the full undo is FlashForge's own
  package — see [Support](support.md).

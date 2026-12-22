# Filament sync with your slicer

OrcaSlicer, and slicers built on it, have a sync button at the top right of
the **Filament** box. With Strata it reads the filament type and colour of
all four heads from the printer and sets them in the slicer for you.

It takes three settings in the slicer, once. Do them **before** you press
the sync button for the first time.

## 1. Get the printer's API key

Open this in a web browser, with your printer's IP address in place of
`<printer-ip>`:

```
http://<printer-ip>:7125/access/api_key
```

The page shows one line like `{"result": "1a2b3c..."}`. The key is the long
code of letters and numbers between the second pair of quotes. Copy it.

## 2. Set up the printer connection in the slicer

1. Select your Creator 5 or Creator 5 Pro printer profile.
2. Click the **Connection** button (the Wi-Fi icon at the top right of the
   **Printer** box). The **Physical Printer** window opens.
3. Set these:

    | Setting | Value |
    |---|---|
    | Printer Agent | Moonraker |
    | Host Type | Moonraker (Klipper) |
    | Hostname, IP or URL | your printer's IP address |
    | API Key / Password | the key from step 1 |

4. Click **OK**.

## 3. Sync

Press the sync button at the top right of the **Filament** box. The slicer
reads the printer and shows "Successfully synchronized color and type of
filament from printer". Each filament slot now has the type and colour of
the filament loaded in that head.

The slicer picks its own filament profile for each type it finds. If you use
your own filament profiles, check each slot afterwards and pick yours again.

## Colour only

If you set your own filament profiles and only want the colours from the
printer, the slicer has a setting for it: **Preferences**, **Online**, under
**Update & sync**, set **Filament sync mode** to **Color only**. The sync then
changes the colour of each slot and leaves your filament profiles and types
as they are. It shows "Successfully synchronized filament color from
printer" instead.

This setting is in recent versions of OrcaSlicer and the slicers built on
them.

## If it says it can't connect

- Check the printer is on and you can open its Mainsail or Fluidd page.
- Check the API key in the **Physical Printer** window matches step 1.
- Your printer needs Strata R15 or later. Update it from the touchscreen
  (Settings, then Updates).

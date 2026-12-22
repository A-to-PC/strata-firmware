# Copying files with SFTP

You can copy files to and from the printer with an SFTP program such as
WinSCP, FileZilla or Cyberduck, or with `scp` and `sftp` from a terminal. It
uses the same login as SSH: user `root`, and the password from
`strata-password.txt` on the USB stick you installed from.

There is nothing to turn on. It works from the first boot after an install or
update that includes it.

## Connecting

In WinSCP, FileZilla or Cyberduck, make a new connection with:

| Setting | Value |
|---|---|
| Protocol | SFTP |
| Host | your printer's IP address |
| Port | 22 |
| User | `root` |
| Password | from `strata-password.txt` |

From a terminal:

```sh
scp myfile.gcode root@<printer-ip>:/usr/data/gcodes/
sftp root@<printer-ip>
```

## Where things are

| Folder | What is in it |
|---|---|
| `/usr/data/gcodes` | your print files, the same ones Mainsail and the touchscreen list |
| `/usr/data/strata-data/config` | your `printer.cfg` and `moonraker-custom.conf` |
| `/usr/data/logs` | Klipper, Moonraker and Strata logs |

Files you copy into `/usr/data/gcodes` show in Mainsail and on the
touchscreen straight away.

## If it does not connect

SSH still works when SFTP does not, so log in with SSH and read
`/usr/data/logs/strata-sftp.log`. It says what happened at the last boot.
A printer that cannot use SFTP keeps its normal SSH login.

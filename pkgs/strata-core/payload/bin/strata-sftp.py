#!/usr/bin/env python3
"""Give the stock SSH server a working SFTP subsystem.

WHY THIS EXISTS. The printer's SSH server is FlashForge's dropbear v2019.78
on the read-only squashfs root, and it has SFTP compiled in: a client that
asks for the "sftp" subsystem gets /usr/libexec/sftp-server run through the
user's shell. That file is not on the rootfs, so WinSCP, FileZilla and the
scp of OpenSSH 9 and later (which speaks SFTP by default) are all turned
away, and nothing can be added under /usr/libexec on a read-only root.

WHAT IT DOES, at every boot, after dropbear-keys has settled the host keys:

  1. /run/strata-sftp-server -> $MODDIR/libexec/sftp-server, a symlink. The
     path has to fit where the stock one was (24 bytes), and the strata path
     does not; /run is a tmpfs, so the link is laid again every boot.
  2. A copy of the stock /usr/sbin/dropbear in /run with that one string
     changed, the rest byte-for-byte FlashForge's.
  3. The copy bind-mounted over /usr/sbin/dropbear, and dropbear restarted
     through stock's own S50dropbear, so it comes back with stock's own
     arguments and keys.

It checks before it commits: the stock binary must hold the string exactly
once, the copy must answer -V as a dropbear, and after the restart port 22
must be listening again. If it is not, the mount comes off and the stock
dropbear is started again, so the worst case is the printer as it shipped.
Nothing on disk is changed: a reboot without this package is stock.

IT NEVER EXITS NON-ZERO. SSH is how the printer is rescued, and a boot
service that failed would be reported as a failed boot for the sake of a
convenience.
"""
import os
import socket
import subprocess
import sys
import time

MODDIR = "/usr/data/strata"
SERVER = MODDIR + "/libexec/sftp-server"
LINK = "/run/strata-sftp-server"
STOCK = "/usr/sbin/dropbear"
PATCHED = "/run/strata-dropbear"
INIT = "/etc/init.d/S50dropbear"
LOG = "/usr/data/logs/strata-sftp.log"

OLD = b"/usr/libexec/sftp-server\0"


def say(msg):
    line = "%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()), msg)
    try:
        os.makedirs(os.path.dirname(LOG), exist_ok=True)
        with open(LOG, "a") as f:
            f.write(line)
    except OSError:
        pass
    sys.stdout.write("sftp: " + msg + "\n")


def patch(blob, new_path):
    """Return blob with dropbear's sftp-server path replaced by new_path.

    The replacement is NUL-padded to the old string's length, so no offset
    in the binary moves. Raises ValueError, with the reason, when the binary
    is not one this can patch.
    """
    new = new_path.encode() + b"\0"
    if len(new) > len(OLD):
        raise ValueError("%s is longer than the path it replaces" % new_path)
    count = blob.count(OLD)
    if count != 1:
        raise ValueError("expected the sftp-server path once in dropbear, found it %d times" % count)
    return blob.replace(OLD, new.ljust(len(OLD), b"\0"))


def is_mounted(path):
    try:
        with open("/proc/mounts") as f:
            return any(line.split()[1] == path for line in f if len(line.split()) > 1)
    except OSError:
        return False


def port22_listening():
    """True when something is LISTENing on port 22 (/proc/net/tcp, state 0A)."""
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(table) as f:
                next(f)
                for line in f:
                    parts = line.split()
                    if len(parts) > 3 and parts[1].endswith(":0016") and parts[3] == "0A":
                        return True
        except (OSError, StopIteration):
            continue
    return False


def ssh_answers():
    """True when port 22 sends an SSH banner, which only a working dropbear does."""
    try:
        with socket.create_connection(("127.0.0.1", 22), timeout=3) as s:
            return s.recv(64).startswith(b"SSH-")
    except OSError:
        return False


def wait_for_ssh(seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        if port22_listening() and ssh_answers():
            return True
        time.sleep(0.5)
    return False


def run(*cmd):
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          timeout=30).returncode


def main():
    if not os.path.isfile(SERVER):
        say("no %s -- SFTP left off" % SERVER)
        return
    if not os.path.isfile(INIT):
        say("no %s -- not this printer's dropbear, SFTP left off" % INIT)
        return

    # The link first and every time: it is what the patched path points at,
    # and /run starts empty each boot.
    try:
        if os.path.islink(LINK) or os.path.exists(LINK):
            os.remove(LINK)
        os.symlink(SERVER, LINK)
    except OSError as e:
        say("cannot make %s: %s -- SFTP left off" % (LINK, e))
        return

    if is_mounted(STOCK):
        say("dropbear already patched this boot")
        return

    try:
        with open(STOCK, "rb") as f:
            blob = patch(f.read(), LINK)
        with open(PATCHED, "wb") as f:
            f.write(blob)
        os.chmod(PATCHED, 0o755)
    except (OSError, ValueError) as e:
        say("%s -- SFTP left off, stock dropbear untouched" % e)
        return

    try:
        out = subprocess.run([PATCHED, "-V"], stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, timeout=10).stdout
    except (OSError, subprocess.SubprocessError) as e:
        out = str(e).encode()
    if b"Dropbear" not in out:
        say("the patched copy does not run (%r) -- SFTP left off" % out[:80])
        return

    if run("mount", "-o", "bind", PATCHED, STOCK) != 0:
        say("bind mount over %s failed -- SFTP left off" % STOCK)
        return

    run(INIT, "restart")
    if wait_for_ssh():
        say("SFTP on: dropbear restarted with %s -> %s" % (LINK, SERVER))
        return

    # Back to stock. The restart is what failed, so a stock start is the
    # whole remedy; the mount comes off first so the start runs FlashForge's
    # binary.
    say("!! dropbear did not come back patched -- restoring stock")
    run(INIT, "stop")
    run("umount", STOCK)
    run(INIT, "start")
    if wait_for_ssh():
        say("stock dropbear back, SFTP off")
    else:
        say("!! stock dropbear did not answer either -- a power cycle restores it")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # never fail the boot for a convenience
        say("!! %s: %s" % (type(e).__name__, e))
    sys.exit(0)

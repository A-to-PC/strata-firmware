"""Link this printer to an Obico server, unlink it, or say which it is.

    strata-obico.py link <server-url> <code>
    strata-obico.py unlink
    strata-obico.py status
    strata-obico.py linked        exit 0 when linked, 1 when not; prints nothing

Run by bin/strata-obico.sh, which the obico.cfg macros reach through
gcode_shell_command -- so every line printed here lands on the Klipper console,
and the touchscreen's Obico screen reads the ones that start "obico: ". Keep
those lines stable: they are an interface, not a log.

LINKING BY CODE. The owner opens their Obico server, presses Link New Printer,
and is shown a 6-digit code; this posts it to /api/v1/octo/verify/, which
answers with the printer's auth_token. That is the agent's own
verify_link_code, called here unchanged, so the protocol is upstream's. The
agent's OTHER way of linking -- LAN discovery, where the printer shows a code
to type into the website -- needs flask and is not shipped; strata.patch keeps
the agent from importing it.

The agent itself (s6 service "obico") waits while there is no auth_token and
starts the moment one appears; link and unlink restart it so neither waits
out the poll.
"""
import configparser
import os
import re
import subprocess
import sys

MODDIR = "/usr/data/strata"
CFG = os.environ.get("OBICO_CFG", "/usr/data/strata-data/config/moonraker-obico.cfg")
SERVICE = MODDIR + "/etc/s6/obico"

# Written when the file is first created, and never again: an owner who edits a
# section keeps their edit. [server] url and auth_token are the only keys this
# script ever changes after that.
DEFAULTS = {
    "moonraker": {"host": "127.0.0.1", "port": "7125"},
    # Straight at mjpg-streamer, as moonraker.conf's timelapse does: not
    # through nginx, which is optional. No Janus exists for this printer, so
    # the agent sends snapshots (strata.patch makes that the expected mode
    # rather than a "Webcam Streaming Failed" warning on every start).
    "webcam": {
        "snapshot_url": "http://127.0.0.1:8080/?action=snapshot",
        "stream_url": "http://127.0.0.1:8080/?action=stream",
    },
    # Every log on this printer lives in /usr/data/logs.
    "logging": {"path": "/usr/data/logs/moonraker-obico.log", "level": "INFO"},
    # The agent reports its own crashes to obico.io's Sentry unless told not
    # to. An owner who runs their own server did not ask for that.
    "misc": {"sentry_opt": "out"},
}

CODE_RE = re.compile(r"^\d{6}$")


def say(msg):
    print("obico: " + msg, flush=True)


def load():
    cp = configparser.ConfigParser(interpolation=None)
    if os.path.exists(CFG):
        cp.read(CFG)
    return cp


def save(cp):
    os.makedirs(os.path.dirname(CFG), exist_ok=True)
    tmp = CFG + ".strata-new"
    with open(tmp, "w") as f:
        cp.write(f)
    os.chmod(tmp, 0o600)  # it holds the auth_token
    os.replace(tmp, CFG)


def token(cp):
    return cp.get("server", "auth_token", fallback="").strip()


def normalise_url(raw):
    """What an owner types on a touchscreen, made into what the agent wants.

    "172.16.78.251:3334" -> "http://172.16.78.251:3334". A scheme is added
    only when missing; a trailing slash is dropped because the agent appends
    "/api/..." itself.
    """
    url = raw.strip()
    if not url:
        return ""
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", url):
        url = "http://" + url
    if not re.match(r"^https?://[^/\s]+", url):
        return ""
    return url.rstrip("/")


def restart_agent():
    # s6-svc on the live servicedir. If the service is down (or this is not a
    # booted printer), there is nothing to restart and that is fine: the run
    # script reads the file when it next starts.
    if os.path.isdir(SERVICE):
        subprocess.call([MODDIR + "/bin/s6-svc", "-r", SERVICE],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def cmd_link(raw_url, code):
    url = normalise_url(raw_url)
    if not url:
        say("link failed: '%s' is not a server address" % raw_url.strip())
        return 0
    code = code.strip()
    if not CODE_RE.match(code):
        say("link failed: the code must be the 6 digits Obico shows")
        return 0

    cp = load()
    for section, keys in DEFAULTS.items():
        if not cp.has_section(section):
            cp.add_section(section)
            for k, v in keys.items():
                cp.set(section, k, v)
    if not cp.has_section("server"):
        cp.add_section("server")
    cp.set("server", "url", url)
    if cp.has_option("server", "auth_token"):
        cp.remove_option("server", "auth_token")
    save(cp)

    # The agent's own code from here: same request, same token handling.
    sys.path.insert(0, MODDIR + "/obico")
    try:
        import requests
        from moonraker_obico.config import Config
        from moonraker_obico.utils import verify_link_code
    except Exception as e:  # a broken install, not an owner's mistake
        say("link failed: the Obico agent is not installed correctly (%s)" % e)
        return 0

    say("linking to %s ..." % url)
    config = Config(CFG)
    config.load_from_config_file()
    try:
        resp = verify_link_code(config, code)
    except requests.exceptions.RequestException:
        say("link failed: cannot reach %s -- check the address and that the server is running" % url)
        return 0

    if resp is not None and resp.ok and token(load()):
        say("linked to %s" % url)
        restart_agent()
        return 0
    status = getattr(resp, "status_code", "?")
    if status in (400, 401, 403, 404):
        say("link failed: the code was not accepted -- it may have expired; get a new one from Obico")
    else:
        say("link failed: %s answered HTTP %s -- is that an Obico server?" % (url, status))
    return 0


def cmd_unlink():
    cp = load()
    if cp.has_option("server", "auth_token"):
        cp.remove_option("server", "auth_token")
        save(cp)
    restart_agent()
    say("not linked")
    return 0


def agent_running():
    try:
        out = subprocess.run([MODDIR + "/bin/s6-svstat", "-u", SERVICE],
                             capture_output=True, text=True).stdout.strip()
    except OSError:
        return False
    return out == "true"


def cmd_status():
    cp = load()
    url = cp.get("server", "url", fallback="").strip()
    if token(cp):
        state = "running" if agent_running() else "starting"
        say("linked to %s (agent %s)" % (url, state))
    else:
        say("not linked" + (" (last server %s)" % url if url else ""))
    return 0


def main(argv):
    if len(argv) == 3 and argv[0] == "link":
        return cmd_link(argv[1], argv[2])
    if argv == ["unlink"]:
        return cmd_unlink()
    if argv == ["status"]:
        return cmd_status()
    if argv == ["linked"]:
        return 0 if token(load()) else 1
    if argv and argv[0] == "link":
        say("link failed: give the server address and the 6-digit code")
        return 0
    print(__doc__.split("\n\n")[1], file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

"""The Obico agent: installed, quiet until linked, linked by code, unlinked.

WHAT A REPLICA CAN AND CANNOT SHOW. Everything up to the agent running is
here: the agent imports on the printer's own interpreter with nothing missing
(no flask, which is not shipped), the s6 service is in the compiled database
and waits while unlinked, strata-obico.py links against a server that speaks
Obico's verify API, and the agent then starts under s6 and loads its config.

What it cannot show is the agent talking to a real server. The agent's first
act is to wait for klippy to report ready (moonraker_conn.block_until_klippy_ready)
and on a replica klippy never does -- there are no MCUs. That last hop is
measured on a printer, against a real Obico server, after flashing.

THE SERVER HERE is a few lines of python on the replica's own interpreter,
answering POST /api/v1/octo/verify/?code= the way Obico's does: 200 with
{"printer": {"auth_token": ...}} for the right code, 400 for any other.

Its own module, so it gets its own container: the fixture brings services up
before anything else takes the s6-rc lock (see test_web.py).
"""
import pytest

pytestmark = pytest.mark.replica

MODDIR = "/usr/data/strata"
SCANDIR = MODDIR + "/etc/s6"
LIVE = "/run/s6-rc"
DB = MODDIR + "/etc/s6-rc/compiled/current"
CFG = "/usr/data/strata-data/config/moonraker-obico.cfg"
LOG = "/usr/data/logs/moonraker-obico.log"
TOOL = MODDIR + "/bin/strata-obico.sh"
PY = MODDIR + "/bin/python3.13"
SERVICE = SCANDIR + "/obico"

S6RC_T = 30000
CHANGE_T = 120000

GOOD_CODE = "123456"
TOKEN = "strata-replica-token-0123456789"
PORT = 3334
SERVER = "127.0.0.1:%d" % PORT
REQUESTS_LOG = "/tmp/fake-obico-requests.log"

FAKE_SERVER = r'''
import http.server, json, sys, urllib.parse
GOOD, TOKEN, LOG = sys.argv[1], sys.argv[2], sys.argv[3]
class H(http.server.BaseHTTPRequestHandler):
    def _answer(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    def _log(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n) if n else b""
        with open(LOG, "ab") as f:
            f.write(("%s %s " % (self.command, self.path)).encode() + body + b"\n")
    def do_POST(self):
        self._log()
        u = urllib.parse.urlparse(self.path)
        if u.path == "/api/v1/octo/verify/":
            code = urllib.parse.parse_qs(u.query).get("code", [""])[0]
            if code == GOOD:
                return self._answer(200, {"printer": {"id": 1, "name": "replica",
                                                      "auth_token": TOKEN}})
            return self._answer(400, {"detail": "invalid code"})
        self._answer(404, {})
    def do_GET(self):
        self._log()
        self._answer(404, {})
    def log_message(self, *a):
        pass
http.server.ThreadingHTTPServer(("127.0.0.1", int(sys.argv[4])), H).serve_forever()
'''


@pytest.fixture(scope="module")
def obico(printer):
    """moonraker and the obico service up under the shipped s6, and a fake
    Obico server listening on 127.0.0.1:3334."""
    box = printer
    if not box.file(TOOL).executable:
        pytest.fail("this package ships no Obico agent: %s is missing. Build a "
                    "package from this tree -- `make build`." % TOOL)

    box.write("/tmp/fake-obico.py", FAKE_SERVER)
    box.sh("rm -f %s; setsid %s /tmp/fake-obico.py %s %s %s %d "
           ">/tmp/fake-obico.out 2>&1 &" % (REQUESTS_LOG, PY, GOOD_CODE, TOKEN,
                                             REQUESTS_LOG, PORT))
    for _ in range(60):
        if box.listening(PORT):
            break
        box.sh("sleep 1")
    else:
        pytest.fail("the fake Obico server never listened: %s"
                    % box.file("/tmp/fake-obico.out").text)

    box.sh("mkdir -p %s" % SCANDIR)
    box.sh("setsid %s/bin/s6-svscan %s >>%s/etc/s6-svscan.log 2>&1 &"
           % (MODDIR, SCANDIR, MODDIR))
    for _ in range(20):
        if box.sh("%s/bin/s6-svscanctl -a %s" % (MODDIR, SCANDIR)).ok:
            break
        box.sh("sleep 1")
    else:
        pytest.fail("s6-svscan never answered on %s" % SCANDIR)

    started = box.sh("%s/bin/s6-rc-init -t %d -c %s -l %s %s 2>&1"
                     % (MODDIR, S6RC_T, DB, LIVE, SCANDIR))
    assert started.ok, "s6-rc-init failed: %s" % started.text
    change = box.sh("%s/bin/s6-rc -l %s -t %d -u change obico 2>&1"
                    % (MODDIR, LIVE, CHANGE_T))
    assert change.ok, "could not bring up obico (and moonraker): %s" % change.text
    return box


def _tool(box, *args):
    got = box.sh("%s %s 2>&1" % (TOOL, " ".join(args)), timeout=180)
    lines = [ln for ln in got.out.splitlines() if ln.startswith("obico: ")]
    return got, lines


def _agent_pids(box):
    return [p for p in box.ps() if "moonraker_obico.app" in " ".join(p.argv)]


def _wait(box, cond, secs):
    for _ in range(secs):
        if cond():
            return True
        box.sh("sleep 1")
    return cond()


# ------------------------------------------------------------- installed

def test_the_agent_imports_on_the_printers_python(printer):
    """The whole import graph of the agent's entry point, on the interpreter
    the service runs. app.py imports flask at module scope upstream; this is
    what fails if strata.patch stops applying or a dependency is left out."""
    got = printer.sh("cd %s/obico && %s -c 'import moonraker_obico.app' 2>&1"
                     % (MODDIR, PY), timeout=300)
    assert got.ok, "the agent does not import:\n%s" % got.text


def test_no_janus_binaries_shipped(printer):
    got = printer.sh("ls %s/obico/moonraker_obico/bin/janus/precomplied 2>&1" % MODDIR)
    assert not got.ok, "Janus builds for other boards shipped: %s" % got.text


def test_the_service_is_in_the_boot_set(printer):
    got = printer.sh("%s/bin/s6-rc-db -c %s contents ok-all" % (MODDIR, DB))
    assert got.ok, "s6-rc-db could not read the compiled database: %s" % got.text
    assert "obico" in got.out.split(), "obico is not in ok-all: %s" % got.out


def test_the_service_starts_after_moonraker(printer):
    got = printer.sh("%s/bin/s6-rc-db -c %s dependencies obico" % (MODDIR, DB))
    assert "moonraker" in got.out.split(), got.text


def test_obico_cfg_reaches_the_config_directory(printer):
    got = printer.sh("cmp %s/config/obico.cfg /usr/data/strata-data/config/obico.cfg"
                     % MODDIR)
    assert got.ok, "obico.cfg is not in the live config directory: %s" % got.text
    assert printer.sh("grep -qx '\\[include obico.cfg\\]' "
                      "/usr/data/strata-data/config/printer.base.cfg").ok


# --------------------------------------------------------------- unlinked

def test_unlinked_the_service_waits_and_runs_no_agent(obico):
    assert obico.sh("%s/bin/s6-svstat %s" % (MODDIR, SERVICE)).out.startswith("up")
    obico.sh("sleep 3")
    assert not _agent_pids(obico), "the agent started with no link"
    _, lines = _tool(obico, "status")
    assert lines and lines[0].startswith("obico: not linked"), lines


# ----------------------------------------------------- link: what fails

def test_a_code_that_is_not_six_digits_is_refused_before_the_network(obico):
    _, lines = _tool(obico, "link", SERVER, "12345")
    assert lines == ["obico: link failed: the code must be the 6 digits Obico shows"], lines
    assert not obico.sh("grep -q . %s" % REQUESTS_LOG).ok, "it asked the server anyway"


def test_an_unreachable_server_says_so(obico):
    _, lines = _tool(obico, "link", "127.0.0.1:1", GOOD_CODE)
    assert lines[-1].startswith("obico: link failed: cannot reach http://127.0.0.1:1"), lines
    assert not obico.sh("grep -q '^auth_token' %s" % CFG).ok


def test_a_wrong_code_is_not_accepted(obico):
    _, lines = _tool(obico, "link", SERVER, "654321")
    assert lines[-1].startswith("obico: link failed: the code was not accepted"), lines
    assert not obico.sh("grep -q '^auth_token' %s" % CFG).ok
    assert not _agent_pids(obico)


# -------------------------------------------------------- link: success

def test_the_right_code_links_and_starts_the_agent(obico):
    _, lines = _tool(obico, "link", SERVER, GOOD_CODE)
    assert lines[-1] == "obico: linked to http://%s" % SERVER, lines

    cfg = obico.file(CFG).text
    assert "auth_token = %s" % TOKEN in cfg, cfg
    assert "url = http://%s" % SERVER in cfg, cfg
    mode = obico.sh("%s -c 'import os,sys; print(oct(os.stat(sys.argv[1]).st_mode & 0o777))' %s"
                    % (PY, CFG))
    assert mode.out.strip() == "0o600", "the token file is not owner-only: %s (stat says %r)" % (
        mode.text, obico.sh("stat -c %%a %s" % CFG).text)
    assert "sentry_opt = out" in cfg, "crash reporting to obico.io is not switched off"
    assert "snapshot_url = http://127.0.0.1:8080/?action=snapshot" in cfg, cfg

    assert _wait(obico, lambda: bool(_agent_pids(obico)), 60), (
        "linked, but the agent never started. run script output:\n%s"
        % obico.sh("cat /usr/data/logs/s6.log 2>/dev/null | tail -20").text)
    # Up and staying up: an import or config failure dies within seconds and
    # s6 restarts it, so the pid would change.
    first = [p.pid for p in _agent_pids(obico)]
    obico.sh("sleep 15")
    assert [p.pid for p in _agent_pids(obico)] == first, "the agent is restarting"
    assert _wait(obico, lambda: "moonraker-obico config" in obico.file(LOG).text, 60), (
        "the agent never logged its config: %s" % obico.file(LOG).text[-2000:])


def test_status_reports_the_link(obico):
    _, lines = _tool(obico, "status")
    assert lines and lines[0].startswith("obico: linked to http://%s" % SERVER), lines


def test_the_token_never_reaches_the_log(obico):
    assert TOKEN not in obico.file(LOG).text


def test_no_streaming_failed_warning_is_posted(obico):
    """No Janus here is the expected mode (strata.patch), not an event the
    owner gets told about on every start."""
    assert "Streaming Failed" not in obico.file(REQUESTS_LOG).text


def test_moonraker_does_not_refuse_the_agent(obico):
    """The agent is a trusted local client of a Moonraker with API keys
    switched off, and that Moonraker answers 401 to any request carrying a
    key. An agent that fetches a key and sends it never gets past Moonraker,
    so the server only ever sees the printer as offline."""
    mr_log = "/usr/data/logs/moonraker.log"
    obico.sh("sleep 20")
    agent = obico.file(LOG).text
    assert "Moonraker rejected the API key" not in agent, agent[-2000:]
    assert "trying to fetch one" not in agent, agent[-2000:]
    refused = obico.sh("grep -c '401 GET /server/info (127.0.0.1)' %s" % mr_log)
    assert refused.out.strip() == "0", obico.sh("grep ' 401 ' %s | tail -5" % mr_log).text


# ------------------------------------------------------------- unlink

def test_unlink_removes_the_token_and_stops_the_agent(obico):
    _, lines = _tool(obico, "unlink")
    assert lines == ["obico: not linked"], lines
    assert not obico.sh("grep -q '^auth_token' %s" % CFG).ok
    assert _wait(obico, lambda: not _agent_pids(obico), 30), "the agent kept running"
    # s6-supervise holds a respawn for a second after a quick death, so "down
    # (signal SIGTERM) 0 seconds, want up" is the restart in progress.
    svstat = "%s/bin/s6-svstat %s" % (MODDIR, SERVICE)
    assert _wait(obico, lambda: obico.sh(svstat).out.startswith("up"), 10), (
        "the service went down instead of back to waiting: %s" % obico.sh(svstat).text)
    _, lines = _tool(obico, "status")
    assert lines[0] == "obico: not linked (last server http://%s)" % SERVER, lines

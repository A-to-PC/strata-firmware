#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
#
# strata-ai.py -- the on-printer AI check: watches the camera during a print
# and warns, or pauses, when it sees a failure.
#
# AI model provided by Printer Buddy (https://github.com/printer-buddy/printer-buddy).
# The model and its numpy runner (ai/lite_numpy.py) ship unchanged, with their
# LICENSE and NOTICE beside them in $MODDIR/ai. This file is Strata's own; it
# imports that runner, so it carries the runner's licence.
#
# A CHOICE, OFF UNTIL THE OWNER TURNS IT ON (Jason, 23/12/2026: "no one is
# going to run both, I am adding it for a choice"). It does not talk to Obico
# and Obico does not talk to it; either can be used, alone.
#
#   AI_CHECK ENABLE=1         turn it on (Mainsail/Fluidd console or macro list)
#   AI_CHECK PAUSE=0          warn only, never pause
#   AI_CHECK                  show the settings
#
# The settings live in Klipper's saved variables (ai_check, ai_check_pause,
# ai_check_threshold), read through Moonraker every loop, so a change takes
# effect at the next check without a restart.
#
# HOW IT DECIDES, while a print is running and the check is on: a camera
# snapshot every 30 s, scored by the model. If any of the failure labels
# (spaghetti, warping, first layer, failure) scores at or over the threshold
# (0.6) on 3 checks in a row, it shows a message on the screen and in the
# console, and pauses the print when ai_check_pause is 1 (the default). One
# alert per run of bad checks: after a resume it starts counting again.
#
# DARK FRAMES ARE SKIPPED. Measured 23/12/2026 on a C5 Pro: with the chamber
# light off the camera's dark, noisy frame scored spaghetti 0.81-0.92; with the
# light on every label scored 0.008 or less. A frame whose mean brightness is
# under 40 (of 255) is not scored and does not count toward the 3; the light
# is switched on by START_PRINT, so this only bites when someone turns it off.
#
# MEMORY: the model is loaded only while the check is on and a print runs
# (about 25 MB more), and dropped when the check is turned off. Scoring a frame
# takes about half a second of one core.
import gc
import io
import json
import os
import sys
import time
import urllib.request

MODDIR = os.environ.get("MODDIR", "/usr/data/strata")
AI_DIR = os.path.join(MODDIR, "ai")
MOONRAKER = "http://127.0.0.1:7125"
SNAPSHOT = "http://127.0.0.1/webcam/?action=snapshot"
RUN_DIR = "/run/strata-ai"
STATE = os.path.join(RUN_DIR, "state.json")
LOG = "/usr/data/logs/strata-ai.log"
LOG_MAX = 512 * 1024

INTERVAL = 30.0          # seconds between checks while printing
IDLE_POLL = 10.0         # seconds between looks at the print state otherwise
IN_A_ROW = 3             # bad checks in a row before the alert
DEFAULT_THRESHOLD = 0.6  # Printer Buddy's own default
MIN_BRIGHTNESS = 40.0    # mean of 0-255; under this the frame is not scored
RECENT = 20              # checks kept in the state file


def log(*parts):
    line = time.strftime("%Y-%m-%d %H:%M:%S ") + " ".join(str(p) for p in parts)
    print(line, flush=True)
    try:
        if os.path.exists(LOG) and os.path.getsize(LOG) > LOG_MAX:
            os.replace(LOG, LOG + ".1")
        with open(LOG, "a") as f:
            f.write(line + "\n")
    except OSError:
        pass


# --------------------------------------------------------------------------
# The decision, kept apart from the I/O so the tests can drive it.
# --------------------------------------------------------------------------

def settings_from(variables):
    """Klipper saved variables -> (enabled, pause, threshold). Off by default."""
    v = variables or {}

    def num(key, default):
        try:
            return float(v.get(key, default))
        except (TypeError, ValueError):
            return default

    enabled = num("ai_check", 0) >= 1
    pause = num("ai_check_pause", 1) >= 1
    threshold = num("ai_check_threshold", DEFAULT_THRESHOLD)
    if not 0.05 <= threshold <= 0.99:
        threshold = DEFAULT_THRESHOLD
    return enabled, pause, threshold


def top_alert(labels, scores, alert):
    """The highest-scoring failure label: (label, score)."""
    best = None
    for name, score in zip(labels, scores):
        if name in alert and (best is None or score > best[1]):
            best = (name, float(score))
    return best


class Watch:
    """Counts bad checks in a row and says when to alert (once per run)."""

    def __init__(self, in_a_row=IN_A_ROW):
        self.in_a_row = in_a_row
        self.reset()

    def reset(self):
        self.strikes = 0
        self.alerted = False

    def check(self, label, score, threshold):
        """One scored frame. Returns True exactly when the alert should fire."""
        if score >= threshold:
            self.strikes += 1
        else:
            self.strikes = 0
            self.alerted = False
        if self.strikes >= self.in_a_row and not self.alerted:
            self.alerted = True
            return True
        return False


def brightness(img):
    """Mean brightness 0-255 of a PIL image, on a small copy."""
    from PIL import ImageStat
    small = img.convert("L").resize((64, 36))
    return float(ImageStat.Stat(small).mean[0])


def alert_text(label, score, paused):
    what = label.replace("_", " ")
    text = "AI check: possible %s (%d%%)" % (what, int(round(score * 100)))
    return text + (", print paused" if paused else "")


# --------------------------------------------------------------------------
# I/O
# --------------------------------------------------------------------------

def get(url, timeout=15):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read()


def post(url, body=None, timeout=15):
    data = json.dumps(body or {}).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def printer_status():
    """(print state, saved variables) from Moonraker."""
    j = json.loads(get(MOONRAKER + "/printer/objects/query?print_stats=state&save_variables"))
    st = j["result"]["status"]
    return (st.get("print_stats", {}).get("state", ""),
            st.get("save_variables", {}).get("variables", {}))


def gcode(script):
    post(MOONRAKER + "/printer/gcode/script", {"script": script})


def tell(text):
    """The alert on the screen and console (ff-ai.cfg _AI_TELL). Never raises:
    a failed message must not stop anything after it."""
    msg = text.replace('"', "'")
    try:
        gcode('_AI_TELL MSG="%s"' % msg)
    except Exception as e:
        log("could not show the alert: %s" % e)


def write_state(state):
    try:
        os.makedirs(RUN_DIR, exist_ok=True)
        tmp = STATE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(state, f)
        os.replace(tmp, STATE)
    except OSError:
        pass


def load_model():
    sys.path.insert(0, AI_DIR)
    from lite_numpy import LiteModel
    model = LiteModel.load(os.path.join(AI_DIR, "printer-buddy-lite.npz"))
    with open(os.path.join(AI_DIR, "model.json")) as f:
        meta = json.load(f)
    return model, meta["labels"], set(meta.get("alert", []))


def main():
    log("started; off until AI_CHECK ENABLE=1")
    watch = Watch()
    model = labels = alert = None
    recent = []
    dark_noted = False
    was = None
    while True:
        try:
            state, variables = printer_status()
            enabled, pause, threshold = settings_from(variables)
            if (enabled, pause, threshold) != was:
                log("settings: %s, %s, threshold %.2f" % (
                    "on" if enabled else "off", "pause" if pause else "warn only", threshold))
                was = (enabled, pause, threshold)
            if not enabled and model is not None:
                model = labels = alert = None
                gc.collect()
                log("model unloaded")
            if not enabled or state != "printing":
                watch.reset()
                dark_noted = False
                write_state({"time": time.time(), "enabled": enabled, "pause": pause,
                             "threshold": threshold, "printing": state == "printing",
                             "strikes": 0, "recent": recent})
                time.sleep(IDLE_POLL)
                continue

            if model is None:
                t = time.time()
                model, labels, alert = load_model()
                log("model loaded in %.1f s" % (time.time() - t))

            started = time.time()
            from PIL import Image
            img = Image.open(io.BytesIO(get(SNAPSHOT)))
            img.load()
            light = brightness(img)
            if light < MIN_BRIGHTNESS:
                if not dark_noted:
                    log("frame too dark to judge (brightness %.0f): not scored until the light is on" % light)
                    dark_noted = True
                entry = {"time": started, "dark": round(light, 1)}
            else:
                dark_noted = False
                scores = model.score(model.preprocess(img))
                label, score = top_alert(labels, scores, alert)
                fire = watch.check(label, score, threshold)
                entry = {"time": started, "label": label, "score": round(score, 3),
                         "strikes": watch.strikes}
                log("%s %.0f%% (%d in a row, %.1f s)" % (
                    label, score * 100, watch.strikes, time.time() - started))
                if fire:
                    text = alert_text(label, score, pause)
                    if pause:  # the pause first: nothing may stand in its way
                        post(MOONRAKER + "/printer/print/pause")
                    tell(text)
                    log("ALERT: " + text)
                    entry["alert"] = True
            recent = (recent + [entry])[-RECENT:]
            write_state({"time": time.time(), "enabled": True, "pause": pause,
                         "threshold": threshold, "printing": True,
                         "strikes": watch.strikes, "recent": recent})
            time.sleep(max(1.0, INTERVAL - (time.time() - started)))
        except KeyboardInterrupt:
            return
        except Exception as e:  # Moonraker restarting, camera busy: try again
            log("error:", e)
            time.sleep(15)


if __name__ == "__main__":
    main()

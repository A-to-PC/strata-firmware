"""The Moonraker config we ship: the camera.

One camera, and it is the printer's live MJPEG stream. mjpg-streamer serves a
real stream on :8080, so Mainsail plays it directly at the camera's own rate.
`mjpegstreamer-adaptive` would instead poll snapshots at target_fps, which is
the choppier picture, and a printer that also carried a stream entry from an
older install showed the same feed twice.
"""
import configparser

import pytest

from lib.paths import ROOT

pytestmark = pytest.mark.static

CONF = ROOT / "pkgs" / "moonraker" / "payload" / "config" / "moonraker.conf"


def _conf():
    parser = configparser.RawConfigParser(strict=False)
    parser.read_string(CONF.read_text())
    return parser


def _webcams(parser):
    return [s for s in parser.sections() if s.split()[0] == "webcam"]


def test_one_camera_is_shipped():
    assert _webcams(_conf()) == ["webcam strata"]


def test_the_camera_is_the_live_stream_not_snapshot_polling():
    cam = _conf()["webcam strata"]
    assert cam.get("service") == "mjpegstreamer"
    assert cam.get("stream_url") == "/webcam/?action=stream"
    assert cam.get("snapshot_url") == "/webcam/?action=snapshot"

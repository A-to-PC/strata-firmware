# Strata: power the printer off and back on through a network power switch.
#
# Moonraker's own [power <name>] device gives On and Off (and HelixScreen,
# Mainsail and Fluidd show it). A printer cannot switch itself back on, so a
# Restart needs a switch that turns its outlet off for a time and back on by
# itself -- the Dataprobe iBoot-G2's timed off (s=0&t=<seconds>), Tasmota's
# PulseTime, a Shelly's toggle_after. This component sends that one request.
#
#   [strata_power]
#   device: Printer            # the [power Printer] section it belongs to
#   restart_url: http://172.16.77.204/?s=0&t=30&u=admin&p={secrets.iboot.password|urlencode}
#   #restart_delay: 1.0        # seconds between the reply and the request
#
# The URL is a template, so a password can come from moonraker.secrets.
#
#   GET  /machine/strata_power/info     {"device": ..., "can_restart": true}
#   POST /machine/strata_power/restart  replies first, then sends the request
#   remote method strata_power_restart  for the POWER_RESTART macro
#
# Our own code (Jason, 21/12/2026: "a setable power device for on off restart
# to function on screen"). A restart is allowed during a print; the screen
# warns first (Jason, 22/12/2026), and power-loss recovery can resume it.
from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Dict

from ..common import RequestType

if TYPE_CHECKING:
    from ..common import WebRequest
    from ..confighelper import ConfigHelper


class StrataPower:
    def __init__(self, config: ConfigHelper) -> None:
        self.server = config.get_server()
        self.device: str = config.get("device", "Printer")
        self.restart_url: str = config.gettemplate("restart_url").render()
        self.restart_delay: float = config.getfloat(
            "restart_delay", 1., minval=0.)
        self.pending = False
        self.server.register_endpoint(
            "/machine/strata_power/info", RequestType.GET, self._handle_info)
        self.server.register_endpoint(
            "/machine/strata_power/restart", RequestType.POST,
            self._handle_restart)
        self.server.register_remote_method(
            "strata_power_restart", self.restart)

    def info(self) -> Dict[str, Any]:
        return {"device": self.device, "can_restart": bool(self.restart_url),
                "restarting": self.pending}

    async def _handle_info(self, web_request: WebRequest) -> Dict[str, Any]:
        return self.info()

    async def _handle_restart(self, web_request: WebRequest) -> Dict[str, Any]:
        self.restart()
        return {"result": "restarting", "device": self.device,
                "delay": self.restart_delay}

    def restart(self) -> None:
        """Answer now, switch later: the request takes this server's power
        away, so whoever asked gets its reply before the switch is called."""
        if self.pending:
            return
        self.pending = True
        logging.info("strata_power: restarting '%s' in %.1f s",
                     self.device, self.restart_delay)
        self.server.get_event_loop().delay_callback(
            self.restart_delay, self._send)

    async def _send(self) -> None:
        client = self.server.lookup_component("http_client")
        try:
            # Moonraker's own [power] http device's numbers: the iBoot-G2
            # can be slow to answer, or drop a connection while it is busy.
            resp = await client.get(self.restart_url, request_timeout=20.,
                                    attempts=3, retry_pause_time=1.,
                                    enable_cache=False)
            resp.raise_for_status()
        except Exception as e:
            # Never log the URL: it can carry the switch's password.
            logging.warning("strata_power: the switch for '%s' did not take "
                            "the restart (%s)", self.device,
                            type(e).__name__)
            self.pending = False
            return
        logging.info("strata_power: '%s' switched off; it comes back on by "
                     "itself", self.device)


def load_component(config: ConfigHelper) -> StrataPower:
    return StrataPower(config)

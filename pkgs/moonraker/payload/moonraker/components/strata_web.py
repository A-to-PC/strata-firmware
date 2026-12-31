# Strata: which web page answers on the printer's plain address (port 80).
#
#   [strata_web]
#   #default_file: /usr/data/strata-data/web-default.conf
#   #www: /usr/data/strata/www
#   #nginx_service: /usr/data/strata/etc/s6/nginx
#   #s6_svc: /usr/data/strata/bin/s6-svc
#
# Jason, 31/12/2026: "a setting in firmware to set which is standard 80 for
# no :81-82 needed, just ip". Every page keeps its own port as well
# (Mainsail 83, Fluidd 81, Strata Dashboard 82); port 80 shows the one picked
# here, Mainsail until the owner changes it.
#
# nginx's port 80 server includes default_file, which holds one `root` line.
# This writes it and reloads nginx (s6-svc -h); the choice itself is kept in
# Moonraker's database so it survives updates. The nginx run script seeds the
# file with Mainsail when it is missing or not one of ours, so nginx always
# starts.
#
#   GET  /server/strata_web/default   {"default": id, "choices": [...]}
#   POST /server/strata_web/default   default=<id>
#
# Our own code.
from __future__ import annotations

import asyncio
import logging
import os
from typing import TYPE_CHECKING, Any, Dict, List

from ..common import RequestType

if TYPE_CHECKING:
    from ..common import WebRequest
    from ..confighelper import ConfigHelper

DB_NAMESPACE = "strata_web"
DEFAULT = "mainsail"

# id -> (label, its own port, folder under www)
CHOICES: Dict[str, tuple] = {
    "mainsail": ("Mainsail", 83, "mainsail"),
    "fluidd": ("Fluidd", 81, "fluidd"),
    "dashboard": ("Strata Dashboard", 82, "strata-dashboard"),
}


def choice_list() -> List[Dict[str, Any]]:
    return [{"id": k, "label": v[0], "port": v[1]} for k, v in CHOICES.items()]


def root_conf(www: str, choice: str) -> str:
    """The line nginx's port 80 server includes for a choice."""
    if choice not in CHOICES:
        raise ValueError("default must be one of %s" % ", ".join(CHOICES))
    return "root %s/%s;\n" % (www.rstrip("/"), CHOICES[choice][2])


def write_atomic(path: str, text: str) -> bool:
    """Write text to path whole; False (nothing written) when it is already
    there, so an unchanged choice does not reload nginx."""
    try:
        with open(path, "r") as fh:
            if fh.read() == text:
                return False
    except OSError:
        pass
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)
    return True


class StrataWeb:
    def __init__(self, config: ConfigHelper) -> None:
        self.server = config.get_server()
        self.default_file: str = config.get(
            "default_file", "/usr/data/strata-data/web-default.conf")
        self.www: str = config.get("www", "/usr/data/strata/www")
        self.nginx_service: str = config.get(
            "nginx_service", "/usr/data/strata/etc/s6/nginx")
        self.s6_svc: str = config.get(
            "s6_svc", "/usr/data/strata/bin/s6-svc")
        database = self.server.lookup_component("database")
        self.db = database.register_local_namespace(DB_NAMESPACE)
        self.choice = DEFAULT
        self.server.register_endpoint(
            "/server/strata_web/default", RequestType.GET | RequestType.POST,
            self._handle_default)

    async def component_init(self) -> None:
        saved = await self.db.get("default", DEFAULT)
        self.choice = saved if saved in CHOICES else DEFAULT
        await self.apply()

    def status(self) -> Dict[str, Any]:
        return {"default": self.choice, "choices": choice_list()}

    async def _handle_default(self, web_request: WebRequest
                              ) -> Dict[str, Any]:
        if web_request.get_request_type() == RequestType.POST:
            choice = web_request.get_str("default")
            if choice not in CHOICES:
                raise self.server.error(
                    "default must be one of %s" % ", ".join(CHOICES), 400)
            self.choice = choice
            await self.db.insert("default", choice)
            await self.apply()
        return self.status()

    async def apply(self) -> None:
        try:
            changed = write_atomic(self.default_file,
                                   root_conf(self.www, self.choice))
        except OSError:
            logging.exception("strata_web: could not write %s",
                              self.default_file)
            return
        if changed:
            await self.reload_nginx()

    async def reload_nginx(self) -> None:
        """s6-svc -h: nginx re-reads its config, open pages stay up."""
        try:
            proc = await asyncio.create_subprocess_exec(
                self.s6_svc, "-h", self.nginx_service,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE)
            _, err = await asyncio.wait_for(proc.communicate(), 10.)
        except Exception:
            logging.exception("strata_web: nginx reload failed")
            return
        if proc.returncode:
            logging.warning("strata_web: s6-svc -h exit %s: %s",
                            proc.returncode, err.decode(errors="replace"))
        else:
            logging.info("strata_web: port 80 now shows %s", self.choice)


def load_component(config: ConfigHelper) -> StrataWeb:
    return StrataWeb(config)

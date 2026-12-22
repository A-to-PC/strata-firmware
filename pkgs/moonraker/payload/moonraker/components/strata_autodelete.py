# Strata: delete uploaded G-code files that were never printed, once they are
# older than a set number of days.
#
#   [strata_autodelete]
#   #days: 30              # a file this many days old, never printed, goes
#   #check_hours: 24       # how often it looks
#
# OFF until the owner turns it on (touchscreen, or the settings endpoint); the
# switch is kept in Moonraker's database so it survives updates.
#
# "Never printed" = no job in Moonraker's print history names the file. The
# age is the file's modified time, which is its upload time for a file sent
# from a slicer. A file being printed is never deleted (Moonraker refuses it).
#
#   GET  /server/strata_autodelete/status    enabled, days, last run, last deleted
#   POST /server/strata_autodelete/settings  enabled=true|false
#   POST /server/strata_autodelete/run       now; dry_run=true lists only,
#                                            folder=<dir> limits it to one folder
#
# Our own code (Jason, 21/12/2026: "delete models older then 30days not
# printed on/off toggle"; 22/12/2026: ships off).
from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from ..common import RequestType

if TYPE_CHECKING:
    from ..common import WebRequest
    from ..confighelper import ConfigHelper

DB_NAMESPACE = "strata_autodelete"
FIRST_CHECK_DELAY = 600.


def pick_victims(files: Dict[str, Dict[str, Any]], printed: set,
                 now: float, days: float,
                 folder: Optional[str] = None) -> List[str]:
    """The files to delete: never printed, modified more than `days` ago,
    and inside `folder` when one is given. Paths are relative to gcodes."""
    cutoff = now - days * 86400.
    prefix = folder.strip("/") + "/" if folder else ""
    out = []
    for path, info in files.items():
        if prefix and not path.startswith(prefix):
            continue
        if path in printed:
            continue
        mtime = info.get("modified") or 0
        if 0 < mtime < cutoff:
            out.append(path)
    return sorted(out)


class StrataAutoDelete:
    def __init__(self, config: ConfigHelper) -> None:
        self.server = config.get_server()
        self.days: float = config.getfloat("days", 30., minval=1.)
        self.check_hours: float = config.getfloat(
            "check_hours", 24., minval=1.)
        database = self.server.lookup_component("database")
        self.db = database.register_local_namespace(DB_NAMESPACE)
        self.enabled = False
        self.last_run: float = 0.
        self.last_deleted: List[str] = []
        self.timer = self.server.get_event_loop().register_timer(self._tick)
        self.server.register_endpoint(
            "/server/strata_autodelete/status", RequestType.GET,
            self._handle_status)
        self.server.register_endpoint(
            "/server/strata_autodelete/settings", RequestType.POST,
            self._handle_settings)
        self.server.register_endpoint(
            "/server/strata_autodelete/run", RequestType.POST,
            self._handle_run)

    async def component_init(self) -> None:
        self.enabled = bool(await self.db.get("enabled", False))
        self.timer.start(delay=FIRST_CHECK_DELAY)

    def status(self) -> Dict[str, Any]:
        return {"enabled": self.enabled, "days": self.days,
                "last_run": self.last_run, "last_deleted": self.last_deleted}

    async def _handle_status(self, web_request: WebRequest) -> Dict[str, Any]:
        return self.status()

    async def _handle_settings(self, web_request: WebRequest
                               ) -> Dict[str, Any]:
        self.enabled = web_request.get_boolean("enabled")
        await self.db.insert("enabled", self.enabled)
        logging.info("strata_autodelete: %s",
                     "on" if self.enabled else "off")
        return self.status()

    async def _handle_run(self, web_request: WebRequest) -> Dict[str, Any]:
        dry_run = web_request.get_boolean("dry_run", False)
        folder = web_request.get_str("folder", None)
        return await self.run(dry_run=dry_run, folder=folder)

    async def _tick(self, eventtime: float) -> float:
        if self.enabled:
            try:
                await self.run()
            except Exception:
                logging.exception("strata_autodelete: check failed")
        return eventtime + self.check_hours * 3600.

    async def printed_files(self) -> set:
        history = self.server.lookup_component("history")
        cursor = await history.history_table.execute(
            "SELECT DISTINCT filename FROM job_history", ())
        await cursor.set_arraysize(1000)
        return {row["filename"] for row in await cursor.fetchall()}

    async def run(self, dry_run: bool = False,
                  folder: Optional[str] = None) -> Dict[str, Any]:
        fm = self.server.lookup_component("file_manager")
        files = fm.get_file_list("gcodes")
        victims = pick_victims(files, await self.printed_files(),
                               time.time(), self.days, folder)
        if dry_run:
            return {"dry_run": True, "files": victims}
        deleted: List[str] = []
        for path in victims:
            try:
                await fm.delete_file("gcodes/" + path)
            except Exception as e:
                logging.info("strata_autodelete: kept '%s' (%s)", path, e)
                continue
            deleted.append(path)
        self.last_run = time.time()
        self.last_deleted = deleted
        logging.info("strata_autodelete: deleted %d never-printed file(s) "
                     "older than %g days", len(deleted), self.days)
        return {"dry_run": False, "files": deleted}


def load_component(config: ConfigHelper) -> StrataAutoDelete:
    return StrataAutoDelete(config)

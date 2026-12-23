"""Is there a newer version? Asks GitHub for the project's latest published release, at most once a day.

Only the downloaded Mac and Windows app does this (the App Store updates the Apple app). The request carries
nothing about the rider: no id, no version, no settings (see PRIVACY.md). The rider can switch it off on the
About screen; the choice and the last answer are kept in DATA_DIR/update.json. Without a network, or with an
answer that makes no sense, nothing is shown and the next start tries again.
"""

import json
import logging
import re
import threading
import time
import urllib.request
from collections.abc import Callable
from pathlib import Path

from wattdisco.core.files import write_atomic
from wattdisco.core.net import tls_context

log = logging.getLogger(__name__)

LATEST_URL = "https://api.github.com/repos/hunorkertesz/wattdisco/releases/latest"
RELEASE_PAGE = "https://github.com/hunorkertesz/wattdisco/releases/tag/v{}"
EVERY_S = 24 * 3600
RETRY_S = 15 * 60  # no answer: not again on every screen
TIMEOUT_S = 6
MAX_ANSWER = 1_000_000  # bytes


def parse(version: str | None) -> tuple[int, int, int] | None:
    """"v1.7.0" -> (1, 7, 0); None for anything else (a beta, a made-up tag)."""
    m = re.fullmatch(r"v?(\d{1,4})\.(\d{1,4})\.(\d{1,4})", version or "")
    return tuple(int(x) for x in m.groups()) if m else None


def fetch_latest() -> str:
    """The tag of the latest published release."""
    request = urllib.request.Request(LATEST_URL, headers={"User-Agent": "WattDisco", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(request, timeout=TIMEOUT_S, context=tls_context()) as r:
        return str(json.loads(r.read(MAX_ANSWER))["tag_name"])


class Updates:
    """The version check: the rider's choice, the last answer, and when to ask again."""

    def __init__(self, path: Path, current: str, fetch: Callable[[], str] = fetch_latest,
                 now: Callable[[], float] = time.time) -> None:
        self.path = path
        self.current = current
        self.fetch = fetch
        self.now = now
        self._tried = float("-inf")
        self._lock = threading.Lock()  # two screens may ask at once
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        self.data = data if isinstance(data, dict) else {}

    @property
    def on(self) -> bool:
        return self.data.get("on") is not False

    def set_on(self, on: bool) -> None:
        with self._lock:
            self.data = {**self.data, "on": bool(on)}
            self._save()

    def status(self) -> dict:
        """What the screens show; asks GitHub first when a day has passed. Blocks: run it in a thread."""
        with self._lock:
            checked = self.data.get("checked")
            due = not isinstance(checked, (int, float)) or not 0 <= self.now() - checked < EVERY_S
            if self.on and due and not 0 <= self.now() - self._tried < RETRY_S:
                self._tried = self.now()
                try:
                    tag = self.fetch()
                    if parse(tag):
                        self.data = {**self.data, "latest": tag.removeprefix("v"), "checked": self.now()}
                        self._save()
                except Exception as e:  # offline, blocked, a changed answer: never the rider's problem
                    log.info("no answer about new versions: %s", type(e).__name__)
            latest, mine = parse(self.data.get("latest")), parse(self.current)
            newer = bool(self.on and latest and mine and latest > mine)
            version = ".".join(map(str, latest)) if newer else None
            return {"supported": True, "on": self.on, "current": self.current, "available": version,
                    "url": RELEASE_PAGE.format(version) if newer else None}

    def _save(self) -> None:
        try:
            write_atomic(self.path, json.dumps(self.data))
        except OSError as e:
            log.warning("could not save the version check: %s", e)

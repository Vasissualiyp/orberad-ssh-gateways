"""The chosen way of each group, kept in `ways.json` so that every process shares it, and one
probe at a time per group within a process."""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from typing import Any

from agentctl_core.hosts import inventory
from agentctl_core.hosts.inventory import HostConf
from agentctl_core.kernel.clock import Clock
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.store import JsonStore

from actl_ssh_gateways.chain import SOCK_RE, Way
from actl_ssh_gateways.config import DEST_RE, Group, Settings
from actl_ssh_gateways.probe import probe_group

_WAY_KEYS = ("via", "via_local", "via_ssh", "sock", "at")  # the fields of a Way after `group`
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


def _lock(gid: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(gid, threading.Lock())


def _table(data: dict[str, Any]) -> dict[str, Any]:
    ways = data.get("ways")
    return ways if isinstance(ways, dict) else {}


def _shaped(entry: Any) -> bool:
    """Whether a stored entry can be trusted to have the fields that are read from it."""
    if not isinstance(entry, dict) or not isinstance(entry.get("at"), (int, float)):
        return False
    if entry.get("ok") is False:
        return isinstance(entry.get("text"), str)
    via_ssh, sock = entry.get("via_ssh"), entry.get("sock")
    return (
        entry.get("ok") is True
        and isinstance(entry.get("via"), str)
        and isinstance(entry.get("via_local"), bool)
        and isinstance(via_ssh, str)
        and (entry["via_local"] or DEST_RE.fullmatch(via_ssh) is not None)
        and (sock is None or (isinstance(sock, str) and SOCK_RE.fullmatch(sock) is not None))
    )


class Ways:
    def __init__(
        self,
        store: JsonStore,
        settings: Settings,
        *,
        clock: Clock,
        hosts: Callable[[], Sequence[HostConf]] = inventory.hosts,
    ) -> None:
        self.store, self.settings, self.clock, self.hosts = store, settings, clock, hosts

    def choose(self, group: Group, *, timeout: float | None = None) -> Way:
        """The cached way, else a fresh probe; Refused when no candidate has one."""
        with _lock(group.id):
            entry = self.cached(group.id)
            if entry is not None:
                age = self.clock.now() - entry["at"]
                if not entry["ok"] and age < self.settings.retry_s:
                    raise self._refused(group, entry["text"])
                if entry["ok"] and age < self.settings.cache_s and self.fits(entry, group):
                    return Way(group.id, *(entry[k] for k in _WAY_KEYS))
            limit = self.settings.probe_timeout_s
            way, text = self._probe(group, min(limit, timeout or limit))
            if way is None:
                raise self._refused(group, text)
            return way

    def fits(self, entry: dict[str, Any], group: Group) -> bool:
        """Whether a positive entry still answers this group as it is configured now."""
        return entry["via"] in group.candidates and (entry["sock"] is not None) == (
            group.probe == "control_socket"
        )

    def cached(self, gid: str) -> dict[str, Any] | None:
        entry = _table(self.store.read()).get(gid)
        return dict(entry) if _shaped(entry) else None

    def probe(self, group: Group) -> Way | None:
        with _lock(group.id):
            self.forget(group.id)
            return self._probe(group, self.settings.probe_timeout_s)[0]

    def forget(self, gid: str | None = None) -> list[str]:
        gone: list[str] = []

        def drop(data: dict[str, Any]) -> dict[str, Any] | None:
            ways = _table(data)
            gone.extend(k for k in ways if gid is None or k == gid)
            if not gone:
                return None
            return {**data, "ways": {k: v for k, v in ways.items() if k not in gone}}

        self.store.update(drop)
        return gone

    def _probe(self, group: Group, timeout: float) -> tuple[Way | None, str]:
        """Probe, store what came out, and give it with the refusal text."""
        without_bash: list[str] = []
        way = probe_group(
            group,
            self.hosts(),
            timeout=timeout,
            remote_ssh=self.settings.remote_ssh,
            now=self.clock.now,
            without_bash=without_bash,
        )
        text = group.refusal
        if without_bash:
            text += f" (bash is missing on {', '.join(without_bash)})"
        if way is None:
            entry: dict[str, Any] = {"ok": False, "at": self.clock.now(), "text": text}
        else:
            entry = {
                "ok": True,
                "via": way.via,
                "via_local": way.via_local,
                "via_ssh": way.via_ssh,
                "sock": way.sock,
                "probe": group.probe,
                "at": way.at,
            }
        self.store.update(lambda data: {**data, "ways": {**_table(data), group.id: entry}})
        return way, text

    @staticmethod
    def _refused(group: Group, text: str) -> Refused:
        return Refused("host_down", text, status="unreachable", group=group.id)

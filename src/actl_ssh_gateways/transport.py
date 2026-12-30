"""The `core.transports` item that carries calls through a gateway, and the service that offers
the same to other plugins."""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from typing import Any

from agentctl_core.hosts import inventory
from agentctl_core.hosts.inventory import HostConf
from agentctl_core.hosts.transport import run_bounded
from agentctl_core.kernel.clock import Clock, iso
from agentctl_core.kernel.errors import NotFound, Refused

from actl_ssh_gateways import chain
from actl_ssh_gateways.config import Group, Settings
from actl_ssh_gateways.probe import require_ssh
from actl_ssh_gateways.ways import Ways


def host_conf(name: str) -> HostConf:
    """The usable [[hosts]] entry of `name`: NotFound, or Refused as core refuses it before it
    calls a transport (a config error, `mode = "off"`)."""
    conf = next((h for h in inventory.hosts() if h.name == name), None)
    if conf is None:
        raise NotFound(f"no host {name!r}")
    if conf.error:
        raise Refused("host_down", f"{name}: {conf.error}", host=name, status="config")
    if conf.mode == "off":
        raise Refused("host_down", f"{name} is switched off in the config", host=name, status="off")
    return conf


class Lazy:
    """A value built on its first use and kept: settings need the inventory, which must not be
    read while the plugin registers."""

    def __init__(self, build: Callable[[], Any]) -> None:
        self._build = build
        self._lock = threading.Lock()
        self._value: Any = None

    def get(self) -> Any:
        with self._lock:
            if self._value is None:
                self._value = self._build()
            return self._value


class GatewayTransport:
    id = "ssh-gateways"

    def __init__(self, settings: Settings | Lazy, ways: Ways | Lazy, *, clock: Clock) -> None:
        self._settings, self._ways, self.clock = settings, ways, clock

    @property
    def settings(self) -> Settings:
        return self._settings.get() if isinstance(self._settings, Lazy) else self._settings

    @property
    def ways(self) -> Ways:
        return self._ways.get() if isinstance(self._ways, Lazy) else self._ways

    def group_for(self, host: HostConf) -> Group:
        """The usable group of a host, or the Refused that says what to fix."""
        group = self.settings.group_of(host.name)
        if group is None:
            text = (
                f"{host.name} uses transport ssh-gateways but is in no gateway group: "
                "add it to members of a group in [plugins.ssh-gateways]"
            )
        elif group.error:
            text = f"{host.name}: gateway group {group.id}: {group.error}"
        else:
            return group
        raise Refused("host_down", text, host=host.name, status="config")

    def choose(self, host: HostConf, group: Group, *, timeout: float | None = None) -> chain.Way:
        require_ssh(host.name)
        try:
            return self.ways.choose(group, timeout=timeout)
        except Refused as refused:
            extra = {**refused.extra, "host": host.name}
            raise Refused(refused.code, refused.text, **extra) from None

    def chain(self, host: HostConf, group: Group, way: chain.Way, argv: Sequence[str], **how: Any):
        """The whole command line; `how` may say interactive=True."""
        try:
            return chain.command(
                group, way, host.ssh, argv, remote_ssh=self.settings.remote_ssh, **how
            )
        except ValueError:
            text = f"{host.name}: not an ssh destination"
            raise Refused("host_down", text, host=host.name, status="config") from None

    def run(
        self, host: HostConf, argv: list[str], *, input: bytes | None = None, timeout: float = 20.0
    ) -> tuple[int, bytes, bytes]:
        group = self.group_for(host)
        started = self.clock.monotonic()
        way = self.choose(host, group, timeout=timeout)
        left = timeout - (self.clock.monotonic() - started)
        late = f"timed out after {timeout:g} s".encode()  # core reads this as status "timeout"
        if left < 1:
            return 255, b"", late
        full = self.chain(host, group, way, argv)
        code, out, err = run_bounded(full, input=input, timeout=left)
        if code == 255:  # perhaps the way broke: probe again at the next call
            self.ways.forget(group.id)
            if err == f"timed out after {left:g} s".encode():
                err = late
        return code, out, err


def status(transport: GatewayTransport) -> dict[str, Any]:
    """The groups and their cached ways, as `actl ssh-gateways --json` prints them; no probe."""
    settings, ways = transport.settings, transport.ways
    rows = [_row(group, ways) for group in settings.groups]
    return {"groups": rows, "errors": list(settings.errors)}


def _row(group: Group, ways: Ways) -> dict[str, Any]:
    entry = None if group.error else ways.cached(group.id)
    if entry and entry["ok"] and not ways.fits(entry, group):
        entry = None
    way = refusal = checked = None
    if entry:
        checked = iso(entry["at"])
        if entry["ok"]:
            age = round(max(0.0, ways.clock.now() - entry["at"]), 1)
            way = {"via": entry["via"], "sock": entry["sock"], "age_s": age}
        else:
            refusal = entry["text"]
    return {
        "id": group.id,
        "label": group.label,
        "probe": group.probe,
        "members": list(group.members),
        "candidates": list(group.candidates),
        "tty": group.tty,
        "error": group.error,
        "way": way,
        "refusal": refusal,
        "checked_at": checked,
    }


def host_field(transport: GatewayTransport) -> Callable[[Any, Any], dict[str, Any] | None]:
    """The `core.host_fields` function: a member's cached way (never a probe), else None."""

    def field(conf: Any, _board_row: Any) -> dict[str, Any] | None:
        group = transport.settings.group_of(getattr(conf, "name", ""))
        if group is None or group.error:
            return None
        way = _row(group, transport.ways)["way"] or {}
        return {"via": way.get("via"), "probe": group.probe, "age_s": way.get("age_s")}

    return field


class Runner:
    """The service "ssh-gateways.runner" 1.0."""

    def __init__(self, transport: GatewayTransport) -> None:
        self._transport = transport

    def run(self, host: str, argv: Sequence[str], *, input: bytes | None = None, timeout=20.0):
        """(code, stdout, stderr) of `argv` on the member `host`; NotFound or Refused."""
        return self._transport.run(host_conf(host), list(argv), input=input, timeout=timeout)

    def way(self, host: str) -> dict[str, Any] | None:
        group = self._transport.settings.group_of(host)
        return None if group is None else _row(group, self._transport.ways)["way"]

    def status(self) -> dict[str, Any]:
        return status(self._transport)

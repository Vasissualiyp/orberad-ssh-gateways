"""SSH gateways: machines that are reached through another machine that already holds a login.

Only the standard library and core's kernel and hosts packages are imported here and by what this
module loads: a machine that runs only the node archive loads the plugin too.
"""

from __future__ import annotations

from typing import Any

from agentctl_core.kernel.contrib import CliCommand, HostField, SettingsSchema

from actl_ssh_gateways import config
from actl_ssh_gateways.transport import GatewayTransport, Lazy, Runner, host_field
from actl_ssh_gateways.ways import Ways

__version__ = "0.1.0"

_KEYS = ("cache_s", "retry_s", "probe_timeout_s", "remote_ssh", "groups")


class Contributor:
    id = "ssh-gateways"
    owner = "ssh-gateways"
    requires: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()

    def register(self, api: Any) -> None:
        """Add the transport, the command, the settings, the hosts-board field and the service.
        Reads no inventory and no file: the settings are parsed on first use."""
        section = {k: api.settings.get(k) for k in _KEYS if api.settings.get(k) is not None}
        store, clock = api.store("ways"), api.clock
        settings = Lazy(lambda: _parse(section))
        ways = Lazy(lambda: Ways(store, settings.get(), clock=clock))
        transport = GatewayTransport(settings, ways, clock=clock)
        api.points.contribute("core.transports", transport)
        api.points.contribute(
            "core.cli",
            CliCommand(
                "ssh-gateways",
                "machines reached through a gateway machine",
                "actl_ssh_gateways.cli:Command",
                inside_agent="allow",
            ),
        )
        api.points.contribute(
            "core.settings", SettingsSchema("ssh-gateways", "server", config.SCHEMA)
        )
        # the way on the hosts board; the first row also parses the settings, hence the budget
        api.points.contribute(
            "core.host_fields", HostField("ssh-gateways", host_field(transport), budget_ms=50)
        )
        api.services.provide("ssh-gateways.runner", Runner(transport), version="1.0")


def _parse(section: dict[str, Any]) -> config.Settings:
    from agentctl_core.hosts import inventory

    return config.parse(section, inventory.hosts())


contributor = Contributor()

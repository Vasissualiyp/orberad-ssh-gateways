"""Config texts and objects that several tests use."""

from __future__ import annotations

import tomllib
from collections.abc import Callable

from agentctl_core.hosts import inventory
from agentctl_core.hosts.inventory import HostConf
from agentctl_core.kernel.clock import FakeClock
from agentctl_core.kernel.paths import Paths
from agentctl_core.kernel.store import JsonStore

from actl_ssh_gateways import config
from actl_ssh_gateways.transport import GatewayTransport
from actl_ssh_gateways.ways import Ways
from conftest import LOGIN, Machines

CONFIG = f"""
[plugins]
extra = ["actl_ssh_gateways:contributor"]

[[hosts]]
name = "box2"

[[hosts]]
name = "node1"
transport = "ssh-gateways"
group = "cluster1"
node = ["python3", "-P", "-m", "agentctl_core"]

[[plugins.ssh-gateways.groups]]
id = "cluster1"
label = "Cluster 1"
probe = "control_socket"
login = "{LOGIN}"
sockets = ["~/.ssh/cm-cluster1-*"]
refusal = "no approved login to Cluster 1 is open: run `ssh login.cluster1.example.com` on box1"
"""


def host(name: str, **values: object) -> HostConf:
    values.setdefault("ssh", name)
    return HostConf(name, **values)


HOSTS = (
    host("box1", local=True),
    host("box2"),
    host("node1", ssh="alice@node1", group="cluster1", transport="ssh-gateways"),
    host("node2", group="cluster1", transport="ssh-gateways"),
)


def socket_group(**more: object) -> dict:
    return {
        "id": "cluster1",
        "probe": "control_socket",
        "login": LOGIN,
        "sockets": ["~/.ssh/cm-cluster1-*"],
        **more,
    }


def parsed(*groups: dict, **top: object) -> config.Settings:
    return config.parse({"groups": list(groups), **top}, inventory.hosts())


def section(use_config: Callable[[str], None], text: str = CONFIG) -> config.Settings:
    """Write the config and parse its plugin section as the contributor does."""
    use_config(text)
    values = tomllib.loads(text)["plugins"]["ssh-gateways"]
    return config.parse(values, inventory.hosts())


def gateway(
    settings: config.Settings, clock: FakeClock | None = None
) -> tuple[GatewayTransport, Ways, FakeClock]:
    clock = clock or FakeClock()
    store = JsonStore(Paths.from_env().plugin_state_dir / "ssh-gateways" / "ways.json")
    ways = Ways(store, settings, clock=clock)
    return GatewayTransport(settings, ways, clock=clock), ways, clock


def cluster(machines: Machines) -> str:
    """box2, the login machine and node1, with a master open on box2; the socket path."""
    box2 = machines.add("box2")
    machines.add(LOGIN)
    machines.add("node1")
    return machines.master(box2)

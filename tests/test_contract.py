"""The plugin inside core: both boots, and one call end to end through two gateways."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from agentctl_core import builtin
from agentctl_core.hosts import node, transport
from agentctl_core.kernel import config as configuration
from agentctl_core.kernel.boot import Booted, boot
from agentctl_core.kernel.errors import Refused
from agentctl_core.kernel.paths import Paths
from agentctl_core.testing import plugins

from conftest import LOGIN, Machines
from helpers import CONFIG, cluster

TREE = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def restored_transports(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(transport, "_installed", {})


def booted(light: bool = False) -> Booted:
    paths = Paths.from_env()
    cfg = configuration.load(paths)
    make = builtin.light_contributors if light else builtin.contributors
    return boot(
        make(config=cfg, env={}),
        paths=paths,
        config=cfg,
        disabled=builtin.disabled_owners(cfg),
    )


@pytest.mark.parametrize("light", [False, True])
def test_it_boots(use_config: Callable[[str], None], light: bool) -> None:
    use_config(CONFIG)
    found = booted(light)
    entry = next(e for e in found.report if e.id == "ssh-gateways")
    assert (entry.status, entry.reason) == ("ok", "")
    assert {t.id for t in found.points.items("core.transports")} == {"ssh", "ssh-gateways"}
    assert found.services.require("ssh-gateways.runner", ">=1,<2")
    assert "ssh-gateways" in {f.id for f in found.points.items("core.host_fields")}
    if not light:
        assert "ssh-gateways" in {c.name for c in found.points.items("core.cli")}


def test_the_plugin_check_passes() -> None:
    assert plugins.contract(TREE) == []


def test_a_node_call_goes_through_the_gateway(
    use_config: Callable[[str], None], machines: Machines
) -> None:
    use_config(CONFIG)
    sock = cluster(machines)
    found = booted()

    assert node.call("node1", "info", {})["host"] == "node1"
    lines = machines.lines()
    check = next(i for i, line in enumerate(lines) if "-O" in line)
    through = [i for i, line in enumerate(lines) if "-O" not in line and "-S" in line]
    assert lines[check][lines[check].index("-S") + 1] == sock
    assert check < through[0]
    assert [line[line.index("--") + 1] for line in lines[check + 1 :]] == ["box2", LOGIN, "node1"]
    for line in lines:
        assert "BatchMode=yes" in line
        assert "ControlMaster=no" in line
    for i in through:  # a dead master fails there instead of opening a new login
        assert "ProxyCommand=false" in lines[i][: lines[i].index("--")]

    machines.close_masters()
    ways = found.services.require("ssh-gateways.runner", ">=1,<2")._transport.ways
    assert ways.forget() == ["cluster1"]
    with pytest.raises(Refused) as refused:
        node.call("node1", "info", {})
    assert refused.value.text.startswith("no approved login to Cluster 1")
    assert refused.value.extra["host"] == "node1"

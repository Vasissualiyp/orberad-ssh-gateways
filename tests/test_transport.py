from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from agentctl_core.hosts import inventory
from agentctl_core.hosts.transport import run_bounded
from agentctl_core.kernel.errors import NotFound, Refused

from actl_ssh_gateways import chain
from actl_ssh_gateways.transport import Runner, host_field
from conftest import LOGIN, Machines
from helpers import CONFIG, cluster, gateway, section

SRC = Path(__file__).resolve().parent.parent / "src"


def node1():
    return inventory.get("node1")


@pytest.fixture
def setup(use_config: Callable[[str], None], machines: Machines):
    settings = section(use_config)
    cluster(machines)
    return gateway(settings)


def refusal(call: Callable[[], object]) -> Refused:
    with pytest.raises(Refused) as refused:
        call()
    assert refused.value.code == "host_down"
    return refused.value


def test_stdin_reaches_the_member(setup, machines: Machines) -> None:
    transport, _, _ = setup
    assert transport.run(node1(), ["cat"], input=b"hello\n") == (0, b"hello\n", b"")
    for line in machines.lines():
        assert "BatchMode=yes" in line
        assert "ControlMaster=no" in line


def test_a_host_in_no_group_or_in_a_broken_one(use_config: Callable[[str], None]) -> None:
    lonely = CONFIG + '\n[[hosts]]\nname = "node9"\ntransport = "ssh-gateways"\n'
    transport, _, _ = gateway(section(use_config, lonely))
    found = refusal(lambda: transport.run(inventory.get("node9"), ["true"]))
    assert found.extra == {"host": "node9", "status": "config"}
    assert "add it to members of a group in [plugins.ssh-gateways]" in found.text
    transport, _, _ = gateway(section(use_config, CONFIG.replace("~/.ssh/cm-", "$")))
    found = refusal(lambda: transport.run(node1(), ["true"]))
    assert found.extra["status"] == "config"
    assert "gateway group cluster1: socket glob" in found.text


def test_no_way_gives_the_configured_refusal(setup, machines: Machines) -> None:
    transport, _, _ = setup
    machines.close_masters()
    found = refusal(lambda: transport.run(node1(), ["true"]))
    assert found.text.startswith("no approved login to Cluster 1")
    assert found.extra == {"host": "node1", "status": "unreachable", "group": "cluster1"}


def test_a_broken_way_is_forgotten(setup, machines: Machines) -> None:
    transport, ways, _ = setup
    assert transport.run(node1(), ["true"])[0] == 0
    assert ways.cached("cluster1")["ok"]
    machines.close_masters()  # the cache still says box2
    assert transport.run(node1(), ["true"])[0] == 255
    assert ways.cached("cluster1") is None


def test_no_time_left_is_a_time_out(setup) -> None:
    transport, ways, clock = setup
    choose = ways.choose

    def slow(*args, **kwargs):
        way = choose(*args, **kwargs)
        clock.advance(4.5)
        return way

    ways.choose = slow
    assert transport.run(node1(), ["true"], timeout=5) == (255, b"", b"timed out after 5 s")


def test_a_call_that_runs_too_long_reports_the_callers_time_out(setup) -> None:
    transport, ways, clock = setup
    choose = ways.choose

    def slow(*args, **kwargs):
        way = choose(*args, **kwargs)
        clock.advance(1)
        return way

    ways.choose = slow
    assert transport.run(node1(), ["sleep", "4"], timeout=2.5) == (
        255,
        b"",
        b"timed out after 2.5 s",
    )


def test_without_ssh_the_text_says_what_to_install(setup, monkeypatch: pytest.MonkeyPatch) -> None:
    transport, _, _ = setup
    monkeypatch.setenv("ACTL_SSH_BIN", "/nonexistent/ssh")
    found = refusal(lambda: transport.run(node1(), ["true"]))
    assert found.extra == {"host": "node1", "status": "missing"}
    assert "install OpenSSH to reach node1" in found.text


def test_the_runner_service(setup, use_config: Callable[[str], None]) -> None:
    transport, _, _ = setup
    runner = Runner(transport)
    assert runner.way("node1") is None
    assert runner.run("node1", ["echo", "hi"])[1] == b"hi\n"
    assert runner.way("node1")["via"] == "box2"
    assert runner.way("box2") is None
    assert runner.status()["groups"][0]["members"] == ["node1"]
    with pytest.raises(NotFound):
        runner.run("node9", ["true"])
    use_config(CONFIG.replace('name = "node1"', 'name = "node1"\nmode = "off"'))
    assert refusal(lambda: runner.run("node1", ["true"])).extra["status"] == "off"


def test_the_node_archive_can_load_everything_but_the_command() -> None:
    code = """
import sys
for name in ("web", "auth", "cli", "tui"):
    sys.modules["agentctl_core." + name] = None
import actl_ssh_gateways
from actl_ssh_gateways import chain, config, probe, transport, ways
"""
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    subprocess.run([sys.executable, "-P", "-c", code], env=env, check=True)


def test_a_dead_master_never_opens_a_new_login(
    setup, machines: Machines, monkeypatch: pytest.MonkeyPatch
) -> None:
    transport, ways, _ = setup
    assert transport.run(node1(), ["true"])[0] == 0
    way = ways.choose(transport.settings.groups[0])
    machines.close_masters()  # the cache still names the socket on box2
    assert transport.run(node1(), ["true"])[0] == 255
    assert not [line for line in machines.lines() if line[0] == "new-login"]
    # the fake behaves as ssh does: without ProxyCommand=false the same chain logs in anew
    monkeypatch.setattr(chain, "NO_NEW_LOGIN", ())
    group = transport.settings.groups[0]
    full = chain.command(group, way, "node1", ["true"], remote_ssh="ssh")
    assert run_bounded(full)[0] == 0
    assert ["new-login", LOGIN] in machines.lines()


def test_the_hosts_board_field_reads_the_cache_only(setup, machines: Machines) -> None:
    transport, _, clock = setup
    field = host_field(transport)
    assert field(node1(), None) == {"via": None, "probe": "control_socket", "age_s": None}
    assert machines.lines() == []
    transport.run(node1(), ["true"])
    clock.advance(12)
    asked = len(machines.lines())
    assert field(node1(), None) == {"via": "box2", "probe": "control_socket", "age_s": 12.0}
    assert field(inventory.get("box2"), None) is None
    assert len(machines.lines()) == asked

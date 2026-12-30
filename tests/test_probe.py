from __future__ import annotations

import socket
import time

import pytest
from orberad.hosts.transport import run_bounded

from conftest import LOGIN, Machines
from helpers import HOSTS, cluster
from orberad_ssh_gateways import chain, probe
from orberad_ssh_gateways.config import Group


def socket_group() -> Group:
    return Group(
        "cluster1",
        "Cluster 1",
        "control_socket",
        ("node1",),
        ("box1", "box2"),
        login=LOGIN,
        sockets=("~/.ssh/cm-cluster1-*",),
    )


def tcp_group(port: int, candidates: tuple[str, ...] = ("box1", "box2")) -> Group:
    return Group("lab", "Lab", "tcp", ("node1",), candidates, tcp=(f"127.0.0.1:{port}",))


def ask(group: Group, timeout: float = 8.0, **more: object) -> chain.Way | None:
    return probe.probe_group(
        group, HOSTS, timeout=timeout, remote_ssh="ssh", now=lambda: 5.0, **more
    )


def closed_port() -> int:
    with socket.create_server(("127.0.0.1", 0)) as server:
        return server.getsockname()[1]


def test_the_socket_is_found_on_box2(machines: Machines) -> None:
    sock = cluster(machines)
    assert ask(socket_group()) == chain.Way("cluster1", "box2", False, "box2", sock, 5.0)
    remote = [line for line in machines.lines() if "box2" in line]
    assert all("BatchMode=yes" in line and "ControlMaster=no" in line for line in remote)


def test_no_master_means_no_way(machines: Machines) -> None:
    cluster(machines)
    machines.close_masters()
    assert ask(socket_group()) is None


def test_the_local_answer_does_not_wait_for_a_hanging_candidate(
    machines: Machines, monkeypatch: pytest.MonkeyPatch
) -> None:
    machines.add("box2")
    monkeypatch.setenv("ORBERAD_FAKE_HANG", "box2")
    with socket.create_server(("127.0.0.1", 0)) as server:
        started = time.monotonic()
        way = ask(tcp_group(server.getsockname()[1]))
    assert (way.via, way.via_local, way.via_ssh, way.sock) == ("box1", True, "", None)
    assert time.monotonic() - started < 0.5


def test_a_closed_port_is_no_way(machines: Machines) -> None:
    assert not probe.tcp_local([f"127.0.0.1:{closed_port()}"])
    machines.add("box2")
    assert ask(tcp_group(closed_port())) is None


def test_a_probe_is_bounded(machines: Machines, monkeypatch: pytest.MonkeyPatch) -> None:
    machines.add("box2")
    monkeypatch.setenv("ORBERAD_FAKE_HANG", "box2")
    started = time.monotonic()
    assert ask(tcp_group(closed_port()), timeout=1.0) is None
    assert time.monotonic() - started < 1.5


def test_a_candidate_without_bash_says_so() -> None:
    snippet = chain.probe_snippet(tcp_group(1), ssh_program="ssh")
    code, _, _ = run_bounded(["/bin/sh", "-c", snippet], env={"PATH": "/nonexistent"})
    assert code == 127


@pytest.mark.parametrize(
    ("candidates", "expected"), [(("box2",), ["box2"]), (("box1", "box2"), [])]
)
def test_bash_missing_is_reported_only_when_every_candidate_lacks_it(
    monkeypatch: pytest.MonkeyPatch, candidates: tuple, expected: list
) -> None:
    monkeypatch.setattr(probe, "run_bounded", lambda *_, **__: (127, b"", b""))
    lacking: list[str] = []
    assert ask(tcp_group(closed_port(), candidates), without_bash=lacking) is None
    assert lacking == expected


def test_a_socket_named_after_user_host_and_port_is_found(machines: Machines) -> None:
    box2 = machines.add("box2")
    sock = machines.master(box2, "cm-cluster1-alice@h.example.com:22")
    assert ask(socket_group()).sock == sock

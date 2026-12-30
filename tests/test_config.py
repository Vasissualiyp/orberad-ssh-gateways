from __future__ import annotations

import pytest

from helpers import HOSTS, LOGIN, host, socket_group
from orberad_ssh_gateways import config


def one(*groups: dict, hosts=HOSTS) -> config.Group:
    return config.parse({"groups": list(groups)}, hosts).groups[-1]


def test_empty_section_is_the_defaults() -> None:
    assert config.parse({}, HOSTS) == config.Settings()


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"id": None}, "id is missing"),
        ({"id": "Bad Id"}, "id is missing"),
        ({"probe": "ping"}, "probe must be"),
        ({"login": ""}, "login must be"),
        ({"login": "-oProxyCommand=x"}, "login must be"),
        ({"sockets": []}, "1 to 8"),
        ({"sockets": ["~/.ssh/cm-$(x)"]}, "not allowed"),
        ({"sockets": ["a b"]}, "not allowed"),
        ({"probe": "tcp", "tcp": ["node1"]}, "not host:port"),
        ({"probe": "tcp", "tcp": ["node1:0"]}, "not host:port"),
        ({"probe": "tcp", "tcp": ["node1:65536"]}, "not host:port"),
        ({"probe": "tcp", "tcp": ["a:1"] * 9}, "at most 8"),
        ({"members": ["node9"]}, "member node9 is not in"),
        ({"id": "empty"}, "no member"),
        ({"candidates": ["box9"]}, "candidate box9 is not in"),
        ({"refusal": "x" * 301}, "refusal must be"),
        ({"label": "x" * 61}, "label must be"),
        ({"tty": "yes"}, "tty must be"),
        ({"members": "node1"}, "array of strings"),
    ],
)
def test_group_errors(changes: dict, expected: str) -> None:
    group = one(socket_group(**changes))
    assert expected in group.error


def test_a_repeated_id_marks_the_later_group() -> None:
    settings = config.parse({"groups": [socket_group(), socket_group()]}, HOSTS)
    assert settings.groups[0].error is None
    assert "used twice" in settings.groups[1].error
    assert settings.group("cluster1") is settings.groups[0]


def test_no_candidate_is_an_error() -> None:
    hosts = (host("node1", group="cluster1", transport="ssh-gateways"),)
    assert one(socket_group(), hosts=hosts).error == "no machine can be the gateway"


def test_members_come_from_the_host_group_or_the_list() -> None:
    assert one(socket_group()).members == ("node1", "node2")
    assert one(socket_group(members=["node2"])).members == ("node2",)
    settings = config.parse({"groups": [socket_group(members=["node2"])]}, HOSTS)
    assert settings.group_of("node2") is settings.groups[0]
    assert settings.group_of("node1") is None


def test_default_tcp_targets_are_the_first_two_members() -> None:
    assert one({"id": "cluster1"}).tcp == ("node1:22", "node2:22")
    assert one({"id": "cluster1", "tcp": ["192.0.2.1:2222"]}).tcp == ("192.0.2.1:2222",)


CANDIDATES = (
    host("box2"),
    host("box1", local=True),
    host("off1", mode="off"),
    host("odd1", transport="other"),
    host("bad1", error="bad value of ssh"),
    host("quiet1", mode="agentless"),
    host("node1", group="cluster1"),
    host("node3", group="cluster2"),
)


def test_candidates_leave_out_the_unfit_and_start_here() -> None:
    settings = config.parse(
        {"groups": [{"id": "cluster1"}, {"id": "cluster2"}]},
        CANDIDATES,
    )
    assert settings.groups[0].candidates == ("box1", "box2", "quiet1")
    assert one({"id": "cluster1", "candidates": ["box2", "box1"]}, hosts=CANDIDATES).candidates == (
        "box1",
        "box2",
    )


@pytest.mark.parametrize("name", ["off1", "odd1", "bad1", "node3"])
def test_an_explicit_candidate_must_qualify(name: str) -> None:
    settings = config.parse(
        {"groups": [{"id": "cluster1", "candidates": [name]}, {"id": "cluster2"}]}, CANDIDATES
    )
    assert f"{name} cannot be a gateway" in settings.groups[0].error


def test_bad_top_level_values_fall_back() -> None:
    settings = config.parse(
        {"cache_s": 1, "retry_s": "x", "probe_timeout_s": True, "remote_ssh": "a b", "groups": [1]},
        HOSTS,
    )
    assert (settings.cache_s, settings.retry_s, settings.probe_timeout_s) == (30, 10, 8)
    assert settings.remote_ssh == "ssh"
    assert len(settings.errors) == 5
    assert config.parse({"groups": "x"}, HOSTS).errors


def test_the_default_refusal_names_what_to_do() -> None:
    assert one(socket_group(label="Cluster 1")).refusal == (
        f"no machine holds an open login to Cluster 1: open one (ssh {LOGIN}) on one of box1, box2"
    )
    assert one({"id": "cluster1"}).refusal == (
        "no machine can reach cluster1: connect one of box1, box2 to its network"
    )
    assert one(socket_group(refusal="do {this}")).refusal == "do {this}"


def test_the_page_sets_the_times_only_never_a_program_or_a_way() -> None:
    assert set(config.SCHEMA["properties"]) == {"cache_s", "retry_s", "probe_timeout_s"}
    assert all(p["x-restart"] for p in config.SCHEMA["properties"].values())


def test_a_group_without_id_takes_no_member_and_leaves_candidates_alone() -> None:
    settings = config.parse({"groups": [{"probe": "tcp"}, {"id": "cluster1"}]}, HOSTS)
    nameless, cluster = settings.groups
    assert nameless.members == ()
    assert "id is missing" in nameless.error
    assert cluster.candidates == ("box1", "box2")
    assert settings.group_of("box2") is None

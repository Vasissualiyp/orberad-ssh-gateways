from __future__ import annotations

import shlex
import socket

import pytest
from orberad.hosts.transport import run_bounded

from conftest import FAKES, Machines
from helpers import LOGIN
from orberad_ssh_gateways import chain
from orberad_ssh_gateways.config import Group

BATCH = list(chain.BATCH)
ARGV = ["sh", "-c", "x y", "orberad", "node", "call", "info"]


@pytest.fixture(autouse=True)
def plain_ssh(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ORBERAD_SSH_BIN")


def group(probe: str = "tcp", **more: object) -> Group:
    values: dict = {"members": ("node1",), "candidates": ("box1", "box2")}
    if probe == "control_socket":
        values |= {"login": LOGIN, "sockets": ("~/.ssh/cm-cluster1-*", "/run/cm/*")}
    else:
        values |= {"tcp": ("node1:22", "192.0.2.1:2222")}
    return Group("cluster1", "Cluster 1", probe, **{**values, **more})


def way(local: bool, sock: str | None = None) -> chain.Way:
    via, via_ssh = ("box1", "") if local else ("box2", "box2")
    return chain.Way("cluster1", via, local, via_ssh, sock, 0.0)


def build(g: Group, w: chain.Way, member: str = "node1", **more: object) -> list[str]:
    more.setdefault("remote_ssh", "rssh")
    return chain.command(g, w, member, ARGV, **more)


FINAL = ["--", "node1", shlex.join(ARGV)]


def test_tcp_from_here() -> None:
    assert build(group(), way(True)) == ["ssh", *BATCH, *FINAL]


def test_tcp_through_box2() -> None:
    inner = ["rssh", *BATCH, *FINAL]
    assert build(group(), way(False)) == ["ssh", *BATCH, "--", "box2", shlex.join(inner)]


def test_socket_from_here() -> None:
    final = ["rssh", *BATCH, *FINAL]
    assert build(group("control_socket"), way(True, "/s")) == [
        "ssh",
        *BATCH,
        "-S",
        "/s",
        "-o",
        "ProxyCommand=false",
        "--",
        LOGIN,
        shlex.join(final),
    ]


def test_socket_through_box2() -> None:
    final = ["rssh", *BATCH, *FINAL]
    login = [
        "rssh",
        *BATCH,
        "-S",
        "/s",
        "-o",
        "ProxyCommand=false",
        "--",
        LOGIN,
        shlex.join(final),
    ]
    assert build(group("control_socket"), way(False, "/s")) == [
        "ssh",
        *BATCH,
        "--",
        "box2",
        shlex.join(login),
    ]


def test_the_login_machine_runs_the_command_itself() -> None:
    assert build(group("control_socket"), way(True, "/s"), LOGIN) == [
        "ssh",
        *BATCH,
        "-S",
        "/s",
        "-o",
        "ProxyCommand=false",
        "--",
        LOGIN,
        shlex.join(ARGV),
    ]


def test_new_host_keys_are_accepted_only_when_asked_and_only_behind_the_gateway() -> None:
    assert "StrictHostKeyChecking=accept-new" not in shlex.join(build(group(), way(False)))
    built = build(group(accept_new_host_keys=True), way(False))
    assert "StrictHostKeyChecking=accept-new" not in built[:-1]
    assert "StrictHostKeyChecking=accept-new" in shlex.split(built[-1])


def test_interactive_has_a_tty_everywhere_and_prompts_only_at_the_end() -> None:
    built = build(group("control_socket"), way(False, "/s"), interactive=True)
    second = shlex.split(built[-1])
    third = shlex.split(second[-1])
    for words in (built, second):
        assert "-t" in words
        assert "BatchMode=yes" in words[: words.index("--")]
    assert "-t" in third
    assert "BatchMode=yes" not in third
    shell = chain.command(group(), way(True), "node1", [], remote_ssh="ssh", interactive=True)
    assert shell == ["ssh", *chain.TTY_FINAL, "--", "node1"]


def test_a_bad_destination_or_no_command_is_refused() -> None:
    with pytest.raises(ValueError, match="destination"):
        build(group(), way(True), "-oProxyCommand=x")
    with pytest.raises(ValueError, match="no command"):
        chain.command(group(), way(True), "node1", [], remote_ssh="ssh")


def test_socket_probe_snippet() -> None:
    assert chain.probe_snippet(group("control_socket"), ssh_program="ssh") == (
        'for s in ~/.ssh/cm-cluster1-* /run/cm/*; do [ -S "$s" ] && ssh -S "$s" '
        "-o ControlMaster=no -o BatchMode=yes -O check -- "
        f"{LOGIN} >/dev/null 2>&1 && "
        "{ printf 'ORBERAD-GW %s\\n' \"$s\"; exit 0; }; done; exit 1"
    )


def test_tcp_probe_snippet() -> None:
    assert chain.probe_snippet(group(), ssh_program="ssh") == (
        "command -v bash >/dev/null 2>&1 || exit 127; "
        "T=; command -v timeout >/dev/null 2>&1 && T='timeout 3'; "
        "for t in node1:22 192.0.2.1:2222; do h=${t%:*}; p=${t##*:}; "
        """$T bash -c 'exec 3<>"/dev/tcp/$0/$1"' "$h" "$p" >/dev/null 2>&1 """
        "&& { echo 'ORBERAD-GW -'; exit 0; }; done; exit 1"
    )


def test_the_tcp_snippet_really_connects() -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:
        open_port = server.getsockname()[1]
        g = group(tcp=(f"127.0.0.1:{open_port}",))
        code, out, _ = run_bounded(["sh", "-c", chain.probe_snippet(g, ssh_program="ssh")])
    assert (code, chain.parse_answer(out)) == (0, (True, None))


@pytest.mark.parametrize(
    ("out", "expected"),
    [
        (b"ORBERAD-GW /run/cm/a\n", (True, "/run/cm/a")),
        (b"motd\nORBERAD-GW -\n", (True, None)),
        (b"hello\n", (False, None)),
        (b"ORBERAD-GW /run/$(x)\n", (False, None)),
        (b"ORBERAD-GW relative\n", (False, None)),
        (b"ORBERAD-GW /a\nORBERAD-GW /b\n", (True, "/b")),
    ],
)
def test_parse_answer(out: bytes, expected: tuple) -> None:
    assert chain.parse_answer(out) == expected


def test_every_word_survives_three_hops(
    machines: Machines, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ORBERAD_SSH_BIN", str(FAKES / "ssh"))
    box2 = machines.add("box2")
    machines.add(LOGIN)
    machines.add("node1")
    sock = machines.master(box2)
    words = ["a b", "it's", "$(touch PWNED)", ";", "*", "\\", "é"]
    w = chain.Way("cluster1", "box2", False, "box2", sock, 0.0)
    full = chain.command(
        group("control_socket"), w, "node1", ["printf", "%s\n", *words], remote_ssh="ssh"
    )
    # the login machine sees the master of box2 in the list of open ones
    code, out, err = run_bounded(full)
    assert (code, err) == (0, b"")
    assert out.decode().splitlines() == words
    assert len(machines.lines()) == 3
    assert not list(machines.root.rglob("PWNED"))


def hops(argv: list[str]) -> list[list[str]]:
    """Every ssh hop of a chain, outermost first."""
    found = [argv]
    while True:
        rest = found[-1][found[-1].index("--") + 1 :]
        inner = shlex.split(rest[1]) if len(rest) == 2 else []
        if not inner or inner[0] not in ("ssh", "rssh"):
            return found
        found.append(inner)


@pytest.mark.parametrize("interactive", [False, True])
@pytest.mark.parametrize("local", [False, True])
@pytest.mark.parametrize("member", ["node1", LOGIN])
def test_every_hop_through_a_socket_cannot_open_a_new_login(
    interactive: bool, local: bool, member: str
) -> None:
    built = build(group("control_socket"), way(local, "/s"), member, interactive=interactive)
    through = [h for h in hops(built) if "-S" in h]
    assert len(through) == 1
    options = through[0][: through[0].index("--")]
    assert options[options.index("-S") + 1] == "/s"
    assert "ProxyCommand=false" in options
    assert "ControlMaster=no" in options

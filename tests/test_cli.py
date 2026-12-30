"""`orberad ssh-gateways`, run as a person or an agent would run it."""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from conftest import LOGIN, Machines
from helpers import CONFIG, cluster

SRC = Path(__file__).resolve().parent.parent / "src"
TTY = CONFIG.replace('label = "Cluster 1"', 'label = "Cluster 1"\ntty = true')
# A test may run under an agent, which `ssh` refuses: run detached from the process tree.
DETACHED = (
    "import os, sys; from orberad.testing.fakessh import _detached; "
    "sys.exit(_detached(sys.argv[1:], os.getcwd(), os.environ))"
)


def orberad(*args: str, person: bool = False) -> tuple[int, str, str]:
    words = [sys.executable, "-P", "-m", "orberad", "ssh-gateways", *args]
    if person:
        words = [sys.executable, "-P", "-c", DETACHED, *words]
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    done = subprocess.run(words, env=env, capture_output=True, text=True, timeout=60, check=False)
    return done.returncode, done.stdout, done.stderr


@pytest.fixture
def sock(use_config: Callable[[str], None], machines: Machines) -> str:
    use_config(CONFIG)
    return cluster(machines)


def test_no_groups(use_config: Callable[[str], None]) -> None:
    use_config('[plugins]\nextra = ["orberad_ssh_gateways:contributor"]\n')
    assert orberad() == (0, "no gateway groups: see [plugins.ssh-gateways] in the README\n", "")


def test_a_group_never_checked(sock: str, machines: Machines) -> None:
    assert orberad() == (0, "cluster1  Cluster 1  not checked yet  node1\n", "")
    code, out, _ = orberad("--json")
    assert code == 0
    assert json.loads(out) == {
        "groups": [
            {
                "id": "cluster1",
                "label": "Cluster 1",
                "probe": "control_socket",
                "members": ["node1"],
                "candidates": ["box1", "box2"],
                "tty": False,
                "error": None,
                "way": None,
                "refusal": None,
                "checked_at": None,
            }
        ],
        "errors": [],
    }
    assert machines.lines() == []


def test_probe_and_forget(sock: str, machines: Machines) -> None:
    code, out, _ = orberad("probe")
    assert code == 0
    assert out.startswith(f"cluster1  Cluster 1  via box2 (control socket {sock}, ")
    assert out.endswith(" s ago)  node1\n")
    way = json.loads(orberad("--json")[1])["groups"][0]["way"]
    assert (way["via"], way["sock"]) == ("box2", sock)
    assert orberad("forget") == (0, "forgot cluster1\n", "")
    assert orberad("forget") == (0, "nothing cached\n", "")
    machines.close_masters()
    code, out, _ = orberad("probe", "cluster1")
    assert code == 3
    assert "no approved login to Cluster 1 is open" in out
    row = json.loads(orberad("--json")[1])["groups"][0]
    assert row["way"] is None
    assert row["refusal"].startswith("no approved login")
    assert row["checked_at"]
    assert orberad("probe", "nope")[0] == 4


def test_a_broken_group_is_shown(use_config: Callable[[str], None]) -> None:
    use_config(CONFIG.replace(f'login = "{LOGIN}"', "") + "\n[plugins.ssh-gateways]\ncache_s = 1\n")
    code, out, _ = orberad()
    assert code == 0
    assert out.splitlines() == [
        "cluster1  ?  config: login must be an ssh destination",
        "config: cache_s must be a number from 5 to 3600; using 30",
    ]


def test_ssh_print(sock: str, use_config: Callable[[str], None]) -> None:
    use_config(TTY)
    code, out, err = orberad("ssh", "node1", "--print", "--", "uptime", person=True)
    assert (code, err) == (0, "")
    first = shlex.split(out)
    login = shlex.split(first[-1])
    final = shlex.split(login[-1])
    assert first[first.index("--") + 1 :][0] == "box2"
    assert "-t" in first
    assert "BatchMode=yes" in first
    assert login[login.index("--") + 1] == LOGIN
    assert login[login.index("-S") + 1] == sock
    assert {"-t", "BatchMode=yes", "ProxyCommand=false"} <= set(login)
    assert final[final.index("--") + 1 :] == ["node1", "uptime"]
    assert "-t" in final
    assert "BatchMode=yes" not in final


def test_ssh_refusals(sock: str, monkeypatch: pytest.MonkeyPatch) -> None:
    code, _, err = orberad("ssh", "node1", "--print", person=True)
    assert code == 3
    assert "tty is off for gateway group cluster1" in err
    assert orberad("ssh", "node9", person=True)[0] == 4
    assert orberad("ssh", "box2", person=True)[0] == 2
    monkeypatch.setenv("ORBERAD_AGENT", "claude-abc")
    code, _, err = orberad("--json", "ssh", "node1", "--print")
    assert code == 3
    assert json.loads(err)["code"] == "inside_agent"


def test_probe_without_ssh(sock: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ORBERAD_SSH_BIN", "/nonexistent/ssh")
    code, _, err = orberad("probe")
    assert code == 3
    assert "install OpenSSH to reach node1" in err


def test_text_from_the_config_cannot_drive_the_terminal(use_config: Callable[[str], None]) -> None:
    use_config(CONFIG.replace('label = "Cluster 1"', 'label = "Cluster\\u001b[2J 1"'))
    code, out, _ = orberad()
    assert code == 0
    assert "\x1b" not in out
    assert out.startswith("cluster1  Cluster [2J 1  not checked yet")

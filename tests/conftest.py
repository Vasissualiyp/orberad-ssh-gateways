"""The fake machines on top of core's test isolation.

core's `agentctl_core.testing.isolation` (loaded with `-p` in pyproject.toml) gives each test its
own ACTL_HOME, HOME and XDG roots, ACTL_HOST_NAME=box1 and failing stubs of real tools. Here the
fake ssh comes first on PATH and a context reads the test's config. No real ssh host is reached.
"""

from __future__ import annotations

import json
import os
import socket
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

import pytest
from agentctl_core.agents import records
from agentctl_core.kernel.paths import Paths
from agentctl_core.testing.agents import make_context

FAKES = Path(__file__).resolve().parent / "fakes"
LOGIN = "alice@login.cluster1.example.com"


@pytest.fixture(autouse=True)
def fake_ssh(isolated: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("PATH", f"{FAKES}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("PYTHON", sys.executable)
    monkeypatch.setenv("ACTL_SSH_BIN", str(FAKES / "ssh"))
    restore = records.use(make_context(tmp_path))
    yield
    restore()


@pytest.fixture
def use_config(tmp_path: Path) -> Callable[[str], None]:
    """Write config.toml and read it; call it before anything reads the inventory."""
    restores = []

    def write(text: str) -> None:
        target = Paths.from_env().config_file
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
        restores.append(records.use(make_context(tmp_path)))

    yield write
    for restore in reversed(restores):
        restore()


class Machines:
    """Fake machines, each with a home of its own, and their control sockets."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.monkeypatch = monkeypatch
        self.homes: dict[str, Path] = {}
        self.masters: list[str] = []
        # short, for socket paths
        self.root = Path(tempfile.mkdtemp(prefix="gw", dir="/tmp"))
        self.log = self.root / "ssh.log"
        monkeypatch.setenv("ACTL_FAKESSH_LOG", str(self.log))

    def add(self, destination: str, name: str | None = None) -> Path:
        home = self.root / f"m{len(self.homes)}"
        (home / ".ssh").mkdir(parents=True)
        self.homes[destination] = home
        table = {
            d: {"home": str(h), "host": name if d == destination and name else d.split("@")[0]}
            for d, h in self.homes.items()
        }
        self.monkeypatch.setenv("ACTL_FAKESSH_MAP", json.dumps(table))
        return home

    def master(self, home: Path, name: str = "cm-cluster1-x") -> str:
        path = str(home / ".ssh" / name)
        with socket.socket(socket.AF_UNIX) as sock:
            sock.bind(path)
        self.masters.append(path)
        self._publish()
        return path

    def close_masters(self) -> None:
        self.masters.clear()
        self._publish()

    def _publish(self) -> None:
        self.monkeypatch.setenv("ACTL_FAKE_MASTERS", json.dumps(self.masters))

    def lines(self) -> list[list[str]]:
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]


@pytest.fixture
def machines(monkeypatch: pytest.MonkeyPatch) -> Machines:
    return Machines(monkeypatch)

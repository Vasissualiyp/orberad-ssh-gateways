"""Ask every candidate of a group at once whether it holds a way in; the first yes wins."""

from __future__ import annotations

import queue
import shutil
import socket
import threading
import time
from collections.abc import Callable, Sequence

from agentctl_core.hosts.inventory import HostConf
from agentctl_core.hosts.transport import run_bounded
from agentctl_core.kernel.errors import Refused

from actl_ssh_gateways import chain
from actl_ssh_gateways.config import Group


def require_ssh(host: str) -> None:
    """Without ssh here nothing can be reached; say what to install."""
    if shutil.which(chain.local_ssh()) is None:
        text = f"ssh is not installed on this machine: install OpenSSH to reach {host}"
        raise Refused("host_down", text, host=host, status="missing")


def tcp_local(targets: Sequence[str], *, timeout: float = 3.0) -> bool:
    """Whether one of the "host:port" targets takes a connection from this machine."""
    for target in targets:
        host, _, port = target.rpartition(":")
        try:
            with socket.create_connection((host, int(port)), timeout=timeout):
                return True
        except (OSError, UnicodeError):
            continue
    return False


def _ask(
    group: Group, conf: HostConf, *, timeout: float, remote_ssh: str
) -> tuple[bool, str | None, bool]:
    """(found, socket path, bash is missing there) for one candidate."""
    if conf.local:
        if group.probe == "tcp":
            return tcp_local(group.tcp, timeout=min(3.0, timeout)), None, False
        snippet = chain.probe_snippet(group, ssh_program=chain.local_ssh())
        argv = ["sh", "-c", snippet]
    else:
        snippet = chain.probe_snippet(group, ssh_program=remote_ssh)
        argv = chain.hop(chain.local_ssh(), chain.BATCH, conf.ssh, ["sh", "-c", snippet])
    code, out, _ = run_bounded(argv, timeout=timeout)
    found, sock = chain.parse_answer(out)
    # a socket group needs the path, a tcp answer carries none
    usable = code == 0 and found and (sock is not None) == (group.probe == "control_socket")
    return usable, sock, group.probe == "tcp" and code == 127


def probe_group(
    group: Group,
    hosts: Sequence[HostConf],
    *,
    timeout: float,
    remote_ssh: str,
    now: Callable[[], float],
    without_bash: list[str] | None = None,
) -> chain.Way | None:
    """The first candidate that says yes within `timeout` seconds, else None. When every
    candidate lacks bash their names are added to `without_bash`."""
    chosen = [h for h in hosts if h.name in group.candidates]
    answers: queue.Queue[tuple[HostConf, tuple[bool, str | None, bool]]] = queue.Queue()

    def work(conf: HostConf) -> None:
        try:
            answer = _ask(group, conf, timeout=timeout, remote_ssh=remote_ssh)
        except Exception:  # a candidate that cannot be asked says no
            answer = (False, None, False)
        answers.put((conf, answer))

    for conf in chosen:
        threading.Thread(target=work, args=(conf,), daemon=True).start()
    deadline = time.monotonic() + timeout
    lacking: list[str] = []
    for _ in chosen:
        try:
            conf, (found, sock, no_bash) = answers.get(
                timeout=max(0.0, deadline - time.monotonic())
            )
        except queue.Empty:
            break
        if found:
            via_ssh = "" if conf.local else conf.ssh
            return chain.Way(group.id, conf.name, conf.local, via_ssh, sock, now())
        if no_bash:
            lacking.append(conf.name)
    if without_bash is not None and chosen and len(lacking) == len(chosen):
        without_bash.extend(h.name for h in chosen)
    return None

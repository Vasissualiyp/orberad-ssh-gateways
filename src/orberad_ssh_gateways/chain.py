"""The ssh command lines, as pure functions: one hop per machine, built inside out, and the one
line of shell that asks a candidate whether it holds a way in."""

from __future__ import annotations

import os
import re
import shlex
from collections.abc import Sequence
from dataclasses import dataclass

from orberad_ssh_gateways.config import DEST_RE, Group

MARK = "ORBERAD-GW "
SOCK_RE = re.compile(r"/[A-Za-z0-9_./@%+=,:-]{1,200}")
_QUIET = ("-o", "ConnectTimeout=5", "-o", "LogLevel=ERROR")
BATCH = ("-T", "-x", "-a", "-o", "BatchMode=yes", "-o", "ControlMaster=no", *_QUIET)
TTY_FINAL = ("-t", "-x", "-a", "-o", "ControlMaster=no", *_QUIET)
TTY_HOP = ("-t", *BATCH[1:])  # interactive, but a hop before the last never prompts
ACCEPT_NEW = ("-o", "StrictHostKeyChecking=accept-new")
# `ControlMaster=no` alone lets ssh open a new connection when the master behind -S is gone. A
# running master never runs the proxy command; without one, this fails before anything connects.
NO_NEW_LOGIN = ("-o", "ProxyCommand=false")


@dataclass(frozen=True)
class Way:
    group: str
    via: str  # candidate host name
    via_local: bool
    via_ssh: str  # its ssh destination ("" when local)
    sock: str | None  # control_socket: the socket path on `via`; tcp: None
    at: float  # epoch seconds of the probe


def local_ssh() -> str:
    return os.environ.get("ORBERAD_SSH_BIN") or "ssh"


def hop(program: str, options: Sequence[str], dest: str, inner: Sequence[str]) -> list[str]:
    """One ssh step. `inner` becomes one string with every word quoted; empty means no command."""
    if not DEST_RE.fullmatch(dest):
        raise ValueError(f"not an ssh destination: {dest[:80]!r}")
    command = [shlex.join(inner)] if inner else []
    return [program, *options, "--", dest, *command]


def command(
    group: Group,
    way: Way,
    member_ssh: str,
    argv: Sequence[str],
    *,
    remote_ssh: str,
    interactive: bool = False,
) -> list[str]:
    """The whole chain that runs `argv` on the member from this machine."""
    if not argv and not interactive:
        raise ValueError("no command")
    here = local_ssh()
    there = here if way.via_local else remote_ssh  # the program of the hops after the gateway
    extra = ACCEPT_NEW if group.accept_new_host_keys else ()
    final = TTY_FINAL if interactive else BATCH
    before = TTY_HOP if interactive else BATCH
    through_socket = group.probe == "control_socket"
    inner = list(argv)
    at_login = through_socket and member_ssh == group.login
    if not at_login:
        # behind a login hop this one runs on the login machine, never here
        program = remote_ssh if through_socket else there
        inner = hop(program, (*final, *extra), member_ssh, inner)
    if through_socket:
        options = final if at_login else before
        options = (*options, *extra, "-S", way.sock or "", *NO_NEW_LOGIN)
        inner = hop(there, options, group.login, inner)
    if not way.via_local:
        inner = hop(here, before, way.via_ssh, inner)
    return inner


def probe_snippet(group: Group, *, ssh_program: str) -> str:
    """One line of POSIX sh that prints a MARK line and exits 0 when this machine has a way."""
    if group.probe == "control_socket":
        ssh, login = shlex.quote(ssh_program), shlex.quote(group.login)
        return (
            f"for s in {' '.join(group.sockets)}; do "
            f'[ -S "$s" ] && {ssh} -S "$s" -o ControlMaster=no -o BatchMode=yes '
            f"-O check -- {login} >/dev/null 2>&1 "
            "&& { printf 'ORBERAD-GW %s\\n' \"$s\"; exit 0; }; done; exit 1"
        )
    targets = " ".join(map(shlex.quote, group.tcp))
    return (
        "command -v bash >/dev/null 2>&1 || exit 127; "
        "T=; command -v timeout >/dev/null 2>&1 && T='timeout 3'; "
        f"for t in {targets}; do h=${{t%:*}}; p=${{t##*:}}; "
        """$T bash -c 'exec 3<>"/dev/tcp/$0/$1"' "$h" "$p" >/dev/null 2>&1 """
        "&& { echo 'ORBERAD-GW -'; exit 0; }; done; exit 1"
    )


def parse_answer(out: bytes) -> tuple[bool, str | None]:
    """(found, socket path or None) from the last MARK line of a probe's output."""
    marked = [line for line in out.decode(errors="replace").split("\n") if line.startswith(MARK)]
    if not marked:
        return False, None
    rest = marked[-1][len(MARK) :]
    if rest == "-":
        return True, None
    return (True, rest) if SOCK_RE.fullmatch(rest) else (False, None)

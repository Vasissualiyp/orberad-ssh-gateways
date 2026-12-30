"""`actl ssh-gateways`: the groups and their ways, a fresh probe, and a terminal through one."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import unicodedata
from typing import Any, TextIO

from agentctl_core.agents import rails
from agentctl_core.kernel.errors import NotFound, Refused

from actl_ssh_gateways.probe import require_ssh
from actl_ssh_gateways.transport import GatewayTransport, host_conf, status

NO_GROUPS = "no gateway groups: see [plugins.ssh-gateways] in the README"
EXIT_REFUSED = 3  # core's exit status of a refusal
_BIDI = frozenset("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")


def clean(text: str) -> str:
    """One line safe for a terminal: no control characters (escapes included) or direction
    overrides."""
    return "".join(
        " " if unicodedata.category(c) in ("Cc", "Cs") or c in _BIDI else c for c in text
    )


class Command:
    @staticmethod
    def configure(parser: argparse.ArgumentParser) -> None:
        actions = parser.add_subparsers(dest="action", metavar="ACTION")
        for name, text in (("probe", "forget and probe now"), ("forget", "drop cached ways")):
            sub = actions.add_parser(name, help=text, description=text)
            sub.add_argument("groups", nargs="*", metavar="GROUP")
        text = "interactive terminal on HOST through its group's way"
        ssh = actions.add_parser("ssh", help=text, description=text)
        ssh.add_argument("host", metavar="HOST")
        ssh.add_argument("--print", action="store_true", help="print the command, do not run it")
        ssh.add_argument("command", nargs="*", metavar="COMMAND", help="after --")

    @staticmethod
    def run(args: argparse.Namespace, out: TextIO) -> int:
        transport = next(
            t for t in args.booted.points.items("core.transports") if t.id == "ssh-gateways"
        )
        if args.action == "ssh":
            return _ssh(transport, args, out)
        if args.action == "forget":
            return _forget(transport, args.groups, out)
        if args.action == "probe":
            return _probe(transport, args, out)
        _show(status(transport), args.json, out)
        return 0


def _probe(transport: GatewayTransport, args: argparse.Namespace, out: TextIO) -> int:
    settings = transport.settings
    for gid in args.groups:
        if settings.group(gid) is None:
            raise NotFound(f"no gateway group {gid!r}")
    chosen = [g for g in settings.groups if not args.groups or g.id in args.groups]
    failed = False
    for group in (g for g in chosen if g.error is None):
        require_ssh(group.members[0])
        failed = transport.ways.probe(group) is None or failed
    data = status(transport)
    ids = {g.id for g in chosen}
    data["groups"] = [row for row in data["groups"] if row["id"] in ids]
    _show(data, args.json, out)
    return EXIT_REFUSED if failed else 0


def _forget(transport: GatewayTransport, groups: list[str], out: TextIO) -> int:
    ways = transport.ways
    gone = [i for gid in groups for i in ways.forget(gid)] if groups else ways.forget()
    for gid in gone:
        print(f"forgot {clean(gid)}", file=out)
    if not gone:
        print("nothing cached", file=out)
    return 0


def _show(data: dict[str, Any], as_json: bool, out: TextIO) -> None:
    if as_json:
        print(json.dumps(data, separators=(",", ":")), file=out)
        return
    if not data["groups"]:
        print(NO_GROUPS, file=out)
    for row in data["groups"]:
        print(clean(_line(row)), file=out)
    for error in data["errors"]:
        print(clean(f"config: {error}"), file=out)


def _line(row: dict[str, Any]) -> str:
    if row["error"]:
        return f"{row['id']}  ?  config: {row['error']}"
    way = row["way"]
    if way:
        kind = f"control socket {way['sock']}" if way["sock"] else "network"
        state = f"via {way['via']} ({kind}, {way['age_s']:.0f} s ago)"
    else:
        state = row["refusal"] or "not checked yet"
    return "  ".join((row["id"], row["label"], state, " ".join(row["members"])))


def _ssh(transport: GatewayTransport, args: argparse.Namespace, out: TextIO) -> int:
    if rails.cli_actor().agent is not None:
        raise Refused("inside_agent", "an agent may not open a terminal through a gateway")
    conf = host_conf(args.host)
    if conf.transport != transport.id:
        raise Refused("bad_request", f"{conf.name} does not use transport {transport.id}")
    group = transport.group_for(conf)
    if not group.tty:
        text = f"tty is off for gateway group {group.id}: set tty = true in [plugins.ssh-gateways]"
        raise Refused("unsupported", text)
    way = transport.choose(conf, group)
    argv = transport.chain(conf, group, way, args.command, interactive=True)
    if args.print:
        print(shlex.join(argv), file=out)
        return 0
    out.flush()
    os.execvp(argv[0], argv)  # noqa: S606 - no shell; every word is checked or quoted
    return 0  # not reached

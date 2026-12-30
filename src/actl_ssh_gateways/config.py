"""The `[plugins.ssh-gateways]` settings, checked. `parse` never raises: a bad top-level value
falls back to its default and a bad group is kept, with `error` saying what is wrong."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from agentctl_core.hosts.inventory import HostConf

GROUP_ID_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
# the same rule as core's SSH_DESTINATION
DEST_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.@:%+\[\]-]{0,252}")
# Globs reach a shell unquoted: no blanks, quotes, $, `, ;, |, &, <, >, (, ), \ or newline.
GLOB_RE = re.compile(r"(~/)?[A-Za-z0-9_./*?%+=,@:-]{1,200}")  # ":" as in %h:%p
TCP_RE = re.compile(r"[A-Za-z0-9_.-]{1,253}:[0-9]{1,5}")
PROGRAM_RE = re.compile(r"[A-Za-z0-9_./+-]{1,100}")
PROBES = ("tcp", "control_socket")
DEFAULT_REFUSAL = {
    "control_socket": (
        "no machine holds an open login to {label}: open one (ssh {login}) on one of {candidates}"
    ),
    "tcp": "no machine can reach {label}: connect one of {candidates} to its network",
}
# name -> (default, lowest, highest)
NUMBERS = {"cache_s": (30, 5, 3600), "retry_s": (10, 0, 600), "probe_timeout_s": (8, 1, 60)}


@dataclass(frozen=True)
class Group:
    id: str
    label: str
    probe: str  # "tcp" | "control_socket"
    members: tuple[str, ...]  # resolved host names
    candidates: tuple[str, ...]  # resolved, this machine first when allowed
    login: str = ""
    sockets: tuple[str, ...] = ()
    tcp: tuple[str, ...] = ()  # resolved targets
    accept_new_host_keys: bool = False
    tty: bool = False
    refusal: str = ""  # the configured text, else DEFAULT_REFUSAL formatted
    error: str | None = None  # set: the group is unusable; the text says what is wrong


@dataclass(frozen=True)
class Settings:
    cache_s: float = 30.0
    retry_s: float = 10.0
    probe_timeout_s: float = 8.0
    remote_ssh: str = "ssh"
    groups: tuple[Group, ...] = ()
    errors: tuple[str, ...] = ()  # problems not tied to one group

    def group(self, gid: str) -> Group | None:
        return next((g for g in self.groups if g.id == gid), None)

    def group_of(self, host: str) -> Group | None:
        return next((g for g in self.groups if host in g.members), None)


class _Bad(Exception):
    """What is wrong with one group."""


def parse(section: Mapping[str, Any], hosts: Sequence[HostConf]) -> Settings:
    errors: list[str] = []
    values: dict[str, Any] = {}
    for name, (default, low, high) in NUMBERS.items():
        value = section.get(name, default)
        number = isinstance(value, (int, float)) and not isinstance(value, bool)
        if not (number and low <= value <= high):
            errors.append(f"{name} must be a number from {low} to {high}; using {default}")
            value = default
        values[name] = float(value)
    program = section.get("remote_ssh", "ssh")
    if not isinstance(program, str) or not PROGRAM_RE.fullmatch(program):
        errors.append("remote_ssh must be one program name or path; using ssh")
        program = "ssh"
    groups = _groups(section.get("groups", []), hosts, errors)
    return Settings(**values, remote_ssh=program, groups=groups, errors=tuple(errors))


def _groups(listed: Any, hosts: Sequence[HostConf], errors: list[str]) -> tuple[Group, ...]:
    if not isinstance(listed, list):
        errors.append("groups must be an array of tables ([[plugins.ssh-gateways.groups]])")
        return ()
    tables = [raw for raw in listed if isinstance(raw, dict)]
    if len(tables) != len(listed):
        errors.append("a group that is not a table is skipped")
    # Members of every group first: a member of any group is never a candidate.
    members = [_members(raw, hosts) for raw in tables]
    taken = {name for found in members for name in found}
    seen: set[str] = set()
    out = []
    for raw, found in zip(tables, members, strict=True):
        out.append(_group(raw, found, hosts, taken, seen))
    return tuple(out)


def _members(raw: Mapping[str, Any], hosts: Sequence[HostConf]) -> tuple[str, ...]:
    listed = raw.get("members", [])
    if isinstance(listed, list) and listed:
        return tuple(dict.fromkeys(n for n in listed if isinstance(n, str)))
    gid = raw.get("id")
    if not isinstance(gid, str) or not GROUP_ID_RE.fullmatch(gid):
        return ()  # never the hosts without a group, whose `group` is None too
    return tuple(h.name for h in hosts if not h.local and h.group == gid)


def _group(
    raw: Mapping[str, Any],
    members: tuple[str, ...],
    hosts: Sequence[HostConf],
    taken: set[str],
    seen: set[str],
) -> Group:
    gid = raw.get("id")
    gid = gid if isinstance(gid, str) and gid else "?"
    label = raw.get("label") or gid
    probe = raw.get("probe", "tcp")
    values: dict[str, Any] = {"candidates": ()}
    error = None
    try:
        if not GROUP_ID_RE.fullmatch(gid):
            raise _Bad("id is missing or is not made of a-z, 0-9, _ and -")
        if gid in seen:
            raise _Bad(f"id {gid} is used twice")
        seen.add(gid)
        _check(raw, members, hosts, values)
        values["candidates"] = _candidates(raw.get("candidates", []), hosts, taken)
    except _Bad as bad:
        error = str(bad)
    label = _line(label) if isinstance(label, str) else gid
    probe = probe if probe in PROBES else "tcp"
    refusal = raw.get("refusal")
    refusal = _line(refusal) if isinstance(refusal, str) else ""
    refusal = refusal or DEFAULT_REFUSAL[probe].format(
        label=label, login=values.get("login", ""), candidates=", ".join(values["candidates"])
    )
    return Group(gid, label, probe, members, refusal=refusal, error=error, **values)


def _line(text: str) -> str:
    return " ".join(text.split())


def _strings(raw: Mapping[str, Any], key: str) -> list[str]:
    value = raw.get(key, [])
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise _Bad(f"{key} must be an array of strings")
    return value


def _check(
    raw: Mapping[str, Any],
    members: tuple[str, ...],
    hosts: Sequence[HostConf],
    values: dict[str, Any],
) -> None:
    """Fill `values` with the checked keys of one group."""
    probe = raw.get("probe", "tcp")
    if probe not in PROBES:
        raise _Bad('probe must be "tcp" or "control_socket"')
    for key, limit in (("label", 60), ("refusal", 300)):
        text = raw.get(key, "")
        if not isinstance(text, str) or len(text) > limit:
            raise _Bad(f"{key} must be text of at most {limit} characters")
    for key in ("accept_new_host_keys", "tty"):
        value = raw.get(key, False)
        if not isinstance(value, bool):
            raise _Bad(f"{key} must be true or false")
        values[key] = value
    _strings(raw, "members")
    known = {h.name: h for h in hosts}
    unknown = [n for n in members if n not in known]
    if unknown:
        raise _Bad(f"member {unknown[0]} is not in [[hosts]]")
    if not members:
        raise _Bad("no member: list members, or set group on [[hosts]] entries to this id")
    if probe == "control_socket":
        values.update(_socket(raw))
    else:
        values["tcp"] = _targets(_strings(raw, "tcp"), [known[n] for n in members])


def _socket(raw: Mapping[str, Any]) -> dict[str, Any]:
    login = raw.get("login", "")
    if not isinstance(login, str) or not DEST_RE.fullmatch(login):
        raise _Bad("login must be an ssh destination")
    sockets = _strings(raw, "sockets")
    if not 1 <= len(sockets) <= 8:
        raise _Bad("sockets must list 1 to 8 globs")
    for glob in sockets:
        if not GLOB_RE.fullmatch(glob):
            raise _Bad(f"socket glob {glob[:80]!r} has characters that are not allowed")
    return {"login": login, "sockets": tuple(sockets)}


def _targets(listed: list[str], members: Sequence[HostConf]) -> tuple[str, ...]:
    """The configured targets, else port 22 of the first two members."""
    if len(listed) > 8:
        raise _Bad("tcp takes at most 8 targets")
    targets = listed or [f"{m.ssh.rpartition('@')[2]}:22" for m in members[:2]]
    for target in targets:
        if not TCP_RE.fullmatch(target) or not 1 <= int(target.rpartition(":")[2]) <= 65535:
            raise _Bad(f"tcp target {target[:80]!r} is not host:port")
    return tuple(targets)


def _unfit(host: HostConf, taken: set[str]) -> str | None:
    """Why this machine cannot be a gateway; None when it can."""
    if host.local:
        return None
    if host.error:
        return host.error
    if host.mode not in ("node", "agentless"):
        return f"its mode is {host.mode}"
    if host.transport != "ssh":
        return f"its transport is {host.transport}"
    if host.name in taken:
        return "it is a member of a gateway group"
    return None


def _candidates(listed: Any, hosts: Sequence[HostConf], taken: set[str]) -> tuple[str, ...]:
    if not isinstance(listed, list) or not all(isinstance(v, str) for v in listed):
        raise _Bad("candidates must be an array of strings")
    known = {h.name: h for h in hosts}
    for name in listed:
        if name not in known:
            raise _Bad(f"candidate {name} is not in [[hosts]]")
        why = _unfit(known[name], taken)
        if why:
            raise _Bad(f"{name} cannot be a gateway: {why}")
    chosen = [h for h in hosts if (h.name in listed if listed else not _unfit(h, taken))]
    if not chosen:
        raise _Bad("no machine can be the gateway")
    return tuple(h.name for h in sorted(chosen, key=lambda h: not h.local))


# title and description of each number, for the generated Settings page
_TEXT = {
    "cache_s": ("Keep a found way (s)", "How long a found way is used without probing again."),
    "retry_s": ("Believe no way (s)", "How long a probe that found no way is believed."),
    "probe_timeout_s": ("Probe time limit (s)", "One probe round, all candidates together."),
}


# `remote_ssh` and `groups` are left out: they say which program runs and which way commands take,
# so only config.toml sets them, never a signed-in page.
SCHEMA: dict[str, Any] = {
    "type": "object",
    "title": "SSH gateways",
    "properties": {
        name: {
            "type": "number",
            "title": _TEXT[name][0],
            "description": _TEXT[name][1],
            "default": default,
            "minimum": low,
            "maximum": high,
            "x-restart": True,
        }
        for name, (default, low, high) in NUMBERS.items()
    },
}

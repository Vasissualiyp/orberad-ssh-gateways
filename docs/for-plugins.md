# For other plugins

Service `ssh-gateways.runner`, version 1.0:

- `run(host, argv, *, input=None, timeout=20.0) -> (code, stdout, stderr)`: run `argv` on a member.
- `way(host)`: the cached way of the host's group as `{"via", "sock", "age_s"}`, or `None`. No probe.
- `status()`: the object that `orberad ssh-gateways --json` prints.

Hosts board: each member's row carries `x["ssh-gateways"]` = `{"via", "probe", "age_s"}`, read from
the cached way only (never a probe); `via` and `age_s` are `null` while no way is known. Core
recomputes it when the row changes, so `age_s` is as old as the row. Other hosts get nothing.

An unknown host raises `NotFound`. A host that cannot be reached raises `Refused` with code
`host_down` and `extra["host"]`, `extra["status"]`: `config` (no group, a broken group or host
entry), `unreachable` (no way in), `missing` (no ssh here) or `off` (switched off).

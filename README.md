# orberad-ssh-gateways

<img src="docs/orberad.svg" align="right" width="72" alt="The logo of Orberad">

Reach machines that only answer through another machine of yours, one that already holds a login or a
VPN. A plugin of [Orberad](https://github.com/Vasissualiyp/orberad).

![orberad ssh-gateways probes a group and finds the way through box2 and its control socket](docs/screenshots/ways.png)

## What it does

- Your cluster login nodes or lab machines become ordinary hosts of Orberad.
- You keep one login (an ssh control master) or one VPN up, by hand, on any of your machines. Calls go
  through whichever machine holds it now.
- When no machine holds a way in, the host shows as down, with your own text that says what to do.
- `orberad ssh-gateways` shows the way in use, probes again, and opens a terminal on a member.

**It never asks for a password or a second factor, and never opens a control master.** Probes and calls run
ssh with `BatchMode=yes` and `ControlMaster=no`, so they succeed only with a login you already hold or with
keys that need no typing. The one exception is `orberad ssh-gateways ssh`, a terminal you ask for yourself,
where the last machine may ask for a password.

Words used here: a **member** is a machine reached through a gateway, a **group** is a set of members
that share one way in, a **candidate** is one of your machines that may act as the gateway.

## What you need

- Orberad, interface 1.5 or newer (below 2). No other plugin.
- `ssh` on this machine and on the candidates. Keys, users and jump hosts belong in each machine's ssh
  configuration.
- `bash` on the candidates, only for groups with `probe = "tcp"`.
- For `probe = "control_socket"`: a control master that you open by hand.

## Install

1. Install [Orberad](https://github.com/Vasissualiyp/orberad) and check it with `orberad doctor`.
2. Add the plugin. It shows what it declares and asks before it installs:

   ```
   orberad plugin add https://github.com/Vasissualiyp/orberad-ssh-gateways
   ```

3. Name the machines and one group in `~/.config/orberad/config.toml`. `box2` is a machine you
   reach directly, `node1` sits behind a login:

   ```toml
   [[hosts]]
   name = "box2"

   [[hosts]]
   name = "node1"
   ssh = "node1"                  # the name the gateway side knows it by
   transport = "ssh-gateways"
   group = "cluster1"

   [[plugins.ssh-gateways.groups]]
   id = "cluster1"
   label = "Cluster 1"
   probe = "control_socket"
   login = "alice@login.cluster1.example.com"
   sockets = ["~/.ssh/cm-*@login.cluster1.example.com:*"]
   ```

4. On `box2`, keep that login open. For example in its `~/.ssh/config`:

   ```
   Host login.cluster1.example.com
       User alice
       ControlMaster auto
       ControlPath ~/.ssh/cm-%r@%h:%p
       ControlPersist 12h
   ```

   Then run `ssh login.cluster1.example.com` there and approve the login. The `sockets` globs must match
   the `ControlPath`.

5. If the web server runs, `orberad web restart`.
6. See that it works: `orberad ssh-gateways probe` prints `via box2` and the socket it found.

A group found by a network route (the VPN is up on some machine) looks like this:

```toml
[[plugins.ssh-gateways.groups]]
id = "lab"
label = "Lab"
probe = "tcp"
members = ["node3", "node4"]
tcp = ["node3.example.com:22", "192.0.2.10:22"]
```

`node3` and `node4` need `[[hosts]]` entries with `transport = "ssh-gateways"`. A `[[hosts]]` entry whose `group`
is the group's id is a member too, without being listed.

**From a checkout** instead of step 2:

```toml
[plugins]
paths = ["~/src/orberad-ssh-gateways"]
```

**Update, switch off, remove** (restart the web server after each):

```
orberad plugin update ssh-gateways
orberad plugin disable ssh-gateways     # back on: orberad plugin enable ssh-gateways
orberad plugin remove ssh-gateways      # --purge also deletes its state and settings
```

Take the `transport` lines out of `[[hosts]]` before you remove it.

On the members:

- `orberad hosts setup` does not work through a gateway. Install Orberad there by hand, or set
  `mode = "agentless"` so that core runs tmux over this transport.
- When Orberad is installed somewhere unusual, set `node = ["python3", "/path/to/node.pyz"]` in the
  `[[hosts]]` entry.

## Use it

```
orberad ssh-gateways [--json]                      the groups and their cached ways; probes nothing
orberad ssh-gateways probe [GROUP...] [--json]     forget and probe now
orberad ssh-gateways forget [GROUP...]             drop cached ways
orberad ssh-gateways ssh HOST [--print] [-- COMMAND...]   a terminal on HOST through its group's way
```

```
$ orberad ssh-gateways
cluster1  Cluster 1  via box2 (control socket /home/alice/.ssh/cm-alice@login.cluster1.example.com:22, 12 s ago)  node1
lab  Lab  not checked yet  node3 node4
```

`probe` exits 3 when a group it checked has no way. `ssh` needs `tty = true` and is refused inside
an agent; `--print` shows the command without running it.

## Settings

Settings are read when Orberad starts. The Settings page of the web app can change the three times
(`cache_s`, `retry_s`, `probe_timeout_s`); `remote_ssh` and `groups` say which program runs and which
way commands take, so only `config.toml` sets them.

Keys of `[plugins.ssh-gateways]`:

| Key               | Default | Meaning                                                       |
| ----------------- | ------- | ------------------------------------------------------------- |
| `cache_s`         | 30      | 5 to 3600: how long a found way is used without probing again |
| `retry_s`         | 10      | 0 to 600: how long "no way" is believed                       |
| `probe_timeout_s` | 8       | 1 to 60: one probe round, all candidates together             |
| `remote_ssh`      | `"ssh"` | the ssh program on candidates and gateways                    |
| `groups`          | none    | the groups                                                    |

Keys of a group:

| Key                    | Default                          | Meaning                                                               |
| ---------------------- | -------------------------------- | --------------------------------------------------------------------- |
| `id`                   | required                         | a-z, 0-9, `_`, `-`; unique                                            |
| `label`                | the id                           | display text, at most 60 characters                                   |
| `members`              | hosts whose `group` is the id    | host names                                                            |
| `probe`                | `"tcp"`                          | `"tcp"` or `"control_socket"`                                         |
| `login`                |                                  | `control_socket`: the ssh destination of the gateway login (required) |
| `sockets`              |                                  | `control_socket`: 1 to 8 globs of control sockets (required)          |
| `tcp`                  | port 22 of the first two members | `tcp`: up to 8 `"host:port"` targets                                  |
| `candidates`           | see below                        | host names allowed as gateway                                         |
| `accept_new_host_keys` | `false`                          | accept a first-seen host key on the hops after the gateway            |
| `tty`                  | `false`                          | `orberad ssh-gateways ssh` may open a terminal through this group     |
| `refusal`              | a default naming the candidates  | shown when no way is found, at most 300 characters                    |

Candidates are this machine and every host with `mode` `node` or `agentless` and the ordinary `ssh`
transport that is not a member of any group. All are asked at once and the first yes wins; this
machine needs no ssh to answer, so it usually wins. A member whose `ssh` equals the group's `login`
is the login machine itself: the command runs there with no further hop.

## Privacy and security

- Config words are validated before they reach a shell, and every other word is quoted for every hop.
  Socket globs are the only unquoted words, so they may hold only path and glob characters.
- What a probed machine prints is untrusted: only a plain socket path after the plugin's mark counts.
- No agent or X11 forwarding through any hop (`-a -x`).
- `accept_new_host_keys = true` trusts the first key a host shows. Leave it off unless you need it.
- An agent may list, probe and forget, but `orberad ssh-gateways ssh` is refused to it.
- This is not a wall around your login: whatever runs as your user, an agent too, can use an open control master or
  your keys, through Orberad or with `ssh` itself.
- The cached choice is in `<state>/plugins/ssh-gateways/ways.json`, readable by you only.
- The hop through a control socket also sets `ProxyCommand=false`: a running master never uses it, and
  when the master is gone ssh fails there without connecting anywhere.

## Limits and what is not verified

- Tested with a stand-in ssh and made-up machines only. It was never run against a real cluster login, a
  real second factor or a real VPN.
- The hosts board gets the way as data only: core shows no plugin text on a host row yet. Until a
  page shows it, the board shows the refusal as the host's error, and `orberad ssh-gateways` shows the
  way in use.
- tmux sessions that live on your own machines on behalf of a host are not handled here; they belong
  to the `tmux-launcher` plugin.

## For other plugins

The service `ssh-gateways.runner` runs a command on a member: [docs/for-plugins.md](docs/for-plugins.md).

## Development

Python 3.11 or newer and a checkout of orberad. The plugin itself is not installed and
`PYTHONPATH` is not needed: the tests load it from this directory.

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e "path/to/orberad[dev]"   # pytest, Playwright, ruff
playwright install chromium                    # for the browser tests

python -m pytest -q
ruff format --check . && ruff check .
orberad plugin check .
```

## Licence

AGPL-3.0-or-later. See [LICENSE](LICENSE).

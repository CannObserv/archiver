# Tailscale - the archiver host's network

How this service reaches the change-bus broker now that neither shares a host
with the other (#193). Companion to [DEPLOYMENT.md](../DEPLOYMENT.md).

exe.dev VMs are **isolated from each other** - "there is not a private network
which connects them." Until #193 archiver reached the broker over `localhost`
because it *operated* the broker on its own VM. It no longer does either. A
tailnet replaces that hop.

The cluster-wide primer lives in `CannObserv/observo`
`docs/reference/tailscale.md` (what a tailnet is, WireGuard, MagicDNS, the
coordination server not being in the data path). This file covers only what is
specific to archiver.

## This deployment

**The broker is a network hop.** Archiver reaches it over the tailnet as
`redis://default:<password>@broker:6379/0`. This host has two names,
`co-registrar` and `archiver`, and since #517 neither reaches port 8000: the
service binds loopback, so **test the tailnet by address or from the peer, never
with an HTTP request to a short name**. Node identity, the ACL, the bind
decision, and the two MagicDNS failures (one took down three services, one
cuts every public name): the sections below.

- **Tailnet:** `cannobserv.org.github`, tied to the CannObserv GitHub org - so
  nodes are org-owned rather than owned by one person's login.
- **This node:** MagicDNS name `archiver`, tag `tag:archiver`, address
  `100.109.138.101`. **Non-ephemeral and tagged**, so it never expires.
- **The one peer that matters:** `broker`, `tag:broker`, `100.97.91.19` - the
  Redis change bus (CannObserv/broker#1). This is archiver's only tailnet
  destination.
- **Also on the tailnet, and irrelevant to archiver:** `watcher`
  (`100.120.218.69`), `notifier` (`100.98.9.17`), and the *user-owned*
  `observo-primary` (`100.105.63.31`, not tagged - reached by a `hosts` entry
  in the ACL rather than by tag).

### The node is named `archiver`; the machine is named `co-registrar`

Two names, two resolvers, one host:

```
$ getent hosts archiver
100.109.138.101 archiver.taild0fb76.ts.net      # MagicDNS -> the tailnet
$ getent hosts co-registrar
10.42.0.42      co-registrar.exe.xyz            # /etc/hosts ("managed by exe.dev") -> the VM's eth0
```

Neither name reaches the service: **archiver binds `127.0.0.1:8000`** (D3,
below). `http://archiver:8000/health`, `http://co-registrar:8000/health` and
`http://$(tailscale ip -4):8000/health` are all refused from this VM; only
`http://127.0.0.1:8000/health` (or `localhost`, which resolves to `127.0.0.1`
alone here) answers. The same holds for the dev server on 8001 and any
worktree server on 8002 (#517, measured 2026-11-17).

Two traps follow from the `/etc/hosts` line. **The public hostname does not go
through the proxy from this VM:** `https://co-registrar.exe.xyz:8001` resolves
to eth0, so no probe of the proxy can be run from here - run it off-VM. And
before #517 the `0.0.0.0` bind answered every one of those URLs, which made a
broken tailnet invisible from this VM's own `curl`. notifier#43 lost an
afternoon to the sharper form (Ubuntu maps the short hostname to `127.0.1.1`,
so the name resolves locally instead of through MagicDNS, and nothing is
listening).

**Verify the tailnet from the peer, or by address.** `tailscale ping broker`
and `tailscale status` are the honest checks; an HTTP 200 on a short name is
not one.

### ACL

```jsonc
{
  "tagOwners": {
    "tag:archiver": ["autogroup:admin"]
  },
  "acls": [
    // Archiver is a broker client and nothing else. No rule lists tag:archiver
    // as a dst: its HTTP surface is proxy-gated (D3) and has no tailnet caller
    // (D4); its one machine caller, the CLI, comes through the proxy with a VM
    // token (#665). Its GCS egress goes to the internet, not across the mesh.
    { "action": "accept", "src": ["tag:archiver"], "dst": ["tag:broker:6379"] }
  ]
}
```

> **Peer visibility follows `acls`, not `ssh`.** An `ssh` block alone does not
> make a node reachable - it governs Tailscale SSH once the peer is already
> visible. Both blocks are needed for an administered node, and assuming
> otherwise costs a second policy edit before anything works.

**ACL granularity is per-VM, not per-service** - but that no longer costs
archiver anything, because #193 gave it a VM of its own. On the shared host
`tag:watcher` had granted tailnet access to watcher *and* archiver *and*
replicator.

The ACL does **not** open port 22. Administering this host goes over
`ssh archiver` (Tailscale SSH) or the public `co-registrar.exe.xyz`.

## The bind, and the boot race archiver does not have

**D3: archiver binds `127.0.0.1:8000`**, behind the exe.dev HTTPS proxy's
login gate, and the dev server binds `127.0.0.1` too (archiver#517; pinned by
`tests/deploy/test_archiver_unit_bind.py` and `tests/scripts/test_dev_server.py`).

The dashboard's entire identity model is the proxy-injected `X-ExeDev-UserID` /
`X-ExeDev-Email` pair, trusted from any peer, with no email allowlist: any
request carrying both is an operator with every dashboard write. So who can put
those headers on a request *is* the authorization model, and only the proxy may
reach the port:

- **The proxy connects from loopback** [measured: on 8001 in #404, 2026-11-16;
  on 8000 in #517, every peer `127.0.0.1` while the operator browsed,
  2026-11-17]. A loopback bind keeps it.
- **The proxy does not pass a client's own pair through** [measured, #517,
  2026-11-17]. Unauthenticated, the private site's gate answers `307` and
  nothing reaches the app. Authenticated, a forged pair sent from the
  operator's browser arrived on 8001 as exactly one `X-ExeDev-UserID` and one
  `X-ExeDev-Email`, neither of them the forged value. The same fetch on
  production left `app_users` unchanged (no new row, no email update). The
  site is Private with no shares (`share show`), so only the VM owner gets
  past the gate. Making it public would, with no allowlist, make every exe.dev
  account an operator.
- **eth0 (`10.42.0.42`) and tailscale0 (`100.109.138.101`) carry no proxy.**
  Before #517 both answered with the forged pair trusted. `co-watcher`'s own
  eth0 is also `10.42.0.42`, so its `curl http://10.42.0.42:8000` reached
  itself, not us; this host's tailnet address timed out from there (the ACL
  has no `tag:archiver` destination). No outside path to either was found, so
  the bind is defence in depth, not a fix for a hole shown to be live.

Not a tailnet-only bind either: that path has no proxy, so **no operator could
log in**. Both earlier choices, `0.0.0.0` and tailnet-only, are weighed out.

**What the bind does not close:** any process on this VM can still send a
forged pair to `127.0.0.1:8000`. An allowlist would not stop it (the email is
the forged value); only a proxy-signed identity would, and exe.dev documents
none. Agents on this host must not send an authenticated request to 8000, not even
a `GET`: the first sight of an identity upserts an `AppUser` row on production
(AGENTS.md § Server Lifecycle: anything that writes targets 8001).

**The off-VM machine caller (archiver#665).** The CLI, on the operator's
workstation, is the first machine caller of the HTTP surface. It passes the
gate with an exe.dev **VM token** (`X-Exedev-Authorization`, consumed and
stripped by the proxy) and authorizes with its `X-API-Key`; neither the bind nor
the ACL changes. The proxy hands a token caller the same identity pair, so a
token would hold every dashboard write. **Decision (option 2):** the CLI's token
is signed with a `ctx`, which reaches the app as `X-ExeDev-Token-Ctx`, and the
dashboard refuses any request carrying it (403). A token minted without `ctx` is
indistinguishable from a browser, so only the runbook's are minted. Runbook,
revocation, limits: [API_KEYS.md](../API_KEYS.md) § Off-VM callers. Making the
site public, the other way off the VM, stays refused (above).

**notifier#43's R1 does not apply here.** There is no `tailnet_bind.sh`, no
`serve.sh`, no wait-for-address `ExecStartPre`, and no startup race: loopback
exists before any unit starts, so nothing on this host binds an address
tailscaled has to assign first, and loopback `curl` works from the first second
of boot.

The broker node *does* carry that race, and solves it there. See
`CannObserv/broker:deploy/redis-server.service.d/broker.conf` and its
`wait-for-tailnet-addr.sh` - the drop-in slot on that node carries unit
ordering and nothing else, the tuning having moved to
`deploy/redis.conf.broker` (broker#1 Phase 5, archiver#196).

## Reaching the broker

`ARCHIVER_REDIS_URL` is `redis://default:<password>@broker:6379/0` - a MagicDNS
short name, resolved by tailscaled.

Two things about that URL that are not cosmetic:

- **`default:` is load-bearing.** The empty-username form
  `redis://:<password>@...` authenticates for redis-py and **fails** for
  `redis-cli`, which sends a two-argument `AUTH "" <password>` and gets
  `WRONGPASS`. The service comes up green while every shell tool degrades
  silently - which is exactly how `scripts/check_redis_floor.sh` went blind on
  two services during the cutover (archiver#195).
- **The hostname, not the address.** A tailnet IP is stable for the life of the
  node registration, but the name survives a re-registration and the address
  does not.

Path quality, measured from this node (archiver#193 step 31):

| | n | min | p50 | max |
|---|---|---|---|---|
| **Cold** - fresh TCP + `AUTH` + `PING` | 6 | 5.19 ms | **6.35 ms** | 10.90 ms |
| Warm `PING` on an open connection | 30 | 0.53 ms | **0.58 ms** | 2.89 ms |
| Warm `XADD` (publish round trip) | 20 | 0.53 ms | **0.59 ms** | 0.89 ms |

`tailscale ping` reports 1 ms, direct. **The cold path costs about 11x the warm
one**, which is the ratio worth carrying, but the absolute number is small
because the hop is same-region and direct: notifier#43's equivalent cold start
was **85 ms** over a DERP relay, and this hop measured 36-40 ms when it was
cross-region and relayed during the migration.

**What this does not measure.** "Cold" here is a fresh *connection* over an
already-warm tailnet path. A genuinely cold *path* - the peer idle long enough
that the direct route is torn down and traffic falls back to DERP while it is
rebuilt - would be worse and was not reproduced. It is unlikely in steady state
because the live consumers keep the path continuously exercised, but that is a
reason it is hard to measure, not evidence it cannot happen.

`tailscale status` names the path:

```
100.97.91.19  broker  tagged-devices  linux  active; direct 16.145.19.221:13218
```

`direct` is the word to look for. `relay "xxx"` there means DERP, and a
consumer loop waking from idle pays that on its cold path.

## Identity survives a reboot - verified, not assumed

notifier#43 called this the only check that actually proves a tagged node's
identity is durable. Done on this host 2026-09-08, comparing before and after:

| | before | after |
|---|---|---|
| Node ID | `nWBVfy2NUY11CNTRL` | **same** |
| Tailnet IPs | `100.109.138.101`, `fd7a:115c:a1e0::5a30:8a66` | **same** |
| Tags | `tag:archiver` | **same** |
| `archiver.service` | active, `NRestarts=0` | active, `NRestarts=0` |
| Path to `broker` | direct | **direct** - not relayed |

Back in about ten seconds. All four units (`archiver`, `postgresql`,
`tailscaled`, `archiver-bus-health.timer`) came up enabled, `/health` answered
200, row counts were identical, both group consumers reattached, and the
`info.watch-status` tail resumed **from its `bus_tail_cursors` row**
(`start_id: 1788903300828-0`) rather than replaying from `0-0` - the behaviour
`docs/BUS_CONSUMERS.md` describes, observed rather than inferred.

## Joining or re-joining this host

```bash
# Key staged in a 0600 file, never in argv - PAM audits argv into journald
# (observo#264). Generate it Pre-approved + Tagged + NOT Ephemeral, and
# single-use (NOT Reusable) with a short expiry: a key in a --setup-script
# comes back at every boot, so it must already be dead by then (#284).
sudo install -m 600 /dev/null /run/ts.key
sudo tee /run/ts.key >/dev/null <<< 'tskey-auth-...'
sudo systemctl enable --now tailscaled
sudo tailscale up --auth-key=file:/run/ts.key --hostname=archiver
sudo shred -u /run/ts.key
```

**Shred outside `set -euo pipefail`, or shred before you can fail.** During
#193's provisioning `tailscale up` exited non-zero on an SSH-ACL *warning*, the
script aborted under `-e`, and the shred never ran - leaving the auth key in
`/exe.dev/setup` and in journald. The cleanup has to be unconditional.

**The setup script is not first-boot-only**, whatever `exe-setup.service`'s
description says. `new --setup-script` cannot be re-run on demand, but exe.dev
puts `/exe.dev/setup` back before **every** boot, and the unit is gated only on
`ConditionPathExists=/exe.dev/setup` (#284, CannObserv/replicator#122). Here it
ran six times - every boot journald retains after the first (09-04, 09-08,
09-09, 09-26, and twice on 09-29, the first after a platform `restart` for
#285) - each `Result=success`: `systemctl enable --now tailscaled`, `tailscale
up --auth-key=file:… --hostname=archiver --ssh`, then both `shred` and the
unit's `rm`. exe.dev confirmed it is a bug, not intended, with the fix still
undecided (2026-10-01, #290).

**`exe-setup.service` is disabled here** (2026-10-01, #290) on exe.dev's advice:
`sudo systemctl disable exe-setup.service`. Nothing else pulls the unit in, and
`tailscaled`'s enablement and its prefs (`RunSSH`, `Hostname`) persist in their
own state, so the re-runs added nothing. So:

- **A present file is now expected.** Only the script's `shred` and the unit's
  `rm` ever removed `/exe.dev/setup`; with the unit disabled, the copy delivered
  at each boot stays on disk. Neither a present nor an absent file says whether
  the script ran - the journal does.
- **Revoking the key is the only step that lasts.** It is the one thing that
  covers the copy on disk, exe.dev's stored script and every transcript at
  once. A re-join succeeding on an already-registered node proves nothing about
  the key: the node does not need it. #193's key was **not reusable and is
  revoked** (owner, 2026-09-29), so the copy on disk is inert. Whether exe.dev
  can view, replace or clear the stored script is cohort-wide now, tracked in
  CannObserv/provisioner#4 (under #1).
- **Keep the script harmless to re-run anyway.** A `systemctl enable` or
  `preset` (the unit's preset reads `enabled`) restores the per-boot run, and a
  new VM created with a script starts with the unit enabled.

Check it read-only - pattern names, counts and modes, never a value:

```bash
systemctl show exe-setup.service -p UnitFileState                        # disabled
sudo journalctl -b -u exe-setup.service --no-pager | grep -c Starting   # 0 = did not run this boot
sudo stat -c '%a %U:%G %y' /exe.dev/setup                                # present = delivered, not run
sudo journalctl -u exe-setup.service -o cat --no-pager | grep -c 'Failed with result'
sudo journalctl -u exe-setup.service --no-pager | grep -cE 'tskey-|ghp_|github_pat_|PRIVATE KEY'
```

A whole-journal count for `tskey-` also matches sudo's audit line for any
`sudo grep 'tskey-…'` run to look for it - including that check itself.

**Tags bind at device registration.** Re-authenticating an existing node with a
differently-tagged key does *not* retag it - `tailscale up --reset` leaves the
old tags in place. Changing them takes `tailscale logout` followed by a fresh
`tailscale up`, which re-registers. Cheap on a new host; disruptive on one
peers already depend on, so **get the tag right before the first join.**

A key scoped to more than one tag applies *all* of them and cannot be narrowed
with `--advertise-tags`. Generate one single-tag key per node.

## DNS

`tailscale up` takes over `/etc/resolv.conf`, pointing it at MagicDNS
(`100.100.100.100`). Short names then resolve with nothing to maintain, which
is what makes `redis://...@broker:6379/0` legible.

**Check `CorpDNS` when a service cannot resolve a peer.** MagicDNS is a
per-node preference and it can be off while `tailscale status` looks perfectly
healthy - the node is up, the peers are listed, and every name lookup still
fails:

```bash
tailscale debug prefs | grep CorpDNS     # must be true
sudo tailscale set --accept-dns=true     # if it is not
```

During #193's cutover this was false on the watcher VM and took down watcher,
replicator and archiver simultaneously with `Error -5` (name resolution). It
stayed hidden because the checks that had been run were an IP-based probe from
that host and a name-based probe from *this* one - neither of which exercises
the broken thing.

### Public names SERVFAIL, tailnet names resolve: the resolvconf shim

The second MagicDNS failure has the opposite shape: `broker` resolves and every
public name (`github.com`, `storage.googleapis.com`) returns SERVFAIL. The
cause is the `systemd-resolved` package's `/usr/sbin/resolvconf -> resolvectl`
shim, which is installed here even though the service is masked. A tailscaled
that starts and finds its own `/etc/resolv.conf` still in place (header
`…/s/resolvconf-overwrite`) reads that header as resolvconf's. It then takes the
shim for openresolv and keeps no upstream. The start that did this was a
**reboot**: it took down Power Map on 2026-12-02 (CannObserv/power-map#944). A
clean `systemctl restart` is not that start, because its `--cleanup` (below)
puts the backup back first. The mechanism and the cohort standard are on
CannObserv/provisioner#250.

The signature:

```bash
sudo journalctl -u tailscaled -b | grep 'dns: \['
#   failing: dns: [rc=resolvconf resolvconf=openresolv ret=openresolv]
#   healthy: dns: [rc=unknown ret=direct]  (or rc=resolvconf resolvconf=no ret=direct)
sudo journalctl -u tailscaled -b | grep 'health(warnable=dns-read-os-config-failed)'
tailscale status --json | jq .Health     # human-readable text, no warnable codes; the
                                         #   Tailscale SSH ACL notice is always there
```

**Mitigated on this host since 2026-12-03 (#592)** by the interim diversion, which
`dpkg` keeps in place across package upgrades:

```bash
dpkg-divert --list | grep resolvconf     # expect: local diversion of /usr/sbin/resolvconf
                                         #   to /usr/sbin/resolvconf.disabled-by-cannobserv
# apply:  sudo dpkg-divert --local --rename --divert /usr/sbin/resolvconf.disabled-by-cannobserv --add /usr/sbin/resolvconf
# revert: sudo dpkg-divert --local --rename --remove /usr/sbin/resolvconf
# then:   sudo systemctl restart tailscaled    # tailnet names drop for ~2 s
```

Leave `systemd-resolved` masked, not purged, and leave
`/etc/resolv.pre-tailscale-backup.conf` (`nameserver 169.254.169.254`) alone:
it is the upstream tailscaled reads once the shim is gone. The restart's
`ExecStopPost=tailscaled --cleanup` restores that backup first, so a deliberate
restart is the safe way to apply or revert the diversion. When provisioner#250
settles its standard (an image bake plus a sensor), adopt it in place of this
interim.

## Token vocabulary

| Token | Direction | Where |
|---|---|---|
| Tailscale **auth key** (`tskey-auth-...`, pre-approved + tagged + non-ephemeral) | this VM -> joins the tailnet | admin console -> staged 0600, shredded after join |
| exe.dev **API token** (`exe1....`) | agent -> `POST https://exe.dev/exec` | operator's `.env` as `EXE_API_TOKEN`; the `cmds` scope has to name `ssh` and `set-region` explicitly if they are needed |
| Redis `requirepass` (inside `ARCHIVER_REDIS_URL`) | archiver -> broker | `/etc/archiver/.env`, unit-scoped |
| `X-API-Key` | caller -> archiver | `information.api_keys`; no tailnet caller (D4), one off-VM caller (the CLI, #665). Each key holds a scope, `read` < `create` < `admin` ([API_KEYS.md](../API_KEYS.md), #381) |
| exe.dev **VM token** (`exe0....`, signed for `v0@co-registrar.exe.xyz`, `ctx` `{"caller":"co-cli"}`) | CLI -> the proxy, beside `X-API-Key` | CLI `.env` as `CO_ARCHIVER_EXEDEV_TOKEN`; refused by the dashboard; revoked by removing its signing key ([API_KEYS.md](../API_KEYS.md) § Off-VM callers, #665) |

Independent secrets for independent hops. A tailnet key never authenticates a
Redis connection, and the Redis password is not what gets a host onto the
tailnet.

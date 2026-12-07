# blast-radius

**What breaks if this fails?** A redundancy-aware failure model for networks. Describe what depends on what, including which dependencies are redundant, and `blast` answers:

- **impact**: what goes down, why (the dependency chain), and what is now running on its last path
- **explain**: given everything reported down, which failures actually explain it (alert correlation)
- **spof**: single points of failure, ranked by what they cost
- **shared**: what each redundant group protects, so you know which "redundant" pairs must not share a conduit, a power feed or an upstream
- **pairs**: N-2 analysis, failure pairs that are worse together than apart
- **diff**: compare topology snapshots and fail closed on suspicious ones

![ci](https://github.com/jaredvv/blast-radius/actions/workflows/ci.yml/badge.svg)

## The model

A node is up when **every** requirement is met, and an `any:` requirement is met while **at least one** member is up. That is the rule "down only if all parents are down", applied per redundancy group:

```yaml
hub-aps-floor:
  requires:
    - {any: [hub-access-1, hub-access-2]}   # either access switch...
    - {any: [hub-wlc-1, hub-wlc-2]}         # ...and either wireless controller
br1-fw:
  requires:
    - {any: [br1-isp-a, br1-isp-b, br1-lte]}
```

A plain graph of "A connects to B" can't answer impact questions: it treats a dual-homed switch the same as a single-homed one. Redundancy groups make the answer honest. See [`examples/hybrid.yml`](examples/hybrid.yml) for a two-site hybrid network (campus fabric, HA firewalls, DX + VPN to the cloud, a branch on three circuits).

## Examples

**One power feed at the hub fails.** Nothing users notice goes down, but much of the site is now on its last path:

```console
$ blast impact examples/hybrid.yml hub-power-a
Failing hub-power-a takes down 4 other node(s) (weight 5 of 271).

Down:
  hub-border-1 [hub]  (router)  via hub-power-a -> hub-border-1
  hub-dx-1 [hub]  (circuit)  via hub-power-a -> hub-border-1 -> hub-dx-1
  hub-fw-a [hub]  (firewall)  via hub-power-a -> hub-fw-a
  hub-spine-1 [hub]  (switch)  via hub-power-a -> hub-spine-1

Still up, redundancy reduced:
  hub-access-1: 1/2 of [hub-spine-1, hub-spine-2]  <- LAST PATH
  hub-access-2: 1/2 of [hub-spine-1, hub-spine-2]  <- LAST PATH
  hub-access-3: 1/2 of [hub-spine-1, hub-spine-2]  <- LAST PATH
  hub-cloud-path: 2/3 of [hub-dx-1, hub-dx-2, hub-vpn]
  hub-fw: 1/2 of [hub-fw-a, hub-fw-b]  <- LAST PATH
  ...
```

**An alert storm collapses to its root causes.** Seven things reported down; two failures explain all of them:

```console
$ blast explain examples/hybrid.yml --down br1-fw,br1-vpn,br1-aps,br1-users,hub-access-3,hub-aps-office,hub-office-users
7 node(s) reported down -> 2 root cause(s): br1-fw, hub-access-3
  br1-fw: explains 3 (br1-aps, br1-users, br1-vpn)
  hub-access-3: explains 2 (hub-aps-office, hub-office-users)
```

It also works the other way: anything the roots *should* have taken down but nobody reported shows up as **predicted but not reported**, which means missing alerts, a monitoring gap, or a stale dependency in the model.

**A hidden dependency.** Branch access points join the hub's wireless controllers over the VPN, so the hub controller pair protects branch users too (`shared` lists the groups heaviest first):

```console
$ blast shared examples/hybrid.yml
[hub-border-1, hub-border-2] protects 21 node(s), weight 200
  ...
[hub-spine-1, hub-spine-2] protects 13 node(s), weight 192
  ...
[hub-wlc-1, hub-wlc-2] protects 6 node(s), weight 185
  if they share a fate (conduit, power, upstream): br1-aps, br1-users, hub-aps-floor, hub-aps-office, hub-office-users, hub-pos-terminals
...
```

**N-2.** Each hub power feed is survivable on its own; both together is the worst power or circuit pair (across every kind, only losing both hub border routers is worse, at 200):

```console
$ blast pairs examples/hybrid.yml --kind power --kind circuit
hub-power-a + hub-power-b: extra weight 196 lost beyond either failing alone
```

**Diagrams.** `blast render` writes Mermaid (failed, down, degraded). This is `blast render examples/hybrid.yml --fail br1-fw`:

```mermaid
flowchart TD
  br1_isp_a["br1-isp-a<br/><small>circuit</small>"]
  br1_isp_b["br1-isp-b<br/><small>circuit</small>"]
  br1_lte["br1-lte<br/><small>circuit</small>"]
  cloud_tgw["cloud-tgw<br/><small>cloud</small>"]
  br1_access_1["br1-access-1<br/><small>switch</small>"]
  br1_access_2["br1-access-2<br/><small>switch</small>"]
  br1_fw["br1-fw<br/><small>firewall</small>"]
  br1_vpn["br1-vpn<br/><small>path</small>"]
  hub_wlc_1["hub-wlc-1<br/><small>wlc</small>"]
  hub_wlc_2["hub-wlc-2<br/><small>wlc</small>"]
  hub_cloud_path["hub-cloud-path<br/><small>path</small>"]
  br1_aps["br1-aps<br/><small>ap-group</small>"]
  br1_users["br1-users<br/><small>service</small>"]
  br1_isp_a -.-> br1_fw
  br1_isp_b -.-> br1_fw
  br1_lte -.-> br1_fw
  br1_fw --> br1_vpn
  cloud_tgw --> br1_vpn
  br1_access_1 -.-> br1_aps
  br1_access_2 -.-> br1_aps
  br1_vpn --> br1_aps
  hub_cloud_path --> br1_aps
  hub_wlc_1 -.-> br1_aps
  hub_wlc_2 -.-> br1_aps
  br1_aps --> br1_users
  classDef failed fill:#7f1d1d,color:#fff,stroke:#450a0a
  classDef down fill:#fecaca,stroke:#b91c1c,color:#450a0a
  classDef degraded fill:#fef3c7,stroke:#b45309,color:#451a03
  class br1_fw failed
  class br1_aps,br1_users,br1_vpn down
```

## Snapshot guard

Topology is usually rebuilt from inventory and controllers on a schedule. A bad pull (an API timeout, a half-synced inventory) can produce a snapshot missing half the network, and everything that relies on it then gives confidently wrong answers. `blast diff` **fails closed**:

```console
$ blast diff examples/hybrid.yml candidate.yml --max-removed 10 --protect firewall
+0 -7 ~3 nodes, +0 -19 dependencies
  removed: br1-access-1, br1-access-2, hub-access-1, hub-access-2, hub-access-3, hub-aps-floor, hub-aps-office
  changed: br1-aps, hub-office-users, hub-pos-terminals
REJECT: 7 of 39 nodes removed (18% > 10%); 19 of 71 dependencies removed (27% > 15%)
```

Exit code 1 on reject, so a pipeline keeps the last good snapshot. Every command exits 2 on bad input (an unreadable file, invalid YAML, a duplicate key, an unknown or repeated reference, a dependency cycle) with a one-line `blast: ...` message, so a broken snapshot is never mistaken for a rejected one.

## How it's tested

- **Property-based tests** ([Hypothesis](https://hypothesis.works)) generate hundreds of random topologies and failure sets per run and check invariants that must always hold:
  - the result is exactly the fixed point (a node is down if and only if it lost a whole group)
  - more failures never bring a node back up
  - every explanation chain is a real dependency path
  - feeding an outage back into `explain` gives roots that come from the real failures, reproduce the outage exactly, and are each necessary
- **A mutation check** ([`scripts/mutation_check.py`](scripts/mutation_check.py)) plants 17 deliberate bugs in the engine, one at a time, and fails CI if the tests miss any of them. Its first run found 6 survivors, and the tests were tightened until it caught all of them. One is an *equivalent mutant*: a code change no input can distinguish from the original. It is documented and left out, since no test can catch it. (A second one was first written off the same way; a later review showed a test could catch it, so it now has one.)
- **[mutmut](https://github.com/boxed/mutmut)** also runs in CI, so the score doesn't rest on bugs I picked. It generates every mutant it can in the engine, model and snapshot guard (386) and CI fails if any survives. A mutant that makes the tests time out counts as caught: one turns the explanation-chain walk into an endless loop, which the tests notice by never finishing. Its first run found 36 survivors in that code, mostly behaviour no test pinned down: error messages, default thresholds, tie-breaking in rankings, and one function that turned out to be dead code. They are now covered by [`tests/test_edge_cases.py`](tests/test_edge_cases.py), or the code was simplified where the mutant could never change behaviour. The CLI and output formatting are left out, since mutating help text mostly tests wording.
- Unit tests on the example network and the CLI.

## Use it

```bash
pip install git+https://github.com/jaredvv/blast-radius
blast impact topology.yml <node> [<node>...]
blast explain topology.yml --down a,b,c
blast spof topology.yml --kind circuit
blast impact topology.yml X --format json      # for other tools
```

The engine is a small library (`from blast_radius import load, impact, explain`) with one runtime dependency (PyYAML). Building the topology YAML from a source of truth (NetBox cables and device roles, controller topology, cloud transit-gateway attachments) is a separate step. The model is deliberately simple so any of those can feed it.

Related: [gnmi-telemetry-lab](https://github.com/jaredvv/gnmi-telemetry-lab) (its two-spine EVPN-VXLAN fabric is [`examples/telemetry-lab.yml`](examples/telemetry-lab.yml): no single spine is a SPOF, each leaf is for its hosts) and [alarm-to-ticket](https://github.com/jaredvv/alarm-to-ticket), where `explain` is the natural next step: one ticket per root cause instead of one per alert.

## License

MIT

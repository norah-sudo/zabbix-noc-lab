# Zabbix NOC Lab

A small network-operations lab that distinguishes a failed data-plane link,
a missing OSPF adjacency, and a stopped service while management reachability
remains available. Each controlled drill includes recorded fault/repair
commands, Zabbix problem and recovery events, and supporting observations.

This is a separate monitoring extension of the
[Network Troubleshooting Intelligence Platform](https://github.com/norah-sudo/network-troubleshooting-intelligence-platform).
It reuses that project's Containerlab routers. The original platform performs
on-demand diagnosis; Zabbix supplies periodic monitoring in this extension.

## Demonstrated work

- Monitored two FRRouting routers through ICMP and restricted native SSH checks.
- Monitored a small Python HTTP listener on the WSL Docker bridge using ICMP
  and a TCP service check.
- Tested three failure types and recorded recovery, including a repeated link
  drill after tuning OSPF alert behavior during convergence.
- Preserved raw SSH observations, event updates, command timestamps and an
  auditable measurement table; documented escalation and shift handover.

The reviewed export contains **4 controlled runs across 3 scenario types**,
**9 problem events with 9 recoveries**, and **1,635 historical readings**.
Two of the problem events were short OSPF alerts during the first link recovery;
they are retained and explained, not counted as extra successful scenarios.

## Architecture

```mermaid
flowchart TB
    WEB["Zabbix web: localhost 8088"] --> DB["PostgreSQL 16"]
    ZS["Zabbix server 7.0"] --> DB
    ZS -. "ICMP and restricted SSH" .-> R1["R1: FRRouting"]
    ZS -. "ICMP and restricted SSH" .-> R2["R2: FRRouting"]
    ZS -. "ICMP and TCP 18080" .-> HTTP["WSL lab HTTP listener"]
    R1 <-- "eth1 data-plane link and OSPF" --> R2
```

The SSH account permits only `show interface eth1` and
`show ip ospf neighbor`. Fault injection uses separate administrative Docker
commands. Management ICMP can remain healthy while the tested data-plane link
or its OSPF adjacency has failed.

## Recorded results

All displayed times below are Saudi time, **2026-12-02, UTC+03:00**.
Intervals use whole-second command/event timestamps and are approximate.

| Run | Target | Problem opened | Recovered | Command to problem | Repair command to alert recovery |
| --- | --- | --- | --- | --- | --- |
| S01 repeated interface drill | R1 | 02:29:46 | 02:33:16 | about 52 s | about 41 s |
| S01 repeated interface drill | R2 | 02:29:51 | 02:33:20 | about 57 s | about 45 s |
| S02 OSPF adjacency drill | R1 | 02:40:17 | 02:44:17 | about 89–90 s | about 61 s |
| S02 OSPF adjacency drill | R2 | 02:40:21 | 02:44:21 | about 93–94 s | about 65 s |
| S03 stopped HTTP listener | WSL service | 03:00:55 | 03:04:25 | about 37–38 s | about 40–41 s |

These are command-to-event observations from a small isolated lab. They include
polling, consecutive-sample filtering and, for OSPF, protocol behavior. They are
not production detection guarantees or measured application downtime. Alert
duration, first healthy sample, repair command and alert recovery are kept
separate in [the measurement table](evidence/measurements.csv).

During the first interface recovery, raw OSPF output showed `2-Way/DROther`
before `Full`. Two OSPF alerts remained open for 31 and 32 seconds. The revised
rule requires all observed interface values in the last 120 seconds to be UP,
with at least four observations. The repeated interface drill produced no new
OSPF problem events; S02 subsequently confirmed detection of a sustained OSPF
failure with interfaces UP. This is one successful retest, not a statistical
false-positive-rate claim.

![Resolved service, OSPF and interface events](screenshots/S03-recovery.webp)

## Incident records and operations

| Document | Contents |
| --- | --- |
| [S01 interface incident](docs/INCIDENT_S01_INTERFACE.md) | Initial fault, alert tuning, repeated drill and recovery |
| [S02 OSPF incident](docs/INCIDENT_S02_OSPF.md) | Missing adjacency with interface and management checks healthy |
| [S03 service incident](docs/INCIDENT_S03_SERVICE.md) | Listener stopped while the host still answered ICMP |
| [Alert policy](docs/ALERT_POLICY.md) | Actual trigger logic, severity and proposed lab escalation rules |
| [Shift handover](docs/HANDOVER.md) | Last verified state, resolved cases and planned shutdown |
| [Operations](docs/OPERATIONS.md) | Local setup, resume, stop and evidence export |
| [Engineering log](docs/ENGINEERING_LOG.md) | Observed problems, confirmed evidence, changes and limits |
| [Evidence guide](evidence/README.md) | Provenance, timestamps, published transformations and verification |

## Verify the reviewed evidence offline

```bash
python3 scripts/verify_evidence.py
```

This checks the packaged evidence, recomputes measurements and cross-checks raw
SSH parsing against dependent-item samples. It does not start containers or
inject a live fault. Its checks are distinct from the original platform's
20-run matrix and 30 Python tests.

## Run locally

The tested laptop had 8 GB physical RAM; its WSL2 distribution is named
`Containerlab`. Zabbix uses three on-demand containers: server, web frontend and
PostgreSQL. Each has a configured 512 MiB ceiling; that is a limit, not a measured
working-set claim. The HTTP listener is a small separate Python process.

The runtime directory is `~/zabbix-noc-lab`; a reviewed source checkout can live
separately at `~/zabbix-noc-source`. Follow [Operations](docs/OPERATIONS.md).
The bootstrap refuses an existing runtime directory or database volume.

The captured Zabbix deployment reported **7.0.32**. Container tags track the 7.0
series and can change; the bootstrap records actual local image IDs/digests in
`runtime/images.json`. The supplied Compose file is the bootstrap definition,
not an exported database or a portable copy of the local SSH mount.

## Scope and limits

- Network monitoring is limited to two router interfaces/adjacencies and their
  management reachability; the Open vSwitch bridges are not monitored by this extension.
- The service check proves TCP-listener availability, not application content,
  authentication or a successful user transaction.
- A separate 90-second missing-data condition is configured. Collection loss
  and service-host loss were not independently fault-tested in these runs.
- Repeated interface alerts were not acknowledged; acknowledgement is present
  for the initial link drill, S02 and S03. No missing operator action is invented.
- Escalation thresholds are documented lab procedures, not a customer SLA.
  No external notification or escalation delivery was tested.
- The final export was healthy, then monitoring and the managed listener were
  intentionally stopped. The export describes that captured session.

## References

- [Zabbix 7.0 simple checks](https://www.zabbix.com/documentation/7.0/en/manual/config/items/itemtypes/simple_checks)
- [Zabbix 7.0 trigger expressions](https://www.zabbix.com/documentation/7.0/en/manual/config/triggers/expression)
- [Zabbix 7.0 SSH checks](https://www.zabbix.com/documentation/7.0/en/manual/config/items/itemtypes/ssh_checks)
- [FRRouting OSPF documentation](https://docs.frrouting.org/en/stable-10.7/ospfd.html)

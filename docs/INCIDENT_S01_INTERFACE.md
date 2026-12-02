# S01 — Data-plane interface failure and recovery

**Scope:** one controlled `eth1` link failure, observed from both FRR routers.
Two router alerts describe the same link drill; they are not two independent
production incidents. Management ICMP remained available in the exported samples.

## Initial drill

The operator issued `docker exec clab-ospftest-r1 ip link set eth1 down`.
The recorded command window was **02:00:47–02:00:47 Saudi time** on 2026-12-02
(23:00:47 UTC on 2026-12-01). Both command exit records are zero for fault and repair.

| Event | R1 | R2 |
| --- | --- | --- |
| First sampled interface DOWN | 02:01:16 | 02:00:50 |
| Interface problem opened | 02:01:47, event 31 | 02:01:20, event 30 |
| Operator acknowledged | 02:09:43 | 02:09:43 |
| Repair command `ip link set eth1 up` | 02:09:51 | Same shared-link repair |
| First sampled interface UP | 02:10:16 | 02:10:20 |
| Interface problem recovered | 02:10:46 | 02:10:50 |
| Short OSPF problem opened | 02:10:46, event 33 | 02:10:50, event 35 |
| First sampled OSPF FULL | 02:10:48 | 02:10:51 |
| Short OSPF problem recovered | 02:11:17 | 02:11:22 |

Acknowledgement text: “Confirmed eth1 link failure on both routers; management
ICMP remains reachable. Restoring R1 eth1.” The recorded acknowledgement is an
operator action during a guided lab session, not a production response-time target.

## Diagnosis and tuning

Raw `show interface eth1` observations changed to DOWN, while management
`icmpping` stayed 1. OSPF neighbor samples became non-FULL. This supports a
data-plane link failure with working management access; it does not establish
the impact on an unmeasured application or every VLAN path.

During repair, raw OSPF samples at 02:10:17 on R1 and 02:10:21 on R2 showed
`2-Way/DROther`; later samples showed `Full`. The old OSPF condition could fire
when two UP interface samples arrived while its last two OSPF samples remained
non-FULL. The interface and OSPF observations were collected at different times.
The record supports convergence and sampling timing as the mechanism for these
short recovery alerts; packet-level transition times were not measured.

The OSPF interface gate was changed from two UP samples to:

```text
min(/HOST/lab.if.eth1.up,120s)=1
and count(/HOST/lab.if.eth1.up,120s)>=4
```

Two non-FULL OSPF samples and valid recent collection are still required. This
is a condition on observations in a time window, not proof that the physical
interface was continuously UP between polls. The change intentionally defers an
OSPF alert immediately following a sampled link failure.

## Repeated drill after tuning

The fault command was recorded at **02:28:54** and the repair at **02:32:35**.

| Measurement | R1, event 38 | R2, event 39 |
| --- | --- | --- |
| First sampled interface DOWN | 02:29:16 | 02:29:20 |
| Problem opened | 02:29:46 | 02:29:51 |
| Recorded command to problem | about 52 s | about 57 s |
| First sampled interface UP | 02:32:46 | 02:32:50 |
| Problem recovered | 02:33:16 | 02:33:20 |
| Repair command to alert recovery | about 41 s | about 45 s |
| Acknowledgement | Not recorded | Not recorded |

OSPF FULL returned in samples at 02:33:18 and 02:33:21. There were no new OSPF
problem events from the repeated fault through the later S02 injection.
S02 then demonstrated that a sustained OSPF failure on an already-stable link
was still detected. The result validates this retest, not an overall false-positive rate.

## Priority, escalation and handover

The configured severity is **High** because the monitored data-plane link is
down. The lab procedure groups the two router views into one link investigation.
Capture both interface states, management reachability, neighbor state and the
last change before an approved repair. Escalate according to the proposed
[lab policy](ALERT_POLICY.md); no external escalation occurred in this drill.

Handover: repeated S01 resolved on both routers, interface and OSPF samples
healthy, recovery-alert tuning applied. Retain the two original OSPF events as
engineering evidence. Repeated-drill acknowledgements are absent and remain absent.

## Evidence

- Cases `S01-byg9PDs4` and `S01-retest-Le12kd63` in [drill records](../evidence/drill-records.json).
- Events 30, 31, 33, 35, 38 and 39 in [problem events](../evidence/problem-events.json).
- [Raw/numeric observations](../evidence/observations.json), keyed by host, command item and timestamp.
- [Computed measurements](../evidence/measurements.csv) and [recovery screenshot](../screenshots/S01-retest-recovery.webp).

# S03 — HTTP listener stopped while the host remained reachable

**Scope:** one managed Python HTTP listener bound to the existing WSL
Containerlab bridge gateway, `172.20.20.1:18080` in the captured lab.
Zabbix independently checked ICMP reachability and TCP-listener availability.
The endpoint serves fixed in-memory content rather than a host directory.

## Fault, evidence and restoration

The baseline had both simple checks UP. The lab operator used:

```bash
python3 scripts/configure_zabbix_service.py --stop
```

That command validates the recorded process identity before sending a signal.
The fault command window was **03:00:17–03:00:18 Saudi time**, 2026-12-02.
An independent `fping` from the Zabbix server container returned **2/2 packets,
0% loss** after the listener was stopped. The TCP check became 0 while every
exported service-host ICMP sample remained 1.

| Event | Recorded time, Saudi |
| --- | --- |
| Fault command window | 03:00:17–03:00:18 |
| First sampled listener DOWN | 03:00:25 |
| Problem opened, event 46 | 03:00:55 |
| Operator acknowledged | 03:03:26 |
| Restart command window | 03:03:44–03:03:45 |
| First sampled listener UP after restart | 03:03:55 |
| Problem recovered | 03:04:25 |

The restart command was:

```bash
python3 scripts/configure_zabbix_service.py --start
```

Both command exit records are zero. The service helper checks its managed
`/health` response; the Zabbix item then supplies independent server-side
TCP observations. The alert cleared after two healthy listener samples.

Recorded command-to-problem time was **about 37–38 seconds**. Restart-command
to alert recovery was **about 40–41 seconds**. The **210-second alert duration**
is a different interval. The exact period of application unavailability was
not continuously measured, and this TCP check does not validate user transactions.

Acknowledgement: “S03 controlled test: HTTP listener unavailable while host
remains reachable. Restarting the managed HTTP service.”

## Priority, escalation and handover

The configured severity is **Average**. Retained ICMP evidence directs the
investigation toward the listener/process or its port, rather than assuming
the entire host is unavailable. The runbook permits restarting this explicitly
managed lab listener; a real service would follow its owner's change authority.
Escalate repeated or persistent listener failures to the service/infrastructure
owner with process, port, last-change and error evidence. These are proposed
procedures; external notification delivery was not tested.

Handover: event 46 acknowledged and resolved. Both service-host checks were
healthy in the final export at 03:10:01 Saudi time. After that export, the
Zabbix containers and the managed listener were intentionally stopped for the
session break. That planned shutdown is separate from the measured S03 drill.

## Evidence

- Case `S03-tCfcWKWP`, including the independent `fping`, in [drill records](../evidence/drill-records.json).
- Event 46 in [problem events](../evidence/problem-events.json).
- [Observations](../evidence/observations.json), [measurements](../evidence/measurements.csv) and [recovery screenshot](../screenshots/S03-recovery.webp).

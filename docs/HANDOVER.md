# Shift handover — captured lab session

**Last reviewed export:** 2026-12-02 00:10:01 UTC / 03:10:01 Saudi time.
**Subsequent operator action:** planned stop of all three Zabbix containers,
followed by the managed HTTP listener. The original evidence archive was copied
to the operator's Downloads folder. The base network lab is a separate lifecycle.

| Case | Final recorded state | Important follow-up |
| --- | --- | --- |
| S01 interface | Repeated drill resolved: R1 02:33:16, R2 02:33:20 Saudi | Keep original short OSPF recovery events 33/35. Stability gate applied. Retest acknowledgement absent. |
| S02 OSPF | Events 42/43 acknowledged and resolved: 02:44:17 / 02:44:21 | Both expected neighbors FULL in later observations; no interface-down event during this drill. |
| S03 HTTP listener | Event 46 acknowledged and resolved at 03:04:25 | Final ICMP/TCP samples healthy; listener then stopped intentionally after export. |

At export, both router interface items and expected-neighbor items were 1;
all monitored host ICMP values were 1; the service TCP item was 1. All recorded
problem events had recovery events. This describes the export, not a claim of
ongoing availability after the planned shutdown.

Next operator: follow [Operations](OPERATIONS.md) for resuming the local lab.
Review fresh samples before starting another drill. Preserve original evidence
and create a new case directory for each future test. Publication and CV updates
use only the documented lab scope and measurements.

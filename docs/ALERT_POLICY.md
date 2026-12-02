# Alert logic and lab escalation procedure

The expressions below describe the configuration captured in the reviewed
export. The suggested escalation timings are lab runbook choices, not a
customer SLA or a tested notification integration. Severity is a configured
classification and does not establish measured business impact.

## Collection and state

Router SSH master items execute `show interface eth1` and
`show ip ospf neighbor` every 30 seconds. Dependent numeric items record
interface UP=1/DOWN=0 and the expected neighbor FULL=1/non-FULL=0.
Malformed evidence raises a preprocessing error instead of being converted to
a confirmed network failure or a healthy value. Raw text is retained for one
day in the configured items; derived state for seven days.

Router ICMP items use the built-in ICMP Ping template at one-minute intervals.
The WSL service's ICMP and HTTP TCP checks use 30-second intervals and seven-day
history. Sampling times differ by item and host.

| Condition | Problem rule | Recovery | Severity |
| --- | --- | --- | --- |
| Router collection stale | Either derived state has no valid data for 90 s | The expression becomes false after data resumes | Warning |
| Router eth1 DOWN | Last two interface values are 0 and collection is fresh | Two UP interface samples, fresh collection | High |
| OSPF missing | Last two neighbor values are 0; every interface sample in the last 120 s is UP, at least four interface samples exist, both items are fresh | Two FULL neighbor samples with fresh collection | Average |
| Service collection stale | ICMP or TCP item has no data for 90 s | Expression becomes false after data resumes | Warning |
| Service host unreachable | Last two ICMP values are 0 and collection is fresh | Two healthy ICMP samples | High |
| HTTP listener unavailable | Last two TCP values are 0, last two ICMP values are 1, both items are fresh | Two healthy TCP samples | Average |

“Fresh” means `nodata(item,90s)=0`. Missing-data evaluation and polling are
periodic, so a threshold is not an exact wall-clock delivery promise.
Explicit recovery expressions require both the problem expression to be false
and the configured recovery expression to be true.

Interface triggers depend on collection health. OSPF triggers depend on both
collection health and interface-down triggers. The HTTP-listener trigger depends
on service collection health and host reachability. Dependencies and the
interface-stability gate reduce overlapping symptoms; they do not establish
root cause by themselves.

The final snapshot contains nine custom project triggers and six inherited
router ICMP triggers. The missing-data and service-host-unreachable conditions
are configured controls, not independently injected and validated scenarios.

## Proposed escalation procedure

| Condition | Initial operator action | Escalate when / owner | Include |
| --- | --- | --- | --- |
| High: eth1 DOWN | Group peer router alerts into one link incident; check both interfaces and management access | Immediately if the monitored node is also unreachable or multiple links fail; otherwise after 5 minutes unresolved, to the network owner | Both interface outputs, neighbor state, reachability, times and last change |
| Average: OSPF non-FULL | Confirm UP link and fresh data; inspect approved OSPF changes | Unknown cause, unexpected configuration, or still non-FULL 3 minutes after an approved repair, to the network owner | Neighbor outputs, interface state, relevant area/timer/MTU/passive settings and command timeline |
| Average: HTTP listener down | Confirm ICMP, inspect this managed process and its port | Failed approved restart, recurrence, or no recovery after 90 seconds, to the service/infrastructure owner | ICMP/TCP samples, listener identity, start/stop results and errors |
| Warning: stale collection | Investigate collection path, credentials/key access, process and parser errors | No valid samples after 3 minutes of investigation, to the monitoring owner | Last successful sample, item error, SSH preflight result and server health |

Use only approved actions within the operator's authority. Administrative lab
fault commands are separate from the restricted collector account. Document
the first alert, acknowledgement, diagnostic evidence, repair command window,
first healthy observation and alert recovery. Acknowledgement records response;
it does not repair a network state or prove a diagnosis.

No email, chat, paging integration, automatic escalation message or production
incident-management platform was exercised in this lab.

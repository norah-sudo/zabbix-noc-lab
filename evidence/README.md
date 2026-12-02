# Reviewed evidence

The source is the operator-supplied `evidence-fcu2azvp.zip`, captured at
**2026-12-02 00:10:01 UTC / 03:10:01 Saudi time**. Its window begins at
2026-12-01 22:57:47 UTC. All file hashes listed in the source manifest matched
the supplied bytes. Hashes provide integrity/provenance relative to that archive;
they are not independent attestation of lab activity or clock synchronization.

## Published contents

| File | Meaning |
| --- | --- |
| `source-metadata.json` | Source ZIP SHA-256, export window, counts and stated transformations |
| `observations.json` | All 1,635 exported values, including 579 raw SSH texts, mapped to host/item keys |
| `problem-events.json` | All 9 problems paired with their recovery events; acknowledgement actions/messages |
| `drill-records.json` | Original top-level command timestamp/status and CLI text records for four runs |
| `measurements.json` / `.csv` | Recomputed command, observation, acknowledgement and recovery intervals |
| `trigger-snapshot.json` | Configuration/state captured at export, including the final stability gate |
| `public-manifest.json` | Hashes of the reviewed evidence/configuration/screenshot files |

Administrative user IDs and account/profile fields were removed from event
updates. Observation values and their recorded times were retained; raw command
output includes private lab addresses and synthetic virtual-interface MACs.
No private key, actual `.env`, live database or real database credential is
included. The YAML snapshot contains collector account/key **filenames**, not
the contents of a private key.

## Interpreting the measurements

Fault and repair commands were bracketed by `date -u` records, at whole-second
precision. When before/after records differ, the table displays the resulting
command-window range. The reported intervals remain approximate to about a
second and are not calibrated clock-error bounds. Event/sample nanoseconds are
retained for traceability, but are not used to imply sub-second precision for
the whole-second administrative command windows.

Command-to-problem includes the time before a protocol state changes, polling
and consecutive-sample filtering. First healthy sample is an observation,
not the exact instant the underlying service recovered. Alert recovery occurs
after the configured recovery condition. Alert-open duration includes operator
investigation/waiting and is not equivalent to application downtime or MTTR.

The four runs are the original S01, the tuned S01 retest, S02 and S03.
The nine problems comprise two original interface alerts, two short original
OSPF recovery alerts, two retest interface alerts, two S02 OSPF alerts and one
S03 service alert. The peer router alerts represent shared faults.

Retest S01 has no acknowledgement record. No acknowledgement or escalation is
invented to complete a narrative. Other acknowledgements are the actual exported
actions/messages. No external escalation delivery was tested.

The snapshot records the final trigger configuration; earlier events 33/35 used
the older two-UP-interface-sample gate. Both versions are described in the S01
incident report and engineering log. No new OSPF event occurred in the repeated
interface drill before the later intentional S02 injection.

Run `python3 scripts/verify_evidence.py` from the reviewed source directory to
check hashes, timestamps, event recovery, recomputed measurements and the raw
SSH-to-dependent-state correspondence. This is offline evidence verification,
not a live fault-injection test or an additional production scenario.

# Evidence review and acceptance

Review source: the supplied `evidence-fcu2azvp.zip`, exported on 2026-12-02 at
00:10:01 UTC. Every source-manifest file hash matched. The archive contains
18 trigger events: nine problems and their nine recoveries. Its 1,635 history
rows comprise 288 floating-point, 768 unsigned numeric and 579 text values.

All 579 raw SSH values were parsed again using the reviewed interface/OSPF
parsers and matched the corresponding dependent-state observation at the same
host, timestamp and nanosecond value. This verifies the supplied records;
it is not a new live test or 579 separate test scenarios.

## Acceptance by run

| Run | Supported outcome | Limit or follow-up |
| --- | --- | --- |
| Original S01 | Both interface alerts, acknowledgement and recovery recorded | Two short OSPF recovery alerts identified; preserved as tuning evidence |
| Repeated S01 | Both interface alerts recovered; no new OSPF problem before S02 | One retest only; acknowledgements absent in this retest |
| S02 | Both OSPF alerts acknowledged/recovered; interface observations stayed UP | Command-to-event time includes protocol behavior and monitoring filters |
| S03 | One service alert acknowledged/recovered; ICMP stayed healthy | Validates TCP-listener availability, not complete application health |

The final captured states were healthy. After export, the operator stopped the
monitoring stack and managed listener intentionally. Published results refer
to the captured session.

## Checks completed during review

- Verified archive-manifest integrity and retained the source archive SHA-256.
- Recomputed seven per-router/service measurement rows from the actual command
  windows and event/recovery records.
- Preserved the missing acknowledgements instead of filling them in.
- Verified two bad observations at problem creation and two healthy observations
  at recorded recovery for each state problem.
- Verified the repeated-interface window did not contain a new OSPF problem,
  and that subsequent S02 events satisfied the final interface-stability gate.
- Confirmed the YAML authentication entries contain `collector` and key
  filenames rather than private-key contents. Excluded live credentials,
  runtime process state, local SSH override and the database from the package.
- Checked Python syntax, relative documentation links and the source package
  for private-key/token markers. The public evidence verifier passes offline.

The escalation runbook is a documented proposed procedure. Collection-loss,
service-host loss, external alert delivery, prolonged load and production SLA
behavior remain outside the completed live drill set. The independent project
does not inherit the original platform's 20-run or 30-test result counts.

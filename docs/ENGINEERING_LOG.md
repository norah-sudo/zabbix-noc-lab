# Engineering and troubleshooting log

## Router containers running without the data-plane interfaces

Observed: after the old router containers were restarted, `ip -br addr` showed
only loopback and management `eth0`; no OSPF neighbors were present.
Container state alone was insufficient evidence of a usable lab topology.

Action: ran the original `lab/scripts/deploy-lab.sh`. Containerlab recreated the
router nodes/links, the restoration scripts reapplied addressing and switching,
and the deploy checks verified FULL neighbors and restricted SSH. The deployment
output confirms what was restored; the exact earlier kernel/link-loss mechanism
was not independently instrumented.

## Frontend unavailable through localhost

Observed: the Windows browser did not initially open the localhost URL; direct
IPv4 `http://127.0.0.1:8088` subsequently worked. That address is used in the API
helpers and local instructions. The record does not establish a specific DNS,
IPv6 or WSL-forwarding root cause.

## Default Linux-agent alert without an installed agent

Observed: the default Zabbix server host reported its Linux agent unavailable.
This installation did not include that agent. The unused Linux-by-agent template
was unlinked/cleared after backing up the host configuration; internal Zabbix
server-health monitoring was retained. A default-template alert was separated
from actual router-monitoring evidence.

## ICMP reachability was insufficient for a link diagnosis

Observed in S01: router management pings stayed healthy while the data-plane
interface and OSPF neighbor states failed. Added restricted native SSH checks
and preserved their raw evidence, rather than using ICMP as a proxy for OSPF.

## Short OSPF alerts during link recovery

Observed in the initial S01: interface problems cleared at 02:10:46 and
02:10:50 Saudi time; OSPF alerts opened at those same times, lasting 31/32 s.
Raw neighbor samples progressed through `2-Way/DROther` to `Full`.

Confirmed mechanism: the earlier rule allowed an OSPF problem after two UP
interface samples while the most recent two OSPF observations were still
non-FULL. Separate collection times and real protocol convergence overlapped.
Exact packet-level transition times remain unmeasured.

Change: require all observed interface samples in the preceding 120 s to be UP
and at least four observations, retaining the two-bad-neighbor and freshness
conditions. The original local configuration was backed up by the tuning helper.

Verification: the repeated interface drill recorded no new OSPF problem event
through the later S02 fault injection. S02 then detected a sustained missing
adjacency on a stable UP interface. This supports the change for the tested
cases; it is not a general false-positive or reliability estimate.

Interview framing: “A link recovery produced brief protocol alerts. I compared
the raw OSPF samples and interface timestamps, adjusted the interface-stability
condition, repeated the link drill, and separately checked that real OSPF failure
detection still worked.”

## Small host-alive/service-down test

Action: used a managed Python HTTP listener on the existing WSL bridge gateway.
Separate ICMP and TCP checks demonstrated that a stopped listener did not imply
host loss. The start/stop helper checks process identity and binds to the lab
bridge address. The service test validates listener availability, not a full
application transaction.

## Evidence preservation and stopping

Raw SSH history is configured for one day. Before stopping the session, exported
events, acknowledgements, histories, configuration and local command records.
The final export held 9 problems, 9 recoveries and 1,635 observations with no
export warnings. It was copied to Downloads; then Zabbix and the managed listener
were stopped. The supplied archive's manifest hashes were verified during review.

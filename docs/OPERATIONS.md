# Local setup and operations

## Environment and directories

The tested Windows 11 laptop has 8 GB physical RAM and a WSL2 distribution named
`Containerlab`. Docker, Containerlab and the existing FRR/OVS lab are prerequisites.
Python helpers use the standard library; the existing network lab provisions
the restricted `collector` SSH account and key pair.

| Path | Purpose |
| --- | --- |
| `~/network-troubleshooting-platform` | Existing running network-lab source on the tested laptop |
| `~/network-troubleshooting-intelligence-platform` | Public-source copy of the original project |
| `~/zabbix-noc-lab` | Local Zabbix runtime, Compose, private environment and helper scripts |
| `~/zabbix-noc-source` | Suggested separate reviewed source/publishing directory |
| `~/.local/share/network-troubleshooting-platform/collector_ed25519` | Existing collector private key, outside the repository |
| `~/.local/share/zabbix-noc-lab/ssh` | Private key copy mounted read-only into Zabbix server |

## Resume the tested installation

In Windows PowerShell:

```powershell
wsl -d Containerlab -u clab
```

In that Linux shell, restore and verify the existing network topology:

```bash
cd ~/network-troubleshooting-platform
sudo sh lab/scripts/deploy-lab.sh
```

That script reconstructs lab links/configuration when necessary and checks
OSPF FULL plus the restricted collector account. Merely starting old Docker
containers did not restore missing interfaces in the earlier session.

Start the managed listener before resuming monitoring, then start Zabbix:

```bash
cd ~/zabbix-noc-lab
python3 scripts/configure_zabbix_service.py --start
docker compose up -d
```

If routers were recreated, their management addresses or host keys may have
changed. Re-run the existing setup helper to discover current addresses,
refresh the locally verified SSH preflight and verify fresh native samples:

```bash
python3 scripts/configure_zabbix_ssh.py
```

Open [the local frontend](http://127.0.0.1:8088). Under Monitoring → Latest data,
select the Network Lab group. Confirm current ICMP, interface, OSPF and service
values are healthy. Collection freshness matters; old displayed values are not
a current verification. Reconfiguration/startup is a planned lab operation,
not another scored fault run. Review any startup alerts separately.

The initial Admin password applies only to a newly initialized database. Use
the existing chosen password for this installation. API helpers prompt locally
with hidden input and do not save it.

## Set up a separate new runtime

First deploy the original network lab and provision its collector account/key.
Keep this reviewed source at `~/zabbix-noc-source`, separate from a new runtime.
The bootstrap refuses an existing runtime directory, Compose project or database
volume; it is not an upgrade command for the tested installation.

```bash
bash ~/zabbix-noc-source/scripts/setup_zabbix_noc.sh
mkdir -p ~/zabbix-noc-lab/scripts
cp ~/zabbix-noc-source/scripts/*.py ~/zabbix-noc-lab/scripts/
python3 ~/zabbix-noc-lab/scripts/configure_zabbix_hosts.py
python3 ~/zabbix-noc-lab/scripts/configure_zabbix_ssh.py
python3 ~/zabbix-noc-lab/scripts/configure_zabbix_service.py
```

The final OSPF gate is already in the reviewed SSH helper. The historical
`fix_zabbix_ospf_recovery.py` exists to document/migrate the earlier installation;
new setups do not need to run that migration.

The Compose definition starts three official containers on demand. PostgreSQL
uses a named volume. Server and frontend published ports bind to IPv4 loopback.
Only the Zabbix server joins the existing lab management bridge. The generated
SSH override and real `.env` remain local. The bootstrap records actual image
IDs/digests in `runtime/images.json`; its image tags are mutable within 7.0.

## Evidence export

After a completed, recovered drill:

```bash
cd ~/zabbix-noc-lab
python3 scripts/export_zabbix_evidence.py
```

The exporter reads only owned project hosts, their events/updates, selected
histories and monitoring configuration. It also preserves top-level drill text
records. It does not copy private keys, `.env` or the database. Review its
warnings: missing history is a limitation, not proof that a device was healthy.
Record a new case directory for every run; preserve the previous one.

## Planned stop

Export the recovered state first. Stop monitoring before stopping the listener,
so the intended session break is separate from a service-fault drill:

```bash
cd ~/zabbix-noc-lab
docker compose stop
python3 scripts/configure_zabbix_service.py --stop
```

The ordinary Compose stop retains the PostgreSQL volume. An evidence export is
a portable review snapshot, not a full PostgreSQL backup. Base network-lab
lifecycle is separate. This source package does not contain its live database,
private SSH key or local database password.

## Controlled fault commands

Only use these in the isolated lab, with a healthy baseline and recorded fault
and repair windows. They are administrative actions, not commands permitted to
the read-only SSH collector.

| Scenario | Fault | Reversal |
| --- | --- | --- |
| S01 | `docker exec clab-ospftest-r1 ip link set eth1 down` | `docker exec clab-ospftest-r1 ip link set eth1 up` |
| S02 | FRR configuration mode, `interface eth1`, `ip ospf passive` | Same interface context, `no ip ospf passive` |
| S03 | `python3 scripts/configure_zabbix_service.py --stop` | `python3 scripts/configure_zabbix_service.py --start` |

The published historical measurements are not automatically rerun by any
offline review command. Future results need their own timestamps and evidence.

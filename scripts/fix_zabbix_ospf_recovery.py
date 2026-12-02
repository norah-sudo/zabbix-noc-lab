#!/usr/bin/env python3
"""Tune the two project OSPF triggers after the observed S01 recovery alerts."""

from datetime import datetime, timezone
import getpass
import json
from pathlib import Path
import re
import tempfile
import sys

try:
    from configure_zabbix_hosts import API, OWNER_TAG, discover_routers
    from configure_zabbix_ssh import (
        EXPECTED_NEIGHBOR, parse_interface, parse_ospf, run, save_private,
    )
except ImportError:
    raise SystemExit("Keep this file in zabbix-noc-lab/scripts beside the two configuration helpers.")

PROJECT = Path.home() / "zabbix-noc-lab"
DESCRIPTION = "NOC: OSPF not FULL while eth1 is up"
OLD_FRAGMENT = 'f"and min({iface},#2)=1 and count({iface},#2)=2 "'
NEW_FRAGMENT = 'f"and min({iface},120s)=1 and count({iface},120s)>=4 "'
OLD_NOTE = "OSPF failure: two consecutive non-FULL samples while eth1 has two up samples."
NEW_NOTE = (
    "OSPF failure: two consecutive non-FULL samples while all eth1 observations "
    "in the last 120 seconds are UP, with at least four observations."
)


def normalize(expression):
    return re.sub(r"\s+", "", expression)


def expression_for(host, stable):
    interface = f"/{host}/lab.if.eth1.up"
    ospf = f"/{host}/lab.ospf.eth1.full"
    gate = (
        f"min({interface},120s)=1 and count({interface},120s)>=4"
        if stable else
        f"min({interface},#2)=1 and count({interface},#2)=2"
    )
    return (
        f"max({ospf},#2)=0 and count({ospf},#2)=2 and {gate} "
        f"and nodata({interface},90s)=0 and nodata({ospf},90s)=0"
    )


def patched_source(source):
    if source.count(OLD_FRAGMENT) == 1 and NEW_FRAGMENT not in source:
        result = source.replace(OLD_FRAGMENT, NEW_FRAGMENT, 1)
    elif source.count(NEW_FRAGMENT) == 1 and OLD_FRAGMENT not in source:
        result = source
    else:
        raise RuntimeError("The configuration helper differs from the expected version; it was not overwritten.")
    return result.replace(OLD_NOTE, NEW_NOTE, 1)


def project_owned(tags):
    return any(
        tag.get("tag") == OWNER_TAG["tag"] and tag.get("value") == OWNER_TAG["value"]
        for tag in tags
    )


def recovered_network():
    evidence = []
    for router in discover_routers():
        interface = run([
            "docker", "exec", router["container"], "vtysh", "-c", "show interface eth1",
        ]).stdout
        ospf = run([
            "docker", "exec", router["container"], "vtysh", "-c", "show ip ospf neighbor",
        ]).stdout
        if parse_interface(interface) != 1:
            raise RuntimeError(f"{router['host']} eth1 is not UP; no trigger updates were made.")
        if parse_ospf(ospf, EXPECTED_NEIGHBOR[router["host"]]) != 1:
            raise RuntimeError(f"{router['host']} OSPF is not FULL; no trigger updates were made.")
        evidence.append({
            "host": router["host"], "interface_output": interface,
            "ospf_output": ospf,
            "verified_at_utc": datetime.now(timezone.utc).isoformat(),
        })
        print(f"PASS: {router['host']} eth1 UP and OSPF FULL.", flush=True)
    ping = run([
        "docker", "exec", "clab-ospftest-r1",
        "ping", "-c", "3", "-W", "1", "10.0.12.2",
    ]).stdout
    print(ping, flush=True)
    return {"routers": evidence, "r1_to_r2_ping": ping}


def plan_updates(api):
    hosts = api.call("host.get", {
        "output": ["hostid", "host"],
        "filter": {"host": ["LAB-R1", "LAB-R2"]},
        "selectTags": "extend",
    })
    if {host["host"] for host in hosts} != {"LAB-R1", "LAB-R2"} or len(hosts) != 2:
        raise RuntimeError("Both project hosts must exist.")
    updates, snapshots = [], []
    for host in sorted(hosts, key=lambda value: value["host"]):
        if not project_owned(host.get("tags", [])):
            raise RuntimeError("A matching host is not owned by this project.")
        triggers = api.call("trigger.get", {
            "output": ["triggerid", "description", "expression", "templateid"],
            "hostids": [host["hostid"]],
            "expandExpression": True, "selectTags": "extend",
        })
        triggers = [item for item in triggers if item["description"] == DESCRIPTION]
        if len(triggers) != 1:
            raise RuntimeError("Expected exactly one matching OSPF trigger per router.")
        trigger = triggers[0]
        if not project_owned(trigger.get("tags", [])) or str(trigger["templateid"]) != "0":
            raise RuntimeError("The OSPF trigger ownership needs review.")
        desired = expression_for(host["host"], True)
        current = normalize(trigger["expression"])
        if current not in (
            normalize(expression_for(host["host"], False)), normalize(desired),
        ):
            raise RuntimeError("A different trigger expression was found; no updates were made.")
        snapshots.append({
            "host": host["host"], "hostid": host["hostid"],
            "triggerid": trigger["triggerid"],
            "before_expression": trigger["expression"],
            "after_expression": desired,
        })
        if current != normalize(desired):
            updates.append({"triggerid": trigger["triggerid"], "expression": desired})
    return hosts, updates, snapshots


def main():
    config_file = PROJECT / "scripts/configure_zabbix_ssh.py"
    original_source = config_file.read_text()
    new_source = patched_source(original_source)
    case_dir = Path((PROJECT / "runtime/current-s01.txt").read_text().strip()).resolve()
    case_dir.relative_to((PROJECT / "runtime").resolve())
    if not case_dir.is_dir():
        raise RuntimeError("The S01 case directory is missing.")
    evidence = recovered_network()
    api = API()
    version = api.call("apiinfo.version", {})
    if not isinstance(version, str) or not version.startswith("7.0."):
        raise RuntimeError("This patch targets Zabbix 7.0.")
    password = getpass.getpass("Zabbix Admin password (input hidden): ")
    if not password:
        raise RuntimeError("A password is required.")
    try:
        api.token = api.call("user.login", {"username": "Admin", "password": password})
    finally:
        password = None
    try:
        hosts, updates, snapshots = plan_updates(api)
        backup_dir = Path(tempfile.mkdtemp(prefix="ospf-tuning-", dir=case_dir))
        save_private(backup_dir / "configure_zabbix_ssh.before.py", original_source)
        exported = api.call("configuration.export", {
            "options": {"hosts": [host["hostid"] for host in hosts]}, "format": "yaml",
        })
        save_private(backup_dir / "hosts-before-tuning.yaml", exported)
        save_private(backup_dir / "plan.json", json.dumps(snapshots, indent=2) + "\n")
        save_private(backup_dir / "network-recovery.json", json.dumps(evidence, indent=2) + "\n")
        if updates:
            api.call("trigger.update", updates)
        verified = api.call("trigger.get", {
            "output": ["triggerid", "expression"],
            "triggerids": [item["triggerid"] for item in snapshots],
            "expandExpression": True,
        })
        found = {item["triggerid"]: normalize(item["expression"]) for item in verified}
        if any(found.get(item["triggerid"]) != normalize(item["after_expression"])
               for item in snapshots):
            raise RuntimeError("The trigger update could not be verified; keep the backup for review.")
        if new_source != original_source:
            config_file.write_text(new_source)
        notes = PROJECT / "docs/SSH_MONITORING.md"
        if notes.exists():
            text = notes.read_text()
            if OLD_NOTE in text:
                notes.write_text(text.replace(OLD_NOTE, NEW_NOTE, 1))
        save_private(backup_dir / "result.json", json.dumps({
            "applied_at_utc": datetime.now(timezone.utc).isoformat(),
            "verified_triggers": snapshots,
            "regression_retest": "Pending another controlled interface recovery.",
        }, indent=2) + "\n")
        print("PASS: both OSPF triggers use the 120-second interface-stability gate.", flush=True)
        print("PASS: the local configuration helper matches the updated policy.", flush=True)
        print("Backup and recovery evidence:", backup_dir, flush=True)
        print("Next: repeat the interface-failure test to verify recovery alert behavior.", flush=True)
    finally:
        if api.token is not None:
            try:
                api.call("user.logout", [])
            except RuntimeError:
                pass
            api.token = None


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, KeyError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(1)
    except KeyboardInterrupt:
        print("\nStopped. Keep the saved case data and backups for review.", file=sys.stderr)
        raise SystemExit(130)

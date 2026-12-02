#!/usr/bin/env python3
"""Export project events, acknowledgments, histories and local drill records.

Read-only against Zabbix, apart from the login/logout session itself.
No private SSH keys, .env files or database credentials are copied.
"""

from datetime import datetime, timezone, timedelta
import csv
import getpass
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import time
import zipfile

from configure_zabbix_hosts import API, OWNER_TAG

PROJECT = Path.home() / "zabbix-noc-lab"
HOSTS = {"LAB-R1", "LAB-R2", "LAB-SERVICE"}
KEYS = {
    "icmpping", "icmppingloss", "icmppingsec", "ssh.run[noc_eth1]",
    "ssh.run[noc_ospf]", "lab.if.eth1.up", "lab.ospf.eth1.full",
    "net.tcp.service[http,,18080]",
}
MAX_RECORDS = 20000


def owned(tags):
    return any(tag.get("tag") == OWNER_TAG["tag"] and
               tag.get("value") == OWNER_TAG["value"] for tag in tags)


def utc(epoch):
    return datetime.fromtimestamp(float(epoch), timezone.utc).isoformat()


def write(path, value):
    path.write_text(value, encoding="utf-8")
    path.chmod(0o600)


def dump(path, value):
    write(path, json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def cases_and_start(runtime):
    cases, epochs = [], []
    for directory in sorted(runtime.iterdir()):
        if directory.is_symlink() or not directory.is_dir() or not directory.name.startswith(("S01-", "S02-", "S03-")):
            continue
        files = []
        for path in sorted(directory.iterdir()):
            if path.is_symlink() or not path.is_file() or path.suffix != ".txt":
                continue
            if path.stat().st_size > 131072:
                continue
            # Only top-level time, command status and network evidence files.
            text = path.read_text(encoding="utf-8")
            files.append({"name": path.name, "text": text})
            if path.name == "fault_before_utc.txt":
                try:
                    stamp = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
                    if stamp.tzinfo is None:
                        raise ValueError("Timestamp has no timezone")
                    epochs.append(int(stamp.timestamp()))
                except ValueError:
                    pass
        cases.append({"directory": directory.name, "files": files})
    start = max(0, min(epochs) - 180) if epochs else int(time.time()) - 7200
    if start < int(time.time()) - 7 * 86400:
        raise RuntimeError("A drill is older than seven days. Review the export window explicitly.")
    return cases, start


def summary(events, triggers):
    by_id = {event["eventid"]: event for event in events}
    by_trigger = {item["triggerid"]: item for item in triggers}
    rows = []
    for event in events:
        if str(event["value"]) != "1":
            continue
        end = by_id.get(event.get("r_eventid", "0"))
        acks = sorted(
            int(ack["clock"]) for ack in event.get("acknowledges", [])
            if int(ack.get("action", "0")) & 2
        )
        trigger = by_trigger.get(event["objectid"], {})
        rows.append({
            "eventid": event["eventid"],
            "hosts": ", ".join(host["host"] for host in trigger.get("hosts", [])),
            "problem": event["name"],
            "opened_utc": utc(event["clock"]),
            "opened_riyadh": datetime.fromtimestamp(int(event["clock"]), timezone(timedelta(hours=3))).isoformat(),
            "recovered_utc": utc(end["clock"]) if end else "",
            "alert_open_seconds": int(end["clock"]) - int(event["clock"]) if end else "",
            "first_acknowledged_utc": utc(acks[0]) if acks else "",
            "acknowledged": event.get("acknowledged", ""),
        })
    return rows


def export_evidence(api):
    runtime = PROJECT / "runtime"
    runtime.mkdir(exist_ok=True)
    cases, start = cases_and_start(runtime)
    end = int(time.time())
    hosts = api.call("host.get", {
        "output": ["hostid", "host", "name"],
        "filter": {"host": sorted(HOSTS)}, "selectTags": "extend",
    })
    hosts = [host for host in hosts if owned(host.get("tags", []))]
    if not {"LAB-R1", "LAB-R2"}.issubset({host["host"] for host in hosts}):
        raise RuntimeError("Both project router hosts are required for evidence export.")
    hostids = [host["hostid"] for host in hosts]
    folder = Path(tempfile.mkdtemp(prefix="evidence-", dir=runtime))
    manifest = {"state": "started", "exported_at_utc": utc(end),
                "window_from_utc": utc(start), "window_till_utc": utc(end),
                "warnings": [], "files": []}
    dump(folder / "manifest.json", manifest)
    dump(folder / "local-drill-records.json", cases)
    dump(folder / "hosts.json", hosts)
    triggers = api.call("trigger.get", {
        "output": ["triggerid", "description", "expression", "recovery_expression", "recovery_mode", "priority", "value", "status"],
        "hostids": hostids, "expandExpression": True,
        "selectHosts": ["hostid", "host"], "selectTags": "extend",
        "selectDependencies": ["triggerid"],
    })
    dump(folder / "triggers.json", triggers)
    items = api.call("item.get", {
        "output": ["itemid", "hostid", "name", "key_", "value_type", "lastclock", "lastvalue", "state", "error", "delay", "history"],
        "hostids": hostids,
    })
    items = [item for item in items if item["key_"] in KEYS]
    dump(folder / "items.json", items)
    events = api.call("event.get", {
        "output": "extend", "source": 0, "object": 0,
        "hostids": hostids, "time_from": start, "time_till": end,
        "selectAcknowledges": "extend", "selectTags": "extend",
        "sortfield": ["clock", "eventid"], "sortorder": "ASC",
        "limit": MAX_RECORDS + 1,
    })
    if len(events) > MAX_RECORDS:
        raise RuntimeError(f"Too many events; partial export retained at {folder}.")
    seen = {event["eventid"] for event in events}
    missing_recoveries = sorted({event.get("r_eventid", "0") for event in events} - seen - {"0"})
    if missing_recoveries:
        events += api.call("event.get", {
            "output": "extend", "eventids": missing_recoveries,
            "source": 0, "object": 0, "selectAcknowledges": "extend",
        })
    dump(folder / "events.json", events)
    history_count = 0
    for kind in sorted({int(item["value_type"]) for item in items}):
        if kind not in (0, 3, 4):
            continue
        ids = [item["itemid"] for item in items if int(item["value_type"]) == kind]
        records = api.call("history.get", {
            "output": "extend", "history": kind, "itemids": ids,
            "time_from": start, "time_till": end,
            "sortfield": ["clock", "ns"], "sortorder": "ASC", "limit": MAX_RECORDS + 1,
        })
        dump(folder / f"history-type-{kind}.json", records)
        if len(records) > MAX_RECORDS:
            raise RuntimeError(f"History limit reached; partial export retained at {folder}.")
        present = {record["itemid"] for record in records}
        for item in items:
            if item["itemid"] in ids and item["itemid"] not in present:
                manifest["warnings"].append(f"No history in this window for {item['itemid']} ({item['key_']}).")
        history_count += len(records)
    exported = api.call("configuration.export", {"options": {"hosts": hostids}, "format": "yaml"})
    write(folder / "monitoring-configuration.yaml", exported)
    rows = summary(events, triggers)
    columns = ["eventid", "hosts", "problem", "opened_utc", "opened_riyadh", "recovered_utc", "alert_open_seconds", "first_acknowledged_utc", "acknowledged"]
    with (folder / "events-summary.csv").open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    (folder / "events-summary.csv").chmod(0o600)
    write(folder / "README.txt", (
        "Private working evidence snapshot for the NOC lab.\n"
        "Events and histories are API reads, not simulated measurements.\n"
        "alert_open_seconds is alert duration, not detection latency or actual service downtime.\n"
        "Fault/repair command windows are in local-drill-records.json.\n"
        "Current configuration may differ from configuration during earlier incidents.\n"
        "An empty history is a collection/retention limitation, not proof of a healthy state.\n"
        "No private SSH key or project .env was copied. Review before publishing.\n"
    ))
    for path in sorted(folder.iterdir()):
        if path.name != "manifest.json":
            manifest["files"].append({"name": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    manifest.update(state="complete", problem_events=len(rows), history_rows=history_count)
    dump(folder / "manifest.json", manifest)
    archive = folder.with_suffix(".zip")
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for path in sorted(folder.iterdir()):
            bundle.write(path, arcname=folder.name + "/" + path.name)
    archive.chmod(0o600)
    print(f"PASS: exported {len(rows)} problem events and {history_count} historical readings.", flush=True)
    for warning in manifest["warnings"]:
        print("REVIEW:", warning, flush=True)
    print("Evidence archive:", archive, flush=True)
    return archive


def login():
    api = API()
    version = api.call("apiinfo.version", {})
    if not isinstance(version, str) or not version.startswith("7.0."):
        raise RuntimeError("This helper targets Zabbix 7.0.")
    password = getpass.getpass("Zabbix Admin password (input hidden): ")
    try:
        if not password:
            raise RuntimeError("A password is required.")
        api.token = api.call("user.login", {"username": "Admin", "password": password})
    finally:
        password = None
    return api


def logout(api):
    if api.token is not None:
        try:
            api.call("user.logout", [])
        except RuntimeError:
            pass
        api.token = None


if __name__ == "__main__":
    try:
        client = login()
        try:
            export_evidence(client)
        finally:
            logout(client)
    except (OSError, RuntimeError, ValueError, KeyError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(1)
    except KeyboardInterrupt:
        raise SystemExit(130)

#!/usr/bin/env python3
"""Configure restricted native SSH monitoring for the existing two-router lab."""

import getpass
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from datetime import datetime, timezone

try:
    from configure_zabbix_hosts import API, OWNER_TAG, configure, discover_routers
except ImportError:
    raise SystemExit(
        "Keep this file beside configure_zabbix_hosts.py in the project's scripts directory."
    )

PROJECT = Path.home() / "zabbix-noc-lab"
SOURCE_KEY = (
    Path.home() / ".local/share/network-troubleshooting-platform/collector_ed25519"
)
PRIVATE_AREA = Path.home() / ".local/share/zabbix-noc-lab"
KEY_DIR = PRIVATE_AREA / "ssh"
KEY_NAME = "collector_ed25519"
EXPECTED_NEIGHBOR = {"LAB-R1": "2.2.2.2", "LAB-R2": "1.1.1.1"}
IF_KEY = "lab.if.eth1.up"
OSPF_KEY = "lab.ospf.eth1.full"
RAW_IF_KEY = "ssh.run[noc_eth1]"
RAW_OSPF_KEY = "ssh.run[noc_ospf]"

IF_JS = r"""
var text = value.replace(/\r/g, '');
var match = /^Interface\s+eth1\s+is\s+(administratively down|up|down)(?:,\s+line protocol is\s+(up|down))?\s*$/im.exec(text);
if (!match) { throw 'Unrecognized eth1 interface evidence'; }
var state = match[1].toLowerCase();
if (state === 'up' && !match[2]) { throw 'UP interface has no line-protocol evidence'; }
return state === 'up' && match[2].toLowerCase() === 'up' ? 1 : 0;
""".strip()


def ospf_js(expected):
    return "var expected = " + json.dumps(expected) + ";\n" + r"""
var lines = value.replace(/\r/g, '').split('\n');
var header = -1;
for (var i = 0; i < lines.length; i++) {
    if (lines[i].indexOf('Neighbor ID') >= 0 && lines[i].indexOf('State') >= 0) {
        header = i;
        break;
    }
}
if (header < 0) { throw 'Unrecognized OSPF neighbor evidence'; }
var full = false;
var states = ['down', 'attempt', 'init', '2-way', 'exstart', 'exchange', 'loading', 'full'];
for (var j = header + 1; j < lines.length; j++) {
    var line = lines[j].replace(/^\s+|\s+$/g, '');
    if (!line) { continue; }
    var cols = line.split(/\s+/);
    if (cols.length < 7 || !/^\d+\.\d+\.\d+\.\d+$/.test(cols[0])) {
        throw 'Malformed OSPF neighbor row';
    }
    var state = cols[2].split('/')[0].toLowerCase();
    if (states.indexOf(state) < 0) { throw 'Unrecognized OSPF neighbor state'; }
    if (cols[0] === expected && cols[6].split(':')[0] === 'eth1' && state === 'full') {
        full = true;
    }
}
return full ? 1 : 0;
""".strip()


def run(arguments, *, timeout=30, capture=True, check=True, cwd=None):
    try:
        result = subprocess.run(
            [str(arg) for arg in arguments], cwd=cwd, timeout=timeout,
            capture_output=capture, text=True,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError(
            f"Could not run {arguments[0]}; keep the existing project files."
        ) from error
    if check and result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip() if capture else ""
        raise RuntimeError(f"{arguments[0]} failed: {detail}")
    return result


def compose(*arguments, **kwargs):
    return run(["docker", "compose", *arguments], cwd=PROJECT, **kwargs)


def save_private(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(0o600)


def parse_interface(text):
    match = re.search(
        r"^Interface\s+eth1\s+is\s+(administratively down|up|down)"
        r"(?:,\s+line protocol is\s+(up|down))?\s*$",
        text.replace("\r", ""), re.I | re.M,
    )
    if not match:
        raise RuntimeError("The eth1 interface output could not be parsed.")
    state, protocol = match.groups()
    if state.lower() == "up" and protocol is None:
        raise RuntimeError("The UP interface output is missing line-protocol evidence.")
    return int(state.lower() == "up" and protocol is not None and protocol.lower() == "up")


def parse_ospf(text, expected):
    lines = text.splitlines()
    header = next(
        (i for i, line in enumerate(lines)
         if "Neighbor ID" in line and "State" in line), None,
    )
    if header is None:
        raise RuntimeError("The OSPF neighbor table could not be identified.")
    found = False
    allowed = {"down", "attempt", "init", "2-way", "exstart", "exchange", "loading", "full"}
    for line in lines[header + 1:]:
        if not line.strip():
            continue
        cols = line.split()
        if len(cols) < 7 or re.fullmatch(r"\d+\.\d+\.\d+\.\d+", cols[0]) is None:
            raise RuntimeError("Malformed OSPF neighbor row.")
        state = cols[2].split("/", 1)[0].lower()
        if state not in allowed:
            raise RuntimeError("Unrecognized OSPF neighbor state.")
        if cols[0] == expected and cols[6].split(":", 1)[0] == "eth1" and state == "full":
            found = True
    return int(found)


def verify_ssh_and_baseline(routers):
    public_file = Path(str(SOURCE_KEY) + ".pub")
    if not SOURCE_KEY.is_file() or not public_file.is_file():
        raise RuntimeError("The existing restricted collector key pair is missing.")
    derived = run(["ssh-keygen", "-y", "-P", "", "-f", SOURCE_KEY]).stdout.split()
    published = public_file.read_text().split()
    if derived[:2] != published[:2]:
        raise RuntimeError("Collector private and public keys do not match.")
    PRIVATE_AREA.mkdir(parents=True, exist_ok=True, mode=0o700)
    if PRIVATE_AREA.is_symlink():
        raise RuntimeError("The private setup directory must not be a symlink.")
    trusted = []
    for router in routers:
        key = run([
            "docker", "exec", router["container"],
            "cat", "/etc/ssh/ssh_host_ed25519_key.pub",
        ]).stdout.split()
        if len(key) < 2 or key[0] != "ssh-ed25519":
            raise RuntimeError("Unexpected router host public key.")
        trusted.append(router["ip"] + " " + " ".join(key[:2]))
    known_hosts = PRIVATE_AREA / "known_hosts"
    save_private(known_hosts, "\n".join(trusted) + "\n")
    evidence = []
    for router in routers:
        base = [
            "ssh", "-i", SOURCE_KEY, "-o", "IdentitiesOnly=yes",
            "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
            "-o", "StrictHostKeyChecking=yes",
            "-o", "GlobalKnownHostsFile=/dev/null",
            "-o", "UserKnownHostsFile=" + str(known_hosts),
            "collector@" + router["ip"],
        ]
        interface = run([*base, "show interface eth1"], timeout=15).stdout
        ospf = run([*base, "show ip ospf neighbor"], timeout=15).stdout
        if parse_interface(interface) != 1:
            raise RuntimeError(f"{router['host']}: restore eth1 before setting a healthy baseline.")
        if parse_ospf(ospf, EXPECTED_NEIGHBOR[router["host"]]) != 1:
            raise RuntimeError(f"{router['host']}: restore its OSPF adjacency before setup.")
        denied = run([*base, "uname -a"], timeout=15, check=False)
        if denied.returncode != 126 or "not permitted" not in (denied.stdout + denied.stderr):
            raise RuntimeError("The collector command restriction needs review.")
        evidence.append({
            "host": router["host"], "management_ip": router["ip"],
            "captured_at_utc": datetime.now(timezone.utc).isoformat(),
            "interface_output": interface, "ospf_output": ospf,
            "unapproved_command_rejected": True,
        })
        print(f"PASS: {router['host']} SSH, eth1 UP, OSPF FULL, restricted commands.", flush=True)
    save_private(
        PROJECT / "runtime/ssh-preflight.json",
        json.dumps(evidence, indent=2) + "\n",
    )


def write_override(path, key_dir):
    desired = {
        "x-zabbix-noc-ssh": 1,
        "services": {
            "server": {
                "environment": {"ZBX_SSHKEYLOCATION": "/var/lib/zabbix/ssh_keys"},
                "volumes": [{
                    "type": "bind", "source": str(key_dir),
                    "target": "/var/lib/zabbix/ssh_keys", "read_only": True,
                }],
            },
        },
    }
    if path.exists():
        try:
            previous = json.loads(path.read_text())
        except (ValueError, OSError) as error:
            raise RuntimeError("An existing Compose override needs review; it was not overwritten.") from error
        if previous != desired:
            raise RuntimeError("A different Compose override exists; it was not overwritten.")
        return
    save_private(path, json.dumps(desired, indent=2) + "\n")


def mount_collector_key():
    server = compose("ps", "--quiet", "server").stdout.strip()
    if not server or "\n" in server:
        raise RuntimeError("The Zabbix server container could not be identified.")
    uid = int(run(["docker", "exec", server, "id", "-u"]).stdout.strip())
    gid = int(run(["docker", "exec", server, "id", "-g"]).stdout.strip())
    if uid == 0:
        raise RuntimeError("Expected the non-root Zabbix server account.")
    if KEY_DIR.is_symlink():
        raise RuntimeError("The SSH key directory must not be a symlink.")
    override = PROJECT / "compose.override.yaml"
    # Reject an unrelated override before making privileged file changes.
    if override.exists():
        write_override(override, KEY_DIR)
    run([
        "sudo", "install", "-d", "-m", "700", "-o", uid, "-g", gid, KEY_DIR,
    ], capture=False)
    for suffix in ("", ".pub"):
        run([
            "sudo", "install", "-m", "600", "-o", uid, "-g", gid,
            Path(str(SOURCE_KEY) + suffix), KEY_DIR / (KEY_NAME + suffix),
        ], capture=False)
    write_override(override, KEY_DIR)
    ignore = PROJECT / ".gitignore"
    contents = ignore.read_text() if ignore.exists() else ""
    missing = [
        entry for entry in ("compose.override.yaml", "__pycache__/", "*.pyc")
        if entry not in contents.splitlines()
    ]
    if missing:
        ignore.write_text(contents.rstrip("\n") + "\n" + "\n".join(missing) + "\n")
    compose("config", "--quiet")
    print("Applying the persistent read-only SSH key mount to Zabbix server...", flush=True)
    compose("up", "-d", "--no-deps", "server", capture=False, timeout=120)
    server = compose("ps", "--quiet", "server").stdout.strip()
    run([
        "docker", "exec", server, "sh", "-c",
        "test -r /var/lib/zabbix/ssh_keys/collector_ed25519 "
        "&& test -r /var/lib/zabbix/ssh_keys/collector_ed25519.pub",
    ])
    print(f"PASS: SSH key files are readable by Zabbix UID {uid}.", flush=True)


def owned(tags):
    return any(
        tag.get("tag") == OWNER_TAG["tag"] and tag.get("value") == OWNER_TAG["value"]
        for tag in tags
    )


def ensure_item(api, host_id, payload):
    found = api.call("item.get", {
        "output": ["itemid", "key_", "templateid"],
        "hostids": [host_id], "filter": {"key_": [payload["key_"]]},
        "selectTags": "extend",
    })
    data = {
        **payload, "hostid": host_id, "status": 0,
        "tags": [OWNER_TAG, {"tag": "component", "value": "network"}],
    }
    if not found:
        return api.call("item.create", data)["itemids"][0]
    if len(found) != 1 or not owned(found[0].get("tags", [])) or str(found[0].get("templateid", "0")) != "0":
        raise RuntimeError("An existing monitoring item needs ownership review.")
    data.pop("hostid")
    data["itemid"] = found[0]["itemid"]
    api.call("item.update", data)
    return data["itemid"]


def ensure_map(api, host_id, name, zero, one):
    found = api.call("valuemap.get", {
        "output": ["valuemapid"], "hostids": [host_id],
        "filter": {"name": [name]},
    })
    if found:
        return found[0]["valuemapid"]
    return api.call("valuemap.create", {
        "hostid": host_id, "name": name,
        "mappings": [
            {"type": 0, "value": "0", "newvalue": zero},
            {"type": 0, "value": "1", "newvalue": one},
        ],
    })["valuemapids"][0]


def configure_items(api, inventory):
    records = []
    for router in inventory:
        host_id = router["hostid"]
        hosts = api.call("host.get", {
            "output": ["hostid"], "hostids": [host_id],
            "selectInterfaces": ["interfaceid", "type", "main"],
        })
        interface = next(
            (item for item in hosts[0]["interfaces"]
             if str(item["type"]) == "1" and str(item["main"]) == "1"), None,
        )
        if interface is None:
            raise RuntimeError("The router management interface needs review.")
        ids = {}
        for key, command, name in (
            (RAW_IF_KEY, "show interface eth1", "eth1 - raw SSH evidence"),
            (RAW_OSPF_KEY, "show ip ospf neighbor", "OSPF - raw SSH evidence"),
        ):
            ids[key] = ensure_item(api, host_id, {
                "name": name, "key_": key, "type": 13, "value_type": 4,
                "interfaceid": interface["interfaceid"], "delay": "30s",
                "history": "1d", "timeout": "5s",
                "authtype": 1, "username": "collector",
                "publickey": KEY_NAME + ".pub", "privatekey": KEY_NAME,
                "params": command,
            })
        interface_map = ensure_map(api, host_id, "NOC interface state", "Down", "Up")
        ospf_map = ensure_map(api, host_id, "NOC OSPF state", "Not FULL", "FULL")
        for key, master, name, script, mapping in (
            (IF_KEY, RAW_IF_KEY, "eth1 operational state", IF_JS, interface_map),
            (OSPF_KEY, RAW_OSPF_KEY, "OSPF neighbor on eth1",
             ospf_js(EXPECTED_NEIGHBOR[router["host"]]), ospf_map),
        ):
            ids[key] = ensure_item(api, host_id, {
                "name": name, "key_": key, "type": 18, "value_type": 3,
                "master_itemid": ids[master], "history": "7d", "trends": "0",
                "valuemapid": mapping,
                "preprocessing": [{
                    "type": 21, "params": script, "error_handler": 0,
                }],
            })
        records.append({**router, "items": ids})
        print(f"Configured four SSH/evidence items on {router['host']}.", flush=True)
    return records


def wait_for_native_samples(api, records):
    wanted = {
        record["items"][key] for record in records for key in (IF_KEY, OSPF_KEY)
    }
    all_ids = [value for record in records for value in record["items"].values()]
    start = int(time.time()) - 5
    deadline = time.monotonic() + 240
    print("Waiting for fresh native Zabbix SSH samples (up to four minutes)...", flush=True)
    attempts = 0
    latest = []
    while time.monotonic() < deadline:
        latest = api.call("item.get", {
            "output": ["itemid", "hostid", "name", "key_", "lastvalue", "lastclock", "state", "error"],
            "itemids": all_ids,
        })
        valid = {
            item["itemid"] for item in latest
            if item["itemid"] in wanted and str(item["state"]) == "0"
            and str(item["lastvalue"]) == "1"
            and int(item["lastclock"]) >= start
            and time.time() - int(item["lastclock"]) < 90
        }
        if valid == wanted:
            return latest
        attempts += 1
        if attempts % 6 == 0:
            print(f"Fresh healthy readings: {len(valid)}/4; waiting...", flush=True)
        time.sleep(5)
    print(json.dumps(latest, indent=2), flush=True)
    raise RuntimeError(
        "Four fresh healthy readings were not confirmed. Keep the setup and send this output."
    )


def trigger_specs(host):
    iface = f"/{host}/{IF_KEY}"
    ospf = f"/{host}/{OSPF_KEY}"
    return [
        {
            "description": "NOC: collection data missing or stale",
            "expression": (
                f"nodata({iface},90s)=1 or nodata({ospf},90s)=1"
            ),
            "priority": 2, "recovery_mode": 0,
            "recovery_expression": "",
        },
        {
            "description": "NOC: eth1 data-plane interface down",
            "expression": (
                f"max({iface},#2)=0 and count({iface},#2)=2 "
                f"and nodata({iface},90s)=0"
            ),
            "priority": 4, "recovery_mode": 1,
            "recovery_expression": (
                f"min({iface},#2)=1 and count({iface},#2)=2 "
                f"and nodata({iface},90s)=0"
            ),
        },
        {
            "description": "NOC: OSPF not FULL while eth1 is up",
            "expression": (
                f"max({ospf},#2)=0 and count({ospf},#2)=2 "
                f"and min({iface},120s)=1 and count({iface},120s)>=4 "
                f"and nodata({iface},90s)=0 and nodata({ospf},90s)=0"
            ),
            "priority": 3, "recovery_mode": 1,
            "recovery_expression": (
                f"min({ospf},#2)=1 and count({ospf},#2)=2 "
                f"and nodata({ospf},90s)=0"
            ),
        },
    ]


def configure_triggers(api, records):
    result = []
    for record in records:
        previous = api.call("trigger.get", {
            "output": ["triggerid", "description", "templateid"],
            "hostids": [record["hostid"]], "selectTags": "extend",
        })
        lookup = {item["description"]: item for item in previous}
        created = []
        for index, spec in enumerate(trigger_specs(record["host"])):
            payload = {
                **spec, "status": 0, "manual_close": 0,
                "tags": [OWNER_TAG, {"tag": "scope", "value": "lab"}],
                "dependencies": [{"triggerid": item} for item in created],
            }
            old = lookup.get(spec["description"])
            if old:
                if not owned(old.get("tags", [])) or str(old.get("templateid", "0")) != "0":
                    raise RuntimeError("An existing trigger needs ownership review.")
                payload["triggerid"] = old["triggerid"]
                trigger_id = api.call("trigger.update", payload)["triggerids"][0]
            else:
                trigger_id = api.call("trigger.create", payload)["triggerids"][0]
            created.append(trigger_id)
        result.append({"host": record["host"], "triggerids": created})
    return result


def write_notes():
    path = PROJECT / "docs/SSH_MONITORING.md"
    if path.exists():
        return
    text = """# Native SSH monitoring

Zabbix uses the existing collector account and its two-command restriction.
The key pair is copied to a private location outside the Git project and
mounted read-only into Zabbix server. The original key files are not modified.
The setup's OpenSSH preflight verifies router host keys obtained from Docker.

The added Compose override is loaded automatically with the base compose.yaml.
Only the Zabbix server service is recreated to add the key mount.
PostgreSQL and the network lab are not redeployed by this script.

Raw commands, every 30 seconds:

- show interface eth1
- show ip ospf neighbor

Two dependent items parse eth1 operational state and the expected FULL OSPF
neighbor on eth1. Invalid or missing evidence raises a preprocessing error;
it is never converted into a healthy value or a confirmed network failure.

Interface failure: two consecutive down samples.
OSPF failure: two consecutive non-FULL samples after the interface-stability
gate passes: all eth1 observations in the last 120 seconds are UP, with at
least four observations. This allows convergence and collection to settle
after an interface recovery.
Recovery: two consecutive healthy samples.
Freshness: after 90 seconds without valid dependent samples, the separate
collection-data trigger reports missing/stale data.

The OSPF trigger depends on the interface and collection-data triggers.
The interface trigger depends on the collection-data trigger.
Numeric history is retained for 7 days and raw SSH text for 1 day.

This stage establishes collection and a healthy baseline. Controlled fault
tests and measured detection/restoration times are documented separately.
"""
    path.write_text(text, encoding="utf-8")


def main():
    if not (PROJECT / "compose.yaml").is_file():
        raise RuntimeError("Run the initial Zabbix setup first.")
    routers = discover_routers()
    verify_ssh_and_baseline(routers)
    mount_collector_key()
    api = API()
    version = api.call("apiinfo.version", {})
    if not isinstance(version, str) or not version.startswith("7.0."):
        raise RuntimeError("This helper targets Zabbix 7.0.")
    password = getpass.getpass("Zabbix Admin password (input hidden): ")
    if not password:
        raise RuntimeError("A password is required.")
    try:
        api.token = api.call("user.login", {"username": "Admin", "password": password})
    finally:
        password = None
    try:
        inventory = configure(api, routers)
        records = configure_items(api, inventory)
        # Request a cache refresh; the regular refresh remains a fallback.
        compose(
            "exec", "-T", "server", "zabbix_server", "-R", "config_cache_reload",
            check=False,
        )
        samples = wait_for_native_samples(api, records)
        triggers = configure_triggers(api, records)
        save_private(PROJECT / "runtime/ssh-baseline.json", json.dumps({
            "verified_at_utc": datetime.now(timezone.utc).isoformat(),
            "zabbix_version": version, "routers": records,
            "samples": samples, "triggers": triggers,
            "fault_tests": "Not performed by this setup.",
        }, indent=2) + "\n")
        write_notes()
        for record in records:
            print(f"PASS: {record['host']} native SSH: eth1=Up, OSPF=FULL.", flush=True)
        print("Six project triggers are configured. No faults were injected.", flush=True)
        print("Review the new rows in Monitoring -> Latest data.", flush=True)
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
    except (RuntimeError, ValueError, KeyError, StopIteration) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(1)
    except KeyboardInterrupt:
        print("\nStopped. Existing files, hosts and database are retained.", file=sys.stderr)
        raise SystemExit(130)

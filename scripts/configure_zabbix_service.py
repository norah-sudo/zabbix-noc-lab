#!/usr/bin/env python3
"""Prepare a small, owned HTTP listener for the S03 NOC drill.

Default: export prior evidence, start service, configure monitoring, verify it.
--stop / --start: manage only this script's recorded service process.
No additional image, VM, package or monitoring agent is installed.
"""

import argparse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid

from configure_zabbix_hosts import OWNER_TAG, docker_json
from configure_zabbix_ssh import run, save_private, owned, ensure_map
from export_zabbix_evidence import export_evidence, login, logout
from fix_zabbix_ospf_recovery import recovered_network

PROJECT = Path.home() / "zabbix-noc-lab"
SELF = Path(__file__).resolve()
STATE = PROJECT / "runtime/http-service.json"
PORT = 18080
HOST = "LAB-SERVICE"
PING = "icmpping"
HTTP = "net.tcp.service[http,,18080]"
STALE_DESC = "NOC: service monitoring data missing or stale"
HOST_DESC = "NOC: service host unreachable"
HTTP_DESC = "NOC: HTTP listener down while host is reachable"


def now():
    return datetime.now(timezone.utc).isoformat()


def serve(address, port, token):
    ipaddress.IPv4Address(address)
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = b"1\n" if self.path == "/health" else b"NOC lab HTTP service\n"
            self.send_response(200 if self.path in ("/", "/health") else 404)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-NOC-Instance", token)
            self.end_headers()
            self.wfile.write(body)
        def log_message(self, *_):
            pass
    class Server(ThreadingHTTPServer):
        allow_reuse_address = True
        allow_reuse_port = False
    with Server((address, port), Handler) as server:
        server.serve_forever(poll_interval=0.2)


def target():
    env = (PROJECT / ".env").read_text().splitlines()
    network = next((line.split("=", 1)[1].strip() for line in env if line.startswith("CLAB_NETWORK=")), "")
    if not network:
        raise RuntimeError("CLAB_NETWORK is missing from the prepared project.")
    networks = docker_json(["network", "inspect", network])
    if len(networks) != 1 or networks[0].get("Driver") != "bridge":
        raise RuntimeError("Expected the existing Containerlab bridge network.")
    gateways = [entry.get("Gateway", "") for entry in networks[0]["IPAM"]["Config"]]
    addresses = [value for value in gateways if value and ipaddress.ip_address(value).version == 4]
    if len(addresses) != 1:
        raise RuntimeError("Expected one IPv4 gateway on the Containerlab bridge.")
    return addresses[0]


def process_info(pid):
    try:
        root = Path(f"/proc/{pid}")
        fields = (root / "stat").read_text().rsplit(")", 1)[1].split()
        return {"state": fields[0], "start_ticks": fields[19],
                "uid": root.stat().st_uid,
                "command": (root / "cmdline").read_bytes().rstrip(b"\0").decode().split("\0")}
    except (FileNotFoundError, ProcessLookupError):
        return None


def status(state):
    if state["boot_id"] != Path("/proc/sys/kernel/random/boot_id").read_text().strip():
        return "gone"
    info = process_info(int(state["pid"]))
    if info is None or info["state"] in ("Z", "X"):
        return "gone"
    if info["uid"] != os.getuid() or info["command"] != state["command"] or info["start_ticks"] != state["start_ticks"]:
        return "foreign"
    return "running"


def load_state():
    if not STATE.exists():
        return None
    data = json.loads(STATE.read_text())
    required = {"pid", "boot_id", "command", "start_ticks", "address", "port", "token"}
    if not required.issubset(data) or not isinstance(data["pid"], int) or data["pid"] <= 1:
        raise RuntimeError("The managed service state needs review.")
    return data


def healthy(state):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        url = f"http://{state['address']}:{state['port']}/health"
        with opener.open(url, timeout=2) as response:
            return response.status == 200 and response.headers.get("X-NOC-Instance") == state["token"] and response.read(32) == b"1\n"
    except (OSError, urllib.error.URLError):
        return False


def stop_service():
    state = load_state()
    if state is None:
        raise RuntimeError("No managed service process has been recorded.")
    condition = status(state)
    if condition == "foreign":
        raise RuntimeError("The recorded PID no longer matches this service; no signal was sent.")
    if condition == "gone":
        print("Managed HTTP service is already stopped.", flush=True)
        return state
    before = now()
    os.kill(state["pid"], signal.SIGTERM)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and status(state) != "gone":
        time.sleep(0.1)
    if status(state) != "gone":
        raise RuntimeError("The service did not stop within five seconds.")
    state.update(stopped_before_utc=before, stopped_after_utc=now())
    save_private(STATE, json.dumps(state, indent=2) + "\n")
    print("PASS: only the managed HTTP listener was stopped.", flush=True)
    return state


def start_service(address):
    previous = load_state()
    if previous:
        condition = status(previous)
        if condition == "foreign":
            raise RuntimeError("The stored PID belongs to a different process; review it first.")
        if condition == "running":
            if previous["address"] != address or previous["port"] != PORT or not healthy(previous):
                raise RuntimeError("The recorded running listener needs review.")
            print("PASS: the managed HTTP listener is already healthy.", flush=True)
            return previous
    with socket.socket() as probe:
        probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        probe.bind((address, PORT))
    STATE.parent.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex
    command = [sys.executable, str(SELF), "--serve", address, str(PORT), token]
    before = now()
    log_path = STATE.parent / "http-service.log"
    with log_path.open("a", encoding="utf-8") as log:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log,
                                   stderr=subprocess.STDOUT, start_new_session=True)
    log_path.chmod(0o600)
    info = process_info(process.pid)
    if info is None:
        raise RuntimeError("The listener process exited; review runtime/http-service.log.")
    state = {"pid": process.pid, "boot_id": Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
             "command": command, "start_ticks": info["start_ticks"], "address": address,
             "port": PORT, "token": token, "started_before_utc": before}
    save_private(STATE, json.dumps(state, indent=2) + "\n")
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("The listener exited; review runtime/http-service.log.")
        if healthy(state):
            state["started_after_utc"] = now()
            save_private(STATE, json.dumps(state, indent=2) + "\n")
            print(f"PASS: managed HTTP service healthy at {address}:{PORT}.", flush=True)
            return state
        time.sleep(0.2)
    stop_service()
    raise RuntimeError("The managed listener did not become healthy.")


def service_host(api, address):
    groups = api.call("hostgroup.get", {"output": ["groupid"], "filter": {"name": ["Network Lab"]}})
    if len(groups) != 1:
        raise RuntimeError("The existing Network Lab host group is required.")
    hosts = api.call("host.get", {
        "output": ["hostid", "status"], "filter": {"host": [HOST]},
        "selectTags": "extend", "selectInterfaces": "extend",
    })
    if not hosts:
        hostid = api.call("host.create", {
            "host": HOST, "name": "WSL - NOC HTTP Service", "status": 0,
            "groups": [{"groupid": groups[0]["groupid"]}],
            "interfaces": [{"type": 1, "main": 1, "useip": 1, "ip": address, "dns": "", "port": "10050"}],
            "tags": [OWNER_TAG, {"tag": "role", "value": "lab-service"}],
            "description": "Small HTTP listener on the WSL Containerlab bridge gateway. Native ICMP and TCP service checks; no Zabbix agent is used.",
        })["hostids"][0]
        hosts = api.call("host.get", {"output": ["hostid", "status"], "hostids": [hostid], "selectTags": "extend", "selectInterfaces": "extend"})
    if len(hosts) != 1 or not owned(hosts[0].get("tags", [])):
        raise RuntimeError("A matching service host is not owned by this project.")
    host = hosts[0]
    interfaces = [value for value in host.get("interfaces", []) if str(value["type"]) == "1" and str(value["main"]) == "1"]
    if len(interfaces) != 1:
        raise RuntimeError("The service host interface needs review.")
    interface = interfaces[0]
    if interface["ip"] != address or str(interface["useip"]) != "1":
        api.call("hostinterface.update", {"interfaceid": interface["interfaceid"], "ip": address, "dns": "", "useip": 1})
    if str(host["status"]) != "0":
        api.call("host.update", {"hostid": host["hostid"], "status": 0})
    return host["hostid"], interface["interfaceid"]


def configure_items(api, hostid, interfaceid):
    mapping = ensure_map(api, hostid, "NOC service state", "Down", "Up")
    records = []
    for key, name in ((PING, "ICMP reachability"), (HTTP, "HTTP listener on TCP/18080")):
        found = api.call("item.get", {"output": ["itemid", "templateid"], "hostids": [hostid], "filter": {"key_": [key]}, "selectTags": "extend"})
        payload = {"name": name, "key_": key, "type": 3, "value_type": 3,
                   "interfaceid": interfaceid, "delay": "30s", "history": "7d", "trends": "0",
                   "valuemapid": mapping, "status": 0,
                   "tags": [OWNER_TAG, {"tag": "component", "value": "service"}]}
        if found:
            if len(found) != 1 or not owned(found[0].get("tags", [])) or str(found[0].get("templateid", "0")) != "0":
                raise RuntimeError("An existing service item needs ownership review.")
            api.call("item.update", {**payload, "itemid": found[0]["itemid"]})
            itemid = found[0]["itemid"]
        else:
            itemid = api.call("item.create", {**payload, "hostid": hostid})["itemids"][0]
        records.append({"key": key, "itemid": itemid})
    return records


def trigger_specs():
    ping, http = f"/{HOST}/{PING}", f"/{HOST}/{HTTP}"
    fresh = f"nodata({ping},90s)=0 and nodata({http},90s)=0"
    return [
        {"description": STALE_DESC, "expression": f"nodata({ping},90s)=1 or nodata({http},90s)=1", "priority": 2, "recovery_mode": 0, "recovery_expression": ""},
        {"description": HOST_DESC, "expression": f"max({ping},#2)=0 and count({ping},#2)=2 and nodata({ping},90s)=0", "priority": 4, "recovery_mode": 1,
         "recovery_expression": f"min({ping},#2)=1 and count({ping},#2)=2 and nodata({ping},90s)=0"},
        {"description": HTTP_DESC, "expression": f"max({http},#2)=0 and count({http},#2)=2 and min({ping},#2)=1 and count({ping},#2)=2 and {fresh}", "priority": 3, "recovery_mode": 1,
         "recovery_expression": f"min({http},#2)=1 and count({http},#2)=2 and nodata({http},90s)=0"},
    ]


def configure_triggers(api, hostid):
    found = api.call("trigger.get", {"output": ["triggerid", "description", "templateid"], "hostids": [hostid], "selectTags": "extend"})
    ids = []
    for spec in trigger_specs():
        matches = [value for value in found if value["description"] == spec["description"]]
        data = {**spec, "status": 0, "manual_close": 0,
                "tags": [OWNER_TAG, {"tag": "component", "value": "service"}],
                "dependencies": [{"triggerid": value} for value in ids]}
        if matches:
            if len(matches) != 1 or not owned(matches[0].get("tags", [])) or str(matches[0].get("templateid", "0")) != "0":
                raise RuntimeError("An existing service trigger needs ownership review.")
            triggerid = matches[0]["triggerid"]
            api.call("trigger.update", {**data, "triggerid": triggerid})
        else:
            triggerid = api.call("trigger.create", data)["triggerids"][0]
        ids.append(triggerid)
    return ids


def wait_for_samples(api, records, since):
    ids = [record["itemid"] for record in records]
    deadline = time.monotonic() + 180
    print("Waiting for fresh native ICMP and HTTP listener readings (up to three minutes)...", flush=True)
    latest = []
    while time.monotonic() < deadline:
        latest = api.call("item.get", {"output": ["itemid", "name", "key_", "lastvalue", "lastclock", "state", "error"], "itemids": ids})
        if len(latest) == 2 and all(str(value["state"]) == "0" and str(value["lastvalue"]) == "1" and int(value["lastclock"]) >= since and time.time() - int(value["lastclock"]) < 90 for value in latest):
            return latest
        time.sleep(5)
    save_private(PROJECT / "runtime/service-sample-review.json", json.dumps(latest, indent=2) + "\n")
    raise RuntimeError("Fresh healthy readings were not confirmed. Keep the service running and send the output.")


def setup():
    if not (PROJECT / "compose.yaml").is_file():
        raise RuntimeError("The prepared Zabbix project is required.")
    network_evidence = recovered_network()
    api = login()
    try:
        archive = export_evidence(api)
        address = target()
        start_service(address)
        state = run(["docker", "compose", "ps", "--quiet", "server"], cwd=PROJECT).stdout.strip()
        if not state or "\n" in state:
            raise RuntimeError("The Zabbix server container is not running.")
        run(["docker", "exec", state, "/usr/sbin/fping", "-c", "2", "-t", "1000", address])
        hostid, interfaceid = service_host(api, address)
        records = configure_items(api, hostid, interfaceid)
        baseline = wait_for_samples(api, records, int(time.time()) - 1)
        triggers = configure_triggers(api, hostid)
        save_private(PROJECT / "runtime/service-baseline.json", json.dumps({
            "verified_at_utc": now(), "address": address, "port": PORT,
            "hostid": hostid, "items": baseline, "triggerids": triggers,
            "prior_evidence_archive": str(archive), "router_recovery": network_evidence,
        }, indent=2) + "\n")
        docs = PROJECT / "docs"
        docs.mkdir(exist_ok=True)
        save_private(docs / "SERVICE_MONITORING.md", """# S03 service monitoring

A small managed Python HTTP listener binds only to the IPv4 gateway of the
existing Containerlab bridge. It serves fixed in-memory text, not files.
Start/stop commands validate the recorded PID, boot ID, start time, user and
command line before signaling the process. It runs on demand in the WSL lab.

Two native Zabbix simple checks poll every 30 seconds: ICMP reachability and
net.tcp.service[http,,18080]. The latter verifies a TCP listener; it does not
prove application content, authentication or a successful user transaction.
Setup separately confirms the managed /health endpoint and fresh server-side
monitoring readings. This stage does not inject a fault.

Three triggers distinguish stale collection, an unreachable host, and a
stopped HTTP listener while the host still answers ICMP. Two consecutive bad
samples are needed; recovery requires two consecutive healthy samples.

python3 scripts/configure_zabbix_service.py --stop
python3 scripts/configure_zabbix_service.py --start

Fault/repair command windows and actual event timestamps must be recorded
for the drill before reporting measured detection or recovery results.
""")
        print("PASS: LAB-SERVICE native readings: ICMP=Up and HTTP listener=Up.", flush=True)
        print("PASS: three service triggers configured. No service fault was injected.", flush=True)
        print("Review Monitoring -> Latest data -> Network Lab -> WSL - NOC HTTP Service.", flush=True)
    finally:
        logout(api)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--start", action="store_true")
    group.add_argument("--stop", action="store_true")
    group.add_argument("--serve", nargs=3, metavar=("BIND", "PORT", "TOKEN"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.serve:
        serve(args.serve[0], int(args.serve[1]), args.serve[2])
    elif args.stop:
        stop_service()
    elif args.start:
        start_service(target())
    else:
        setup()


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, KeyError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(1)
    except KeyboardInterrupt:
        print("\nStopped. Existing evidence and configuration are retained.", file=sys.stderr)
        raise SystemExit(130)

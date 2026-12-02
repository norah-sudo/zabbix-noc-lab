#!/usr/bin/env python3
"""Add the lab routers to local Zabbix 7.0 using its built-in ICMP template.

The password is entered locally and is neither saved nor printed.
This stage checks management reachability; interface and OSPF checks follow.
"""

import getpass
import ipaddress
import json
from pathlib import Path
import subprocess
import sys
from datetime import datetime, timezone
import urllib.error
import urllib.request

PROJECT = Path.home() / "zabbix-noc-lab"
API_URL = "http://127.0.0.1:8088/api_jsonrpc.php"
OWNER_TAG = {"tag": "project", "value": "zabbix-noc-lab"}


class API:
    def __init__(self):
        self.token = None
        self.request_id = 0
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({})
        )

    def call(self, method, params):
        self.request_id += 1
        body = {
            "jsonrpc": "2.0", "method": method,
            "params": params, "id": self.request_id,
        }
        if self.token is not None:
            body["auth"] = self.token
        request = urllib.request.Request(
            API_URL, data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with self.opener.open(request, timeout=15) as response:
                result = json.load(response)
        except (OSError, ValueError) as error:
            raise RuntimeError(
                f"{method}: API response unavailable. Keep existing data; "
                "rerunning this tool checks for existing hosts."
            ) from error
        if "error" in result:
            if method == "user.login":
                raise RuntimeError(
                    "Login failed. Check the Admin password in the browser."
                )
            detail = result["error"]
            raise RuntimeError(
                f"{method}: {detail.get('message', 'API error')} "
                f"{detail.get('data', '')}"
            )
        if "result" not in result:
            raise RuntimeError(f"{method}: unexpected API response.")
        return result["result"]


def docker_json(arguments):
    try:
        result = subprocess.run(
            ["docker", *arguments], check=True, capture_output=True, text=True
        )
        return json.loads(result.stdout)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        raise RuntimeError(
            "Could not inspect the lab containers. Keep Containerlab and Docker running."
        ) from error


def discover_routers():
    try:
        network = next(
            line.partition("=")[2].strip()
            for line in (PROJECT / ".env").read_text().splitlines()
            if line.startswith("CLAB_NETWORK=")
        )
    except (OSError, StopIteration) as error:
        raise RuntimeError("The prepared project .env could not be read.") from error
    nodes = docker_json(
        ["inspect", "clab-ospftest-r1", "clab-ospftest-r2"]
    )
    routers = []
    for node in nodes:
        if not node["State"]["Running"]:
            raise RuntimeError("Both routers must be running before configuration.")
        name = node["Name"].lstrip("/")
        if name not in ("clab-ospftest-r1", "clab-ospftest-r2"):
            raise RuntimeError("Unexpected container identity.")
        address = node["NetworkSettings"]["Networks"].get(network, {}).get("IPAddress")
        if not address:
            raise RuntimeError(f"{name} has no address on the Zabbix lab network.")
        ipaddress.IPv4Address(address)
        router = name.rsplit("-", 1)[1].upper()
        routers.append({
            "host": f"LAB-{router}", "name": f"{router} - FRRouting",
            "container": name, "ip": address,
        })
    if {router["host"] for router in routers} != {"LAB-R1", "LAB-R2"}:
        raise RuntimeError("Expected two distinct router containers.")
    return sorted(routers, key=lambda item: item["host"])


def verify_ping_path(routers):
    try:
        server_id = subprocess.check_output(
            ["docker", "compose", "ps", "--quiet", "server"],
            cwd=PROJECT, text=True,
        ).strip()
        if not server_id or "\n" in server_id:
            raise RuntimeError("The Zabbix server container is not running.")
        result = subprocess.run(
            ["docker", "exec", server_id, "/usr/sbin/fping",
             "-c", "2", "-t", "1000", *[item["ip"] for item in routers]],
            text=True, capture_output=True, timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise RuntimeError("Could not run the ping preflight from Zabbix.") from error
    if result.returncode != 0:
        raise RuntimeError(
            "The Zabbix server could not ping both routers. No API changes "
            "have been made. Diagnostic output:\n" + result.stdout + result.stderr
        )
    print("PASS: Zabbix server can ping both management addresses.", flush=True)


def ensure_host(api, router, group_id, template_id):
    existing = api.call("host.get", {
        "output": ["hostid", "host", "status"],
        "filter": {"host": [router["host"]]},
        "selectTags": "extend",
        "selectInterfaces": ["interfaceid", "type", "main", "ip", "useip"],
        "selectParentTemplates": ["templateid"],
    })
    if not existing:
        result = api.call("host.create", {
            "host": router["host"], "name": router["name"], "status": 0,
            "description": (
                "Containerlab router management reachability. The interface "
                "address supports ICMP simple checks; no agent is installed "
                "by this tool. Interface and OSPF monitoring are separate stages."
            ),
            "interfaces": [{
                "type": 1, "main": 1, "useip": 1,
                "ip": router["ip"], "dns": "", "port": "10050",
            }],
            "groups": [{"groupid": group_id}],
            "templates": [{"templateid": template_id}],
            "tags": [OWNER_TAG, {"tag": "role", "value": "router"}],
        })
        print(f"Created {router['host']} -> {router['ip']}", flush=True)
        return result["hostids"][0]
    if len(existing) != 1:
        raise RuntimeError("More than one host matched the requested identity.")
    host = existing[0]
    if not any(
        item.get("tag") == OWNER_TAG["tag"]
        and item.get("value") == OWNER_TAG["value"]
        for item in host.get("tags", [])
    ):
        raise RuntimeError(
            f"{router['host']} already exists without this project's tag. "
            "It has been left unchanged."
        )
    host_id = host["hostid"]
    interface = next(
        (item for item in host.get("interfaces", [])
         if str(item["type"]) == "1" and str(item["main"]) == "1"),
        None,
    )
    if interface is None:
        raise RuntimeError("The existing host needs its interface reviewed.")
    if interface["ip"] != router["ip"] or str(interface["useip"]) != "1":
        api.call("hostinterface.update", {
            "interfaceid": interface["interfaceid"],
            "ip": router["ip"], "useip": 1, "dns": "",
        })
        print(f"Updated {router['host']} management address -> {router['ip']}", flush=True)
    parents = {
        item["templateid"] for item in host.get("parentTemplates", [])
    }
    update = {"hostid": host_id}
    if template_id not in parents:
        update["templates"] = [
            {"templateid": item} for item in sorted(parents | {template_id})
        ]
    if str(host["status"]) != "0":
        update["status"] = 0
    if len(update) > 1:
        api.call("host.update", update)
    print(f"Configured {router['host']} -> {router['ip']}", flush=True)
    return host_id


def configure(api, routers):
    templates = api.call("template.get", {
        "output": ["templateid", "host"],
        "filter": {"host": ["ICMP Ping"]},
    })
    if len(templates) != 1:
        raise RuntimeError("The built-in ICMP Ping template needs review.")
    template_id = templates[0]["templateid"]
    groups = api.call("hostgroup.get", {
        "output": ["groupid"], "filter": {"name": ["Network Lab"]},
    })
    group_id = groups[0]["groupid"] if groups else api.call(
        "hostgroup.create", {"name": "Network Lab"}
    )["groupids"][0]
    return [
        {**router, "hostid": ensure_host(api, router, group_id, template_id)}
        for router in routers
    ]


def align_default_self_monitoring(api):
    """Keep internal server health and remove the uninstalled-agent template."""
    hosts = api.call("host.get", {
        "output": ["hostid", "host"],
        "filter": {"host": ["Zabbix server"]},
        "selectParentTemplates": ["templateid", "host", "name"],
    })
    if len(hosts) != 1:
        print("Default self-monitoring host left unchanged for review.", flush=True)
        return
    host = hosts[0]
    templates = host.get("parentTemplates", [])
    health = [
        item for item in templates
        if item.get("host") == "Zabbix server health"
    ]
    linux_agent = [
        item for item in templates
        if item.get("host") == "Linux by Zabbix agent"
    ]
    if not linux_agent:
        print("Default host: no Linux agent template needs unlinking.", flush=True)
        return
    if len(health) != 1 or len(linux_agent) != 1:
        print(
            "Default templates need review; no self-monitoring configuration "
            "was changed.", flush=True,
        )
        return
    runtime = PROJECT / "runtime"
    runtime.mkdir(exist_ok=True)
    backup = runtime / "zabbix-server-before-agent-template.yaml"
    if not backup.exists():
        exported = api.call("configuration.export", {
            "options": {"hosts": [host["hostid"]]}, "format": "yaml",
        })
        backup.write_text(exported, encoding="utf-8")
        backup.chmod(0o600)
    api.call("host.update", {
        "hostid": host["hostid"],
        "templates_clear": [{"templateid": linux_agent[0]["templateid"]}],
    })
    verify = api.call("host.get", {
        "output": ["hostid"], "hostids": [host["hostid"]],
        "selectParentTemplates": ["templateid", "host"],
    })
    if len(verify) != 1:
        raise RuntimeError("Self-monitoring host could not be verified.")
    remaining = {
        item["templateid"] for item in verify[0].get("parentTemplates", [])
    }
    if health[0]["templateid"] not in remaining:
        raise RuntimeError("The server health template needs immediate review.")
    if linux_agent[0]["templateid"] in remaining:
        raise RuntimeError("The unused Linux agent template is still linked.")
    print(
        "Self-monitoring aligned: Zabbix server health retained; unused "
        "Linux by Zabbix agent template unlinked and cleared.",
        flush=True,
    )


def main():
    if not (PROJECT / "compose.yaml").is_file():
        raise RuntimeError(f"Project setup is missing: {PROJECT}")
    routers = discover_routers()
    verify_ping_path(routers)
    api = API()
    version = api.call("apiinfo.version", {})
    if not isinstance(version, str) or not version.startswith("7.0."):
        raise RuntimeError("This helper targets the installed Zabbix 7.0 series.")
    password = getpass.getpass("Zabbix Admin password (input hidden): ")
    if not password:
        raise RuntimeError("A password is required.")
    try:
        api.token = api.call("user.login", {
            "username": "Admin", "password": password,
        })
    finally:
        password = None
    try:
        inventory = configure(api, routers)
        align_default_self_monitoring(api)
        runtime = PROJECT / "runtime"
        runtime.mkdir(exist_ok=True)
        snapshot = {
            "configured_at_utc": datetime.now(timezone.utc).isoformat(),
            "zabbix_version": version, "template": "ICMP Ping",
            "hosts": inventory,
            "measurement_status": "Awaiting first Zabbix polling results.",
        }
        target = runtime / "icmp-hosts.json"
        target.write_text(json.dumps(snapshot, indent=2) + "\n")
        target.chmod(0o600)
        print("\nRouter hosts configured with the ICMP Ping template.", flush=True)
        print(
            "Open Monitoring -> Latest data; select LAB-R1 and LAB-R2. "
            "Wait for the first collected values.",
            flush=True,
        )
        print("ICMP ping = 1 means management reachability.", flush=True)
    finally:
        if api.token is not None:
            try:
                api.call("user.logout", [])
            except RuntimeError:
                pass
            api.token = None
    print("\nCurrent memory:", flush=True)
    subprocess.run(["free", "-h"], check=False)
    print("\nContainer memory usage:", flush=True)
    subprocess.run([
        "docker", "stats", "--no-stream", "--format",
        "table {{.Name}}\t{{.MemUsage}}",
    ], check=False)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, ValueError, KeyError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        raise SystemExit(1)
    except KeyboardInterrupt:
        print("\nStopped. Existing hosts and data are retained.", file=sys.stderr)
        raise SystemExit(130)

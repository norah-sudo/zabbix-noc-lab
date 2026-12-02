#!/usr/bin/env bash
# Prepare and start the first stage of Norah's independent Zabbix NOC lab.
# This script does not redeploy, stop, or reconfigure the networking lab.
set -Eeuo pipefail
umask 077

project_dir="$HOME/zabbix-noc-lab"
prepare_only=0
while (( $# )); do
    case "$1" in
        --prepare-only) prepare_only=1; shift ;;
        --directory)
            if (( $# < 2 )); then
                printf '%s\n' 'ERROR: --directory requires an absolute path.' >&2
                exit 2
            fi
            project_dir="$2"
            shift 2
            ;;
        *)
            printf '%s\n' 'Usage: bash setup_zabbix_noc.sh [--prepare-only] [--directory /absolute/new/directory]' >&2
            exit 2
            ;;
    esac
done

case "$project_dir" in
    /*) ;;
    *) printf '%s\n' 'ERROR: The project directory must be absolute.' >&2; exit 2 ;;
esac
if [[ -e "$project_dir" || -L "$project_dir" ]]; then
    printf 'ERROR: %s already exists; nothing has been overwritten.\n' "$project_dir" >&2
    printf '%s\n' 'To resume a previous setup, enter that directory and run: docker compose up -d' >&2
    exit 1
fi
for dependency in docker python3; do
    if ! command -v "$dependency" >/dev/null 2>&1; then
        printf 'ERROR: Required command is missing: %s\n' "$dependency" >&2
        exit 1
    fi
done
docker info >/dev/null
docker compose version
if [[ -n "$(docker ps -aq --filter label=com.docker.compose.project=zabbix-noc)" ]]; then
    printf '%s\n' 'ERROR: A zabbix-noc Docker project already exists; nothing has been changed.' >&2
    exit 1
fi
if docker volume inspect zabbix-noc_database >/dev/null 2>&1; then
    printf '%s\n' 'ERROR: An existing Zabbix database volume was found; keep it for review.' >&2
    exit 1
fi

# Discover the routers' common management network; do not assume an address.
clab_network="$(
    docker inspect clab-ospftest-r1 clab-ospftest-r2 |
    python3 -c '
import json, re, sys
nodes = json.load(sys.stdin)
if len(nodes) != 2 or any(not node["State"]["Running"] for node in nodes):
    sys.exit("ERROR: Both lab routers must be running.")
common = set(nodes[0]["NetworkSettings"]["Networks"]).intersection(
    nodes[1]["NetworkSettings"]["Networks"]
)
if len(common) != 1:
    sys.exit("ERROR: Could not identify one common router management network.")
name = next(iter(common))
if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name):
    sys.exit("ERROR: Unexpected network name; manual inspection is needed.")
print(name)
'
)"

if (( ! prepare_only )); then
    python3 -c '
import socket
for port in (8088, 10051):
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            raise SystemExit(f"ERROR: Local port {port} is already in use.")
'
fi

mkdir -- "$project_dir"
trap 'printf "\nSetup stopped. Keep the generated files; send the error above for review.\n" >&2' ERR
cd -- "$project_dir"
mkdir docs runtime
printf '%s\n' 'zabbix-noc-bootstrap-v1' > .bootstrap-id
python3 - "$clab_network" <<'PY'
from pathlib import Path
import secrets
import sys

Path(".env").write_text(
    "DB_PASSWORD=" + secrets.token_hex(24) + "\n"
    "CLAB_NETWORK=" + sys.argv[1] + "\n",
    encoding="utf-8",
)
Path(".env").chmod(0o600)
PY

cat > compose.yaml <<'YAML'
name: zabbix-noc

services:
  postgres:
    image: postgres:16-alpine
    restart: "no"
    mem_limit: 512m
    command: ["postgres", "-c", "shared_buffers=64MB"]
    environment:
      POSTGRES_DB: zabbix
      POSTGRES_USER: zabbix
      POSTGRES_PASSWORD: $DB_PASSWORD
    volumes:
      - database:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U zabbix -d zabbix"]
      interval: 5s
      timeout: 3s
      retries: 30
      start_period: 10s
    networks: [backend]

  server:
    image: zabbix/zabbix-server-pgsql:alpine-7.0-latest
    init: true
    restart: "no"
    mem_limit: 512m
    depends_on:
      postgres:
        condition: service_healthy
    environment:
      DB_SERVER_HOST: postgres
      POSTGRES_DB: zabbix
      POSTGRES_USER: zabbix
      POSTGRES_PASSWORD: $DB_PASSWORD
      ZBX_STARTPOLLERS: "2"
      ZBX_STARTPINGERS: "1"
      ZBX_STARTTRAPPERS: "1"
      ZBX_STARTHTTPPOLLERS: "1"
      ZBX_STARTDISCOVERERS: "0"
      ZBX_STARTDBSYNCERS: "1"
      ZBX_CACHESIZE: "16M"
    ports:
      - "127.0.0.1:10051:10051"
    networks: [backend, lab]

  web:
    image: zabbix/zabbix-web-nginx-pgsql:alpine-7.0-latest
    restart: "no"
    mem_limit: 512m
    depends_on:
      postgres:
        condition: service_healthy
      server:
        condition: service_started
    environment:
      ZBX_SERVER_HOST: server
      ZBX_SERVER_NAME: Norah NOC Lab
      DB_SERVER_HOST: postgres
      POSTGRES_DB: zabbix
      POSTGRES_USER: zabbix
      POSTGRES_PASSWORD: $DB_PASSWORD
      PHP_TZ: Asia/Riyadh
    ports:
      - "127.0.0.1:8088:8080"
    networks: [backend]

volumes:
  database:

networks:
  backend:
  lab:
    external: true
    name: $CLAB_NETWORK
YAML

cat > .gitignore <<'TEXT'
.env
.env.*
!.env.example
.bootstrap-id
runtime/
evidence/raw/
*.key
*.pem
TEXT

cat > .env.example <<'TEXT'
# Copy to .env only when setting up a new database.
# Keep the real .env private; the bootstrap creates it automatically.
DB_PASSWORD=replace_with_a_random_password
CLAB_NETWORK=replace_with_the_existing_router_management_network
TEXT

cat > README.md <<'TEXT'
# Zabbix NOC Lab

Status: installation scaffold. Monitoring scenarios and measured results are pending.
This is a separate extension of Network Troubleshooting Intelligence Platform:
https://github.com/norah-sudo/network-troubleshooting-intelligence-platform

## First stage

Three containers run Zabbix Server 7.0, PostgreSQL 16, and the Nginx web frontend.
Each container has an initial 512 MiB memory ceiling. These are trial settings,
not measured usage or a guarantee of suitable performance.

Only the Zabbix server joins the existing Containerlab management network.
The frontend and database use the new project's backend network.
The two published ports bind to loopback.
The existing network topology and router settings are not changed by this setup.

The database uses a named Docker volume. Containers start on request.

    docker compose up -d
    docker compose ps
    docker compose stop

The normal stop command retains the database. Removing its volume deletes
the saved Zabbix configuration and history.

## First login

Open http://localhost:8088 on the Windows laptop.
For a new database, the initial login is Admin / zabbix.
Change that initial password after signing in. Keep the chosen password private.
The generated .env contains the database password and is excluded from Git.

## Planned version 1 scope

1. Detect a router data-plane interface failure and its recovery.
2. Detect a missing OSPF adjacency while the interface remains up.
3. Detect a stopped service while its host remains reachable.

For each scenario: record fault, alert, acknowledgement, service restoration,
and alert recovery times; document investigation, priority, escalation criteria,
and a short handover. Planned cases are not completed test results.

## Validation before monitoring

Confirm that the frontend and server are ready and review actual memory usage.
Monitoring hosts, collection methods, triggers, and dashboards are configured
in the next stage. A successful installation is not a completed NOC project.

The Zabbix image tags stay within 7.0 but track its updates. The setup records
the actual image IDs and digests in runtime/images.json after deployment.

## References

https://www.zabbix.com/documentation/7.0/en/manual/installation/containers
https://www.zabbix.com/documentation/7.0/en/manual/quickstart/basic_config/login
TEXT

cat > docs/INCIDENT_TEMPLATE.md <<'TEXT'
# Lab incident record

- Case ID:
- Device or service:
- Expected healthy state:
- Fault introduced:
- Fault time (UTC):
- First alert time (UTC):
- Acknowledgement time (UTC):
- Service restoration time (UTC):
- Alert recovery time (UTC):
- Evidence references:
- Observed impact:
- Assigned priority and reason:
- Diagnostic steps and findings:
- Escalation condition and information to include:
- Fix and independent recovery verification:
- Handover:
- Measurement limits:

Calculate detection time from the recorded fault and alert timestamps.
Keep service restoration time separate from Zabbix alert recovery time.
State the configured polling interval and the clock/timestamp limitations.
TEXT

docker compose config --quiet
printf '\nProject prepared: %s\n' "$project_dir"
if (( prepare_only )); then
    printf '%s\n' 'Preparation only: no images were downloaded and no containers were started.'
    exit 0
fi

printf '%s\n' 'Downloading the three official images...'
docker compose pull
docker compose up -d

printf '%s\n' 'Waiting up to five minutes for the frontend API...'
if ! python3 <<'PY'
import json
import time
import urllib.request

payload = json.dumps(
    {"jsonrpc": "2.0", "method": "apiinfo.version", "params": {}, "id": 1}
).encode()
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
deadline = time.monotonic() + 300
while time.monotonic() < deadline:
    try:
        request = urllib.request.Request(
            "http://127.0.0.1:8088/api_jsonrpc.php",
            data=payload,
            headers={"Content-Type": "application/json"},
        )
        with opener.open(request, timeout=3) as response:
            result = json.load(response).get("result", "")
        if isinstance(result, str) and result.startswith("7.0."):
            print("Frontend API ready. Zabbix version:", result, flush=True)
            break
    except (OSError, ValueError):
        pass
    time.sleep(3)
else:
    print("The frontend API is not ready yet. Keep the files and containers.")
    raise SystemExit(1)
PY
then
    docker compose ps -a
    printf '%s\n' 'Send this status output; do not delete the database volume.' >&2
    exit 1
fi

# Validate running state and save runtime metadata without printing credentials.
docker compose ps -a
python3 <<'PY'
import json
import subprocess
from pathlib import Path

container_ids = subprocess.check_output(
    ["docker", "compose", "ps", "--all", "--quiet"], text=True
).split()
if len(container_ids) != 3:
    raise SystemExit("ERROR: Expected three project containers; review compose ps.")
containers = json.loads(subprocess.check_output(
    ["docker", "inspect", *container_ids], text=True
))
if any(not item["State"]["Running"] or item["State"].get("OOMKilled", False)
       for item in containers):
    raise SystemExit("ERROR: A project container stopped or ran out of memory.")
print("All three project containers are running.")

image_ids = subprocess.check_output(
    ["docker", "compose", "images", "--quiet"], text=True
).split()
details = json.loads(subprocess.check_output(
    ["docker", "image", "inspect", *sorted(set(image_ids))], text=True
))
Path("runtime/images.json").write_text(json.dumps([
    {"id": item["Id"], "repo_tags": item.get("RepoTags", []),
     "repo_digests": item.get("RepoDigests", [])}
    for item in details
], indent=2) + "\n", encoding="utf-8")
PY
printf '\nOpen http://localhost:8088 in the Windows browser.\n'
printf '%s\n' 'For this new database: Admin / zabbix. Change the password after login.'
printf '%s\n' 'Installation is ready for review. Monitoring scenarios are not configured yet.'

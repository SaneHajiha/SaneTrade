"""Check deployed network, process isolation, HTTP and source revision."""

import json
import os
import stat
import subprocess
from ipaddress import IPv4Address
from pathlib import Path
from urllib.request import urlopen


def docker(*args: str) -> str:
    return subprocess.check_output(["docker", *args], text=True).strip()


def check(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def verify_config(config: dict) -> None:
    services = config["services"]
    db, api = services["db"], services["api"]
    check(set(services) == {"db", "api"}, "Unexpected deployed services")
    check(not db.get("ports"), "PostgreSQL has published ports")
    ports = api.get("ports", [])
    check(
        len(ports) == 1
        and ports[0]["host_ip"] == "127.0.0.1"
        and str(ports[0]["published"]) == "8000"
        and ports[0]["target"] == 8000,
        "Panel outside expected loopback endpoint",
    )
    check(set(db.get("networks", {})) == {"database"}, "Unexpected DB network")
    check(set(api.get("networks", {})) == {"database", "panel"}, "Unexpected API network")
    check(config["networks"]["database"]["internal"], "Database network is externally routed")
    panel_options = config["networks"]["panel"]["driver_opts"]
    check(
        panel_options.get("com.docker.network.bridge.host_binding_ipv4") == "127.0.0.1"
        and panel_options.get("com.docker.network.bridge.enable_ip_masquerade") == "false",
        "Panel network lacks loopback and no-masquerade controls",
    )
    check(
        set(api.get("cap_drop", [])) == {"ALL"}
        and api.get("read_only") is True
        and api.get("user") == "10001:10001"
        and "no-new-privileges:true" in api.get("security_opt", []),
        "API sandbox controls are missing",
    )
    for service in services.values():
        for field in ("privileged", "network_mode", "pid", "devices"):
            check(not service.get(field), f"Unsafe service field: {field}")
        check(
            all(mount.get("type") == "volume" for mount in service.get("volumes", [])),
            "Unexpected deployment mount",
        )
        check(
            {item["source"] for item in service.get("secrets", [])} == {"postgres_password"},
            "Unexpected secret boundary",
        )


def http(path: str) -> tuple[int, str]:
    with urlopen(f"http://127.0.0.1:8000{path}", timeout=5) as response:  # noqa: S310
        return response.status, response.read(20000).decode()


def main() -> None:
    base = (
        "compose",
        "--project-name",
        "sanetrade-core",
        "-f",
        "compose.yaml",
        "-f",
        "compose.core.yaml",
    )
    config = json.loads(docker(*base, "config", "--format", "json"))
    verify_config(config)
    expected = os.environ["SANETRADE_REVISION"]
    for service in ("api", "db"):
        container = docker(*base, "ps", "-q", service)
        ports = json.loads(docker("inspect", "-f", "{{json .HostConfig.PortBindings}}", container))
        if service == "db":
            check(not ports, "Docker published database port")
        else:
            check(
                ports == {"8000/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8000"}]},
                "Docker API binding differs from config",
            )
            revision = docker(
                "inspect",
                "-f",
                '{{index .Config.Labels "org.opencontainers.image.revision"}}',
                container,
            )
            check(revision == expected, "Container revision differs from expected Git revision")
            peer = str(IPv4Address(os.environ["SANETRADE_MT5_PEER"]))
            docker(
                "exec",
                container,
                "/app/.venv/bin/python",
                "-c",
                "import socket, sys; conn = socket.socket(); conn.settimeout(3); "
                "raise SystemExit(conn.connect_ex((sys.argv[1], 22)) == 0)",
                peer,
            )
            print("API container to MT5 management port: denied")
        health = docker("inspect", "-f", "{{.State.Health.Status}}", container)
        check(health == "healthy", f"{service} is {health}")
        print(f"{service}: {health}; bindings: {ports or {}}")

    socket = Path("/var/run/docker.sock").stat()
    check(
        stat.S_ISSOCK(socket.st_mode)
        and socket.st_uid == 0
        and stat.S_IMODE(socket.st_mode) in {0o600, 0o660},
        "Unsafe Docker Socket permissions",
    )
    bindings = subprocess.check_output(["ss", "-H", "-ltn"], text=True).splitlines()
    for line in bindings:
        local = line.split()[3]
        check(
            not local.endswith((":2375", ":2376", ":5432", ":55432")),
            f"Unexpected TCP listener: {local}",
        )
        if local.endswith(":8000"):
            check(local == "127.0.0.1:8000", f"Unexpected panel listener: {local}")
    check(json.loads(http("/health")[1]) == {"status": "ok"}, "Health probe failed")
    ready = json.loads(http("/ready")[1])
    check(ready == {"status": "ready", "database": "reachable"}, "DB readiness probe failed")
    status, page = http("/")
    check(status == 200 and 'dir="rtl"' in page, "Panel is missing RTL markup")
    print(f"Docker Socket mode: {stat.S_IMODE(socket.st_mode):04o}")
    print(f"Source revision: {expected}")
    print(f"HTTP /health: ok; /ready: {ready}; /: HTTP 200 RTL")


if __name__ == "__main__":
    main()

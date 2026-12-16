"""Render and check this lab offline. No simulator or cloud access."""

import argparse
import json
import re
import subprocess
from ipaddress import IPv4Address, IPv4Interface, IPv4Network
from itertools import combinations
from pathlib import Path

BUILD = Path("build")
PLAN = BUILD / "plan.json"
PORTS = {
    "2911": r"GigabitEthernet0/[0-2]",
    "2960-24TT": r"(?:FastEthernet0/(?:[1-9]|1[0-9]|2[0-4])|GigabitEthernet0/[12])",
    "PC-PT": "FastEthernet0",
    "Server-PT": "FastEthernet0",
}


def require(condition, field):
    if not condition:
        raise ValueError(field)


def check_intent(intent):
    site = IPv4Network(intent["site_cidr"])
    require(site.prefixlen == 16, "site_cidr must be /16")
    ids = intent["lan_ids"]
    require(isinstance(ids, list) and len(ids) == 3 and
            all(type(v) is int and 1 <= v <= 255 for v in ids) and
            len(set(ids)) == len(ids), "lan_ids: invalid or repeated LAN")
    require(type(intent["wan_count"]) is int and intent["wan_count"] == 1,
            "wan_count must match the physical links")
    vpc = IPv4Network(intent["vpc_cidr"])
    require(vpc.prefixlen == 16 and not site.overlaps(vpc),
            "vpc_cidr: expected /16 without site overlap")
    require(ids == [10, 20, 30], "lan_ids: expected office and two zone LANs")
    require(len(intent["zones"]) == len(set(intent["zones"])) == 2, "zones")


def prefixes_for(intent):
    check_intent(intent)
    terraform = ["terraform", "-chdir=ipam"]
    subprocess.run([*terraform, "init", "-backend=false", "-input=false"], check=True)
    result = subprocess.run([*terraform, "console"], input="jsonencode(local.prefixes)\n",
                            text=True, stdout=subprocess.PIPE, check=True)
    prefixes = json.loads(json.loads(result.stdout))
    require(set(prefixes["lan"]) == {str(v) for v in intent["lan_ids"]} and
            len(prefixes["wan"]) == intent["wan_count"], "prefix inventory")
    lans = [IPv4Network(c) for c in prefixes["lan"].values()]
    wans = [IPv4Network(c) for c in prefixes["wan"]]
    require(all(net.prefixlen == 24 for net in lans) and
            all(net.prefixlen == 30 for net in wans), "segment size")
    for a, b in combinations(lans + wans, 2):
        require(not a.overlaps(b), f"overlapping segments: {a} and {b}")
    return prefixes


def variables(intent, prefixes):
    def segment(cidr):
        net = IPv4Network(cidr)
        return {
            "cidr": str(net), "bits": net.prefixlen, "network": str(net.network_address),
            "mask": str(net.netmask), "wildcard": str(net.hostmask),
            "host": {str(i): str(net[i]) for i in (1, 2, 10, 11)
                     if i < net.num_addresses - 1},
        }

    return {
        "intent": intent,
        "lan": {k: dict(segment(c), id=int(k)) for k, c in prefixes["lan"].items()},
        "wan": [segment(c) for c in prefixes["wan"]],
        "vpc": segment(intent["vpc_cidr"]),
    }


def validate_plan(plan, prefixes):
    for key in ("devices", "links", "static_routes"):
        require(plan.get(key), f"{key}: missing or empty")
    require(not plan.get("errors"), "planner errors")
    devices = {}
    for d in plan["devices"]:
        name = d["name"]
        require(name and name not in devices, f"device name: {name}")
        require(d["model"] in PORTS, f"{name}.model")
        devices[name] = d

    peers = {}
    for link in plan["links"]:
        a, b = [(link[f"device_{s}"], link[f"port_{s}"]) for s in "ab"]
        require(a[0] != b[0], f"self link at {a}")
        for end, peer in ((a, b), (b, a)):
            name, port = end
            require(name in devices, f"link device: {name}")
            require(re.fullmatch(PORTS[devices[name]["model"]], port), f"{name}.port: {port}")
            require(end not in peers, f"{name}.port: {port} reused")
            peers[end] = peer
    require({name for name, _ in peers} == set(devices), "links: unconnected device")

    networks = {IPv4Network(c) for c in [*prefixes["lan"].values(), *prefixes["wan"]]}
    addresses = {}
    assigned = {}
    gateways = set()
    for name, d in devices.items():
        if d["model"] != "2960-24TT":
            require(d["interfaces"], f"{name}.interfaces: empty")
        for port, value in d["interfaces"].items():
            require((name, port.split(".")[0]) in peers, f"{name}.interfaces: {port} unlinked")
            addr = IPv4Interface(value)
            require(addr.ip not in addresses, f"{name}.interfaces: duplicate IP {addr.ip}")
            require(addr.network in networks and addr.ip not in
                    (addr.network.network_address, addr.network.broadcast_address),
                    f"{name}.interfaces: bad network or host {addr}")
            addresses[addr.ip] = name
            assigned[name, port] = addr
            if d["model"] == "2911":
                gateways.add(addr.ip)
    require({a.network for a in assigned.values()} == networks, "interfaces: missing segment")

    for name, lines in plan["extra_cli"].items():
        require(name in devices and devices[name]["model"] in ("2911", "2960-24TT"),
                f"extra_cli: unknown target {name}")
        require(isinstance(lines, list) and lines, f"{name}.extra_cli: empty")
        for line in lines:
            require(isinstance(line, str) and line.strip() and line.splitlines() == [line],
                    f"{name}.extra_cli: expected one IOS command per item")
    for name, d in devices.items():
        if d["model"] in ("PC-PT", "Server-PT"):
            host = assigned[name, "FastEthernet0"]
            require(d.get("gateway"), f"{name}.gateway: missing")
            gateway = IPv4Address(d["gateway"])
            require(gateway in host.network and gateway in gateways, f"{name}.gateway: {gateway}")
    for route in plan["static_routes"]:
        router, hop = route["router"], IPv4Address(route["next_hop"])
        require(any(end[0] == router and hop in addr.network and
                    assigned.get(peers[end]) and assigned[peers[end]].ip == hop
                    for end, addr in assigned.items()), f"{router}.next_hop: {hop}")
        IPv4Network((route["destination"], route["mask"]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("build")
    commands.add_parser("check").add_argument("plan", type=Path)
    args = parser.parse_args()
    building = args.command == "build"
    try:
        intent = json.loads(Path("intent.json").read_text())
        prefixes = prefixes_for(intent)
        path = PLAN if building else args.plan
        if building:
            BUILD.mkdir(exist_ok=True)
            (BUILD / "vars.json").write_text(json.dumps(variables(intent, prefixes), indent=2))
            subprocess.run([
                "uvx", "--python", "3.13", "--from", "ansible-core==2.19.5",
                "ansible-playbook", "-i", "localhost,", "-c", "local", "render.yml",
                "-e", "@build/vars.json",
            ], check=True)
        plan = json.loads(path.read_text())
        validate_plan(plan, prefixes)
    except (ValueError, TypeError, KeyError, OSError, subprocess.CalledProcessError) as exc:
        if building:
            PLAN.unlink(missing_ok=True)
        parser.error(str(exc))
    print(f"Validated {path}: {len(plan['devices'])} devices, {len(plan['links'])} links")


if __name__ == "__main__":
    main()

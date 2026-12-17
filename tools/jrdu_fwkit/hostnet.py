# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
"""Internal host network alias and temporary VLAN 960 helpers (auto-cleaned on exit)."""
from __future__ import annotations

import os
import subprocess
import time

from . import ui

IFNAMSIZ_MAX = 15
STOCK_IP = "192.168.33.1"
STOCK_ALIAS = "192.168.33.2/24"
OPENWRT_IP = "192.168.10.1"
OPENWRT_ALIAS = "192.168.10.2/24"
FACTORY_VLAN = 960


def _ip(*args: str) -> str:
    try:
        p = subprocess.run(["ip", *args], capture_output=True, text=True)
    except FileNotFoundError:
        return ""
    return p.stdout


def _sudo_ip(args: list[str], *, dry_run: bool = False, non_interactive: bool = False) -> bool:
    prefix = [] if os.geteuid() == 0 else (["sudo", "-n"] if non_interactive else ["sudo"])
    cmd = prefix + ["ip"] + args
    if dry_run:
        ui.dry(" ".join(cmd))
        return True
    try:
        p = subprocess.run(cmd, capture_output=non_interactive, text=True)
        return p.returncode == 0
    except FileNotFoundError:
        return False


def addresses() -> list[tuple[str, str]]:
    out = []
    for line in _ip("-4", "-o", "addr", "show").splitlines():
        parts = line.split()
        if len(parts) >= 4:
            out.append((parts[1], parts[3]))
    return out


def has_alias(cidr: str) -> str | None:
    for iface, a in addresses():
        if a == cidr:
            return iface
    return None


def has_alias_on(cidr: str, iface: str) -> bool:
    return (iface, cidr) in addresses()


def link_exists(iface: str) -> bool:
    return bool(_ip("link", "show", "dev", iface).strip())


def find_vlan_iface(vlan_id: int) -> str | None:
    for line in _ip("-d", "-o", "link", "show").splitlines():
        if f"vlan protocol 802.1Q id {vlan_id}" in line or f"vlan id {vlan_id} " in line:
            parts = line.split(":", 2)
            if len(parts) >= 2:
                return parts[1].strip().split("@", 1)[0]
    return None


def _vlan_ifname(base: str, vlan_id: int) -> str:
    cand = f"{base}.{vlan_id}"
    return cand if len(cand) <= IFNAMSIZ_MAX else f"vlan{vlan_id}"


NON_ETHERNET_PREFIXES = (
    "wl",
    "tailscale",
    "wg",
    "tun",
    "tap",
    "docker",
    "veth",
    "br-",
    "virbr",
)


def is_candidate_ethernet(name: str) -> bool:
    return bool(name) and name != "lo" and not name.startswith(NON_ETHERNET_PREFIXES)


def list_ethernet_ifaces() -> list[str]:
    out = []
    for line in _ip("-o", "link", "show").splitlines():
        parts = line.split(":", 2)
        if len(parts) < 2:
            continue
        name = parts[1].strip().split("@", 1)[0]
        if not is_candidate_ethernet(name):
            continue
        out.append(name)
    return out


def pick_iface(preferred: str | None = None, *, dry_run: bool = False) -> str:
    if preferred:
        return preferred
    for alias in (STOCK_ALIAS, OPENWRT_ALIAS):
        cur = has_alias(alias)
        if cur:
            return cur.split(".", 1)[0]
    cands = list_ethernet_ifaces()
    default = cands[0] if cands else ""
    if dry_run:
        return default or "eth0"
    if len(cands) == 1:
        return cands[0]
    return ui.prompt("Ethernet interface connected to the switch", default)


def ping_once(ip: str, timeout: int = 1) -> bool:
    try:
        p = subprocess.run(
            ["ping", "-c", "1", "-W", str(max(1, int(timeout))), ip],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout + 2,
        )
        return p.returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def wait_for_ping(ip: str, *, down_timeout: int = 30, up_timeout: int = 120, maintain=None) -> bool:
    if down_timeout > 0:
        print(f"  waiting for {ip} to go down", end="", flush=True)
        t0 = time.time()
        while time.time() - t0 < down_timeout:
            if not ping_once(ip, timeout=1):
                break
            print(".", end="", flush=True)
            time.sleep(2)
        print()
    print(f"  waiting for {ip} to respond to ping", flush=True)
    t0, last = time.time(), 0
    try:
        while time.time() - t0 < up_timeout:
            if ping_once(ip, timeout=1):
                print("  up (ping reply received)")
                return True
            if maintain:
                maintain()
            el = int(time.time() - t0)
            if el - last >= 15:
                print(f"    ...{el}s", flush=True)
                last = el
            time.sleep(2)
    except KeyboardInterrupt:
        print("\n  interrupted.")
        return False
    print("  timed out")
    return False


class AliasManager:
    """Tracks temporary host IP aliases and VLAN subinterfaces and cleans them up on exit."""

    def __init__(self, iface: str | None = None, *, dry_run: bool = False):
        self.iface = iface or ""
        self.dry_run = dry_run
        self._added_aliases: list[tuple[str, str]] = []
        self._created_vlans: list[str] = []
        self._keep_aliases: set[str] = set()

    def ensure_iface(self) -> str:
        if not self.iface:
            self.iface = pick_iface(None, dry_run=self.dry_run)
        return self.iface

    def ensure_alias(self, cidr: str) -> bool:
        cur = has_alias(cidr)
        if cur:
            if not self.iface:
                self.iface = cur.split(".", 1)[0]
            ui.ok(f"{cidr} already on {cur}")
            return True
        iface = self.ensure_iface()
        if not iface:
            ui.err("Could not determine Ethernet interface; pass --iface <if>.")
            return False
        _sudo_ip(["link", "set", "dev", iface, "up"], dry_run=self.dry_run)
        if not _sudo_ip(["addr", "add", cidr, "dev", iface], dry_run=self.dry_run):
            ui.err(f"Failed to add {cidr} on {iface}")
            return False
        self._added_aliases.append((iface, cidr))
        ui.ok(f"Added temporary alias {cidr} on {iface}")
        return True

    def reapply_alias(self, cidr: str) -> bool:
        if self.dry_run or not self.iface:
            return False
        if has_alias_on(cidr, self.iface):
            return True
        return _sudo_ip(["addr", "add", cidr, "dev", self.iface], non_interactive=True)

    def vlan_up(self, vlan_id: int = FACTORY_VLAN, cidr: str = STOCK_ALIAS) -> str | None:
        base = self.ensure_iface()
        if not base:
            return None
        vname = find_vlan_iface(vlan_id)
        if not vname:
            vname = _vlan_ifname(base, vlan_id)
            if not _sudo_ip(["link", "add", "link", base, "name", vname, "type", "vlan", "id", str(vlan_id)], dry_run=self.dry_run):
                return None
            self._created_vlans.append(vname)
        _sudo_ip(["link", "set", "dev", vname, "up"], dry_run=self.dry_run)
        for iface, existing in addresses():
            if existing == cidr and iface != vname:
                _sudo_ip(["addr", "del", cidr, "dev", iface], dry_run=self.dry_run)
        if not has_alias_on(cidr, vname):
            if not _sudo_ip(["addr", "add", cidr, "dev", vname], dry_run=self.dry_run):
                return None
        return vname

    def vlan_down(self, vname: str | None) -> None:
        if not vname:
            return
        if self.dry_run or link_exists(vname):
            _sudo_ip(["link", "delete", vname], dry_run=self.dry_run)
        if vname in self._created_vlans:
            self._created_vlans.remove(vname)

    def keep_alias(self, cidr: str) -> None:
        self._keep_aliases.add(cidr)

    def cleanup(self) -> None:
        for vname in list(self._created_vlans):
            self.vlan_down(vname)
        for iface, cidr in reversed(self._added_aliases):
            if cidr in self._keep_aliases:
                continue
            if self.dry_run or has_alias_on(cidr, iface):
                _sudo_ip(["addr", "del", cidr, "dev", iface], dry_run=self.dry_run)
        self._added_aliases.clear()

    def __enter__(self) -> "AliasManager":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.cleanup()

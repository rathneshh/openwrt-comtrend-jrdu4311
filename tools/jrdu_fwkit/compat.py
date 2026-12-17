# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
"""Read-only hardware & stock-firmware compatibility checker for jrdu-fwkit."""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import bootcfg, hostnet, sshx, ui
from .partitions import PARTITIONS, STOCK_PART_NAMES

EXPECTED_BOOTVER = "SDK3414B-v1.1"

REFERENCE_PROFILE = {
    "hardware": "Comtrend JRDU4311 (RTL8197FH, 64 MiB DDR2, MX35LF1GE4AB 128 MiB NAND, RTL8370MB-CG)",
    "stock_kernel": "3.10.90",
    "stock_fw": "R1.0.33+ (SSH_ENABLE + boot-cfg get_boot_max_cnt)",
    "bootver": EXPECTED_BOOTVER,
    "boot_cfg": "/bin/boot-cfg supports get_boot_max_cnt / set_boot_max_cnt",
    "mtd_layout": "12 stock partitions (mtd0..mtd11, 128 KiB eraseblock)",
    "running_bank": "Bank 0 (root=/dev/mtdblock3)",
}


@dataclass(frozen=True)
class CompatCheckRow:
    item: str
    detected: str
    expected: str
    ok: bool


@dataclass(frozen=True)
class CompatReport:
    rows: list[CompatCheckRow]
    compatible: bool
    fw_profile: str
    nand_info: str = ""
    experimental_r108: bool = False
    maxcnt_supported: bool = True
    bootver: str = ""


def parse_proc_mtd(mtd_text: str) -> dict[str, tuple[int, int]]:
    return {
        name: (int(num), int(sz, 16))
        for num, sz, name in re.findall(
            r'^mtd(\d+):\s+([0-9a-fA-F]+)\s+[0-9a-fA-F]+\s+"([^"]+)"',
            mtd_text,
            re.M,
        )
    }


def parse_kernel_release(
    proc_osrelease: str = "",
    proc_version: str = "",
    uname_r: str = "",
) -> str:
    """Extract kernel release preferring /proc (Stock BusyBox lacks uname)."""
    for raw in (proc_osrelease,):
        s = raw.strip().splitlines()[0].strip() if raw and raw.strip() else ""
        if s and "not found" not in s.lower() and "no such file" not in s.lower():
            return s
    m = re.search(r"Linux\s+version\s+([^\s()]+)", proc_version or "")
    if m:
        return m.group(1)
    u = uname_r.strip().splitlines()[0].strip() if uname_r and uname_r.strip() else ""
    if u and "not found" not in u.lower() and "applet" not in u.lower():
        return u
    return "unknown"


def parse_bootver(bootcfg_all_out: str) -> str:
    """Extract bootver string from `boot-cfg get_all` output."""
    m = re.search(r"^\s*bootver\s*=\s*([^\s(]+)", bootcfg_all_out or "", re.M)
    return m.group(1).strip() if m else ""


def evaluate_compat(
    *,
    uname_r: str = "",
    proc_osrelease: str = "",
    proc_version: str = "",
    etc_version: str,
    ssh_enable_out: str,
    trunk_out: str,
    cmdline: str,
    proc_mtd: str,
    bootcfg_all_out: str,
    bootcfg_maxcnt_rc: int,
    bootcfg_maxcnt_out: str,
    nand_info: str = "",
    experimental_r108: bool = False,
) -> CompatReport:
    rows: list[CompatCheckRow] = []

    # 1. Stock kernel version (/proc/sys/kernel/osrelease -> /proc/version -> uname -r)
    kern = parse_kernel_release(proc_osrelease, proc_version, uname_r)
    kern_ok = "3.10.90" in kern
    rows.append(CompatCheckRow("Stock kernel", kern, REFERENCE_PROFILE["stock_kernel"], kern_ok))

    # Pre-probe boot-cfg capabilities & bootver so firmware classification is accurate
    maxcnt_supported = (
        bootcfg_maxcnt_rc == 0
        and "usage:" not in bootcfg_maxcnt_out.lower()
        and bool(bootcfg_maxcnt_out.strip())
    )
    try:
        bootcfg.parse_bootcfg_get_all(bootcfg_all_out)
        get_all_ok = True
    except RuntimeError:
        get_all_ok = False
    bootver = parse_bootver(bootcfg_all_out)
    bootver_ok = bootver == EXPECTED_BOOTVER

    # 2. Stock firmware profile (R1.0.33+ vs pre-R1.0.33 legacy boot-cfg vs R1.0.8)
    ver_line = ""
    for ln in etc_version.splitlines():
        s = ln.strip()
        if s:
            ver_line = s
            break
    has_ssh_enable = "SSH_ENABLE=" in ssh_enable_out
    if has_ssh_enable and maxcnt_supported:
        fw_profile = "r1033"
        fw_detected = f"R1.0.33+ ({ver_line or 'SSH_ENABLE + maxcnt present'})"
        fw_ok = True
    elif has_ssh_enable and not maxcnt_supported:
        fw_profile = "r10x_legacy_bootcfg"
        suffix = " [experimental opt-in]" if experimental_r108 else ""
        fw_detected = f"pre-R1.0.33 (legacy boot-cfg; {ver_line or 'SSH_ENABLE present'}){suffix}"
        fw_ok = experimental_r108
    elif "R1.0.8" in etc_version or "2024" in ver_line or "PORT_VLAN_TRUNK=" in trunk_out:
        fw_profile = "r108"
        suffix = " [experimental opt-in]" if experimental_r108 else ""
        fw_detected = f"R1.0.8 / legacy ({ver_line or 'SSH_ENABLE absent'}){suffix}"
        fw_ok = experimental_r108
    else:
        fw_profile = "unknown"
        fw_detected = f"unknown ({ver_line or 'no /etc/version'})"
        fw_ok = False
    legacy_opt_in = experimental_r108 and fw_profile in ("r108", "r10x_legacy_bootcfg")
    rows.append(CompatCheckRow("Stock firmware", fw_detected, REFERENCE_PROFILE["stock_fw"], fw_ok))

    # 3. Bootloader version (must match SDK3414B-v1.1 even under --experimental-r108)
    rows.append(CompatCheckRow("Bootloader ver", bootver or "missing", REFERENCE_PROFILE["bootver"], bootver_ok))

    # 4. boot-cfg get_all + get_boot_max_cnt / set_boot_max_cnt support
    if maxcnt_supported and get_all_ok:
        bcfg_ok = True
        bcfg_det = f"OK ({bootcfg_maxcnt_out.strip().splitlines()[0]})"
    elif legacy_opt_in and get_all_ok:
        bcfg_ok = True
        bcfg_det = "get_all OK; get_boot_max_cnt absent (skipped under --experimental-r108)"
    elif not get_all_ok:
        bcfg_ok = False
        bcfg_det = "boot-cfg get_all format mismatch (missing required fields)"
    else:
        bcfg_ok = False
        bcfg_det = "MISSING get_boot_max_cnt/set_boot_max_cnt (legacy boot-cfg)"
    rows.append(CompatCheckRow("boot-cfg CLI", bcfg_det, REFERENCE_PROFILE["boot_cfg"], bcfg_ok))

    # 5. Exact 12-partition /proc/mtd layout
    parsed_mtd = parse_proc_mtd(proc_mtd)
    mismatches = [
        name for name in STOCK_PART_NAMES
        if parsed_mtd.get(name) != (PARTITIONS[name]["mtd"], PARTITIONS[name]["size"])
    ]
    mtd_ok = len(mismatches) == 0
    mtd_det = f"{len(parsed_mtd)}/12 exact match" if mtd_ok else f"mismatch on {', '.join(mismatches[:4])}"
    rows.append(CompatCheckRow("/proc/mtd", mtd_det, REFERENCE_PROFILE["mtd_layout"], mtd_ok))

    # 6. Running Bank 0
    m = re.search(r"root=/dev/mtdblock(\d+)", cmdline)
    bank_det = f"root=/dev/mtdblock{m.group(1)}" if m else (cmdline.strip()[:40] or "unknown")
    bank_ok = bool(m and m.group(1) == "3")
    rows.append(CompatCheckRow("Running bank", bank_det, REFERENCE_PROFILE["running_bank"], bank_ok))

    compatible = all(r.ok for r in rows)
    return CompatReport(
        rows=rows,
        compatible=compatible,
        fw_profile=fw_profile,
        nand_info=nand_info,
        experimental_r108=legacy_opt_in,
        maxcnt_supported=maxcnt_supported,
        bootver=bootver,
    )


def probe_stock_compat(sw, *, experimental_r108: bool = False) -> CompatReport:
    """Run strictly read-only probes over Stock SSH (zero flash or NVRAM writes)."""
    proc_osrelease = sw.run("cat /proc/sys/kernel/osrelease 2>/dev/null || true", timeout=15).out
    proc_version = sw.run("cat /proc/version 2>/dev/null || true", timeout=15).out
    uname_r = ""
    if not proc_osrelease.strip() and not proc_version.strip():
        uname_r = sw.run("uname -r 2>/dev/null || true", timeout=15).out
    etc_ver = sw.run("cat /etc/version 2>/dev/null || true", timeout=15).out
    ssh_en = sw.run("flash get SSH_ENABLE 2>&1", timeout=15).out
    trunk = sw.run("flash get PORT_VLAN_TRUNK 2>&1", timeout=15).out
    cmdline = sw.run("cat /proc/cmdline", timeout=15).out
    proc_mtd = sw.run("cat /proc/mtd", timeout=15).out
    bcfg_all = sw.run("boot-cfg get_all 2>&1", timeout=15).out
    bcfg_max = sw.run("boot-cfg get_boot_max_cnt 2>&1", timeout=15)
    dmesg_out = sw.run("dmesg 2>/dev/null || true", timeout=20).out

    nand_lines = [
        ln.strip() for ln in dmesg_out.splitlines()
        if any(k in ln.lower() for k in ("mx35", "c212", "nand", "rtl8197"))
    ][:3]
    nand_info = "; ".join(nand_lines)

    return evaluate_compat(
        uname_r=uname_r,
        proc_osrelease=proc_osrelease,
        proc_version=proc_version,
        etc_version=etc_ver,
        ssh_enable_out=ssh_en,
        trunk_out=trunk,
        cmdline=cmdline,
        proc_mtd=proc_mtd,
        bootcfg_all_out=bcfg_all,
        bootcfg_maxcnt_rc=bcfg_max.rc,
        bootcfg_maxcnt_out=bcfg_max.out or bcfg_max.err,
        nand_info=nand_info,
        experimental_r108=experimental_r108,
    )


def print_compat_report(report: CompatReport) -> None:
    ui.header("JRDU4311 COMPATIBILITY CHECK (READ-ONLY)")
    ui.info(f"Tested reference: {REFERENCE_PROFILE['hardware']}")
    print()
    for row in report.rows:
        fn = ui.ok if row.ok else ui.err
        fn(f"{row.item:<15} | Detected: {row.detected}")
        if not row.ok:
            ui.info(f"{'':<15} | Expected: {row.expected}")
    if report.nand_info:
        ui.info(f"NAND/SoC dmesg  | {report.nand_info}")
    print()
    if report.compatible and report.experimental_r108:
        ui.warn("VERDICT: EXPERIMENTAL COMPATIBLE (legacy boot-cfg opt-in) — NOT YET HARDWARE-VERIFIED.")
        ui.warn("Pre-R1.0.33 / R1.0.8 stock builds have NOT been hardware-verified past 10 reboots (bootmaxcnt=10).")
        ui.warn("This mode skips `boot-cfg set_boot_max_cnt 255` and relies on `boot-cfg set_fw_dual 0`.")
        ui.info("After install, please confirm 12 consecutive reboots stay on OpenWrt and report the result + backed-up mtd4.bin SHA-256.")
    elif report.compatible:
        ui.ok("VERDICT: COMPATIBLE — unit matches the tested R1.0.33 reference profile.")
    else:
        ui.err("VERDICT: UNVERIFIED — DO NOT USE ZERO-UART INSTALL.")
        if report.fw_profile in ("r108", "r10x_legacy_bootcfg"):
            ui.warn("This stock firmware's `/bin/boot-cfg` lacks `set_boot_max_cnt` and is blocked by default.")
            ui.info("An untested opt-in `--experimental-r108` flag is available for R1.0.8 / pre-R1.0.33 owners willing to verify multi-reboot behavior (12 consecutive reboots).")
        ui.info("Otherwise use the manual UART/TFTP guide in INSTALL-UART.md (back up NAND first),")
        ui.info("or open a GitHub issue pasting the `check` output above.")


def run_check(
    *,
    host: str = hostnet.STOCK_IP,
    iface: str | None = None,
    stock_user: str = "root",
    stock_password: str = "",
    experimental_r108: bool = False,
    dry_run: bool = False,
) -> bool:
    if dry_run:
        ui.header("JRDU4311 COMPATIBILITY CHECK (DRY-RUN)")
        ui.dry(f"connect read-only to {stock_user}@{host} (zero flash/NVRAM writes)")
        ui.dry("probe /proc/sys/kernel/osrelease, /proc/version, /etc/version, flash get SSH_ENABLE, /proc/cmdline, /proc/mtd, boot-cfg get_boot_max_cnt")
        if experimental_r108:
            ui.dry("experimental R1.0.8 opt-in enabled (allows R1.0.8 without SSH_ENABLE / get_boot_max_cnt)")
        return True

    with hostnet.AliasManager(iface, dry_run=dry_run) as aliases:
        if host == hostnet.STOCK_IP and not aliases.ensure_alias(hostnet.STOCK_ALIAS):
            return False
        sw = sshx.connect_stock(host, user=stock_user, password=stock_password, dry_run=dry_run)
        if sw is None:
            if host == hostnet.STOCK_IP:
                if hostnet.ping_once(host, timeout=1) and not sshx.tcp_open(host, 22, 1.0):
                    ui.warn(f"Unit responds on {host} but SSH port 22 is closed (unprovisioned stock unit).")
                    ui.info("Run `sudo ./tools/jrdu-fwkit provision` first to enable SSH, then re-run `sudo ./tools/jrdu-fwkit check`.")
                    return False
                vname = aliases.vlan_up(hostnet.FACTORY_VLAN, hostnet.STOCK_ALIAS)
                on_vlan = False
                if vname:
                    try:
                        on_vlan = (
                            hostnet.ping_once(host, timeout=2)
                            or sshx.tcp_open(host, 80, 1.0)
                            or sshx.tcp_open(host, 22, 1.0)
                        )
                    finally:
                        aliases.vlan_down(vname)
                if on_vlan:
                    ui.warn(f"Detected an unprovisioned factory unit on VLAN {hostnet.FACTORY_VLAN} (typical of stock R1.0.33+).")
                    ui.info("Run `sudo ./tools/jrdu-fwkit provision` first to enable untagged SSH, then re-run `sudo ./tools/jrdu-fwkit check`.")
                    return False
            ui.err(f"Could not connect to Stock SSH at {host} (check cabling, password, or run `sudo ./tools/jrdu-fwkit provision` first).")
            return False
        report = probe_stock_compat(sw, experimental_r108=experimental_r108)
        print_compat_report(report)
        return report.compatible

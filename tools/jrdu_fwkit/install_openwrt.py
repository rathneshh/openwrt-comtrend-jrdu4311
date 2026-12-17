# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
"""Zero-UART sealed-box OpenWrt Bank 2 installer over Ethernet."""
from __future__ import annotations

import hashlib
import json
import re
import struct
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from . import bootcfg, compat, hostnet, provision, sshx, ui
from .backup import backup_stock_safe, mtdblock_exact_md5
from .checksum import md5_bytes, sha256_file, sum16_be
from .partitions import ERASEBLOCK_SIZE, KERNEL_MAX, PAGE_SIZE, PARTITIONS, STOCK_PART_NAMES

UBI_MAX_IMAGE = 14 * 1024 * 1024
UBI_MTD7_OFFSET = 0x00A00000
UBI_MTD7_BLOCKS = 128
UBI_SEEK_BLOCKS = UBI_MTD7_OFFSET // ERASEBLOCK_SIZE
STUB_MAX_BYTES = 10 * 1024 * 1024
CHUNK_SIZE = 1 << 20

CR6C_START_ADDR = 0x82000000
CR6C_BURN_ADDR = 0x00900000
V2R_ENTRY_COUNT = 973
BBT_MAX_ENTRIES = 51
BANK2_BLOCK_RANGE = range(384, 640)

KERNEL_GLOB = "*-comtrend_jrdu4311-squashfs-kernel.cr6c"
UBI_GLOB = "*-comtrend_jrdu4311-squashfs-factory.ubi"
INITRAMFS_GLOB = "*-comtrend_jrdu4311-initramfs-kernel.bin"
SYSUPGRADE_GLOB = "*-comtrend_jrdu4311-squashfs-sysupgrade.bin"


class InstallError(RuntimeError):
    """Raised when offline image validation or a pre-flight safety gate fails."""


@dataclass(frozen=True)
class OpenWrtBinaries:
    binaries_dir: Path
    kernel_cr6c: Path
    factory_ubi: Path
    initramfs: Path | None = None
    sysupgrade: Path | None = None
    sha256sums: Path | None = None


def _pick_single_glob(directory: Path, pattern: str, *, required: bool) -> Path | None:
    matches = sorted(p for p in directory.glob(pattern) if p.is_file())
    if not matches:
        if required:
            raise InstallError(f"No file matching '{pattern}' found in {directory}")
        return None
    if len(matches) > 1:
        raise InstallError(f"Multiple files match '{pattern}' in {directory}: {', '.join(p.name for p in matches)}")
    return matches[0]


def verify_sha256sums(sums_path: Path, files: list[Path]) -> dict[str, str]:
    entries: dict[str, str] = {}
    for line in sums_path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+)$", s)
        if m:
            entries[Path(m.group(2).strip()).name] = m.group(1).lower()
    verified: dict[str, str] = {}
    for path in files:
        if path.name not in entries:
            raise InstallError(f"{sums_path.name} is missing an entry for {path.name}")
        got = sha256_file(path)
        want = entries[path.name]
        if got != want:
            raise InstallError(f"SHA-256 mismatch for {path.name}: got {got}, expected {want}")
        verified[path.name] = got
    return verified


def validate_cr6c(data: bytes) -> dict:
    if len(data) <= 18 or len(data) > KERNEL_MAX:
        raise InstallError(f"kernel.cr6c size {len(data)} B out of range (19..{KERNEL_MAX})")
    magic, start_addr, burn_addr, body_len = struct.unpack(">4sIII", data[:16])
    if magic != b"cr6c":
        raise InstallError(f"kernel.cr6c bad magic {magic!r}")
    if start_addr != CR6C_START_ADDR:
        raise InstallError(f"kernel.cr6c startAddr {start_addr:#010x} != {CR6C_START_ADDR:#010x}")
    if burn_addr != CR6C_BURN_ADDR:
        raise InstallError(f"kernel.cr6c burnAddr {burn_addr:#010x} != {CR6C_BURN_ADDR:#010x}")
    if 16 + body_len != len(data):
        raise InstallError(f"kernel.cr6c length mismatch: 16 + {body_len} != {len(data)}")
    if body_len < 2 or body_len % 2 != 0:
        raise InstallError(f"kernel.cr6c payload length {body_len} must be even and >= 2")
    if sum16_be(data[16:]) != 0:
        raise InstallError("kernel.cr6c 16-bit big-endian sum16 != 0")
    return {
        "size": len(data),
        "md5": md5_bytes(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def validate_factory_ubi(data: bytes) -> dict:
    if len(data) < ERASEBLOCK_SIZE or len(data) > UBI_MAX_IMAGE:
        raise InstallError(f"factory.ubi size {len(data)} B out of range ({ERASEBLOCK_SIZE}..{UBI_MAX_IMAGE})")
    if len(data) % ERASEBLOCK_SIZE != 0:
        raise InstallError(f"factory.ubi size {len(data)} is not a multiple of {ERASEBLOCK_SIZE} B")
    if data[:4] != b"UBI#":
        raise InstallError(f"factory.ubi missing EC magic 'UBI#' at offset 0 (got {data[:4]!r})")
    if data[PAGE_SIZE:PAGE_SIZE + 4] != b"UBI!":
        raise InstallError(f"factory.ubi missing VID magic 'UBI!' at offset {PAGE_SIZE}")
    return {
        "size": len(data),
        "pebs": len(data) // ERASEBLOCK_SIZE,
        "md5": md5_bytes(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def validate_binaries_dir(binaries_dir: Path) -> tuple[OpenWrtBinaries, dict]:
    d = binaries_dir.expanduser().resolve()
    if not d.is_dir():
        raise InstallError(f"Binaries directory does not exist: {d}")
    kpath = _pick_single_glob(d, KERNEL_GLOB, required=True)
    upath = _pick_single_glob(d, UBI_GLOB, required=True)
    assert kpath is not None and upath is not None
    initramfs = _pick_single_glob(d, INITRAMFS_GLOB, required=False)
    sysupgrade = _pick_single_glob(d, SYSUPGRADE_GLOB, required=False)
    sums = d / "sha256sums"
    sums_path = sums if sums.is_file() else None
    if sums_path is not None:
        check_list = [kpath, upath]
        if initramfs is not None:
            check_list.append(initramfs)
        if sysupgrade is not None:
            check_list.append(sysupgrade)
        verify_sha256sums(sums_path, check_list)
    kinfo = validate_cr6c(kpath.read_bytes())
    uinfo = validate_factory_ubi(upath.read_bytes())
    bins = OpenWrtBinaries(d, kpath, upath, initramfs, sysupgrade, sums_path)
    return bins, {"kernel": kinfo, "ubi": uinfo}


def parse_hsqs_stub(data: bytes) -> dict:
    if len(data) < 64:
        raise InstallError("stock rootfs2 stub header too short (< 64 B)")
    magic = data[:4]
    if magic not in (b"hsqs", b"sqsh"):
        raise InstallError(f"stock rootfs2 missing hsqs/sqsh magic (got {magic!r})")
    len_field = int.from_bytes(data[8:12], "big")
    signed_len = len_field + 642
    if signed_len <= 642 or signed_len > STUB_MAX_BYTES or signed_len % 2 != 0:
        raise InstallError(f"stock rootfs2 signed length invalid ({signed_len} B, max {STUB_MAX_BYTES})")
    verified_sum = False
    if len(data) >= signed_len:
        if sum16_be(data[:signed_len]) != 0:
            raise InstallError("stock rootfs2 signed hsqs sum16 != 0")
        verified_sum = True
    return {"magic": magic.decode("ascii"), "signed_len": signed_len, "verified_sum16": verified_sum}


def check_v2r_bbt(v2r_bytes: bytes, bbt_bytes: bytes, *, block_range: range = BANK2_BLOCK_RANGE) -> list[str]:
    need_v2r = V2R_ENTRY_COUNT * 4
    if len(v2r_bytes) < need_v2r:
        raise InstallError(f"v2r read too short: {len(v2r_bytes)} B (need >= {need_v2r})")
    if len(bbt_bytes) < 8:
        raise InstallError(f"BBT read too short: {len(bbt_bytes)} B (need >= 8)")
    v2r = struct.unpack(f"<{V2R_ENTRY_COUNT}I", v2r_bytes[:need_v2r])
    bbt_map: dict[int, int] = {}
    for idx in range(min(BBT_MAX_ENTRIES, len(bbt_bytes) // 8)):
        rec = bbt_bytes[idx * 8:(idx + 1) * 8]
        bad_blk = int.from_bytes(rec[2:4], "little")
        remap_blk = int.from_bytes(rec[6:8], "little")
        if bad_blk in (0xFFFE, 0xFFFF):
            break
        bbt_map[bad_blk] = remap_blk
    conflicts: list[str] = []
    for blk in block_range:
        mapped = v2r[blk]
        if mapped != blk:
            conflicts.append(f"v2r[{blk}] = {mapped} (non-identity shift)")
        if mapped in bbt_map:
            conflicts.append(f"BBT remaps block {mapped} -> RBA {bbt_map[mapped]}")
    return conflicts


def chunk_iter(data: bytes, *, block_offset: int = 0, pad_ff: bool = False) -> Iterator[tuple[int, int, bytes, int]]:
    payload = data
    rem = len(payload) % ERASEBLOCK_SIZE
    if rem:
        if not pad_ff:
            raise ValueError(f"data length {len(payload)} is not aligned to {ERASEBLOCK_SIZE}")
        payload = payload + b"\xff" * (ERASEBLOCK_SIZE - rem)
    pos, idx = 0, 0
    blocks_per_chunk = CHUNK_SIZE // ERASEBLOCK_SIZE
    while pos < len(payload):
        chunk = payload[pos:pos + CHUNK_SIZE]
        yield idx, block_offset + idx * blocks_per_chunk, chunk, len(chunk) // ERASEBLOCK_SIZE
        pos += len(chunk)
        idx += 1


def _flash_chunked_mtdblock(sw, *, label: str, mtd_num: int, data: bytes, block_offset: int, pad_ff: bool) -> bool:
    tmp_remote = "/tmp/.jrdu_flash_chunk"
    for idx, seek_blk, chunk, blk_count in chunk_iter(data, block_offset=block_offset, pad_ff=pad_ff):
        want_md5 = md5_bytes(chunk)
        with tempfile.NamedTemporaryFile(prefix=f"jrdu_{label}_{idx}_", suffix=".bin", delete=False) as tf:
            tf.write(chunk)
            local_tmp = Path(tf.name)
        try:
            if not sw.push_file(local_tmp, tmp_remote, timeout=300):
                return False
        finally:
            local_tmp.unlink(missing_ok=True)
        if not sw.dry_run:
            got_md5 = sw.md5(tmp_remote)
            if got_md5 != want_md5:
                sw.run(f"rm -f {tmp_remote}", mutating=True)
                ui.err(f"{label} chunk {idx} /tmp MD5 mismatch ({got_md5} != {want_md5})")
                return False
        dd_cmd = (
            f"dd if={tmp_remote} of=/dev/mtdblock{mtd_num} bs={ERASEBLOCK_SIZE} "
            f"count={blk_count} seek={seek_blk} 2>/dev/null && sync && rm -f {tmp_remote}"
        )
        r = sw.run(dd_cmd, timeout=300, mutating=True)
        if not r.ok:
            ui.err(f"{label} chunk {idx} write failed: {r.err or r.out}")
            return False
    return True


def _print_openwrt_summary(sw) -> bool:
    compat = sw.run("tr '\\0' ' ' < /proc/device-tree/compatible 2>/dev/null || true", timeout=15).out.strip()
    if "comtrend,jrdu4311" not in compat:
        ui.err(f"Unexpected OpenWrt device compatible: {compat!r}")
        return False
    ui.ok(f"Board compatible: {compat}")
    ecc_fail = sw.run("cat /sys/class/mtd/mtd9/ecc_failures 2>/dev/null || echo ?", timeout=15).out.strip()
    corr_bits = sw.run("cat /sys/class/mtd/mtd9/corrected_bits 2>/dev/null || echo ?", timeout=15).out.strip()
    ok_ecc = ecc_fail == "0"
    (ui.ok if ok_ecc else ui.err)(f"mtd9 (ubi) ecc_failures={ecc_fail}, corrected_bits={corr_bits}")
    poe_r = sw.run("ubus call jrdu.poe status 2>/dev/null || true", timeout=20).out.strip()
    if poe_r:
        try:
            poe = json.loads(poe_r)
            if poe.get("ok"):
                ui.ok(f"PoE MCU FW={poe.get('mcu', {}).get('fw')} ok=true")
        except json.JSONDecodeError:
            pass
    return ok_ecc


def _read_backup_mtd4_sha256(bdir: Path) -> str | None:
    manifest_path = bdir / "manifest.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            sha = manifest.get("files", {}).get("mtd4.bin", {}).get("sha256")
            if isinstance(sha, str) and len(sha) == 64:
                return sha
        except (OSError, json.JSONDecodeError, AttributeError):
            pass
    mtd4_path = bdir / "mtd4.bin"
    if mtd4_path.is_file():
        return sha256_file(mtd4_path)
    return None


def run_install_openwrt(
    binaries_dir: Path,
    *,
    backup_dir: Path | None = None,
    iface: str | None = None,
    stock_user: str = "root",
    stock_password: str = "",
    experimental_r108: bool = False,
    dry_run: bool = False,
) -> bool:
    ui.header("INSTALL OPENWRT TO BANK 2 (ZERO-UART)")

    ui.step(1, f"Validating OpenWrt binaries in {binaries_dir}")
    try:
        bins, bin_info = validate_binaries_dir(binaries_dir)
    except InstallError as e:
        ui.err(str(e))
        return False
    k_bytes = bins.kernel_cr6c.read_bytes()
    u_bytes = bins.factory_ubi.read_bytes()
    ui.ok(f"kernel : {bins.kernel_cr6c.name} ({bin_info['kernel']['size']} B, sum16=0)")
    ui.ok(f"ubi    : {bins.factory_ubi.name} ({bin_info['ubi']['size']} B, {bin_info['ubi']['pebs']} PEBs)")
    if bins.sha256sums:
        ui.ok("sha256sums verified")

    if dry_run:
        ui.dry(f"detect device on {iface or '<auto>'} (auto-provision if VLAN 960), run v2r/BBT & hsqs gates")
        ui.dry(f"stream backup mtd1..mtd11 + hw.bin + boot-cfg -> {backup_dir or './jrdu-stock-backup-<timestamp>'}")
        ui.dry(f"flash_erase /dev/mtd7 {UBI_MTD7_OFFSET:#x} {UBI_MTD7_BLOCKS} && write {bins.factory_ubi.name}")
        ui.dry(f"flash_erase /dev/mtd6 0 0 && write {bins.kernel_cr6c.name}")
        if experimental_r108:
            ui.dry(
                "killall timelycheck; boot-cfg set_bootrstop 1 / set_cnt 0 / [skip set_boot_max_cnt 255 on R1.0.8] / set_fw_dual 0 / set_bank 1; reboot"
            )
        else:
            ui.dry("killall timelycheck; boot-cfg set_bootrstop 1 / set_cnt 0 / set_boot_max_cnt 255 / set_fw_dual 0 / set_bank 1; reboot")
        ui.dry("verify OpenWrt at http://192.168.10.1")
        return True

    with hostnet.AliasManager(iface, dry_run=dry_run) as aliases:
        ui.step(2, "Detecting connected switch state")
        if not aliases.ensure_alias(hostnet.STOCK_ALIAS):
            return False
        aliases.ensure_alias(hostnet.OPENWRT_ALIAS)

        sw_owrt = sshx.connect_openwrt(hostnet.OPENWRT_IP)
        if sw_owrt is not None:
            ui.ok("Switch is ALREADY running OpenWrt at 192.168.10.1 (flash untouched).")
            _print_openwrt_summary(sw_owrt)
            aliases.keep_alias(hostnet.OPENWRT_ALIAS)
            ui.info("Use LuCI (http://192.168.10.1 -> System -> Backup / Flash Firmware) or `sysupgrade` for upgrades.")
            return True

        # Check untagged stock vs factory VLAN 960
        if not hostnet.ping_once(hostnet.STOCK_IP, timeout=1) and not sshx.tcp_open(hostnet.STOCK_IP, 22, 1.0):
            vname = aliases.vlan_up(hostnet.FACTORY_VLAN, hostnet.STOCK_ALIAS)
            on_vlan = False
            if vname:
                try:
                    on_vlan = (
                        hostnet.ping_once(hostnet.STOCK_IP, timeout=2)
                        or sshx.tcp_open(hostnet.STOCK_IP, 80, 1.0)
                        or sshx.tcp_open(hostnet.STOCK_IP, 22, 1.0)
                    )
                finally:
                    aliases.vlan_down(vname)
            if on_vlan:
                ui.warn("Detected a factory stock unit on VLAN 960. Running provision...")
                if not provision.run_provision(
                    iface=aliases.iface, stock_user=stock_user, stock_password=stock_password, dry_run=dry_run
                ):
                    return False
                aliases.ensure_alias(hostnet.STOCK_ALIAS)
        elif hostnet.ping_once(hostnet.STOCK_IP, timeout=1) and not sshx.tcp_open(hostnet.STOCK_IP, 22, 1.0):
            ui.warn("Unit responds on 192.168.33.1 with SSH closed. Running provision...")
            if not provision.run_provision(
                iface=aliases.iface, stock_user=stock_user, stock_password=stock_password, dry_run=dry_run
            ):
                return False
            aliases.ensure_alias(hostnet.STOCK_ALIAS)

        sw = sshx.connect_stock(hostnet.STOCK_IP, user=stock_user, password=stock_password, dry_run=dry_run)
        if sw is None:
            ui.err("Could not connect to Stock Bank 0 SSH at 192.168.33.1 (verify password & cabling).")
            return False

        ui.step(3, "Running Stock Bank 0 compatibility & pre-flight gates (read-only)")
        report = compat.probe_stock_compat(sw, experimental_r108=experimental_r108)
        compat.print_compat_report(report)
        if not report.compatible:
            ui.err("Aborting safely before any backup or flash write.")
            return False
        skip_maxcnt = report.experimental_r108 and not report.maxcnt_supported

        # v2r (0x100000) & BBT (0x160000) gate via seekable /dev/mtdblock0 (>= 1 MiB only, never < 1 MiB)
        v2r_bytes = sw.read_bytes("dd if=/dev/mtdblock0 bs=2048 skip=512 count=2 2>/dev/null", timeout=30)
        bbt_bytes = sw.read_bytes("dd if=/dev/mtdblock0 bs=2048 skip=704 count=1 2>/dev/null", timeout=30)
        if not v2r_bytes or not bbt_bytes:
            ui.err("Failed to read v2r/BBT tables from /dev/mtdblock0.")
            return False
        try:
            conflicts = check_v2r_bbt(v2r_bytes, bbt_bytes)
        except InstallError as e:
            ui.err(str(e))
            return False
        if conflicts:
            ui.err("Bad-block remap detected in Bank 2 (blocks 384..639 / 0x03000000..0x05000000):")
            for c in conflicts:
                ui.err(f"  - {c}")
            ui.info("Aborting safely before any flash write. Use the UART/TFTP fallback in INSTALL-UART.md.")
            return False
        ui.ok("v2r/BBT gate passed: 0 bad-block remaps across Bank 2")

        stub_head = sw.read_bytes("dd if=/dev/mtdblock7 bs=4096 count=1 2>/dev/null", timeout=20)
        if not stub_head:
            ui.err("Failed to read /dev/mtdblock7 header.")
            return False
        try:
            stub_meta = parse_hsqs_stub(stub_head)
            signed_len = stub_meta["signed_len"]
            blocks_4k = (signed_len + 4095) // 4096
            stub_signed = sw.read_bytes(f"dd if=/dev/mtdblock7 bs=4096 count={blocks_4k} 2>/dev/null", timeout=120)
            if not stub_signed or len(stub_signed) < signed_len:
                ui.err("Failed to read full rootfs2 hsqs signed span.")
                return False
            parse_hsqs_stub(stub_signed[:signed_len])
        except InstallError as e:
            ui.err(f"Bank 2 rootfs2 stub verification failed: {e}")
            return False

        stub_md5 = mtdblock_exact_md5(sw, 7, STUB_MAX_BYTES, timeout=180)
        mtd2_md5 = mtdblock_exact_md5(sw, 2, PARTITIONS["linux"]["size"], timeout=120)
        mtd3_md5 = mtdblock_exact_md5(sw, 3, PARTITIONS["rootfs"]["size"], timeout=240)
        if not stub_md5 or not mtd2_md5 or not mtd3_md5:
            ui.err("Failed to read baseline MD5s.")
            return False
        ui.ok(f"Stock rootfs2 stub verified (hsqs signed_len={signed_len} B, sum16=0)")

        ui.step(4, "Off-device safe NAND backup (mtd1..mtd11 + hw.bin + boot-cfg)")
        bdir = (backup_dir or Path(time.strftime("jrdu-stock-backup-%Y%m%d-%H%M%S"))).expanduser().resolve()
        if not backup_stock_safe(sw, bdir, dry_run=dry_run, live_mtd2_md5=mtd2_md5, live_mtd3_md5=mtd3_md5):
            return False
        mtd4_sha = _read_backup_mtd4_sha256(bdir)

        ui.step(5, "Flashing Bank 2 (UBI at mtd7 +0xA00000 first, kernel.cr6c at mtd6 last)")
        if not sw.run(f"flash_erase /dev/mtd7 {UBI_MTD7_OFFSET:#x} {UBI_MTD7_BLOCKS}", timeout=300, mutating=True).ok:
            ui.err("flash_erase /dev/mtd7 failed")
            return False
        if not _flash_chunked_mtdblock(sw, label="ubi", mtd_num=7, data=u_bytes, block_offset=UBI_SEEK_BLOCKS, pad_ff=False):
            return False
        got_ubi = sw.run(
            f"dd if=/dev/mtdblock7 bs={ERASEBLOCK_SIZE} skip={UBI_SEEK_BLOCKS} count={bin_info['ubi']['pebs']} 2>/dev/null | md5sum",
            timeout=180,
        )
        if not got_ubi.ok or got_ubi.out.split()[0] != bin_info["ubi"]["md5"]:
            ui.err("UBI read-back MD5 mismatch; bootbank still 0.")
            return False
        if mtdblock_exact_md5(sw, 7, STUB_MAX_BYTES, timeout=180) != stub_md5:
            ui.err("CRITICAL: mtd7 lower 10 MiB stub changed; NOT activating Bank 2!")
            return False
        ui.ok("mtd7 UBI verified & lower 10 MiB stub untouched")

        if not sw.run("flash_erase /dev/mtd6 0 0", timeout=300, mutating=True).ok:
            ui.err("flash_erase /dev/mtd6 failed")
            return False
        if not _flash_chunked_mtdblock(sw, label="kernel", mtd_num=6, data=k_bytes, block_offset=0, pad_ff=True):
            return False
        if mtdblock_exact_md5(sw, 6, len(k_bytes), timeout=120) != bin_info["kernel"]["md5"]:
            ui.err("kernel read-back MD5 mismatch; bootbank still 0.")
            return False
        if mtdblock_exact_md5(sw, 2, PARTITIONS["linux"]["size"], timeout=120) != mtd2_md5:
            ui.err("CRITICAL: Bank 1 mtd2 MD5 changed; refusing boot-cfg switch.")
            return False
        ui.ok("mtd6 kernel verified & Stock Bank 1 untouched")

        ui.step(6, "Updating CFG via boot-cfg and rebooting into Bank 2")
        sw.run("killall timelycheck 2>/dev/null || true", timeout=15, mutating=True)
        if skip_maxcnt:
            ui.warn("Experimental legacy boot-cfg mode: skipping `boot-cfg set_boot_max_cnt 255` (relying on `set_fw_dual 0`).")
            bcfg_cmds: tuple[str, ...] = (
                "boot-cfg set_bootrstop 1",
                "boot-cfg set_cnt 0",
                "boot-cfg set_fw_dual 0",
                "boot-cfg set_bank 1",
            )
            want_cfg = {"bootmode": 0, "bootbank": 1, "bootcnt": 0, "is_boot_stop": 1, "is_fw_dual_image": 0}
        else:
            bcfg_cmds = (
                "boot-cfg set_bootrstop 1",
                "boot-cfg set_cnt 0",
                "boot-cfg set_boot_max_cnt 255",
                "boot-cfg set_fw_dual 0",
                "boot-cfg set_bank 1",
            )
            want_cfg = {"bootmode": 0, "bootbank": 1, "bootcnt": 0, "bootmaxcnt": 255, "is_boot_stop": 1, "is_fw_dual_image": 0}

        for cmd in bcfg_cmds:
            if not sw.run(cmd, timeout=20, mutating=True).ok:
                sw.run("boot-cfg set_bank 0 && boot-cfg set_cnt 0", timeout=20, mutating=True)
                ui.err(f"{cmd} failed; restored bootbank=0.")
                return False

        try:
            cfg1 = bootcfg.parse_bootcfg_get_all(sw.run("boot-cfg get_all", timeout=15).out)
            cfg2 = bootcfg.parse_bootcfg_get_all(sw.run("boot-cfg get_all", timeout=15).out)
        except RuntimeError as e:
            sw.run("boot-cfg set_bank 0 && boot-cfg set_cnt 0", timeout=20, mutating=True)
            ui.err(f"{e}; restored bootbank=0.")
            return False
        if any(cfg1[k] != v or cfg2[k] != v for k, v in want_cfg.items()):
            sw.run("boot-cfg set_bank 0 && boot-cfg set_cnt 0", timeout=20, mutating=True)
            ui.err("boot-cfg double verification failed; restored bootbank=0.")
            return False
        ui.ok("boot-cfg double-verified")
        sw.run("sync && reboot", timeout=15, mutating=True)

        ui.step(7, "Verifying OpenWrt over Ethernet (192.168.10.1)")
        time.sleep(10)
        deadline = time.time() + 90
        sw_new = None
        while time.time() < deadline:
            aliases.reapply_alias(hostnet.OPENWRT_ALIAS)
            sw_new = sshx.connect_openwrt(hostnet.OPENWRT_IP)
            if sw_new is not None:
                break
            time.sleep(2.0)
        if sw_new is None:
            ui.err("Timed out waiting for OpenWrt at 192.168.10.1 (see INSTALL-UART.md for recovery).")
            return False

        ok = _print_openwrt_summary(sw_new)
        if ok:
            aliases.keep_alias(hostnet.OPENWRT_ALIAS)
            ui.header("OPENWRT INSTALLED & VERIFIED")
            ui.ok("LuCI Web UI : http://192.168.10.1 (root, no password yet — run `passwd` immediately!)")
            ui.ok(f"Host alias  : {hostnet.OPENWRT_ALIAS} left active on {aliases.iface} for browser access")
            ui.ok(f"Backup dir  : {bdir} (manifest.json)")
            if mtd4_sha:
                ui.ok(f"mtd4 (boot2): SHA-256 {mtd4_sha}")
            if skip_maxcnt:
                ui.warn("Legacy boot-cfg verification: please confirm 12 consecutive reboots stay on OpenWrt (bootcnt > 10) and report the result + mtd4.bin SHA-256 above.")
        return ok

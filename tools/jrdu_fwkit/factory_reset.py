# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
"""Manifest-verified stock factory-reset (restores mtd6/7/8/10 + hw.bin from user backup)."""
from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path

from . import bootcfg, hostnet, sshx, ui
from .backup import mtdblock_exact_md5
from .checksum import md5_bytes, md5_file, sha256_file
from .partitions import FACTORY_RESET_PARTS, PARTITIONS

CHUNK_SIZE = 1 << 20
REMOTE_CHUNK = "/tmp/.jrdu_factory_reset_chunk"


class FactoryResetError(RuntimeError):
    """Raised when backup manifest validation or pre-flight checks fail."""


def validate_backup_manifest(backup_dir: Path) -> dict[str, Path]:
    """Validate <backup_dir>/manifest.json and verify SHA-256 + exact sizes of mtd6/7/8/10 + hw.bin."""
    root = backup_dir.expanduser().resolve()
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        raise FactoryResetError(f"Missing manifest.json in backup directory: {root}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        raise FactoryResetError(f"Could not parse {manifest_path}: {e}") from e

    files_meta = manifest.get("files")
    if not isinstance(files_meta, dict):
        raise FactoryResetError(f"{manifest_path} is missing a valid 'files' dictionary")

    sources: dict[str, Path] = {}
    for part in FACTORY_RESET_PARTS:
        mtd_num = PARTITIONS[part]["mtd"]
        expected_size = PARTITIONS[part]["size"]
        fname = f"mtd{mtd_num}.bin"
        meta = files_meta.get(fname)
        if not isinstance(meta, dict) or not meta.get("sha256"):
            raise FactoryResetError(f"{manifest_path} missing SHA-256 entry for {fname}")
        path = root / fname
        if not path.is_file():
            raise FactoryResetError(f"Missing backup file: {path}")
        got_size = path.stat().st_size
        if got_size != expected_size:
            raise FactoryResetError(f"{fname}: size {got_size} B != expected {expected_size} B")
        got_sha = sha256_file(path)
        want_sha = str(meta["sha256"]).lower()
        if got_sha != want_sha:
            raise FactoryResetError(f"{fname}: SHA-256 mismatch ({got_sha} != {want_sha})")
        sources[part] = path

    hw_meta = files_meta.get("hw.bin")
    if not isinstance(hw_meta, dict) or not hw_meta.get("sha256"):
        raise FactoryResetError(f"{manifest_path} missing SHA-256 entry for hw.bin")
    hw_path = root / "hw.bin"
    if not hw_path.is_file() or hw_path.stat().st_size == 0:
        raise FactoryResetError(f"Missing or empty backup file: {hw_path}")
    got_hw_sha = sha256_file(hw_path)
    want_hw_sha = str(hw_meta["sha256"]).lower()
    if got_hw_sha != want_hw_sha:
        raise FactoryResetError(f"hw.bin: SHA-256 mismatch ({got_hw_sha} != {want_hw_sha})")
    sources["hw.bin"] = hw_path
    return sources


def _check_stock_layout(sw) -> bool:
    mtd = sw.run("cat /proc/mtd", timeout=15)
    if not mtd.ok:
        ui.err("Could not read /proc/mtd; refusing to write flash.")
        return False
    sizes = {
        int(num): int(sz, 16)
        for num, sz in re.findall(r"^mtd(\d+):\s+([0-9a-fA-F]+)", mtd.out, re.M)
    }
    for part in FACTORY_RESET_PARTS:
        num = PARTITIONS[part]["mtd"]
        exp = PARTITIONS[part]["size"]
        if sizes.get(num) != exp:
            ui.err(f"mtd{num} ({part}) size is {sizes.get(num)!r}, expected {exp}; refusing.")
            return False
    ui.ok("Device /proc/mtd layout matches expected Stock JRDU4311 table")
    return True


def _restore_partition(sw, part: str, source: Path) -> bool:
    mtd = PARTITIONS[part]["mtd"]
    block_size = 65536
    expected_size = PARTITIONS[part]["size"]
    ui.step(part, f"erasing mtd{mtd} and restoring verified {source.name}")
    er = sw.run(f"flash_erase /dev/mtd{mtd} 0 0", mutating=True, timeout=300)
    if not er.ok:
        ui.err(f"flash_erase /dev/mtd{mtd} failed: {er.err or er.out}")
        return False
    with tempfile.TemporaryDirectory(prefix="jrdu-reset-") as tdir:
        cpath = Path(tdir) / "chunk.bin"
        with source.open("rb") as f:
            offset = 0
            while chunk := f.read(CHUNK_SIZE):
                cpath.write_bytes(chunk)
                if not sw.push_file(cpath, REMOTE_CHUNK, timeout=120):
                    return False
                want_md5 = md5_bytes(chunk)
                if not sw.dry_run and sw.md5(REMOTE_CHUNK) != want_md5:
                    ui.err(f"Staged {part} chunk MD5 mismatch at offset {offset}")
                    return False
                blocks = len(chunk) // block_size
                seek_blocks = offset // block_size
                wr = sw.run(
                    f"dd if={REMOTE_CHUNK} of=/dev/mtdblock{mtd} bs={block_size} "
                    f"count={blocks} seek={seek_blocks} conv=notrunc && sync && rm -f {REMOTE_CHUNK}",
                    mutating=True,
                    timeout=180,
                )
                if not wr.ok:
                    ui.err(f"Write to mtd{mtd} failed at offset {offset}: {wr.err or wr.out}")
                    return False
                offset += len(chunk)
    if not sw.dry_run:
        want_full = md5_file(source)
        got_full = mtdblock_exact_md5(sw, mtd, expected_size, timeout=300)
        if got_full != want_full:
            ui.err(f"Read-back MD5 mismatch on mtd{mtd} ({got_full} != {want_full})")
            return False
    ui.ok(f"mtd{mtd} ({part}) restored and read-back MD5 verified")
    return True


def run_factory_reset(
    backup_dir: Path,
    *,
    host: str = hostnet.STOCK_IP,
    iface: str | None = None,
    stock_user: str = "root",
    stock_password: str = "",
    yes: bool = False,
    dry_run: bool = False,
) -> bool:
    ui.header("FACTORY RESET / STOCK RESTORE")
    try:
        sources = validate_backup_manifest(backup_dir)
    except FactoryResetError as e:
        ui.err(str(e))
        return False

    for k, p in sources.items():
        ui.ok(f"Verified backup source {k}: {p.name} ({p.stat().st_size} B)")
    ui.info("Will restore ONLY mtd6, mtd7, mtd8, mtd10, and /hw_setting/hw.bin.")
    ui.info("Bank 0, bootloaders, CFG, and calibration partitions are NEVER touched.")

    if dry_run:
        for part in FACTORY_RESET_PARTS:
            ui.dry(f"flash_erase & restore {part} (mtd{PARTITIONS[part]['mtd']}) from {sources[part]}")
        ui.dry(f"restore /hw_setting/hw.bin from {sources['hw.bin']} and reboot")
        return True

    if not (yes or ui.confirm("Proceed with stock factory restore from verified backup?", default=False, destructive=True)):
        ui.warn("Factory restore cancelled.")
        return False

    with hostnet.AliasManager(iface, dry_run=dry_run) as aliases:
        if host == hostnet.STOCK_IP and not aliases.ensure_alias(hostnet.STOCK_ALIAS):
            return False
        sw = sshx.connect_stock(host, user=stock_user, password=stock_password, dry_run=dry_run)
        if sw is None:
            ui.err(f"Could not connect to Stock Bank 0 SSH at {host}.")
            return False

        if bootcfg.running_bank(sw) != 0:
            ui.err("Switch must be running Stock Bank 0 (root=/dev/mtdblock3) before factory-reset.")
            return False
        if not _check_stock_layout(sw):
            return False

        try:
            for part in ("linux2", "rootfs2"):
                if not _restore_partition(sw, part, sources[part]):
                    return False

            for mp in ("/var/tmp/fwbackup", "/var/tmp/data"):
                um = sw.run(f"umount {mp}", mutating=True, timeout=30)
                if not um.ok:
                    ui.err(f"Could not unmount {mp}: {um.err or um.out}")
                    return False
            mounts = sw.run("cat /proc/mounts", timeout=15).out
            if " /var/tmp/data " in mounts or " /var/tmp/fwbackup " in mounts:
                ui.err("mtd8/mtd10 still mounted; refusing to erase.")
                return False

            for part in ("data", "fw-backup"):
                if not _restore_partition(sw, part, sources[part]):
                    return False

            hw_src = sources["hw.bin"]
            if not sw.push_file(hw_src, REMOTE_CHUNK, timeout=120):
                return False
            want_hw = md5_file(hw_src)
            if sw.md5(REMOTE_CHUNK) != want_hw:
                ui.err("Staged hw.bin MD5 mismatch.")
                return False
            r_hw = sw.run(
                f"test -d /hw_setting && test ! -L /hw_setting/hw.bin && "
                f"cat {REMOTE_CHUNK} > /hw_setting/hw.bin && chmod 775 /hw_setting/hw.bin && sync && rm -f {REMOTE_CHUNK}",
                mutating=True,
                timeout=60,
            )
            if not r_hw.ok or sw.md5("/hw_setting/hw.bin") != want_hw:
                ui.err("Failed to restore/verify /hw_setting/hw.bin.")
                return False
            ui.ok("Restored and verified /hw_setting/hw.bin")

            sw.run("sync && reboot", mutating=True, timeout=15)
            ui.ok("Stock restore complete and reboot triggered.")
            return True
        finally:
            sw.run(f"rm -f {REMOTE_CHUNK}", mutating=True, timeout=10)

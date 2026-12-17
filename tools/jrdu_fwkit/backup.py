# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
"""Safe off-device Stock NAND backup (mtd1..mtd11 + hw.bin + boot-cfg, skipping mtd0)."""
from __future__ import annotations

import json
import re
import shlex
import time
from pathlib import Path

from . import ui
from .checksum import md5_bytes, md5_file, sha256_file
from .partitions import BACKUP_PART_NAMES, ERASEBLOCK_SIZE, HW_FILES, PARTITIONS

CHUNK_SIZE = 1 << 20  # 1 MiB max /tmp footprint when live-RW remount,ro is busy


def mtdblock_exact_md5(sw, mtd_num: int, total_bytes: int, timeout: int = 180) -> str | None:
    full_blocks = total_bytes // ERASEBLOCK_SIZE
    tail = total_bytes % ERASEBLOCK_SIZE
    parts = []
    if full_blocks:
        parts.append(f"dd if=/dev/mtdblock{mtd_num} bs={ERASEBLOCK_SIZE} count={full_blocks} 2>/dev/null")
    if tail:
        parts.append(
            f"dd if=/dev/mtdblock{mtd_num} bs=1 skip={full_blocks * ERASEBLOCK_SIZE} count={tail} 2>/dev/null"
        )
    cmd = "{ " + "; ".join(parts) + "; } | md5sum"
    r = sw.run(cmd, timeout=timeout)
    return r.out.split()[0] if r.ok and r.out else None


def parse_rw_mtd_mounts(mounts_text: str) -> dict[int, tuple[str, str]]:
    rw_mounts: dict[int, tuple[str, str]] = {}
    for line in mounts_text.splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        dev, mp, fstype, opts = parts[:4]
        m = re.match(r"^/dev/mtd(?:block)?(\d+)$", dev)
        if m and "rw" in opts.split(","):
            rw_mounts[int(m.group(1))] = (mp, fstype)
    return rw_mounts


def _pull_via_tmp_chunks(sw, mtd_num: int, size: int, dest: Path) -> bool:
    """Pull mtdblock in 1 MiB MD5-verified /tmp snapshots (max 1 MiB RAM usage)."""
    if size % ERASEBLOCK_SIZE != 0:
        ui.err(f"mtd{mtd_num} size {size} not aligned to {ERASEBLOCK_SIZE}")
        return False
    tmp_part = dest.with_name(dest.name + ".part")
    tmp_remote = "/tmp/.jrdu_bak_chunk"
    total_blocks = size // ERASEBLOCK_SIZE
    blocks_per_chunk = CHUNK_SIZE // ERASEBLOCK_SIZE
    blk_pos = 0
    try:
        with tmp_part.open("wb") as out_f:
            while blk_pos < total_blocks:
                cnt = min(blocks_per_chunk, total_blocks - blk_pos)
                expect_bytes = cnt * ERASEBLOCK_SIZE
                snap = sw.run(
                    f"dd if=/dev/mtdblock{mtd_num} bs={ERASEBLOCK_SIZE} skip={blk_pos} count={cnt} "
                    f"of={tmp_remote} 2>/dev/null && md5sum {tmp_remote}",
                    timeout=180,
                )
                if not snap.ok or not snap.out:
                    ui.err(f"Snapshot of mtd{mtd_num} block {blk_pos} failed: {snap.err or snap.out}")
                    return False
                want_md5 = snap.out.split()[0]
                chunk = sw.read_bytes(f"cat {tmp_remote}", timeout=180)
                sw.run(f"rm -f {tmp_remote}", timeout=15)
                if chunk is None or len(chunk) != expect_bytes:
                    ui.err(f"Short chunk read on mtd{mtd_num}: got {len(chunk) if chunk else 0}, expected {expect_bytes}")
                    return False
                if md5_bytes(chunk) != want_md5:
                    ui.err(f"SSH transfer MD5 mismatch on mtd{mtd_num} block {blk_pos}")
                    return False
                out_f.write(chunk)
                blk_pos += cnt
        tmp_part.replace(dest)
        return True
    finally:
        sw.run(f"rm -f {tmp_remote}", timeout=15)
        tmp_part.unlink(missing_ok=True)


def backup_stock_safe(
    sw,
    backup_dir: Path,
    *,
    dry_run: bool = False,
    live_mtd2_md5: str | None = None,
    live_mtd3_md5: str | None = None,
) -> bool:
    """Stream mtd1..mtd11 (never mtd0) + /hw_setting/hw.bin + boot-cfg into backup_dir with manifest.json."""
    bdir = backup_dir.expanduser().resolve()
    if dry_run:
        ui.dry(f"stream mtd1..mtd11 (skipping mtd0) + hw.bin + boot-cfg -> {bdir}")
        return True

    bdir.mkdir(parents=True, exist_ok=True)
    ui.info(f"Backing up safe stock partitions mtd1..mtd11 to {bdir} (skipping mtd0 <1 MiB BCH region)")

    # Stop timelycheck so it cannot mutate mtd9 (CFG) mid-backup
    sw.run("killall timelycheck 2>/dev/null || true", timeout=15, mutating=True)
    rw_mounts = parse_rw_mtd_mounts(sw.run("cat /proc/mounts", timeout=15).out)

    manifest_files: dict[str, dict] = {}
    sha_lines: list[str] = []
    live_md5_known = {k: v for k, v in ((2, live_mtd2_md5), (3, live_mtd3_md5)) if v}

    for idx, name in enumerate(BACKUP_PART_NAMES, 1):
        info = PARTITIONS[name]
        mtd_num = info["mtd"]
        size = info["size"]
        fname = f"mtd{mtd_num}.bin"
        dest = bdir / fname

        rw_info = rw_mounts.get(mtd_num)
        remounted_ro = False
        use_snapshot = False
        try:
            if rw_info is not None:
                mp, fstype = rw_info
                sw.run("sync", timeout=30)
                if sw.run(f"mount -o remount,ro {shlex.quote(mp)}", timeout=30, mutating=True).ok:
                    remounted_ro = True
                    ui.info(f"[{idx}/{len(BACKUP_PART_NAMES)}] Froze {mp} ({fstype}) read-only for {fname}")
                else:
                    use_snapshot = True
                    ui.warn(
                        f"[{idx}/{len(BACKUP_PART_NAMES)}] mtd{mtd_num} ({name} on {mp}) busy on remount,ro; "
                        "using 1 MiB MD5-verified /tmp snapshots."
                    )

            ui.info(f"[{idx}/{len(BACKUP_PART_NAMES)}] Pulling mtd{mtd_num} ({name}, {ui.human_size(size)})...")
            if use_snapshot:
                if not _pull_via_tmp_chunks(sw, mtd_num, size, dest):
                    return False
                local_md5 = md5_file(dest)
            else:
                cmd = f"dd if=/dev/mtdblock{mtd_num} bs=65536 count={size // 65536} 2>/dev/null"
                if not sw.pull_to_file(cmd, dest, expect_size=size, timeout=300):
                    return False
                local_md5 = md5_file(dest)
                remote_md5 = live_md5_known.get(mtd_num) or mtdblock_exact_md5(sw, mtd_num, size, timeout=300)
                if remote_md5 != local_md5:
                    ui.err(f"{fname} read-back MD5 mismatch ({local_md5} != {remote_md5})")
                    return False
        finally:
            if remounted_ro and rw_info is not None:
                sw.run("sync", timeout=30)
                sw.run(f"mount -o remount,rw {shlex.quote(rw_info[0])}", timeout=30, mutating=True)

        local_sha = sha256_file(dest)
        sha_lines.append(f"{local_sha}  {fname}")
        manifest_files[fname] = {"partition": name, "size": size, "md5": local_md5, "sha256": local_sha}
        ui.ok(f"{fname} ({name}, {ui.human_size(size)}): SHA-256 {local_sha[:12]}...")

    for hf in HW_FILES:
        data = sw.read_bytes(f"test -f /hw_setting/{hf} && cat /hw_setting/{hf}", timeout=30)
        if data is not None:
            (bdir / hf).write_bytes(data)
            hw_sha = sha256_file(bdir / hf)
            sha_lines.append(f"{hw_sha}  {hf}")
            manifest_files[hf] = {"size": len(data), "md5": md5_bytes(data), "sha256": hw_sha}
            ui.ok(f"/hw_setting/{hf} ({len(data)} B)")
    if not (bdir / "hw.bin").is_file():
        ui.err("Failed to back up /hw_setting/hw.bin")
        return False

    cfg_txt = sw.run("boot-cfg get_all", timeout=15).out
    mtd_txt = sw.run("cat /proc/mtd", timeout=15).out
    (bdir / "boot-cfg-get_all.txt").write_text(cfg_txt + "\n", encoding="utf-8")
    (bdir / "proc_mtd.txt").write_text(mtd_txt + "\n", encoding="utf-8")
    (bdir / "SHA256SUMS").write_text("\n".join(sha_lines) + "\n", encoding="utf-8")
    manifest_obj = {
        "schema": 1,
        "backed_up_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "switch_ip": sw.ip,
        "proc_mtd": mtd_txt,
        "files": manifest_files,
        "note": "mtd0 (<1 MiB HW-BCH) omitted to avoid Stock Linux 3.10 panic",
    }
    (bdir / "manifest.json").write_text(json.dumps(manifest_obj, indent=2), encoding="utf-8")
    ui.ok(f"Backup complete in {bdir} (mtd1..mtd11 + hw.bin + boot-cfg + manifest.json)")
    return True

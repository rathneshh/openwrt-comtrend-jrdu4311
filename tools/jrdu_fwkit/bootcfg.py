# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
"""Boot configuration (hwbt / boot-cfg) read and parse helpers."""
from __future__ import annotations

import re
from pathlib import Path

from .partitions import CFG_READ


def parse_cfg(b: bytes | None) -> dict | None:
    if not b or len(b) < 77 or b[:4] != b"hwbt":
        return None
    return {
        "version": b[4:8].hex(),
        "bank": b[8],
        "maxcnt": b[9],
        "cnt": b[10],
        "dual": b[76],
    }


def read_cfg(sw) -> dict | None:
    return parse_cfg(sw.read_bytes(f"dd if=/dev/mtdblock9 bs={CFG_READ} count=1 2>/dev/null", timeout=30))


def running_bank(sw) -> int | None:
    cmdline = sw.run("cat /proc/cmdline", timeout=15).out
    m = re.search(r"root=/dev/mtdblock(\d+)", cmdline)
    if not m:
        return None
    return {3: 0, 7: 1}.get(int(m.group(1)))


def active_bank_setting(sw) -> tuple[int | None, str]:
    out = sw.run("boot-cfg get_bank", timeout=15).out
    m = re.search(r"\b([01])\b", out)
    return (int(m.group(1)) if m else None), out


def parse_bootcfg_get_all(text: str) -> dict[str, int]:
    parsed: dict[str, int] = {}
    for line in text.splitlines():
        m = re.match(r"^\s*([A-Za-z0-9_]+)\s*=\s*(\d+)\b", line)
        if m:
            parsed[m.group(1)] = int(m.group(2))
    required = ("bootmode", "bootbank", "bootcnt", "bootmaxcnt", "is_boot_stop", "is_fw_dual_image")
    missing = [k for k in required if k not in parsed]
    if missing:
        raise RuntimeError(f"boot-cfg get_all output missing keys: {', '.join(missing)}")
    return parsed


def backup_cfg_block(sw, dest_file: Path) -> bool:
    raw = sw.read_bytes(f"dd if=/dev/mtdblock9 bs={CFG_READ} count=1 2>/dev/null", timeout=30)
    if not raw or len(raw) < 77:
        return False
    dest_file.parent.mkdir(parents=True, exist_ok=True)
    dest_file.write_bytes(raw)
    return True

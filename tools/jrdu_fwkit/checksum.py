# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
"""Checksums used by Realtek U-Boot validation and general file hashing."""
from __future__ import annotations

import array
import hashlib
import sys
from pathlib import Path


def md5_file(path: Path | str) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def md5_bytes(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()


def sha256_file(path: Path | str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def sum16_be(data: bytes | bytearray | memoryview) -> int:
    """16-bit big-endian additive sum (Realtek bootloader requires this to be 0)."""
    if len(data) % 2:
        raise ValueError("data length must be even")
    a = array.array("H")
    a.frombytes(bytes(data))
    if sys.byteorder == "little":
        a.byteswap()
    return sum(a) & 0xFFFF

#!/usr/bin/env python3
"""Wrap and verify Realtek cr6c kernel images and hsqs/sqsh rootfs partitions for JRDU4311.

Derived from boot2 (check_kernel 0xa000f4b4, check_rootfs 0xa000f324,
rtk_check_bank_image 0xa000f6fc, boot_kernel 0xa000f970) and verified against
stock NAND partition dumps.
"""
from __future__ import annotations

import argparse
import hashlib
import struct
import sys
from pathlib import Path

LINUX2_MAX_BYTES = 0x600000     # mtd6/mtd7 (linux2/kernel) = 6 MiB
ROOTFS2_MAX_BYTES = 0x1A00000   # stock mtd7 (rootfs2) = 26 MiB
DEFAULT_START_ADDR = 0x82000000
DEFAULT_BURN_ADDR = 0x00900000


def sum16_be(data: bytes) -> int:
    """Compute Realtek 16-bit big-endian unsigned additive sum modulo 0x10000."""
    n = len(data)
    words = n // 2
    total = sum(struct.unpack_from(f">{words}H", data, 0)) if words else 0
    if n & 1:
        total += data[-1] << 8
    return total & 0xFFFF


def parse_cr6c(raw: bytes) -> dict:
    """Parse and validate a cr6c kernel image (or raw mtd partition dump)."""
    if len(raw) < 18:
        raise ValueError(f"file too small for cr6c header + fixup ({len(raw)} bytes)")
    magic, start_addr, burn_addr, body_len = struct.unpack_from(">4sIII", raw, 0)
    if magic not in (b"cr6c", b"cs6c"):
        raise ValueError(f"invalid magic {magic!r} (expected b'cr6c' or b'cs6c')")
    if body_len < 2:
        raise ValueError(f"invalid cr6c length {body_len:#x} (< 2)")
    end = 16 + body_len
    if end > len(raw):
        raise ValueError(f"truncated body: need {end} bytes, have {len(raw)}")
    body = raw[16:end]
    chk = sum16_be(body)
    fixup = struct.unpack_from(">H", body, body_len - 2)[0]
    payload = body[:-2]
    return {
        "magic": magic.decode("ascii"),
        "start_addr": start_addr,
        "burn_addr": burn_addr,
        "body_len": body_len,
        "payload_len": len(payload),
        "total_len": end,
        "sum16": chk,
        "fixup": fixup,
        "payload": payload,
        "sha256_image": hashlib.sha256(raw[:end]).hexdigest(),
        "sha256_payload": hashlib.sha256(payload).hexdigest(),
    }


def build_cr6c(payload: bytes, start_addr: int = DEFAULT_START_ADDR,
               burn_addr: int = DEFAULT_BURN_ADDR,
               max_bytes: int = LINUX2_MAX_BYTES) -> bytes:
    """Wrap payload bytes into a 16-byte cr6c header + body + BE16 fixup (sum16 == 0)."""
    if not payload:
        raise ValueError("empty payload")
    body = bytearray(payload)
    if len(body) & 1:
        body.append(0)
    body.extend(b"\x00\x00")
    fixup = (-sum16_be(body)) & 0xFFFF
    struct.pack_into(">H", body, len(body) - 2, fixup)
    if sum16_be(body) != 0:
        raise RuntimeError("internal error: sum16 != 0 after fixup")
    hdr = struct.pack(">4sIII", b"cr6c", start_addr, burn_addr, len(body))
    out = hdr + bytes(body)
    if max_bytes and len(out) > max_bytes:
        raise ValueError(
            f"wrapped cr6c ({len(out)} B) exceeds partition limit ({max_bytes} B)"
        )
    return out


def verify_rootfs_blob(raw: bytes, max_bytes: int = ROOTFS2_MAX_BYTES) -> dict:
    """Verify Realtek-signed hsqs/sqsh rootfs image matching boot2 check_rootfs (0xa000f324)."""
    if len(raw) < 0x286:
        raise ValueError(f"rootfs dump too small ({len(raw)} bytes)")
    magic = raw[:4]
    if magic not in (b"hsqs", b"sqsh"):
        raise ValueError(f"invalid SquashFS magic {magic!r}")
    declared_len = struct.unpack_from(">I", raw, 8)[0] + 0x282
    if declared_len > len(raw):
        raise ValueError(f"rootfs length {declared_len:#x} > file size {len(raw):#x}")
    if declared_len > max_bytes:
        raise ValueError(f"rootfs length {declared_len:#x} > max {max_bytes:#x}")
    signed = raw[:declared_len]
    chk = sum16_be(signed)
    fixup = struct.unpack_from(">H", signed, declared_len - 2)[0]
    return {
        "magic": magic.decode("ascii"),
        "declared_len": declared_len,
        "len_mod_4k": declared_len % 0x1000,
        "sum16": chk,
        "fixup": fixup,
        "sha256_signed": hashlib.sha256(signed).hexdigest(),
    }


def cmd_wrap(args: argparse.Namespace) -> int:
    in_path = Path(args.input)
    out_path = Path(args.output)
    payload = in_path.read_bytes()
    if len(payload) & 1:
        raise ValueError(
            f"input payload length {len(payload)} is odd; Realtek boot_kernel reads len-2 bytes"
        )
    start_addr = int(args.start_addr, 0)
    burn_addr = int(args.burn_addr, 0)
    wrapped = build_cr6c(payload, start_addr=start_addr, burn_addr=burn_addr)
    parsed = parse_cr6c(wrapped)
    if parsed["sum16"] != 0 or parsed["payload"] != payload:
        raise RuntimeError("round-trip self-check failed")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(wrapped)
    margin = LINUX2_MAX_BYTES - len(wrapped)
    print(f"Wrote {out_path}")
    print(f"  magic={parsed['magic']} start={parsed['start_addr']:#010x} "
          f"burn={parsed['burn_addr']:#010x} len={parsed['body_len']} ({parsed['body_len']:#x})")
    print(f"  total={parsed['total_len']} ({parsed['total_len']:#x}) B / "
          f"{LINUX2_MAX_BYTES} ({LINUX2_MAX_BYTES:#x}) B, margin={margin} ({margin:#x}) B")
    print(f"  fixup={parsed['fixup']:#06x} sum16={parsed['sum16']:#x}")
    print(f"  sha256_wrapped={parsed['sha256_image']}")
    print(f"  sha256_payload={parsed['sha256_payload']}")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    for p in args.files:
        path = Path(p)
        raw = path.read_bytes()
        info = parse_cr6c(raw)
        fits = info["total_len"] <= LINUX2_MAX_BYTES
        margin = LINUX2_MAX_BYTES - info["total_len"]
        status = "OK" if (info["sum16"] == 0 and fits) else "FAIL"
        print(f"[{status}] cr6c {path}: magic={info['magic']} "
              f"start={info['start_addr']:#010x} burn={info['burn_addr']:#010x} "
              f"len={info['body_len']:#x} ({info['body_len']} B) total={info['total_len']} B "
              f"margin_6m={margin} B fixup={info['fixup']:#06x} sum16={info['sum16']:#x} "
              f"sha256_img={info['sha256_image'][:16]}...")
        if info["payload_len"] % 2 == 0:
            rebuilt = build_cr6c(info["payload"], start_addr=info["start_addr"],
                                 burn_addr=info["burn_addr"])
            if rebuilt != raw[:info["total_len"]]:
                print(f"  [FAIL] round-trip mismatch on {path}", file=sys.stderr)
                return 1
            print(f"  [OK] round-trip byte-identical ({len(rebuilt)} B)")
        if status != "OK":
            return 1
    return 0


def cmd_verify_rootfs(args: argparse.Namespace) -> int:
    for p in args.files:
        path = Path(p)
        info = verify_rootfs_blob(path.read_bytes())
        status = "OK" if info["sum16"] == 0 else "FAIL"
        margin = ROOTFS2_MAX_BYTES - info["declared_len"]
        print(f"[{status}] rootfs {path}: magic={info['magic']} "
              f"signed_len={info['declared_len']:#x} ({info['declared_len']} B) "
              f"mod_4k={info['len_mod_4k']} margin_26m={margin} B "
              f"fixup={info['fixup']:#06x} sum16={info['sum16']:#x}")
        if status != "OK":
            return 1
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="JRDU4311 Realtek cr6c & rootfs image tool")
    sub = ap.add_subparsers(dest="cmd", required=True)

    w = sub.add_parser("wrap", help="wrap an initramfs/lzma-loader .bin into a cr6c image")
    w.add_argument("input", help="input binary (e.g. initramfs-kernel.bin)")
    w.add_argument("output", help="output .cr6c file")
    w.add_argument("--start-addr", default=f"{DEFAULT_START_ADDR:#x}")
    w.add_argument("--burn-addr", default=f"{DEFAULT_BURN_ADDR:#x}")
    w.set_defaults(func=cmd_wrap)

    v = sub.add_parser("verify", help="verify one or more cr6c files or mtd kernel dumps")
    v.add_argument("files", nargs="+")
    v.set_defaults(func=cmd_verify)

    r = sub.add_parser("verify-rootfs", help="verify Realtek hsqs/sqsh rootfs checksum")
    r.add_argument("files", nargs="+")
    r.set_defaults(func=cmd_verify_rootfs)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

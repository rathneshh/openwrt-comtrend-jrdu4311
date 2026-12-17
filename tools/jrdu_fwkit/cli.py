# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
"""CLI entry point for standalone jrdu-fwkit (strictly 4 public commands)."""
from __future__ import annotations

import argparse
from pathlib import Path

from . import __version__, backup, compat, factory_reset, hostnet, install_openwrt, provision, sshx, ui


def _add_common_stock_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--iface", default=None, help="Host Ethernet interface connected to the switch")
    p.add_argument("--stock-user", default="root", help="Stock SSH username (default: root)")
    p.add_argument("--stock-password-file", default=None, help="Path to file containing stock SSH password")
    p.add_argument("--dry-run", action="store_true", help="Print planned actions without writing to flash")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jrdu-fwkit",
        description="Standalone zero-UART OpenWrt installer, provisioner, backup, and factory-reset tool for Comtrend JRDU4311.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_chk = sub.add_parser(
        "check",
        help="Read-only compatibility check against the tested R1.0.33 reference profile (zero writes)",
    )
    p_chk.add_argument("--host", default=hostnet.STOCK_IP, help=f"Stock switch IP (default: {hostnet.STOCK_IP})")
    p_chk.add_argument(
        "--experimental-r108",
        action="store_true",
        help="Preview opt-in experimental R1.0.8 compatibility (unverified past 10 reboots)",
    )
    _add_common_stock_args(p_chk)

    p_inst = sub.add_parser(
        "install-openwrt",
        help="Install OpenWrt to Bank 2 over Ethernet (zero-UART)",
    )
    p_inst.add_argument("binaries_dir", type=Path, help="Directory containing OpenWrt kernel.cr6c, factory.ubi, and sha256sums")
    p_inst.add_argument("--backup-dir", type=Path, default=None, help="Destination directory for pre-install NAND backup")
    p_inst.add_argument(
        "--experimental-r108",
        action="store_true",
        help="Opt-in experimental support for stock R1.0.8 (skips set_boot_max_cnt 255; unverified past 10 reboots)",
    )
    _add_common_stock_args(p_inst)

    p_prov = sub.add_parser(
        "provision",
        help="Provision a factory VLAN 960 unit onto flat switching (192.168.33.1) with SSH enabled",
    )
    _add_common_stock_args(p_prov)

    p_bak = sub.add_parser(
        "backup",
        help="Stream safe stock NAND backup (mtd1..mtd11 + hw.bin + boot-cfg + manifest.json)",
    )
    p_bak.add_argument("out_dir", type=Path, help="Output directory for backup files and manifest.json")
    p_bak.add_argument("--host", default=hostnet.STOCK_IP, help=f"Stock switch IP (default: {hostnet.STOCK_IP})")
    _add_common_stock_args(p_bak)

    p_rst = sub.add_parser(
        "factory-reset",
        help="Restore stock mtd6/7/8/10 + hw.bin from a manifest-verified backup directory",
    )
    p_rst.add_argument("--backup-dir", type=Path, required=True, help="Backup directory containing manifest.json and images")
    p_rst.add_argument("--host", default=hostnet.STOCK_IP, help=f"Stock switch IP (default: {hostnet.STOCK_IP})")
    p_rst.add_argument("--yes", action="store_true", help="Skip interactive confirmation prompt")
    _add_common_stock_args(p_rst)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    stock_password = ""
    if not args.dry_run:
        try:
            stock_password = sshx.resolve_stock_password(args.stock_password_file, allow_prompt=True)
        except sshx.CredentialError as e:
            ui.err(str(e))
            return 2

    if args.command == "check":
        ok = compat.run_check(
            host=args.host,
            iface=args.iface,
            stock_user=args.stock_user,
            stock_password=stock_password,
            experimental_r108=args.experimental_r108,
            dry_run=args.dry_run,
        )
        return 0 if ok else 1

    if args.command == "install-openwrt":
        ok = install_openwrt.run_install_openwrt(
            args.binaries_dir,
            backup_dir=args.backup_dir,
            iface=args.iface,
            stock_user=args.stock_user,
            stock_password=stock_password,
            experimental_r108=args.experimental_r108,
            dry_run=args.dry_run,
        )
        return 0 if ok else 1

    if args.command == "provision":
        ok = provision.run_provision(
            iface=args.iface,
            stock_user=args.stock_user,
            stock_password=stock_password,
            dry_run=args.dry_run,
        )
        return 0 if ok else 1

    if args.command == "backup":
        if args.dry_run:
            ok = backup.backup_stock_safe(None, args.out_dir, dry_run=True)
            return 0 if ok else 1
        with hostnet.AliasManager(args.iface, dry_run=args.dry_run) as aliases:
            if args.host == hostnet.STOCK_IP and not aliases.ensure_alias(hostnet.STOCK_ALIAS):
                return 1
            sw = sshx.connect_stock(args.host, user=args.stock_user, password=stock_password, dry_run=args.dry_run)
            if sw is None:
                ui.err(f"Could not connect to Stock Bank 0 SSH at {args.host}.")
                return 1
            ok = backup.backup_stock_safe(sw, args.out_dir, dry_run=args.dry_run)
            return 0 if ok else 1

    if args.command == "factory-reset":
        ok = factory_reset.run_factory_reset(
            args.backup_dir,
            host=args.host,
            iface=args.iface,
            stock_user=args.stock_user,
            stock_password=stock_password,
            yes=args.yes,
            dry_run=args.dry_run,
        )
        return 0 if ok else 1

    return 2

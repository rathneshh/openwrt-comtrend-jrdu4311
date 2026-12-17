# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
"""Flash layout and safety allow-lists for the Comtrend JRDU4311 (128 MiB SPI-NAND)."""
from __future__ import annotations

PARTITIONS = {
    "boot":      {"mtd": 0,  "offset": 0x00000000, "size": 0x00500000, "desc": "Bootloader (<1 MiB HW-BCH)"},
    "setting":   {"mtd": 1,  "offset": 0x00500000, "size": 0x00300000, "desc": "Persistent YAFFS2 (/hw_setting)"},
    "linux":     {"mtd": 2,  "offset": 0x00800000, "size": 0x00600000, "desc": "Bank 0 kernel (stock)"},
    "rootfs":    {"mtd": 3,  "offset": 0x00E00000, "size": 0x01A00000, "desc": "Bank 0 rootfs (stock)"},
    "boot2":     {"mtd": 4,  "offset": 0x02800000, "size": 0x00500000, "desc": "Backup bootloader"},
    "setting2":  {"mtd": 5,  "offset": 0x02D00000, "size": 0x00300000, "desc": "Backup settings"},
    "linux2":    {"mtd": 6,  "offset": 0x03000000, "size": 0x00600000, "desc": "Bank 2 kernel"},
    "rootfs2":   {"mtd": 7,  "offset": 0x03600000, "size": 0x01A00000, "desc": "Bank 2 rootfs / OpenWrt UBI"},
    "data":      {"mtd": 8,  "offset": 0x05000000, "size": 0x00800000, "desc": "Runtime data (JFFS2)"},
    "CFG":       {"mtd": 9,  "offset": 0x05800000, "size": 0x00100000, "desc": "Boot configuration (hwbt)"},
    "fw-backup": {"mtd": 10, "offset": 0x05900000, "size": 0x01000000, "desc": "Factory backup (JFFS2)"},
    "MP_DATA":   {"mtd": 11, "offset": 0x06900000, "size": 0x00100000, "desc": "Factory calibration"},
}

STOCK_PART_NAMES = (
    "boot", "setting", "linux", "rootfs",
    "boot2", "setting2", "linux2", "rootfs2",
    "data", "CFG", "fw-backup", "MP_DATA",
)

# mtd0 (<1 MiB stock-boot-lo) uses 6-bit HW BCH and panics Stock Linux 3.10 if read from offset 0.
BACKUP_PART_NAMES = STOCK_PART_NAMES[1:]

# Partitions factory-reset is allowed to restore (Bank 0, bootloaders, CFG, MP_DATA are never touched).
FACTORY_RESET_PARTS = ("linux2", "rootfs2", "data", "fw-backup")

ERASEBLOCK_SIZE = 131072
PAGE_SIZE = 2048
KERNEL_MAX = PARTITIONS["linux2"]["size"]    # 6 MiB
ROOTFS_MAX = PARTITIONS["rootfs2"]["size"]   # 26 MiB
CFG_READ = 0x800
HW_FILES = ("hw.bin",)

# Building JRDU4311 OpenWrt from Scratch on Ubuntu (22.04 / 24.04)

This guide builds OpenWrt (Linux `6.18.41`, `v1.2.0` — Factory MAC, RTL8370MB Switch Offload, & LuCI Switch Features) for the **Comtrend / Jio JRDU4311** completely from scratch on **Ubuntu 22.04 LTS** or **Ubuntu 24.04 LTS**, producing standalone firmware images ready for zero-UART installation via `tools/jrdu-fwkit` (see [README.md](README.md)), UART/TFTP via `tools/jrdu-install.sh` (see [INSTALL-UART.md](INSTALL-UART.md)), or `sysupgrade`.

---

## 1. Prerequisites & Disk Space

Ensure at least **20 GiB** free disk space in your build directory (`df -h .`) and working internet access for the initial git clones and source tarballs.

Install all OpenWrt and helper prerequisites:

```sh
sudo apt update
sudo apt install -y \
  build-essential git rsync libncurses-dev zlib1g-dev gawk flex bison \
  gettext unzip bzip2 gzip wget file python3 perl
```

Verify key tool versions:

```sh
gcc --version | head -n 1
python3 --version
perl -MData::Dumper -MFindBin -MFile::Copy -MFile::Compare -MThread::Queue -MIPC::Cmd -e 'print "perl ok\n"'
```

Expected: `gcc` >= 10, `python3` >= 3.8, and `perl ok`.

---

## 2. Clone & Pin Upstream Sources

Create a clean workspace (example: `~/jrdu4311-work`) and clone this release repo, upstream OpenWrt, and the `openwrt-ts7022` RTL8197F base overlay at their exact pinned commits:

```sh
mkdir -p ~/jrdu4311-work
cd ~/jrdu4311-work

# 1) Clone this release repository (or use your existing checkout)
git clone <release-repo-url> rmdu-owrt-release

# 2) Clone upstream OpenWrt at pinned commit 82e2e4f4...
git clone https://github.com/openwrt/openwrt.git openwrt-jrdu4311
git -C openwrt-jrdu4311 checkout 82e2e4f492d58b5b6afaf5b55d8286c58da9c224

# 3) Clone RTL8197F target overlay at pinned commit 04eda804...
git clone https://github.com/rastral-null/openwrt-ts7022.git openwrt-ts7022
git -C openwrt-ts7022 checkout 04eda804c5a7e84dae79017207c92f544c84e58d
```

> **Note:** If you already cloned `rmdu-owrt-release`, copy or symlink it into `~/jrdu4311-work/rmdu-owrt-release` and omit the first `git clone`.

---

## 3. Apply RTL8197F Overlay & JRDU4311 Topic Patches

Dry-run first, then apply both the `openwrt-ts7022` target overlay (`openwrt-upstream.patch` + `openwrt/` tree) and all 15 JRDU4311 topic patches (`patches/01`..`15`):

```sh
cd ~/jrdu4311-work/rmdu-owrt-release
./tools/apply-patches.sh ../openwrt-jrdu4311 ../openwrt-ts7022
```

Expected output:

```text
Overlaying openwrt-ts7022 base into .../openwrt-jrdu4311...
Checking JRDU4311 patches in .../openwrt-jrdu4311...
Applying JRDU4311 patches...
  applied 01-rtl819x-board-dts-and-pinmux.patch
  applied 02-rtl819x-lzma-loader-and-spi-nand.patch
  applied 03-rtl819x-eth-dsa-and-port-leds.patch
  applied 04-rtl819x-image-sysupgrade-and-ubi.patch
  applied 05-rtl819x-add-jrdu-poe-ro.patch
  applied 06-rtl819x-add-luci-app-jrdu-poe.patch
  applied 07-mtd-blktrans-guard-register-mtd-blktrans-devs.patch
  applied 08-rtl819x-add-hardware-watchdog.patch
  applied 09-procd-sysupgrade-disarm-watchdog-option-d.patch
  applied 10-rtl819x-add-jrdu-mac-ro-and-preinit-hook.patch
  applied 11-rtl819x-dsa-rtl8365mb-mirror.patch
  applied 12-rtl819x-dsa-rtl8365mb-rate-limit.patch
  applied 13-rtl819x-dsa-rtl8365mb-lag.patch
  applied 14-rtl819x-add-jrdu-switch.patch
  applied 15-rtl819x-add-luci-app-jrdu-switch.patch
Done. Copy config/jrdu4311.diffconfig to .../openwrt-jrdu4311/.config and run 'make defconfig'.
```

---

## 4. Configure & Install Pinned Feeds

Write an explicit `feeds.conf` pinned to the verified `packages` and `luci` commits (do **not** rely on unpinned `feeds.conf.default`):

```sh
cat > ~/jrdu4311-work/openwrt-jrdu4311/feeds.conf <<'EOF'
src-git packages https://git.openwrt.org/feed/packages.git^9bb7c9d0fba9cc8b4b04668a77e145510e346bf7
src-git luci https://git.openwrt.org/project/luci.git^1c70b2b3d0185c394c3ac23de3086c8476e41b87
EOF

cd ~/jrdu4311-work/openwrt-jrdu4311
./scripts/feeds update -a
./scripts/feeds install -a
```

Verify the pinned feed revisions:

```sh
git -C ~/jrdu4311-work/openwrt-jrdu4311/feeds/packages rev-parse HEAD
git -C ~/jrdu4311-work/openwrt-jrdu4311/feeds/luci rev-parse HEAD
```

Expected:
- `9bb7c9d0fba9cc8b4b04668a77e145510e346bf7` (`packages`)
- `1c70b2b3d0185c394c3ac23de3086c8476e41b87` (`luci`)

---

## 5. Apply `jrdu4311.diffconfig` & Run `make defconfig`

Run this **after** `./scripts/feeds install -a` so LuCI and `iperf3` symbols stay enabled:

```sh
cd ~/jrdu4311-work/openwrt-jrdu4311
cp ../rmdu-owrt-release/config/jrdu4311.diffconfig .config
make defconfig
```

Verify critical configuration lines in `.config`:

```sh
grep -E '^(CONFIG_TARGET_rtl819x_rtl8197f_DEVICE_comtrend_jrdu4311|CONFIG_PACKAGE_jrdu-mac-ro|CONFIG_PACKAGE_jrdu-poe-ro|CONFIG_PACKAGE_luci-app-jrdu-poe|CONFIG_PACKAGE_jrdu-switch|CONFIG_PACKAGE_luci-app-jrdu-switch|CONFIG_PACKAGE_tc-tiny|CONFIG_PACKAGE_ip-tiny|CONFIG_PACKAGE_kmod-bonding|CONFIG_PACKAGE_luci|CONFIG_PACKAGE_iperf3)=' .config
```

Expected: all eleven symbols set to `=y`.

---

## 6. (Optional) Run `jrdu-poe-ro` Host Unit Test

Verify the PoE telemetry JSON/CLI parser and strict 30-opcode whitelist locally (`0` failures required):

```sh
cd ~/jrdu4311-work/rmdu-owrt-release
gcc -O2 -Wall -Wextra -Werror -I../openwrt-jrdu4311 tools/host_poe_ro_test.c -o /tmp/host_poe_ro_test
/tmp/host_poe_ro_test && rm -f /tmp/host_poe_ro_test
```

Expected final line: `Summary: ... 0 failures`.

---

## 7. Download Tarballs & Build Firmware Images

Download upstream package sources first, then run the parallel build:

```sh
cd ~/jrdu4311-work/openwrt-jrdu4311
make -j"$(nproc)" download
make -j"$(nproc)"
```

> **Note:** During package scanning, `make` prints harmless `WARNING: Makefile 'package/feeds/.../Makefile' has a dependency on '...', which does not exist` lines for optional packages whose extra feeds are intentionally omitted (`bmx7`, `olsrd`, `babeld`, `gst1-plugins-base` graphics/Wayland deps such as `libmesa`/`libwayland`/`libgraphene`). Only the pinned `packages` and `luci` feeds are required.

If a parallel build hits an intermittent race, inspect the exact error with:

```sh
make -j1 V=s
```

---

## 8. Verify Built Outputs & Collect Standalone Binaries

All outputs are emitted under `bin/targets/rtl819x/rtl8197f/`:

```sh
cd ~/jrdu4311-work/openwrt-jrdu4311/bin/targets/rtl819x/rtl8197f
sha256sum -c sha256sums
```

Verify the Bank 2 kernel (`cr6c`) header and `factory.ubi` alignment:

```sh
~/jrdu4311-work/rmdu-owrt-release/tools/mkcr6c.py verify \
  openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-squashfs-kernel.cr6c

python3 -c '
import os, pathlib
p = pathlib.Path("openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-squashfs-factory.ubi")
b = p.read_bytes()
assert b[:4] == b"UBI#", "bad EC magic"
assert b[2048:2052] == b"UBI!", "bad VID magic"
assert len(b) % 131072 == 0 and len(b) <= 14 * 1024 * 1024
print(f"factory.ubi OK: {len(b)} bytes ({len(b)//131072} PEBs)")
'
```

### Reference Artifacts (v1.2.0)

| Artifact | Purpose | Reference Size & SHA-256 |
|---|---|---|
| `openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-squashfs-kernel.cr6c` | Bank 2 `cr6c` kernel (`mtd6` / `kernel`) | `2,204,802` B (`6277d2aa3b0316bd498d3b3c95f96e2681ca820027624fdad69ce4d12378b571`) |
| `openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-squashfs-factory.ubi` | Initial Bank 2 UBI (`mtd7` `+0xA00000` / `ubi`) | `3,801,088` B (`29` PEBs, `4c4f3022830c9cca35f0f6f7074cd5b4bf708f559b0a0da343cba086d04e458e`) |
| `openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-squashfs-rootfs.squashfs` | RootFS SquashFS image | `3,362,048` B (`b07dcd7e6ca0450a57a9f7e8f301b81a1277c91af9eb593269a7aead2d22c5e0`) |
| `openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-squashfs-sysupgrade.bin` | LuCI / `sysupgrade` tar archive | `5,581,075` B (`60e3eb60d62fe4dc7c274be7a8115c0ee7cf5d0447dd7f303b0b670a7fceee45`) |
| `openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-initramfs-kernel.bin` | UART / TFTP RAM-boot recovery image | `5,296,592` B (`58d7a6d860e1e7b7681751c6cd6089ef690aa4dc7a4fee4c82006f8a08f2fd21`) |

> **Note on clean rebuild verification:** Reference sizes and SHA-256 digests above are from a verified clean from-scratch Ubuntu build (`patches/01`..`15`, `sha256sum -c sha256sums` 10/10 OK, `mkcr6c.py verify` `sum16=0x0` round-trip byte-identical) and flashed `sysupgrade` hardware smoke test. Always verify your build using its own `sha256sums`, `mkcr6c.py verify` (`sum16 == 0`), and the `UBI#`/`UBI!` check above, as timestamps or host compression variance can alter exact digests across build environments.

Copy the binaries into a standalone release directory (or pass `bin/targets/rtl819x/rtl8197f/` directly):

```sh
mkdir -p ~/jrdu4311-binaries
cp -v \
  openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-squashfs-kernel.cr6c \
  openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-squashfs-factory.ubi \
  openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-squashfs-sysupgrade.bin \
  openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-initramfs-kernel.bin \
  sha256sums \
  ~/jrdu4311-binaries/
```

Proceed to install on the JRDU4311 via zero-UART `tools/jrdu-fwkit` (see [README.md](README.md)), manual UART/TFTP `tools/jrdu-install.sh` (see [INSTALL-UART.md](INSTALL-UART.md)), or upgrade an existing OpenWrt installation via `sysupgrade` / LuCI (`System -> Backup / Flash Firmware`).

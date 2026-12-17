# OpenWrt for Comtrend JRDU4311 (v1.2.0 — Factory MAC, Switch Offload & LuCI Switch Features)

Mainline-oriented OpenWrt (Linux 6.18.41) port for the **Comtrend / Jio JRDU4311** 8-port Gigabit PoE switch (RTL8197FH SoC, 64 MiB DDR2, 128 MiB Macronix MX35LF1GE4AB SPI-NAND, RTL8370MB-CG external switch, TI MSP430 reverse-PoE controller).

> **Safety Notice:** Installing custom firmware overwrites **Bank 2** (`kernel` at `0x03000000` and `ubi` at `0x04000000..0x05000000`), leaving **Stock Bank 1** (`0x00000000..0x02800000`) and all factory bootloader/calibration partitions **read-only and untouched**. Always back up all NAND partitions off-device before changing flash or bootloader configuration.

**Jump to:** [Features](#hardware--verified-features-v120) · [Limitations](#known-limitations--safety-warnings) · [Build from Source](#building-from-source) · [Checksums](#v120-reference-image-checksums) · [Quick Install (Zero-UART)](#quick-install-zero-uart-via-toolsjrdu-fwkit) · [Stock Credentials](#stock-default-credentials) · [UART & Recovery](#uart-install-bad-block-fallback--recovery) · [Upgrades](#subsequent-upgrades) · [Credits](#credits--acknowledgments) · [License](#license)

---

## Hardware & Verified Features (v1.2.0)

- **SoC / Memory / Serial**: Realtek RTL8197FH (`mipsel_24kc`), 64 MiB DDR2, UART0 (`38400 8N1`).
- **Networking (DSA) & Factory MAC**: `eth0` conduit to RTL8370MB-CG (`0x6368`) external port 9 (`rtl8_4t` trailer tagging, RGMII, RLDP disabled) exposing `lan1`..`lan8` in `br-lan` (`192.168.10.1/24`, STP `forward_delay=4`), `ethtool`, `iperf3`. At early preinit, `/usr/bin/jrdu-mac-ro` reads the unit's factory MAC from read-only `stock-setting2` (falling back to `stock-setting`, then the DT fallback `02:4a:52:44:55:01`) and applies it to `eth0` and `lan1..lan8` so multiple JRDU4311 switches coexist without MAC collisions.
- **Hardware Switch Offload (`rtl8365mb` DSA) & LuCI `Network -> Switch Features`**:
  - **Port Mirroring** (`0x121C`/`0x12FB`, `tc` `clsact` `pref 100` `skip_sw`): single monitor port, RX/TX/both source mirroring (when both RX and TX are set, hardware requires identical source sets).
  - **Per-Port Ingress Policing & Egress TBF Shaping** (`port*0x20 + 0x0E..0x10`, `port*2 + 0x038C..0x038D`, `0x0300`): hardware ingress policing (`clsact` `pref 200` `skip_sw`) and egress TBF shaping (`root tbf`), `0` (unlimited) or `8..1000000` kbps per port.
  - **Single-Bank Hardware LAG / Trunking** (`0x08CF`–`0x08D3`, `bond0`): 1 active hardware LAG (`802.3ad` LACP or `balance-xor`, `layer2`/`layer2+3`/`layer3+4`, `2..4` member ports strictly within Bank 0 `lan1..lan4` OR Bank 1 `lan5..lan8`), with `lan1` management-port guard, no-flap idempotency, and automatic `br-lan` + `UP` slave restoration on teardown.
  - **Hardware MDB / IGMP Snooping**: Mainline Linux `6.18.41` `rtl8365mb` implements `.port_mdb_add`/`.port_mdb_del` for `br-lan` bridge IGMP/MLD snooping offload (present in kernel; live multicast traffic testing not yet bench-verified).
  - **UCI Persistence & LuCI Panel**: `jrdu-switch` (`/etc/config/jrdu_switch`, `procd` init + hotplug reconcile, read-only `ubus call jrdu.switch status`) and `luci-app-jrdu-switch` (`Network -> Switch Features` with Live Hardware Offload Status card and client-side validation).
- **Storage & Sysupgrade**: RTL8197F `spi-mem` PIO controller + mainline `spi-nand` (Macronix on-die 4-bit ECC) with **13/15 MTD partitions `read-only;`** — only `kernel` (`mtd7`, `cr6c`) and `ubi` (`mtd9`, 16 MiB SquashFS `ubiblock0_0` + UBIFS overlay) are writable. Warm reboot restores `0xB0[4]` (`ECC_EN=1`) on shutdown and ensures WDT `CDBR` is non-zero.
- **Hardware Watchdog (`rtl819x-wdt`)**: RTL8197F SoC WDT (`0x18003118` `CDBR` + `0x1800311C` `WDTCNR`, verified `200 MHz` `lexraclk` divided to `500 kHz`, `33.554 s` max hardware timeout, `stop-on-probe`, `nowayout=false`, non-upstream DT compatible `realtek,rtl8197f-wdt`). Managed by `procd` (`30 s` timeout, `5 s` ping interval); live-verified across keepalive soak, magic-close disarm/re-arm, timed hardware reset (`OVSEL=7`, `8.08–9.09 s`), failed-validation armed check, and flashed Option D `sysupgrade` (`procd` magic-closes WDT after validation succeeds and `upgraded` leaves WDT disarmed when `WDTFD` is unset; post-disarm `execvp` failure re-arm path is code-review-only).
- **LEDs**:
  - System LEDs: `green:status` (`GPIOE[5]`) and `red:status` (`GPIOF[1]`) wired to OpenWrt `diag.sh` aliases.
  - Front Port LEDs (`green:lan-1`..`green:lan-8`): `link`-only `netdev` trigger across all 8 front sockets (`1..8`).
- **PoE Telemetry (Read-Only)**:
  - Bit-banged `i2c-gpio` (`i2c-poe`, open-drain `GPIOE[1]`/`GPIOE[2]`, `10 us` delay) to MSP430 (`0x48`).
  - `/usr/bin/jrdu-poe-ro`: strict 30-opcode v1 read-only whitelist (`0xB2 == 0xBB82` pre-check, `flock` serialization via `/var/lock/jrdu-poe-ro.lock`, `--json` schema v1, `status` & `all`).
  - LuCI `Status -> Power / PoE` (`luci-app-jrdu-poe` + `jrdu.poe` `rpcd` plugin): manual-refresh read-only telemetry tables for MCU status (including clean `Socket N (P<N-1>)` active-port label, `Active PoE-In Voltage` summary row, and factual `0 mV` `SYS_mV` annotation) and Reverse-PoE Input Sockets 1–7.

## Known Limitations & Safety Warnings

- **Socket 8 (Blue) PoE-out has no software control or telemetry**: Port 8 provides hardware-managed active 48–54 V IEEE 802.3af/at PoE-out (automatic detection via internal TI eFuse makes it safe for standard non-PoE Ethernet devices; do not connect 24 V passive PoE gear). OpenWrt does not expose software power toggling or MCU voltage readings for Port 8 (the PoE MCU monitors Reverse-PoE input Ports 1–7 only).
- **Socket channel mapping**: `P4` -> `Socket 5` and `P6` -> `Socket 7` are hardware-verified; remaining `P0..P3` / `P5` follow sequential channel order.
- **No physical reset button**: `GPIOA[0]` shares `SPI_NAND_CK` and no reset switch is populated on the PCB; no reset button handler is registered.
- **Watchdog boot-status (`WDIOF_CARDRESET`)**: `boot2` clears `WDTCNR[20]` (`WatchDogIND`) before Linux boots, so Linux `bootstatus` always reports `0` (while `boot2` prints `Reboot Result from Watchdog Timeout!` on UART). `procd`'s post-disarm `execvp` failure re-arm path is code-review-only.
- **Port LED mode**: Configured as `link`-only (`rtl8365mb` `.get_stats64` refreshes every 3 s).

---

## Building from Source

### 1. Pinned Upstream Revisions

| Component | Repository | Commit |
|---|---|---|
| OpenWrt | `https://github.com/openwrt/openwrt.git` | `82e2e4f492d58b5b6afaf5b55d8286c58da9c224` |
| RTL8197F Base Overlay | `https://github.com/rastral-null/openwrt-ts7022.git` | `04eda804c5a7e84dae79017207c92f544c84e58d` |
| `packages` feed | `https://git.openwrt.org/feed/packages.git` | `9bb7c9d0fba9cc8b4b04668a77e145510e346bf7` |
| `luci` feed | `https://git.openwrt.org/project/luci.git` | `1c70b2b3d0185c394c3ac23de3086c8476e41b87` |

### 2. Build from Source

Follow the complete step-by-step Ubuntu build guide in [BUILD.md](BUILD.md). Summary:

```sh
git clone https://github.com/openwrt/openwrt.git openwrt-jrdu4311
git -C openwrt-jrdu4311 checkout 82e2e4f492d58b5b6afaf5b55d8286c58da9c224

git clone https://github.com/rastral-null/openwrt-ts7022.git openwrt-ts7022
git -C openwrt-ts7022 checkout 04eda804c5a7e84dae79017207c92f544c84e58d

./tools/apply-patches.sh openwrt-jrdu4311 openwrt-ts7022

cat > openwrt-jrdu4311/feeds.conf <<'EOF'
src-git packages https://git.openwrt.org/feed/packages.git^9bb7c9d0fba9cc8b4b04668a77e145510e346bf7
src-git luci https://git.openwrt.org/project/luci.git^1c70b2b3d0185c394c3ac23de3086c8476e41b87
EOF
(cd openwrt-jrdu4311 && ./scripts/feeds update -a && ./scripts/feeds install -a)

cp config/jrdu4311.diffconfig openwrt-jrdu4311/.config
make -C openwrt-jrdu4311 defconfig
make -C openwrt-jrdu4311 -j"$(nproc)" download
make -C openwrt-jrdu4311 -j"$(nproc)"
```

Optionally run the `jrdu-poe-ro` host unit test (`0` failures required):

```sh
gcc -O2 -Wall -Wextra -Werror -Iopenwrt-jrdu4311 tools/host_poe_ro_test.c -o /tmp/host_poe_ro_test
/tmp/host_poe_ro_test && rm -f /tmp/host_poe_ro_test
```

### v1.2.0 Reference Image Checksums

- `openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-initramfs-kernel.bin`: `5,296,592` B (`0x0050d1d0`), SHA-256 `58d7a6d860e1e7b7681751c6cd6089ef690aa4dc7a4fee4c82006f8a08f2fd21`
- `openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-squashfs-sysupgrade.bin`: `5,581,075` B (`0x00552913`), SHA-256 `60e3eb60d62fe4dc7c274be7a8115c0ee7cf5d0447dd7f303b0b670a7fceee45`
- `openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-squashfs-kernel.cr6c`: `2,204,802` B (`0x0021a482`, payload `2,204,786` B / `0x21a472`, `sum16=0x0`), SHA-256 `6277d2aa3b0316bd498d3b3c95f96e2681ca820027624fdad69ce4d12378b571`
- `openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-squashfs-rootfs.squashfs`: `3,362,048` B (`0x00334d00`), SHA-256 `b07dcd7e6ca0450a57a9f7e8f301b81a1277c91af9eb593269a7aead2d22c5e0`
- `openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-squashfs-factory.ubi`: `3,801,088` B (`29` PEBs), SHA-256 `4c4f3022830c9cca35f0f6f7074cd5b4bf708f559b0a0da343cba086d04e458e`

Verify any `.cr6c` file with:

```sh
./tools/mkcr6c.py verify openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-squashfs-kernel.cr6c
```

> Verified in a clean from-scratch Ubuntu build (`patches/01`..`15`) and a flashed `sysupgrade` hardware smoke test (confirming factory MAC extraction, active `rtl819x-wdt`, `mtd9` `0/0` ECC errors, `jrdu.switch` and `jrdu.poe` `ubus` status). Always validate your build against its own `sha256sums`, `mkcr6c.py verify`, and `UBI#`/`UBI!` checks.

---

## Quick Install (Zero-UART via `tools/jrdu-fwkit`)

The standalone `tools/jrdu-fwkit` installer flashes OpenWrt to **Bank 2** over Ethernet with **no UART adapter or case opening required**. It automatically verifies stock firmware compatibility, detects factory VLAN 960 units, provisions them, backs up `mtd1..mtd11` + `hw.bin` + `boot-cfg` off-device, checks for Bank 2 bad-block remaps, flashes OpenWrt, and verifies the running system at `http://192.168.10.1`.

> **Tested Reference Unit & Compatibility Warning:**
> `tools/jrdu-fwkit install-openwrt` has **only been hardware-verified on units matching the exact reference hardware and stock `R1.0.33` firmware profile below**.
> - **Stock `R1.0.8` and intermediate pre-`R1.0.33` builds are blocked by default:** Their `/bin/boot-cfg` binary lacks `get_boot_max_cnt` / `set_boot_max_cnt` (default `bootmaxcnt=10`). An opt-in, not-yet-hardware-verified **`--experimental-r108`** mode (`sudo ./tools/jrdu-fwkit install-openwrt --experimental-r108 /path/to/release_dir`) covers both `R1.0.8` and intermediate pre-`R1.0.33` stock builds (e.g. mid-2024) by skipping `boot-cfg set_boot_max_cnt 255` and relying on `boot-cfg set_fw_dual 0`. Always run `sudo ./tools/jrdu-fwkit check` first; if your unit is flagged `UNVERIFIED` for any other reason, do **not** run zero-UART install — use [INSTALL-UART.md](INSTALL-UART.md) (after backing up NAND) or open a GitHub issue with your `check` output.

| Marker | Verified Reference Profile (`jrdu-fwkit` Tested) |
|---|---|
| **SoC / RAM** | Realtek `RTL8197FH` (`mipsel_24kc`), `64 MiB DDR2` |
| **SPI-NAND** | Macronix `MX35LF1GE4AB` (`128 MiB`, 2 KiB page / 128 KiB eraseblock, ID `0xC2 0x12`) |
| **External Switch / PoE MCU** | Realtek `RTL8370MB-CG` (`0x6368`), TI `MSP430` at I2C `0x48` |
| **Stock Kernel / `/etc/version`** | Linux `3.10.90`, `RTL819xD v1.0 -- Tue Sep 23 00:32:14 UTC 2025` (`R1.0.33`) |
| **Stock Firmware Profile** | `flash get SSH_ENABLE` returns `SSH_ENABLE=0` or `SSH_ENABLE=1` (absent on `R1.0.8`) |
| **`/bin/boot-cfg` CLI** | Supports `boot-cfg get_boot_max_cnt` and `boot-cfg set_boot_max_cnt 255` |
| **`/proc/mtd` & Running Bank** | 12 stock partitions (`mtd0` `boot` `0x500000` .. `mtd11` `MP_DATA` `0x100000`), running Bank 0 (`root=/dev/mtdblock3`) |

### Prerequisites & Port Layout

```text
[ Port 1 ] [ Port 2 ] [ Port 3 ] [ Port 4 ] [ Port 5 ] [ Port 6 ] [ Port 7 ]   [ Port 8 ]
(YELLOW)   (YELLOW)   (YELLOW)   (YELLOW)   (YELLOW)   (YELLOW)   (YELLOW)     (BLUE)
   |                                                      |                    |
   +- PC Connect (VLAN 960 on R1.0.33+)                   +- PoE Power IN      +- Active 802.3af/at PoE Out / Data
```

- **Ports 1–7 (Yellow):** Gigabit Data + Reverse PoE-In (48–54 V 802.3af/at or stock 54 V Jio PoE injector).
- **Port 8 (Blue):** Gigabit Data + active 48–54 V IEEE 802.3af/at PoE-Out (safe for standard non-PoE devices via TI eFuse auto-detection; do not connect 24 V passive PoE gear).
- **Cabling (`R1.0.33+`):** Power the unit via PoE injector into **Port 7**, connect your Linux PC Ethernet cable to **Port 1**, and wait **45–60 seconds** for Stock Linux to boot.
- **Host PC packages (Ubuntu / Debian):**
  ```sh
  sudo apt update && sudo apt install -y python3 python3-pexpect iproute2 openssh-client sshpass
  ```

> **Stock `R1.0.8` & Pre-`R1.0.33` Legacy `boot-cfg` (Experimental):**
> - **Applies to:** Both `R1.0.8` (Jan 2024) and intermediate pre-`R1.0.33` stock builds (e.g. mid-2024) whose `/bin/boot-cfg` lacks `set_boot_max_cnt` (bootloader `SDK3414B-v1.1` still required).
> - **Cabling differs on `R1.0.8`:** Power the unit via PoE-in on **Ports 2–6** and connect your Linux PC Ethernet cable to **Port 7 or Port 8** (intermediate builds with `SSH_ENABLE` use standard `R1.0.33+` cabling).
> - **Opt-in install:** Preview compatibility with `sudo ./tools/jrdu-fwkit check --experimental-r108`, then install with `sudo ./tools/jrdu-fwkit install-openwrt --experimental-r108 /path/to/release_dir`. This skips `boot-cfg set_boot_max_cnt 255` and relies on `boot-cfg set_fw_dual 0`.
> - **Never cross-flash `hw.bin`** between `R1.0.8` and `R1.0.33` units (`hw.bin` is incompatible across stock branches; always restore only a unit's own backed-up `hw.bin`).
> - If you test `--experimental-r108`, please confirm **12 consecutive reboots** stay on OpenWrt (past `bootmaxcnt=10`) and report the result along with your backed-up `mtd4.bin` SHA-256.

### Step 0: Check Compatibility (Read-Only)

Before writing anything to flash, run the read-only compatibility check (prints a side-by-side **Detected vs. Tested Reference** report and writes zero bytes to flash or NVRAM):

```sh
sudo ./tools/jrdu-fwkit check
```

> **Factory-fresh VLAN 960 units:** `check` probes over Stock SSH (`192.168.33.1`). If your unit is still factory-locked on VLAN 960 with SSH closed, `check` will detect VLAN 960 and tell you to run `sudo ./tools/jrdu-fwkit provision` first — or you can run `install-openwrt` directly, which auto-provisions VLAN 960 and then automatically runs `check` before any backup or flash write.

*(Or check manually over Stock SSH / Telnet / UART before running any tool:)*

```sh
cat /proc/sys/kernel/osrelease          # expect: 3.10.90 (fallback: cat /proc/version)
head -n 2 /etc/version                  # expect: RTL819xD v1.0 -- Tue Sep 23 ... 2025 (R1.0.33)
flash get SSH_ENABLE                    # expect: SSH_ENABLE=0 or SSH_ENABLE=1 (fails on R1.0.8)
boot-cfg get_boot_max_cnt               # expect: numeric/value output (fails/prints usage on R1.0.8)
cat /proc/cmdline                       # expect: root=/dev/mtdblock3 (Bank 0)
cat /proc/mtd                           # expect: 12 partitions mtd0..mtd11 (erasesize 00020000)
dmesg | grep -i nand | head -n 3        # expect: Macronix MX35LF1GE4AB / 128 MiB
```

### One-Command Install

Download the `v1.2.0` release files (`*-squashfs-kernel.cr6c`, `*-squashfs-factory.ubi`, `sha256sums`) into one folder (or point directly at `openwrt-jrdu4311/bin/targets/rtl819x/rtl8197f/` from [BUILD.md](BUILD.md)), then run (`install-openwrt` also re-runs the read-only compatibility check automatically before flashing):

```sh
sudo ./tools/jrdu-fwkit install-openwrt /path/to/release_dir
```

Enter the stock `root` password from the table below when prompted (or pass `--stock-password-file <path>` / `JRDU_STOCK_PASS`). Once verified, open **`http://192.168.10.1`** in your browser and set a root password (`passwd` or LuCI `System -> Administration`):

```sh
ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null root@192.168.10.1 '
  dmesg | grep -iE "jrdu4311-mac|wdt"
  cat /sys/class/watchdog/watchdog0/state /sys/class/mtd/mtd9/ecc_failures /sys/class/mtd/mtd9/corrected_bits
  ubus call jrdu.poe status && ubus call jrdu.switch status
'
```

### `tools/jrdu-fwkit` Commands (5 Public Operations)

| Command | Purpose |
|---|---|
| `sudo ./tools/jrdu-fwkit check` | Read-only hardware & stock-firmware compatibility check against the tested `R1.0.33` reference profile (zero flash/NVRAM writes). |
| `sudo ./tools/jrdu-fwkit install-openwrt <dir>` | End-to-end zero-UART OpenWrt Bank 2 install (runs `check`, auto-provisions VLAN 960, backs up NAND, checks `v2r`/`BBT`, flashes, verifies). |
| `sudo ./tools/jrdu-fwkit provision` | Convert a factory VLAN 960 unit to flat untagged switching (`192.168.33.1`) with Dropbear SSH enabled (see also [jio-rmdu-switch-conversion](https://github.com/rathneshh/jio-rmdu-switch-conversion/blob/main/TUTORIAL.md)). |
| `sudo ./tools/jrdu-fwkit backup <out_dir>` | Stream safe off-device backup of `mtd1..mtd11` (skipping `mtd0`), `hw.bin`, `boot-cfg`, and `manifest.json`. |
| `sudo ./tools/jrdu-fwkit factory-reset --backup-dir <dir>` | Restore `mtd6`, `mtd7`, `mtd8`, `mtd10`, and `hw.bin` from a `manifest.json`-verified backup directory (never touches Bank 0 or bootloaders). |

### Stock Default Credentials

| Service | Protocol / Port | Username | Password | Notes |
|---|---|---|---|---|
| **UART Serial Shell** | Serial `38400` | `root` | `YG*vd2!C2DL=LYXn3ni@` | `SUPER_ADMIN_USER_PASSWORD="WUcqdmQyIUMyREw9TFlYbjNuaUA="` |
| **SSH (Dropbear)** | TCP `22` | `root` | `YG*vd2!C2DL=LYXn3ni@` | `SSH_ENABLE=1` (Dropbear v2020.81) |
| **Telnet** | TCP `23` | `root` | `YG*vd2!C2DL=LYXn3ni@` | `TELNET_ENABLE=1` (BusyBox `telnetd`) |
| **Web UI (HTTP/HTTPS)** | TCP `80` / `443` | `admin` | `JRDU4311<lowercase_mac_no_colons>` | Derived dynamically from the unit's MAC address |
| **System Service Account** | N/A | `jio` | N/A | Service account for Boa (`UID 1000, GID 0` in `/etc/passwd_orig`) |

---

## UART Install, Bad-Block Fallback & Recovery

Need manual UART/TFTP installation, `<RealTek>` recovery, or hit a Bank 2 `v2r`/`BBT` bad-block remap? See **[INSTALL-UART.md](INSTALL-UART.md)**.

---

## Subsequent Upgrades

Upgrade an existing OpenWrt installation using LuCI (`System -> Backup / Flash Firmware`) or CLI:

```sh
sysupgrade -T /tmp/openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-squashfs-sysupgrade.bin
sysupgrade /tmp/openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-squashfs-sysupgrade.bin
```

`platform.sh` enforces `kernel` (`mtd7`) bad-block == `0`, `stock-rootfs2-stub` (`mtd8ro`) `sum16 == 0`, UBI-first / kernel-last ordering, read-back SHA-256 verification, and safe halt on write failure without rebooting.

---

## Credits & Acknowledgments

- **[rastral-null/openwrt-ts7022](https://github.com/rastral-null/openwrt-ts7022)** — RTL8197F OpenWrt 6.18 target overlay (`target/linux/rtl819x`) that this port builds upon.
- **OpenWrt Project** — build system, LuCI, `procd`, `ubus`/`rpcd`, and `sysupgrade` infrastructure.
- **Linux DSA & `rtl8365mb` Maintainers** — mainline `realtek-smi` / `rtl8365mb` DSA switch driver and `tag_rtl8_4` tagger framework.

## License

- **OpenWrt port (`patches/`, `config/`, `tools/jrdu-install.sh`, `tools/mkcr6c.py`, `tools/host_poe_ro_test.c`):** licensed under **GPL-2.0-only** (see [LICENSE](LICENSE)).
- **Standalone installer (`tools/jrdu-fwkit` and `tools/jrdu_fwkit/`):** licensed under **PolyForm-Noncommercial-1.0.0** (see [tools/jrdu_fwkit/LICENSE](tools/jrdu_fwkit/LICENSE)). For commercial licensing inquiries, please open an issue on this repository.

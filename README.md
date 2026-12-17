# OpenWrt for Comtrend JRDU4311 (v1.2.0 — Factory MAC, Switch Offload & LuCI Switch Features)

Mainline-oriented OpenWrt (Linux 6.18.41) port for the **Comtrend / Jio JRDU4311** 8-port Gigabit PoE switch (RTL8197FH SoC, 64 MiB DDR2, 128 MiB Macronix MX35LF1GE4AB SPI-NAND, RTL8370MB-CG external switch, TI MSP430 reverse-PoE controller).

> **Safety Notice:** Installing custom firmware overwrites **Bank 2** (`kernel` at `0x03000000` and `ubi` at `0x04000000..0x05000000`), leaving **Stock Bank 1** (`0x00000000..0x02800000`) and all factory bootloader/calibration partitions **read-only and untouched**. Always back up all NAND partitions off-device before changing flash or bootloader configuration.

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

- **Socket 8 (48 V PoE-Out) is always-on**: There is no MCU telemetry or software power switch for Socket 8; do not connect non-PoE hardware to Socket 8 expecting software shutoff.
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

## Installation Guide (`tools/jrdu-install.sh` + UART/TFTP)

### Prerequisites & Hardware Connections

- **3.3 V TTL USB-UART Adapter**: Connect TX, RX, and GND to the JRDU4311 UART0 header.
  > **Warning:** Use **3.3 V logic ONLY — never 5 V** (5 V TTL can permanently damage the SoC UART pins).
  - Serial parameters: **`38400 8N1`**, hardware and software flow control **OFF**.
  - Example host terminal commands:
    ```sh
    picocom -b 38400 --flow n /dev/ttyUSB0
    # or:
    screen /dev/ttyUSB0 38400
    ```
- **Ethernet & Power**: Power the JRDU4311 via Reverse-PoE on Sockets 1–7 and connect your host PC Ethernet cable to one of Sockets 1–7.
  > **Warning:** Socket 8 is **always-on 48 V PoE-out**. Do **not** connect a non-PoE PC Ethernet NIC or 24 V passive PoE gear directly to Socket 8.
- **Host PC Packages (Ubuntu / Debian)**:
  ```sh
  sudo apt update && sudo apt install -y tftp-hpa openssh-client iproute2 coreutils
  ```
- **Required Files** (from the GitHub `v1.2.0` Release or built via [BUILD.md](BUILD.md)):
  - `openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-initramfs-kernel.bin`
  - `openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-squashfs-sysupgrade.bin`
  - `sha256sums`
  - `tools/jrdu-install.sh`

Verify your downloaded or built images on the host PC before touching the switch:

```sh
sha256sum -c --ignore-missing sha256sums
```

### How the Safe Bank 2 Install Works

1. **Stock Bank 1 stays untouched** (`0x00000000..0x02800000`).
2. **Full off-device backup first** (`mtd1..mtd11`, `boot-cfg-get_all.txt`, `proc-mtd.txt`, checksums).
3. **`CFG` is staged with `bootbank=0`** (`bootrstop=1`, `bootcnt=0`, `bootmaxcnt=255`, `is_fw_dual_image=0`), so if anything fails before activation the unit still boots Stock Bank 0 cleanly.
4. **OpenWrt `initramfs` runs purely in RAM** to verify all 15 MTD partitions, `stock-rootfs2-stub` `sum16==0`, and `CFG` safety, then flashes Bank 2 (`ubi` `mtd9` first, `cr6c` `kernel` `mtd7` last with read-back SHA-256 verification).
5. **Bank 2 is activated only after the flash succeeds**, switching `bootbank=1`.

---

### Phase 1 — Access Stock Bank 0 & Transfer `tools/jrdu-install.sh`

Boot Stock Bank 0 with UART attached (`38400 8N1`) and log into the stock root shell. Because Stock Linux 3.10 BusyBox has **no `scp` server**, transfer `tools/jrdu-install.sh` to `/tmp/jrdu-install.sh` using one of these methods:

- **Option A — Pipe over `ssh` stdin (recommended if stock SSH is reachable on `<stock-ip>`):**
  ```sh
  ssh -o KexAlgorithms=+diffie-hellman-group1-sha1 -o HostKeyAlgorithms=+ssh-rsa \
    root@<stock-ip> 'cat > /tmp/jrdu-install.sh' < tools/jrdu-install.sh
  ```
  *(Omit the legacy `-o` flags if your stock Dropbear negotiates modern algorithms.)*
- **Option B — Local HTTP server on your host PC:**
  ```sh
  # On host PC (in the repo root):
  python3 -m http.server 8000
  # On Stock Bank 0 UART shell:
  wget -O /tmp/jrdu-install.sh http://<host-ip>:8000/tools/jrdu-install.sh
  ```
- **Option C — TFTP from your host PC:**
  ```sh
  # On Stock Bank 0 UART shell (with tools/jrdu-install.sh in your host TFTP root):
  tftp -g -r jrdu-install.sh -l /tmp/jrdu-install.sh <host-ip>
  ```

---

### Phase 2 — Pre-Flight Check & Mandatory Off-Device NAND Backup

On the Stock Bank 0 shell:

```sh
chmod +x /tmp/jrdu-install.sh
/tmp/jrdu-install.sh stock-check
/tmp/jrdu-install.sh stock-backup /tmp/jrdu-backup
```

- `stock-check` confirms `boot-cfg`, `linux2`/`rootfs2`/`CFG` in `/proc/mtd`, verifies the `rootfs2` `hsqs` stub (`<= 10 MiB`), and prints `boot-cfg get_all`.
- `stock-backup` dumps `mtd1.bin`..`mtd11.bin`, `boot-cfg-get_all.txt`, `proc-mtd.txt`, and `checksums.md5` (or `checksums.sha256` if `sha256sum` is available). **`mtd0` is intentionally skipped** because the `< 1 MiB` `stock-boot-lo` region uses Realtek 6-bit HW BCH and panics/hangs Stock Linux 3.10 if read from offset `0`.

Copy `/tmp/jrdu-backup` off the router to your host PC and verify checksums before making any changes:

```sh
# On host PC:
mkdir -p ~/jrdu4311-stock-backup
ssh -o KexAlgorithms=+diffie-hellman-group1-sha1 -o HostKeyAlgorithms=+ssh-rsa \
  root@<stock-ip> 'tar -cf - -C /tmp jrdu-backup' | tar -xf - -C ~/jrdu4311-stock-backup/

cd ~/jrdu4311-stock-backup/jrdu-backup
if [ -f checksums.sha256 ]; then sha256sum -c checksums.sha256; else md5sum -c checksums.md5; fi
```

---

### Phase 3 — Stage Bootloader `CFG` Safely (`stock-stage-prep`)

Once your off-device backup checksums pass, stage `CFG` on Stock Bank 0 (you can preview commands first with `--dry-run`):

```sh
/tmp/jrdu-install.sh stock-stage-prep --backup-confirmed --yes
reboot
```

This stops `timelycheck` and sets `bootrstop=1`, `bootcnt=0`, `bootmaxcnt=255`, `is_fw_dual_image=0`, while keeping `bootbank=0`, then double-reads `boot-cfg get_all` twice.

> **Why Stock Bank 1 is never overwritten:** `boot2` increments `bootcnt` on every boot and wraps `255 -> 0`. With `(bootmode=0, is_fw_dual_image=0)` Bank 2 never triggers a 32 MiB overwrite of Bank 1, so OpenWrt keeps `stock-cfg` (`mtd11`) permanently `read-only;`.

---

### Phase 4 — Enter `<RealTek>` Bootloader & TFTP RAM-Boot OpenWrt `initramfs`

1. **Configure your host PC Ethernet interface** (replace `<eth-if>` with your interface name, e.g. `enp3s0`; `<RealTek>` listens on `192.168.1.6`):
   ```sh
   sudo ip link set <eth-if> up
   sudo ip addr replace 192.168.1.2/24 dev <eth-if>
   ```
2. **Hold `ESC` in the UART terminal** during reboot/power-on until the `<RealTek>` prompt appears.
3. **Prepare `<RealTek>` to receive the RAM image** (run each line separately):
   ```text
   AUTOBURN 0
   LOADADDR 82000000
   ```
4. **Upload `initramfs-kernel.bin` in binary mode from your host PC** (`tftp-hpa`):
   ```sh
   tftp -m binary 192.168.1.6 -c put openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-initramfs-kernel.bin
   ```
   Confirm the byte count printed by `<RealTek>` matches the exact file size (`5,296,592` B for `v1.2.0`). Optionally sanity-check RAM at the load address:
   ```text
   DB 82000000 64
   ```
5. **Boot RAM OpenWrt** (`lzma-loader` `board_init` automatically quiesces active bootloader NIC DMA, so leave the Ethernet cable plugged in):
   ```text
   J 82000000
   ```

---

### Phase 5 — Verify & Flash OpenWrt to Bank 2 (`jrdu-install.sh install`)

1. **Switch your host PC Ethernet interface to `192.168.10.2/24`** and verify connectivity to RAM-booted OpenWrt (`192.168.10.1`):
   ```sh
   sudo ip addr del 192.168.1.2/24 dev <eth-if> 2>/dev/null || true
   sudo ip addr replace 192.168.10.2/24 dev <eth-if>
   ping -c 2 192.168.10.1
   ```
2. **Copy `tools/jrdu-install.sh` and `sysupgrade.bin` to `/tmp/` using `scp -O`** (OpenSSH 9+ defaults to SFTP, whereas OpenWrt Dropbear uses legacy SCP; `-O` forces SCP mode):
   ```sh
   scp -O tools/jrdu-install.sh \
     openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-squashfs-sysupgrade.bin \
     root@192.168.10.1:/tmp/
   ```
3. **On the RAM-booted OpenWrt shell (`ssh root@192.168.10.1` or UART), verify the SHA-256, run pre-flight checks, and flash Bank 2:**
   ```sh
   sha256sum /tmp/openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-squashfs-sysupgrade.bin
   chmod +x /tmp/jrdu-install.sh
   /tmp/jrdu-install.sh check
   /tmp/jrdu-install.sh install --yes \
     /tmp/openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-squashfs-sysupgrade.bin \
     60e3eb60d62fe4dc7c274be7a8115c0ee7cf5d0447dd7f303b0b670a7fceee45
   ```
   *(Passing the expected SHA-256 as the optional second argument makes `jrdu-install.sh install` abort automatically on mismatch. Use the SHA-256 of your own build if you built from source.)*

   `jrdu-install.sh check` verifies: board compatible `comtrend,jrdu4311`, 15 MTD partitions with 13/15 read-only (`kernel` `mtd7` and `ubi` `mtd9` writable; `stock-rootfs2-stub` and `stock-cfg` read-only), `mtd7` `bad_blocks == 0`, `stock-rootfs2-stub` `hsqs` + `rtl819x-sum16 == 0`, and `stock-cfg` `hwbt` safety (`maxcnt=0xff`, `dual=0x00`). `install` then runs `sysupgrade -T` and `sysupgrade -n`, flashing `ubi` (`mtd9`) first and `kernel.cr6c` (`mtd7`) last with read-back SHA-256 verification, then warm-reboots back into Stock Bank 0 (because `bootbank` is still `0`).

---

### Phase 6 — Activate Bank 2 from Stock Bank 0 (`stock-activate-bank2`)

Because the reboot cleared `/tmp`, transfer `tools/jrdu-install.sh` to `/tmp/jrdu-install.sh` on Stock Bank 0 one more time (using Phase 1 Option A/B/C), then activate Bank 2:

```sh
chmod +x /tmp/jrdu-install.sh
/tmp/jrdu-install.sh stock-activate-bank2 --yes
reboot
```

`stock-activate-bank2` verifies `linux2` starts with `cr6c` magic (`63723663`) and `rootfs2` keeps its valid `hsqs` stub before setting `bootbank=1`.

---

### Phase 7 — First Boot & Post-Install Verification

Open LuCI at `http://192.168.10.1` or connect via `ssh root@192.168.10.1` from `192.168.10.2/24`, and verify the system health:

```sh
dmesg | grep -iE 'jrdu4311-mac|wdt'
cat /sys/class/watchdog/watchdog0/state
cat /sys/class/mtd/mtd9/ecc_failures /sys/class/mtd/mtd9/corrected_bits
for d in eth0 br-lan lan1 lan8; do ip link show "$d"; done
ubus call jrdu.poe status
ubus call jrdu.switch status
```

Expected:
- `jrdu4311-mac`: applied factory MAC from `stock-setting2` (or `stock-setting`) to `eth0` and `lan1..lan8`.
- `watchdog0/state`: `active`.
- `mtd9` `ecc_failures` = `0`, `corrected_bits` = `0`.
- `ubus call jrdu.poe status` and `ubus call jrdu.switch status`: `"ok": true`.

Finally, set a root password (`passwd` or LuCI `System -> Administration`) and explore **`Status -> Power / PoE`** and **`Network -> Switch Features`**.

---

### Alternative Paths

- **Already running an earlier OpenWrt build (`v1.0.0` / `v1.1.0`) on Bank 2:** Skip Phases 1–6 and use **Subsequent Upgrades** below (`sysupgrade` or LuCI `System -> Backup / Flash Firmware`).
- **Direct RAM-Boot Recovery / Re-Flash (when `bootrstop=1` and Bank 2 are already active):** Enter `<RealTek>` via Phase 4, RAM-boot `initramfs-kernel.bin`, and run `/tmp/jrdu-install.sh install --yes /tmp/...-sysupgrade.bin` (or `sysupgrade -n`) directly without returning to Stock Bank 0.

---

### Troubleshooting

| Symptom | Cause & Fix |
|---|---|
| `scp` fails with `ash: /usr/libexec/sftp-server: not found` | OpenSSH 9+ defaults to SFTP; add **`-O`** (`scp -O ...`) to force legacy SCP with Dropbear. |
| `scp` fails on Stock Bank 0 | Stock BusyBox has no `scp` server; pipe over `ssh root@<stock-ip> 'cat > /tmp/jrdu-install.sh' < tools/jrdu-install.sh` or use HTTP/TFTP. |
| `<RealTek>` does not catch `ESC` | Confirm `38400 8N1` with **flow control OFF**, check TX/RX wiring, and confirm `bootrstop=1` was set in Phase 3 (`stock-stage-prep`). |
| TFTP times out or stalls | Confirm host IP is `192.168.1.2/24` on the connected port (Sockets 1–7), use `-m binary`, and temporarily allow UDP port 69 in host firewall (`ufw`). |
| `jrdu-install.sh check` or `install` aborts | Intentional safety gate — nothing was written to flash. Read the `ERR:` message (e.g., run `stock-stage-prep` first if `CFG` is not `maxcnt=0xff, dual=0x00`). |

---

## Subsequent Upgrades

Upgrade from OpenWrt using standard `sysupgrade` (or LuCI `System -> Backup / Flash Firmware`):

```sh
sysupgrade -T /tmp/sysupgrade.bin
sysupgrade /tmp/sysupgrade.bin
```

`platform.sh` enforces `kernel` (`mtd7`) bad-block == `0`, `stock-rootfs2-stub` (`mtd8ro`) `sum16 == 0`, UBI-first / kernel-last ordering, read-back SHA-256 verification, and safe halt on write failure without rebooting.

---

## Recovery

- **Boot RAM OpenWrt from `<RealTek>`**: hold `ESC` at boot -> `AUTOBURN 0` -> `LOADADDR 82000000` -> TFTP `initramfs-kernel.bin` to `192.168.1.6` -> `J 82000000`.
- **Temporarily boot Stock Bank 1 from `<RealTek>` (read-only flash read to RAM)**:

```text
NANDR 800010 a0a00000 1a900a
EW B8010028 0
EW B8010000 0
EW B801002C FFFFFFFF
J 80a00000
```

Answer `y` when `NANDR` prompts. From Stock Bank 1 you can run `boot-cfg set_bank 0 && boot-cfg set_cnt 0 && reboot` to revert permanently to Stock Bank 0.

---

## Credits & Acknowledgments

- **[rastral-null/openwrt-ts7022](https://github.com/rastral-null/openwrt-ts7022)** — RTL8197F OpenWrt 6.18 target overlay (`target/linux/rtl819x`) that this port builds upon.
- **OpenWrt Project** — build system, LuCI, `procd`, `ubus`/`rpcd`, and `sysupgrade` infrastructure.
- **Linux DSA & `rtl8365mb` Maintainers** — mainline `realtek-smi` / `rtl8365mb` DSA switch driver and `tag_rtl8_4` tagger framework.

## License

All patches, scripts, and packages in this repository are licensed under **GPL-2.0-only** (see [LICENSE](LICENSE)).

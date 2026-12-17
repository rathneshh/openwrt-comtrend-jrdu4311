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

## Installation Guide (`tools/jrdu-install.sh` + UART/TFTP)

Installing OpenWrt writes **Bank 2** only (`ubi` on `mtd9` and `cr6c` `kernel` on `mtd7`), leaving **Stock Bank 1** untouched. Every command below is labeled with where to run it (`[Host PC]`, `[Router — Stock Shell]`, `[Router — <RealTek> UART]`, or `[Router — OpenWrt]`).

### Before You Start

- **Hardware**:
  - **3.3 V TTL USB-UART adapter** connected to UART0 (TX, RX, GND; **3.3 V logic only — never 5 V**). Serial settings: **`38400 8N1`**, flow control **OFF** (`picocom -b 38400 --flow n /dev/ttyUSB0` or `screen /dev/ttyUSB0 38400`).
  - Power the switch via Reverse-PoE on Ports 1–7 (Yellow) and connect your PC Ethernet cable as shown in the **Physical Port Layout** below (Ports 1–7 Yellow = Gigabit Data + Reverse PoE-In; Port 8 Blue = Gigabit Data + active 48–54 V 802.3af/at PoE-Out, safe for standard non-PoE devices, avoid 24 V passive PoE).
- **Host PC packages (Ubuntu / Debian)**:
  ```sh
  # [Host PC]
  sudo apt update && sudo apt install -y tftp-hpa openssh-client sshpass iproute2 coreutils picocom
  ```
- **Stage all 4 required files into ONE working directory (`~/jrdu-flash`)** and stay in `~/jrdu-flash` for the entire install (no directory hopping):
  - `jrdu-install.sh` (copied from `tools/jrdu-install.sh`)
  - `openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-initramfs-kernel.bin`
  - `openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-squashfs-sysupgrade.bin`
  - `sha256sums`
  ```sh
  # [Host PC]
  mkdir -p ~/jrdu-flash
  # Copy tools/jrdu-install.sh and the v1.2.0 release (or built) images into ~/jrdu-flash, then:
  cd ~/jrdu-flash
  sha256sum -c --ignore-missing sha256sums
  ```

---

### Step 0 — Unlock & Provision Factory Unit (Required Prerequisite)

> *Skip Step 0 only if your unit is already converted to flat switching with stock SSH enabled on `192.168.33.1`.*

Out-of-the-box Jio/Comtrend JRDU4311 units lock management to VLAN 960 with port isolation and stock SSH disabled. Run the provisioning script from [jio-rmdu-switch-conversion (TUTORIAL.md)](https://github.com/rathneshh/jio-rmdu-switch-conversion/blob/main/TUTORIAL.md) first:

#### Physical Port Layout

```text
[ Port 1 ] [ Port 2 ] [ Port 3 ] [ Port 4 ] [ Port 5 ] [ Port 6 ] [ Port 7 ]   [ Port 8 ]
(YELLOW)   (YELLOW)   (YELLOW)   (YELLOW)   (YELLOW)   (YELLOW)   (YELLOW)     (BLUE)
   |                                                      |                    |
   +- PC Connect (VLAN 960 on R1.0.33+)                   +- PoE Power IN      +- Active 802.3af/at PoE Out / Data
```

- **Ports 1–7 (Yellow):** Gigabit Data + Reverse PoE-In (48–54 V 802.3af/at or stock 54 V Jio PoE injector).
- **Port 8 (Blue):** Gigabit Data + active 48–54 V IEEE 802.3af/at PoE-Out (safe for standard non-PoE PCs/devices via TI eFuse auto-detection; do not connect 24 V passive PoE gear).

#### Cabling & Provisioning

1. Power the unit via PoE injector into **Port 7** (on R1.0.8 firmware, plug PoE power into Ports 2–6 instead).
2. Connect your Linux PC Ethernet cable to **Port 1** (on R1.0.33+ firmware) or **Port 7 / Port 8** (on R1.0.8 firmware).
3. Wait **45–60 seconds** for Stock Linux to finish booting, then run:
   ```sh
   # [Host PC]
   sudo apt update && sudo apt install -y python3 python3-pexpect git
   git clone https://github.com/rathneshh/jio-rmdu-switch-conversion.git ~/jio-rmdu-switch-conversion
   cd ~/jio-rmdu-switch-conversion
   chmod +x provision_new_rmdu.py
   sudo ./provision_new_rmdu.py
   ```
4. Select the connected Ethernet adapter when prompted and wait for **`CONVERSION SUCCESSFUL!`** (~35 s reboot).

Step 0 removes VLAN 960 / port isolation, enables flat untagged Gigabit switching, disables TR-069/MQTT, and permanently enables Dropbear SSH (`SSH_ENABLE=1`) on `192.168.33.1`. Once `CONVERSION SUCCESSFUL!` finishes, attach your 3.3 V UART adapter (`38400 8N1`), run `cd ~/jrdu-flash`, and proceed to **Step 1**.

#### Stock Default Credentials

The UART serial console (`38400 8N1`) and Stock Dropbear SSH (`192.168.33.1`) use the default stock credentials below:

| Service | Protocol / Port | Username | Password | Notes |
|---|---|---|---|---|
| **UART Serial Shell** | Serial `38400` | `root` | `YG*vd2!C2DL=LYXn3ni@` | `SUPER_ADMIN_USER_PASSWORD="WUcqdmQyIUMyREw9TFlYbjNuaUA="` |
| **SSH (Dropbear)** | TCP `22` | `root` | `YG*vd2!C2DL=LYXn3ni@` | `SSH_ENABLE=1` (Dropbear v2020.81) |
| **Telnet** | TCP `23` | `root` | `YG*vd2!C2DL=LYXn3ni@` | `TELNET_ENABLE=1` (BusyBox `telnetd`) |
| **Web UI (HTTP/HTTPS)** | TCP `80` / `443` | `admin` | `JRDU4311<lowercase_mac_no_colons>` | Derived dynamically from the unit's MAC address |
| **System Service Account** | N/A | `jio` | N/A | Service account for Boa (`UID 1000, GID 0` in `/etc/passwd_orig`) |

---

### Step 1 — Back Up Stock NAND & Stage Bootloader (Stock Bank 0)

1. **`[Host PC]` Enter `~/jrdu-flash`, define your shell helpers once**, bring up `192.168.33.2/24`, and upload `./jrdu-install.sh` (Stock BusyBox has no `scp` server):
   ```sh
   # [Host PC]
   cd ~/jrdu-flash
   IF=<your-eth-if>                        # e.g. enp3s0 or enx... (find with: ip -br link)
   export SSHPASS='YG*vd2!C2DL=LYXn3ni@'   # single quotes required for * and !
   SSH_OPTS="-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null"
   STOCK_SSH="sshpass -e ssh $SSH_OPTS root@192.168.33.1"
   OWRT_SSH="ssh $SSH_OPTS root@192.168.10.1"
   OWRT_SCP="scp -O $SSH_OPTS"

   sudo ip link set "$IF" up
   sudo ip addr replace 192.168.33.2/24 dev "$IF"
   ping -c 2 192.168.33.1

   $STOCK_SSH 'cat > /tmp/jrdu-install.sh && chmod +x /tmp/jrdu-install.sh' < ./jrdu-install.sh
   ```
   *(If you prefer not to use `sshpass`, omit `sshpass -e` from `STOCK_SSH`. If stock SSH is not enabled yet, run `python3 -m http.server 8000` inside `~/jrdu-flash` on `[Host PC]` and `wget -O /tmp/jrdu-install.sh http://192.168.33.2:8000/jrdu-install.sh && chmod +x /tmp/jrdu-install.sh` on `[Router — Stock Shell]`.)*

2. **`[Router — Stock Shell]` Run the read-only pre-flight check:**
   ```sh
   # [Router — Stock Shell]
   /tmp/jrdu-install.sh stock-check
   ```

3. **`[Host PC]` Stream `mtd1..mtd11` + metadata directly off the switch into `./stock-backup/`** (`mtd1..mtd11` total `101 MiB`, which cannot fit in the switch's 64 MiB RAM `/tmp`; `mtd0` is intentionally skipped because its `< 1 MiB` HW-BCH region panics Stock Linux 3.10 if read from offset `0`):
   ```sh
   # [Host PC]
   mkdir -p ./stock-backup

   $STOCK_SSH 'boot-cfg get_all' > ./stock-backup/boot-cfg-get_all.txt
   $STOCK_SSH 'cat /proc/mtd'    > ./stock-backup/proc-mtd.txt
   $STOCK_SSH '[ -f /hw_setting/hw.bin ] && cat /hw_setting/hw.bin' > ./stock-backup/hw.bin || rm -f ./stock-backup/hw.bin

   for i in 1 2 3 4 5 6 7 8 9 10 11; do
     echo "Streaming mtd${i}..."
     $STOCK_SSH "/tmp/jrdu-install.sh stock-dump-part $i" > ./stock-backup/mtd${i}.bin
   done

   # Verify every partition is non-zero and matches /proc/mtd, then record host SHA-256s
   ls -lh ./stock-backup/
   (cd ./stock-backup && sha256sum mtd*.bin boot-cfg-get_all.txt proc-mtd.txt > sha256sums && sha256sum -c sha256sums)
   ```

4. **`[Router — Stock Shell]` Stage `CFG` and reboot** (stops `timelycheck`, sets `bootrstop=1`, `bootcnt=0`, `bootmaxcnt=255`, `is_fw_dual_image=0`, and keeps `bootbank=0` so Stock Bank 1 is never overwritten):
   ```sh
   # [Router — Stock Shell]
   /tmp/jrdu-install.sh stock-stage-prep --backup-confirmed --yes && reboot
   ```

---

### Step 2 — RAM-Boot OpenWrt via `<RealTek>` TFTP

1. **`[Host PC]` Switch `$IF` to `192.168.1.2/24`** (`<RealTek>` listens on `192.168.1.6`):
   ```sh
   # [Host PC]
   sudo ip addr del 192.168.33.2/24 dev "$IF" 2>/dev/null || true
   sudo ip addr replace 192.168.1.2/24 dev "$IF"
   ```

2. **`[Router — <RealTek> UART]` Hold `ESC` during boot** until `<RealTek>` appears, then run each line separately:
   ```text
   AUTOBURN 0
   LOADADDR 82000000
   ```

3. **`[Host PC]` Upload `initramfs-kernel.bin` in binary mode** and confirm `<RealTek>` prints `5,296,592` bytes received (for `v1.2.0`):
   ```sh
   # [Host PC]
   tftp -m binary 192.168.1.6 -c put openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-initramfs-kernel.bin
   ```

4. **`[Router — <RealTek> UART]` Boot RAM OpenWrt** (`lzma-loader` automatically quiesces bootloader NIC DMA, so leave Ethernet plugged in):
   ```text
   J 82000000
   ```

---

### Step 3 — Flash OpenWrt to Bank 2 (RAM-Booted OpenWrt)

1. **`[Host PC]` Switch `$IF` to `192.168.10.2/24` and copy both files with `$OWRT_SCP`** (`-O` forces legacy SCP for Dropbear under OpenSSH 9+, and `$SSH_OPTS` avoids host-key conflicts between ephemeral `initramfs` and flashed OpenWrt):
   ```sh
   # [Host PC]
   sudo ip addr del 192.168.1.2/24 dev "$IF" 2>/dev/null || true
   sudo ip addr replace 192.168.10.2/24 dev "$IF"
   ping -c 2 192.168.10.1

   $OWRT_SCP ./jrdu-install.sh \
     openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-squashfs-sysupgrade.bin \
     root@192.168.10.1:/tmp/
   ```

2. **`[Router — OpenWrt]` Connect via `$OWRT_SSH` (or UART), verify SHA-256, run safety checks, and flash Bank 2** (flashes `ubi` `mtd9` first and `kernel` `mtd7` last with read-back SHA-256, then warm-reboots back into Stock Bank 0):
   ```sh
   # [Router — OpenWrt]
   sha256sum /tmp/openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-squashfs-sysupgrade.bin
   chmod +x /tmp/jrdu-install.sh
   /tmp/jrdu-install.sh check
   /tmp/jrdu-install.sh install --yes \
     /tmp/openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-squashfs-sysupgrade.bin \
     60e3eb60d62fe4dc7c274be7a8115c0ee7cf5d0447dd7f303b0b670a7fceee45
   ```
   *(Replace the optional SHA-256 argument if you built your own image from source.)*

---

### Step 4 — Activate Bank 2 (Stock Bank 0)

1. **`[Host PC]` Switch `$IF` back to `192.168.33.2/24`, re-upload `./jrdu-install.sh`** (the reboot cleared `/tmp`), and clear `SSHPASS`:
   ```sh
   # [Host PC] (re-run the Step 1.1 helper exports if you opened a new terminal)
   sudo ip addr del 192.168.10.2/24 dev "$IF" 2>/dev/null || true
   sudo ip addr replace 192.168.33.2/24 dev "$IF"
   ping -c 2 192.168.33.1

   $STOCK_SSH 'cat > /tmp/jrdu-install.sh && chmod +x /tmp/jrdu-install.sh' < ./jrdu-install.sh
   unset SSHPASS
   ```

2. **`[Router — Stock Shell]` Activate Bank 2 and reboot** (verifies `cr6c` magic on `linux2` and `hsqs` stub on `rootfs2` before setting `bootbank=1`):
   ```sh
   # [Router — Stock Shell]
   /tmp/jrdu-install.sh stock-activate-bank2 --yes && reboot
   ```

---

### Step 5 — First Boot & Quick Health Check (OpenWrt Bank 2)

1. **`[Host PC]` Switch `$IF` back to `192.168.10.2/24`:**
   ```sh
   # [Host PC]
   sudo ip addr del 192.168.33.2/24 dev "$IF" 2>/dev/null || true
   sudo ip addr replace 192.168.10.2/24 dev "$IF"
   ping -c 2 192.168.10.1
   ```

2. **`[Router — OpenWrt]` Open LuCI at `http://192.168.10.1` or connect via `$OWRT_SSH`**, verify system health, and set a root password:

```sh
# [Router — OpenWrt]
dmesg | grep -iE 'jrdu4311-mac|wdt'
cat /sys/class/watchdog/watchdog0/state
cat /sys/class/mtd/mtd9/ecc_failures /sys/class/mtd/mtd9/corrected_bits
for d in eth0 br-lan lan1 lan8; do ip link show "$d"; done
ubus call jrdu.poe status
ubus call jrdu.switch status
passwd
```

Expected: `jrdu4311-mac` applied factory MAC from `stock-setting2` (or `stock-setting`), `watchdog0/state` = `active`, `mtd9` ECC `0` / `0`, and both `ubus` calls return `"ok": true`. Open **`Status -> Power / PoE`** and **`Network -> Switch Features`** in LuCI.

> **Note:** Once flashed OpenWrt is permanently installed, remove any stale `192.168.10.1` host key with `ssh-keygen -R 192.168.10.1` before using plain `ssh root@192.168.10.1`.

---

### Upgrading Existing OpenWrt & Direct RAM-Boot

- **Already on OpenWrt (`v1.0.0` / `v1.1.0`):** Skip Steps 1–4 and use **Subsequent Upgrades** below (`sysupgrade` or LuCI `System -> Backup / Flash Firmware`).
- **Direct RAM-Boot Recovery (when `bootrstop=1` and Bank 2 are already active):** Run Step 2 to RAM-boot `initramfs-kernel.bin`, then flash directly with `/tmp/jrdu-install.sh install --yes /tmp/...-sysupgrade.bin` without returning to Stock Bank 0.

---

### Troubleshooting

| Symptom | Cause & Fix |
|---|---|
| `WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!` | RAM-booted `initramfs` generates a fresh ephemeral Dropbear host key on each boot; use `$OWRT_SSH` / `$OWRT_SCP` (`$SSH_OPTS`) during install, then run `ssh-keygen -R 192.168.10.1` once permanently flashed. |
| `scp` fails with `sftp-server: not found` | OpenSSH 9+ defaults to SFTP; use `$OWRT_SCP` (`scp -O ...`) to force legacy SCP with Dropbear. |
| `scp` fails on Stock Bank 0 | Stock BusyBox has no `scp` server; pipe over `$STOCK_SSH 'cat > /tmp/jrdu-install.sh' < ./jrdu-install.sh` or use HTTP. |
| `<RealTek>` does not catch `ESC` | Confirm `38400 8N1` with **flow control OFF**, check TX/RX wiring, and confirm `bootrstop=1` was set in Step 1. |
| TFTP times out or stalls | Confirm host IP is `192.168.1.2/24` on Sockets 1–7, use `-m binary`, and allow UDP port 69 in host firewall (`ufw`). |
| `jrdu-install.sh check` / `install` aborts | Intentional safety gate — nothing was written to flash. Read the `ERR:` message (e.g., run `stock-stage-prep` if `CFG` is not `maxcnt=0xff, dual=0x00`). |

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

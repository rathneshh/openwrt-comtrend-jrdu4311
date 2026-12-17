# UART / TFTP Installation & Recovery Guide (`tools/jrdu-install.sh`)

> **Looking for the easier zero-UART Ethernet installer?** For units matching the tested stock `R1.0.33` profile, use `tools/jrdu-fwkit install-openwrt` in [README.md](README.md) — no USB-UART adapter or case opening required. Use this UART/TFTP guide if your unit fails `sudo ./tools/jrdu-fwkit check` (such as stock `R1.0.8`, whose `/bin/boot-cfg` lacks `set_boot_max_cnt`), hits a Bank 2 `v2r`/`BBT` bad-block remap, or needs `<RealTek>` recovery. **Always back up NAND (`mtd1..mtd11`) off-device first before modifying flash or `boot-cfg`.**

Installing OpenWrt writes **Bank 2** only (`ubi` on `mtd9` and `cr6c` `kernel` on `mtd7`), leaving **Stock Bank 1** untouched. Every command below is labeled with where to run it (`[Host PC]`, `[Router — Stock Shell]`, `[Router — <RealTek> UART]`, or `[Router — OpenWrt]`).

**Jump to:** [Before You Start](#before-you-start) · [Step 0: Provision](#step-0--unlock--provision-factory-unit-required-prerequisite) · [Credentials](#stock-default-credentials) · [Step 1: Backup & Stage](#step-1--back-up-stock-nand--stage-bootloader-stock-bank-0) · [Step 2: RAM-Boot (`<RealTek>`)](#step-2--ram-boot-openwrt-via-realtek-tftp) · [Step 3: Flash Bank 2](#step-3--flash-openwrt-to-bank-2-ram-booted-openwrt) · [Step 4: Activate Bank 2](#step-4--activate-bank-2-stock-bank-0) · [Step 5: Health Check](#step-5--first-boot--quick-health-check-openwrt-bank-2) · [Recovery](#direct-ram-boot--recovery) · [Troubleshooting](#troubleshooting)

---

## Before You Start

- **Hardware**:
  - **3.3 V TTL USB-UART adapter** connected to UART0 (TX, RX, GND; **3.3 V logic only — never 5 V**). Serial settings: **`38400 8N1`**, flow control **OFF** (`picocom -b 38400 --flow n /dev/ttyUSB0` or `screen /dev/ttyUSB0 38400`).
  - Power the switch via Reverse-PoE on Ports 1–7 (Yellow) and connect your PC Ethernet cable as shown in the **Physical Port Layout** below (Ports 1–7 Yellow = Gigabit Data + Reverse PoE-In; Port 8 Blue = Gigabit Data + active 48–54 V 802.3af/at PoE-Out, safe for standard non-PoE devices, avoid 24 V passive PoE).
- **Host PC packages (Ubuntu / Debian)**:
  ```sh
  # [Host PC]
  sudo apt update && sudo apt install -y tftp-hpa openssh-client sshpass iproute2 coreutils picocom
  ```
- **Stage all 4 required files into ONE working directory (`~/jrdu-flash`)** and stay in `~/jrdu-flash` for the entire install:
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

## Step 0 — Unlock & Provision Factory Unit (Required Prerequisite)

> *Skip Step 0 only if your unit is already converted to flat switching with stock SSH enabled on `192.168.33.1`.*

Out-of-the-box Jio/Comtrend JRDU4311 units lock management to VLAN 960 with port isolation and stock SSH disabled. You can run `sudo ./tools/jrdu-fwkit provision` or follow [jio-rmdu-switch-conversion (TUTORIAL.md)](https://github.com/rathneshh/jio-rmdu-switch-conversion/blob/main/TUTORIAL.md):

```text
[ Port 1 ] [ Port 2 ] [ Port 3 ] [ Port 4 ] [ Port 5 ] [ Port 6 ] [ Port 7 ]   [ Port 8 ]
(YELLOW)   (YELLOW)   (YELLOW)   (YELLOW)   (YELLOW)   (YELLOW)   (YELLOW)     (BLUE)
   |                                                      |                    |
   +- PC Connect (VLAN 960 on R1.0.33+)                   +- PoE Power IN      +- Active 802.3af/at PoE Out / Data
```

### Stock Default Credentials

| Service | Protocol / Port | Username | Password | Notes |
|---|---|---|---|---|
| **UART Serial Shell** | Serial `38400` | `root` | `YG*vd2!C2DL=LYXn3ni@` | `SUPER_ADMIN_USER_PASSWORD="WUcqdmQyIUMyREw9TFlYbjNuaUA="` |
| **SSH (Dropbear)** | TCP `22` | `root` | `YG*vd2!C2DL=LYXn3ni@` | `SSH_ENABLE=1` (Dropbear v2020.81) |
| **Telnet** | TCP `23` | `root` | `YG*vd2!C2DL=LYXn3ni@` | `TELNET_ENABLE=1` (BusyBox `telnetd`) |
| **Web UI (HTTP/HTTPS)** | TCP `80` / `443` | `admin` | `JRDU4311<lowercase_mac_no_colons>` | Derived dynamically from the unit's MAC address |
| **System Service Account** | N/A | `jio` | N/A | Service account for Boa (`UID 1000, GID 0` in `/etc/passwd_orig`) |

---

## Step 1 — Back Up Stock NAND & Stage Bootloader (Stock Bank 0)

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

2. **`[Router — Stock Shell]` Run the read-only pre-flight check:**
   ```sh
   # [Router — Stock Shell]
   /tmp/jrdu-install.sh stock-check
   ```

3. **`[Host PC]` Stream `mtd1..mtd11` + metadata directly off the switch into `./stock-backup/`** (`mtd0` is intentionally skipped because its `< 1 MiB` HW-BCH region panics Stock Linux 3.10 if read from offset `0`):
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

   ls -lh ./stock-backup/
   (cd ./stock-backup && sha256sum mtd*.bin boot-cfg-get_all.txt proc-mtd.txt > sha256sums && sha256sum -c sha256sums)
   ```

4. **`[Router — Stock Shell]` Stage `CFG` and reboot** (keeps `bootbank=0` and prevents Bank 2 from ever overwriting Bank 1):
   ```sh
   # [Router — Stock Shell]
   /tmp/jrdu-install.sh stock-stage-prep --backup-confirmed --yes && reboot
   ```

---

## Step 2 — RAM-Boot OpenWrt via `<RealTek>` TFTP

1. **`[Host PC]` Switch `$IF` to `192.168.1.2/24` and pin a `/32` host route to `192.168.1.6`** (prevents home `192.168.1.0/24` Wi-Fi from stealing `<RealTek>` TFTP packets):
   ```sh
   # [Host PC]
   sudo ip addr del 192.168.33.2/24 dev "$IF" 2>/dev/null || true
   sudo ip addr replace 192.168.1.2/24 dev "$IF"
   sudo ip route replace 192.168.1.6/32 dev "$IF" src 192.168.1.2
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

4. **`[Router — <RealTek> UART]` Boot RAM OpenWrt** (`lzma-loader` automatically quiesces bootloader NIC DMA):
   ```text
   J 82000000
   ```

---

## Step 3 — Flash OpenWrt to Bank 2 (RAM-Booted OpenWrt)

1. **`[Host PC]` Remove the temporary `/32` route, switch `$IF` to `192.168.10.2/24`, and copy both files with `$OWRT_SCP`:**
   ```sh
   # [Host PC]
   sudo ip route del 192.168.1.6/32 2>/dev/null || true
   sudo ip addr del 192.168.1.2/24 dev "$IF" 2>/dev/null || true
   sudo ip addr replace 192.168.10.2/24 dev "$IF"
   ping -c 2 192.168.10.1

   $OWRT_SCP ./jrdu-install.sh \
     openwrt-rtl819x-rtl8197f-comtrend_jrdu4311-squashfs-sysupgrade.bin \
     root@192.168.10.1:/tmp/
   ```

2. **`[Router — OpenWrt]` Connect via `$OWRT_SSH` (or UART), verify SHA-256, run safety checks, and flash Bank 2:**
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

## Step 4 — Activate Bank 2 (Stock Bank 0)

1. **`[Host PC]` Switch `$IF` back to `192.168.33.2/24`, re-upload `./jrdu-install.sh`**, and clear `SSHPASS`:
   ```sh
   # [Host PC]
   sudo ip addr del 192.168.10.2/24 dev "$IF" 2>/dev/null || true
   sudo ip addr replace 192.168.33.2/24 dev "$IF"
   ping -c 2 192.168.33.1

   $STOCK_SSH 'cat > /tmp/jrdu-install.sh && chmod +x /tmp/jrdu-install.sh' < ./jrdu-install.sh
   unset SSHPASS
   ```

2. **`[Router — Stock Shell]` Activate Bank 2 and reboot:**
   ```sh
   # [Router — Stock Shell]
   /tmp/jrdu-install.sh stock-activate-bank2 --yes && reboot
   ```

---

## Step 5 — First Boot & Quick Health Check (OpenWrt Bank 2)

```sh
# [Host PC]
sudo ip addr del 192.168.33.2/24 dev "$IF" 2>/dev/null || true
sudo ip addr replace 192.168.10.2/24 dev "$IF"
ping -c 2 192.168.10.1
```

Open LuCI at **`http://192.168.10.1`** or connect via `$OWRT_SSH`:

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

> Once permanently flashed, clear any stale `192.168.10.1` entry with `ssh-keygen -R 192.168.10.1` before using plain `ssh root@192.168.10.1`.

---

## Direct RAM-Boot & Recovery

- **Boot RAM OpenWrt from `<RealTek>`** (when `bootrstop=1` is already set): run Step 2 (`AUTOBURN 0` -> `LOADADDR 82000000` -> TFTP `initramfs-kernel.bin` -> `J 82000000`), then flash with `/tmp/jrdu-install.sh install --yes /tmp/...-sysupgrade.bin`.
- **Temporarily boot Stock Bank 1 from `<RealTek>` (read-only flash read to RAM):**
  ```text
  NANDR 800010 a0a00000 1a900a
  EW B8010028 0
  EW B8010000 0
  EW B801002C FFFFFFFF
  J 80a00000
  ```
  Answer `y` when `NANDR` prompts. From Stock Bank 1 you can run `boot-cfg set_bank 0 && boot-cfg set_cnt 0 && reboot` to revert permanently to Stock Bank 0.

---

## Troubleshooting

| Symptom | Cause & Fix |
|---|---|
| `WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!` | RAM-booted `initramfs` generates an ephemeral Dropbear host key on each boot; use `$OWRT_SSH` / `$OWRT_SCP`, then run `ssh-keygen -R 192.168.10.1` once permanently flashed. |
| `scp` fails with `sftp-server: not found` | OpenSSH 9+ defaults to SFTP; use `$OWRT_SCP` (`scp -O ...`) for Dropbear. |
| `scp` fails on Stock Bank 0 | Stock BusyBox has no `scp` server; pipe over `$STOCK_SSH 'cat > /tmp/jrdu-install.sh' < ./jrdu-install.sh`. |
| `<RealTek>` does not catch `ESC` | Confirm `38400 8N1` with **flow control OFF**, check TX/RX wiring, and confirm `bootrstop=1` was set in Step 1. |
| TFTP times out or stalls | Confirm `192.168.1.2/24` and the `/32` route to `192.168.1.6` on `$IF`, use `-m binary`, and allow UDP port 69 in host firewall (`ufw`). |
| `jrdu-install.sh check` / `install` aborts | Intentional safety gate — nothing was written to flash. Read the `ERR:` message. |

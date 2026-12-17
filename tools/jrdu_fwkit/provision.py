# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
"""Factory VLAN 960 -> flat untagged switching + Dropbear SSH provisioner.

pexpect is imported lazily inside run_provision() so backup, factory-reset, and
already-provisioned install-openwrt work without python3-pexpect installed.
"""
from __future__ import annotations

import time
import urllib.error
import urllib.request

from . import hostnet, sshx, ui


def trigger_http_endpoint(ip: str, endpoint_name: str) -> bool:
    url = f"http://{ip}/{endpoint_name}"
    ui.info(f"Sending activation trigger: {url}")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "JRDU-Provisioner/1.0"})
        with urllib.request.urlopen(req, timeout=4) as resp:
            return resp.status in (200, 204)
    except urllib.error.HTTPError as e:
        return e.code in (200, 204)
    except Exception:
        return False


def classify_firmware_probe(version_text: str, ssh_enable_out: str, trunk_out: str) -> tuple[str, str]:
    ver_line = ""
    for line in version_text.splitlines():
        s = line.strip()
        if s and not s.startswith("cat ") and not s.endswith("#"):
            ver_line = s
            break
    if "SSH_ENABLE=" in ssh_enable_out:
        return "r1033", ver_line or "R1.0.33+"
    if "R1.0.8" in version_text or "PORT_VLAN_TRUNK=" in trunk_out:
        return "r108", ver_line or "R1.0.8"
    raise RuntimeError(f"Unrecognized stock firmware (version={ver_line!r})")


def build_conversion_pipeline(fw_profile: str) -> list[tuple[str, str]]:
    common_backup = (
        "Preserving original /hw_setting/hw.bin.orig",
        "[ -f /hw_setting/hw.bin.orig ] || cp /hw_setting/hw.bin /hw_setting/hw.bin.orig; sync",
    )
    common_isolation = (
        "Disabling ASIC port isolation",
        "port -i 0; flash set PORT_ISOLATION_MASK_GROUP1 0; flash get PORT_ISOLATION_MASK_GROUP1",
    )
    common_untrunk = (
        "Clearing VLAN trunk mask on all 8 ports",
        "flash set PORT_VLAN_TRUNK 0000000000000000; flash get PORT_VLAN_TRUNK",
    )
    common_dhcp = (
        "Disabling DHCP snooping",
        "flash set DHCP_SNOOPING_ENABLED 0; echo 0 > /proc/rtl865x/switch_dhcp_snooping 2>/dev/null || true",
    )
    common_cwmp = (
        "Disabling TR-069 / CWMP / NTP phone-home",
        "tr069 set tr069_enable 0; flash set CWMP_ENABLED 0; flash set CWMP_INFORM_ENABLE 0; "
        "flash set CWMP_FLAG 0; flash set NTP_ENABLED 0; killall cwmpClient ntp_inet 2>/dev/null || true",
    )
    common_mqtt = (
        "Disabling stock MQTT daemon",
        "flash set MQTT_ENABLE 0; flash get MQTT_ENABLE",
    )
    if fw_profile == "r108":
        return [
            common_backup,
            common_isolation,
            common_untrunk,
            (
                "Configuring flat untagged VLAN 10",
                "flash set VLAN_TBL_NUM 0; flash set VLAN_ENABLED 1; vlan -a -i 10 -p 0 -m 0x1ff -t 0x100; vlan -l",
            ),
            common_dhcp,
            common_cwmp,
            common_mqtt,
        ]
    return [
        common_backup,
        common_isolation,
        common_untrunk,
        (
            "Disabling carrier VLANs in flash MIB",
            "vlan -e 0; flash set VLAN_ENABLED 0; flash get VLAN_ENABLED",
        ),
        common_dhcp,
        common_cwmp,
        common_mqtt,
        (
            "Enabling permanent Dropbear SSH & Telnet",
            "flash set SSH_ENABLE 1; flash set TELNET_ENABLE 1; flash get SSH_ENABLE; flash get TELNET_ENABLE",
        ),
    ]


def run_provision(
    *,
    iface: str | None = None,
    stock_user: str = "root",
    stock_password: str = "",
    dry_run: bool = False,
) -> bool:
    ui.header("PROVISION FACTORY JRDU4311")
    if dry_run:
        ui.dry(f"bring up temporary VLAN {hostnet.FACTORY_VLAN} ({hostnet.STOCK_ALIAS}) on {iface or '<auto>'}")
        ui.dry(f"trigger http://{hostnet.STOCK_IP}/SSH_ENABLE if port 22 is closed")
        ui.dry(f"SSH as {stock_user}@{hostnet.STOCK_IP}, classify R1.0.8/R1.0.33+, apply flat-switch + SSH_ENABLE=1 pipeline, reboot")
        return True

    try:
        import pexpect  # lazy import: only required when provision actually runs
    except ImportError:
        ui.err("python3-pexpect is not installed. Install it with: sudo apt install -y python3-pexpect")
        return False

    with hostnet.AliasManager(iface, dry_run=dry_run) as aliases:
        ip = hostnet.STOCK_IP
        used_vlan: str | None = None

        if not aliases.ensure_alias(hostnet.STOCK_ALIAS):
            return False

        reachable = hostnet.ping_once(ip, timeout=2) or sshx.tcp_open(ip, 22, 1.5) or sshx.tcp_open(ip, 80, 1.5)
        if not reachable:
            ui.info(f"Unit not reachable untagged; probing VLAN {hostnet.FACTORY_VLAN}...")
            used_vlan = aliases.vlan_up(hostnet.FACTORY_VLAN, hostnet.STOCK_ALIAS)
            if not used_vlan:
                ui.err(f"Could not create VLAN {hostnet.FACTORY_VLAN} interface.")
                return False
            time.sleep(1.0)
            reachable = hostnet.ping_once(ip, timeout=2) or sshx.tcp_open(ip, 80, 2.0) or sshx.tcp_open(ip, 22, 2.0)
            if not reachable:
                ui.err(f"Switch did not respond on {ip} (untagged or VLAN {hostnet.FACTORY_VLAN}).")
                return False

        if not sshx.tcp_open(ip, 22, 1.5):
            trigger_http_endpoint(ip, "SSH_ENABLE")
            for _ in range(10):
                if sshx.tcp_open(ip, 22, 1.0):
                    break
                time.sleep(1.0)
            else:
                ui.err(f"SSH port 22 did not open on {ip} after /SSH_ENABLE trigger.")
                return False

        cmd = (
            f"ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null "
            f"-o ConnectTimeout=8 {stock_user}@{ip}"
        )
        child = pexpect.spawn(cmd, timeout=12)
        try:
            idx = child.expect(["[Pp]assword:", "# ", pexpect.EOF, pexpect.TIMEOUT])
            if idx == 0:
                child.sendline(stock_password)
                idx2 = child.expect(["# ", "[Pp]assword:", pexpect.EOF, pexpect.TIMEOUT])
                if idx2 != 0:
                    ui.err("Stock SSH authentication failed (check stock root password in README.md).")
                    return False
            elif idx != 1:
                ui.err("Switch did not offer an SSH login or shell prompt.")
                return False
            ui.ok(f"Authenticated to {ip}")

            child.sendline("cat /etc/version 2>/dev/null || true")
            child.expect("# ")
            ver_txt = child.before.decode(errors="ignore")

            child.sendline("flash get SSH_ENABLE 2>&1 | head -n 1")
            child.expect("# ")
            ssh_out = child.before.decode(errors="ignore")

            child.sendline("flash get PORT_VLAN_TRUNK 2>&1 | head -n 1")
            child.expect("# ")
            trunk_out = child.before.decode(errors="ignore")

            fw_profile, ver_label = classify_firmware_probe(ver_txt, ssh_out, trunk_out)
            ui.ok(f"Detected stock firmware profile: {fw_profile} ({ver_label})")

            pipeline = build_conversion_pipeline(fw_profile)
            for i, (desc, remote_cmd) in enumerate(pipeline, 1):
                ui.step(f"{i}/{len(pipeline)}", desc)
                child.sendline(remote_cmd)
                child.expect("# ")
                time.sleep(0.1)

            ui.info("Rebooting switch into flat-switch mode with SSH enabled...")
            child.sendline("sync && reboot")
            time.sleep(2.0)
        finally:
            try:
                child.close(force=True)
            except Exception:
                pass
            if used_vlan:
                aliases.vlan_down(used_vlan)

        if not aliases.ensure_alias(hostnet.STOCK_ALIAS):
            return False
        if not hostnet.wait_for_ping(
            ip,
            down_timeout=20,
            up_timeout=90,
            maintain=lambda: aliases.reapply_alias(hostnet.STOCK_ALIAS),
        ):
            ui.err("Timed out waiting for provisioned switch on 192.168.33.1.")
            return False
        ui.ok("Provisioning complete! Switch is reachable untagged at 192.168.33.1 with SSH enabled.")
        return True

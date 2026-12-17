# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
"""Credential-free SSH transport to Stock Bank 0 and OpenWrt on the JRDU4311.

Stock passwords are NEVER hardcoded: they come exclusively from --stock-password-file,
the JRDU_STOCK_PASS environment variable, or an interactive getpass() prompt, and are
passed to sshpass -e via the SSHPASS environment variable only (never CLI argv).
"""
from __future__ import annotations

import getpass
import os
import socket
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

from . import ui

SSH_BASE = [
    "-o", "StrictHostKeyChecking=no",
    "-o", "UserKnownHostsFile=/dev/null",
    "-o", "LogLevel=ERROR",
    "-o", "ConnectTimeout=8",
    "-o", "ServerAliveInterval=10",
    "-o", "ServerAliveCountMax=6",
]


class CredentialError(RuntimeError):
    """Raised when no stock password source is available."""


class Result(NamedTuple):
    rc: int
    out: str
    err: str

    @property
    def ok(self) -> bool:
        return self.rc == 0


def tcp_open(ip: str, port: int = 22, timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except OSError:
        return False


def resolve_stock_password(
    password_file: Path | str | None = None,
    *,
    allow_prompt: bool = True,
) -> str:
    """Resolve stock root password from file, JRDU_STOCK_PASS env, or interactive prompt."""
    if password_file is not None:
        p = Path(password_file).expanduser()
        if not p.is_file():
            raise CredentialError(f"Stock password file not found: {p}")
        pw = p.read_text(encoding="utf-8").splitlines()[0] if p.stat().st_size > 0 else ""
        if not pw:
            raise CredentialError(f"Stock password file is empty: {p}")
        return pw

    env_pw = os.environ.get("JRDU_STOCK_PASS")
    if env_pw:
        return env_pw

    if allow_prompt and sys.stdin.isatty():
        pw = getpass.getpass("Stock root password (see README.md): ")
        if pw:
            return pw
        raise CredentialError("Empty stock password entered.")

    raise CredentialError(
        "No stock password supplied. Pass --stock-password-file <path>, set JRDU_STOCK_PASS, "
        "or run in an interactive terminal (see README.md for stock default credentials)."
    )


class Switch:
    def __init__(self, ip: str, *, user: str = "root", password: str = "", port: int = 22, dry_run: bool = False):
        self.ip = ip
        self.user = user
        self.password = password
        self.port = port
        self.dry_run = dry_run
        self._use_password = True

    def _argv(self, remote_cmd: str) -> tuple[list[str], dict[str, str]]:
        env = os.environ.copy()
        argv: list[str] = []
        if self._use_password:
            argv += ["sshpass", "-e"]
            env["SSHPASS"] = self.password
            opts = [
                "-o", "PubkeyAuthentication=no",
                "-o", "PreferredAuthentications=password,keyboard-interactive",
                "-o", "NumberOfPasswordPrompts=1",
            ]
        else:
            opts = ["-o", "BatchMode=yes", "-o", "PasswordAuthentication=no"]
        argv += ["ssh"] + SSH_BASE + opts + ["-p", str(self.port), f"{self.user}@{self.ip}", remote_cmd]
        return argv, env

    def connect(self) -> bool:
        r = self.run("echo jrdu_ok", timeout=20)
        if r.rc == 127:
            ui.err("sshpass is not installed (sudo apt install -y sshpass)")
            return False
        return r.ok and "jrdu_ok" in r.out

    def run(self, cmd: str, timeout: float = 30, mutating: bool = False,
            stdin_data: str | bytes | None = None) -> Result:
        if mutating and self.dry_run:
            ui.dry(f"{self.user}@{self.ip}: {cmd}")
            return Result(0, "", "")
        if isinstance(stdin_data, bytes):
            stdin_data = stdin_data.decode("utf-8", errors="replace")
        argv, env = self._argv(cmd)
        try:
            p = subprocess.run(argv, input=stdin_data, capture_output=True, text=True,
                               errors="replace", timeout=timeout, env=env)
        except FileNotFoundError as e:
            return Result(127, "", f"{e.filename} not found")
        except subprocess.TimeoutExpired:
            return Result(-1, "", "timeout")
        return Result(p.returncode, p.stdout.strip(), p.stderr.strip())

    def read_bytes(self, cmd: str, timeout: float = 120) -> bytes | None:
        argv, env = self._argv(cmd)
        try:
            p = subprocess.run(argv, capture_output=True, timeout=timeout, env=env)
        except (FileNotFoundError, subprocess.TimeoutExpired):
            return None
        return p.stdout if p.returncode == 0 else None

    def pull_to_file(self, cmd: str, dest: Path, expect_size: int | None = None,
                     timeout: float = 600) -> bool:
        argv, env = self._argv(cmd)
        tmp = Path(str(dest) + ".part")
        try:
            with open(tmp, "wb") as f:
                p = subprocess.run(argv, stdout=f, stderr=subprocess.PIPE, timeout=timeout, env=env)
        except (FileNotFoundError, subprocess.TimeoutExpired) as e:
            ui.err(f"pull failed: {e}")
            return False
        if p.returncode != 0:
            ui.err(f"pull failed (rc={p.returncode}): {p.stderr.decode(errors='replace').strip()}")
            tmp.unlink(missing_ok=True)
            return False
        size = tmp.stat().st_size
        if expect_size is not None and size != expect_size:
            ui.err(f"short read: got {size} bytes, expected {expect_size}")
            tmp.unlink(missing_ok=True)
            return False
        tmp.replace(dest)
        return True

    def push_file(self, local: Path, remote: str, timeout: float = 900) -> bool:
        if self.dry_run:
            ui.dry(f"upload {local} -> {self.user}@{self.ip}:{remote}")
            return True
        argv, env = self._argv(f"cat > '{remote}'")
        try:
            with open(local, "rb") as f:
                p = subprocess.run(argv, stdin=f, capture_output=True, timeout=timeout, env=env)
        except (FileNotFoundError, subprocess.TimeoutExpired) as e:
            ui.err(f"upload failed: {e}")
            return False
        if p.returncode != 0:
            ui.err(f"upload failed: {p.stderr.decode(errors='replace').strip()}")
        return p.returncode == 0

    def md5(self, remote_path: str) -> str | None:
        r = self.run(f"md5sum '{remote_path}' 2>/dev/null", timeout=60)
        if r.ok and r.out:
            return r.out.split()[0]
        return None


def connect_stock(ip: str, *, user: str, password: str, dry_run: bool = False) -> Switch | None:
    if not tcp_open(ip, 22, 2.0):
        return None
    sw = Switch(ip, user=user, password=password, dry_run=dry_run)
    if sw.connect():
        return sw
    # Fallback for R1.0.8 Dropbear blank-password mode if configured
    sw_blank = Switch(ip, user=user, password="", dry_run=dry_run)
    if sw_blank.connect():
        return sw_blank
    return None


def connect_openwrt(ip: str = "192.168.10.1", *, port: int = 22) -> Switch | None:
    if not tcp_open(ip, port, 2.0):
        return None
    # Fresh OpenWrt has blank root password; also try SSH key if user configured one
    sw = Switch(ip, user="root", password="", port=port)
    if sw.connect():
        return sw
    sw_key = Switch(ip, user="root", password="", port=port)
    sw_key._use_password = False
    if sw_key.connect():
        return sw_key
    return None

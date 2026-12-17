# SPDX-License-Identifier: PolyForm-Noncommercial-1.0.0
"""Terminal output helpers (colour, prompts, status lines)."""
from __future__ import annotations

import os
import sys

_COLOR = sys.stdout.isatty() and "NO_COLOR" not in os.environ
ASSUME_YES = False
WIDTH = 78


def set_assume_yes(on: bool) -> None:
    global ASSUME_YES
    ASSUME_YES = bool(on)


def _w(code: str, s) -> str:
    return f"\033[{code}m{s}\033[0m" if _COLOR else str(s)


def bold(s): return _w("1", s)
def dim(s): return _w("2", s)
def red(s): return _w("1;31", s)
def green(s): return _w("1;32", s)
def yellow(s): return _w("1;33", s)
def cyan(s): return _w("1;36", s)


def header(title: str) -> None:
    line = "=" * WIDTH
    print(f"\n{bold(line)}\n{bold(title.center(WIDTH))}\n{bold(line)}\n")


def step(n, msg: str) -> None:
    print(f"  {cyan(f'[{n}]')} {msg}")


def ok(msg: str) -> None:
    print(f"  {green('[ok]')}   {msg}")


def warn(msg: str) -> None:
    print(f"  {yellow('[warn]')} {msg}")


def err(msg: str) -> None:
    print(f"  {red('[fail]')} {msg}", file=sys.stderr)


def info(msg: str) -> None:
    print(f"  {dim('[i]')}    {msg}")


def dry(msg: str) -> None:
    print(f"  {yellow('[dry-run]')} {msg}")


def confirm(question: str, default: bool = False, destructive: bool = False) -> bool:
    if ASSUME_YES and not destructive:
        return True
    suffix = " [Y/n] " if default else " [y/N] "
    try:
        ans = input(f"  {yellow('?')} {question}{suffix}").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    if not ans:
        return default
    return ans in ("y", "yes")


def prompt(question: str, default=None) -> str:
    suffix = f" [{default}]: " if default not in (None, "") else ": "
    try:
        ans = input(f"  {cyan('>')} {question}{suffix}").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return str(default or "")
    return ans if ans else str(default or "")


def human_size(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.1f} TB"

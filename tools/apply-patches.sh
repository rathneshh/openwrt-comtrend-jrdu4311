#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Validate upstream OpenWrt / openwrt-ts7022 commits and apply JRDU4311 topic patches.

set -eu

OPENWRT_EXPECTED="82e2e4f492d58b5b6afaf5b55d8286c58da9c224"
TS7022_EXPECTED="04eda804c5a7e84dae79017207c92f544c84e58d"

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
REPO_DIR="$(CDPATH= cd -- "$SCRIPT_DIR/.." && pwd)"
PATCH_DIR="$REPO_DIR/patches"
SERIES_FILE="$PATCH_DIR/series"

CHECK_ONLY=0
FORCE=0

usage() {
	cat >&2 <<EOF
usage: $0 [--check] [--force] <openwrt-dir> [openwrt-ts7022-dir]

Validates upstream OpenWrt commit ($OPENWRT_EXPECTED), optionally overlays
openwrt-ts7022 ($TS7022_EXPECTED) if target/linux/rtl819x is not yet present,
and applies all patches listed in patches/series via git apply.
EOF
	exit 2
}

while [ $# -gt 0 ]; do
	case "$1" in
		--check) CHECK_ONLY=1 ;;
		--force) FORCE=1 ;;
		-h|--help) usage ;;
		-*) echo "Unknown flag: $1" >&2; usage ;;
		*) break ;;
	esac
	shift
done

[ $# -ge 1 ] && [ $# -le 2 ] || usage
OPENWRT_DIR="$(CDPATH= cd -- "$1" && pwd)"
TS7022_DIR=""
if [ $# -eq 2 ]; then
	TS7022_DIR="$(CDPATH= cd -- "$2" && pwd)"
fi

[ -f "$SERIES_FILE" ] || { echo "Missing series file: $SERIES_FILE" >&2; exit 1; }
[ -d "$OPENWRT_DIR/.git" ] || [ -f "$OPENWRT_DIR/.git" ] || {
	echo "Not a git repository: $OPENWRT_DIR" >&2
	exit 1
}

GOT_OWRT="$(git -C "$OPENWRT_DIR" rev-parse HEAD)"
if [ "$GOT_OWRT" != "$OPENWRT_EXPECTED" ]; then
	if [ "$FORCE" -eq 1 ]; then
		echo "WARN: OpenWrt HEAD is $GOT_OWRT (expected $OPENWRT_EXPECTED)" >&2
	else
		echo "ERR: OpenWrt HEAD is $GOT_OWRT, expected $OPENWRT_EXPECTED (pass --force to override)" >&2
		exit 1
	fi
fi

if [ -n "$TS7022_DIR" ]; then
	if [ -d "$TS7022_DIR/.git" ] || [ -f "$TS7022_DIR/.git" ]; then
		GOT_TS="$(git -C "$TS7022_DIR" rev-parse HEAD)"
		if [ "$GOT_TS" != "$TS7022_EXPECTED" ] && [ "$FORCE" -ne 1 ]; then
			echo "ERR: openwrt-ts7022 HEAD is $GOT_TS, expected $TS7022_EXPECTED" >&2
			exit 1
		fi
	fi

	if [ "$CHECK_ONLY" -eq 0 ]; then
		if [ ! -f "$OPENWRT_DIR/target/linux/rtl819x/Makefile" ]; then
			echo "Overlaying openwrt-ts7022 base into $OPENWRT_DIR..."
			if [ -d "$TS7022_DIR/.git" ] || [ -f "$TS7022_DIR/.git" ]; then
				git -C "$TS7022_DIR" show HEAD:openwrt-upstream.patch | git -C "$OPENWRT_DIR" apply
				git -C "$TS7022_DIR" archive HEAD:openwrt | tar -xf - -C "$OPENWRT_DIR"
			else
				if [ -f "$TS7022_DIR/openwrt-upstream.patch" ]; then
					git -C "$OPENWRT_DIR" apply "$TS7022_DIR/openwrt-upstream.patch"
				fi
				cp -a "$TS7022_DIR/openwrt/." "$OPENWRT_DIR/"
			fi
		else
			echo "target/linux/rtl819x already present in $OPENWRT_DIR; skipping overlay."
		fi
	fi
fi

[ -f "$OPENWRT_DIR/target/linux/rtl819x/Makefile" ] || {
	echo "ERR: target/linux/rtl819x missing in $OPENWRT_DIR (pass <openwrt-ts7022-dir> as arg 2)" >&2
	exit 1
}

echo "Checking JRDU4311 patches in $OPENWRT_DIR..."
set --
while IFS= read -r line || [ -n "$line" ]; do
	case "$line" in
		""|\#*) continue ;;
	esac
	p="$PATCH_DIR/$line"
	[ -f "$p" ] || { echo "Missing patch: $p" >&2; exit 1; }
	set -- "$@" "$p"
done < "$SERIES_FILE"

[ $# -gt 0 ] || { echo "No patches listed in $SERIES_FILE" >&2; exit 1; }
cat "$@" | git -C "$OPENWRT_DIR" apply --check

if [ "$CHECK_ONLY" -eq 1 ]; then
	echo "Check OK: all patches in patches/series apply cleanly."
	exit 0
fi

echo "Applying JRDU4311 patches..."
while IFS= read -r line || [ -n "$line" ]; do
	case "$line" in
		""|\#*) continue ;;
	esac
	p="$PATCH_DIR/$line"
	git -C "$OPENWRT_DIR" apply "$p"
	echo "  applied $line"
done < "$SERIES_FILE"

echo "Done. Copy config/jrdu4311.diffconfig to $OPENWRT_DIR/.config and run 'make defconfig'."

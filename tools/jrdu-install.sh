#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-only
# Comtrend JRDU4311 POSIX-sh install & safety helper for both:
#   - Stock Linux 3.10.90 (BusyBox 1.13.4 ash, running Bank 0)
#   - RAM-booted OpenWrt 6.18.41 (first install / verify)
#
# Never writes to Bank 1 (mtd0..mtd4 / stock-boot*/stock-linux1/stock-rootfs1)
# or stock-rootfs2-stub. Every mutating step requires explicit --yes (or
# interactive confirmation) and passes --dry-run / check safely without writes.

set -u

DRY_RUN=0
ASSUME_YES=0
BACKUP_CONFIRMED=0

die() {
	echo "ERR: $*" >&2
	exit 1
}

note() {
	echo "==> $*"
}

have_cmd() {
	local cmd="$1" old_ifs d
	case "$cmd" in
		*/*) [ -x "$cmd" ] && [ ! -d "$cmd" ]; return $? ;;
	esac
	old_ifs="$IFS"
	IFS=:
	for d in $PATH; do
		[ -z "$d" ] && d="."
		if [ -x "$d/$cmd" ] && [ ! -d "$d/$cmd" ]; then
			IFS="$old_ifs"
			return 0
		fi
	done
	IFS="$old_ifs"
	return 1
}

hash_file() {
	if have_cmd sha256sum; then
		sha256sum "$1" | awk '{print $1}'
	else
		md5sum "$1" | awk '{print $1}'
	fi
}

hash_algo() {
	if have_cmd sha256sum; then
		echo "sha256"
	else
		echo "md5"
	fi
}

read_byte_hex() {
	# $1=file $2=byte_offset
	# Pure POSIX dd + wc -l + LC_ALL=C awk (no hexdump, no od, no tr):
	# verified on Stock R1.0.8, Stock R1.0.33, and OpenWrt v1.2.0 BusyBox.
	if [ "$(dd if="$1" bs=1 skip="$2" count=1 2>/dev/null | wc -l)" -eq 1 ]; then
		printf '0a'
		return 0
	fi
	dd if="$1" bs=1 skip="$2" count=1 2>/dev/null | LC_ALL=C awk '
		BEGIN { for (c = 1; c < 256; c++) ord[sprintf("%c", c)] = c; got = 0 }
		{ if (length($0) > 0) { printf "%02x", ord[substr($0, 1, 1)]; got = 1 } exit }
		END { if (!got) printf "00" }
	'
}

read_hex_bytes() {
	# $1=file $2=byte_offset $3=count
	local i=0 out="" b
	while [ "$i" -lt "$3" ]; do
		b="$(read_byte_hex "$1" $(( $2 + i )))"
		out="${out}${b}"
		i=$((i + 1))
	done
	printf '%s\n' "$out"
}

read_hex_u32_be() {
	# $1=file $2=byte_offset
	read_hex_bytes "$1" "$2" 4
}

find_mtd_by_name() {
	# Exact match on quoted /proc/mtd partition name (BRE only: Stock BusyBox grep has no -E)
	grep "\"$1\"$" /proc/mtd | head -n 1 | sed -n 's/^mtd\([0-9][0-9]*\):.*/\1/p'
}

require_stock_env() {
	have_cmd boot-cfg || die "boot-cfg not found (are you running stock Bank 0?)"
	grep -q '"linux2"$' /proc/mtd || die "stock mtd 'linux2' not found in /proc/mtd"
	grep -q '"rootfs2"$' /proc/mtd || die "stock mtd 'rootfs2' not found in /proc/mtd"
	grep -q '"CFG"$' /proc/mtd || die "stock mtd 'CFG' not found in /proc/mtd"
}

check_stock_rootfs2_hsqs() {
	local r2mtd magic len_hex signed_len

	r2mtd="$(find_mtd_by_name rootfs2)"
	[ -n "$r2mtd" ] || die "stock rootfs2 partition not found"

	magic="$(read_hex_u32_be "/dev/mtdblock${r2mtd}" 0)"
	case "$magic" in
		68737173|73717368) ;;
		*) die "stock mtd${r2mtd} (rootfs2 at 0x03600000) lacks hsqs/sqsh magic (got '$magic'); restore Bank 2 stub before enabling Bank 2" ;;
	esac

	len_hex="$(read_hex_u32_be "/dev/mtdblock${r2mtd}" 8)"
	[ -n "$len_hex" ] || die "cannot read rootfs2 signed length"
	signed_len=$((0x$len_hex + 642))
	[ "$signed_len" -gt 642 ] && [ "$signed_len" -le 10485760 ] && [ $((signed_len % 2)) -eq 0 ] || \
		die "stock rootfs2 signed length ($signed_len B) out of <=10 MiB stub bounds"

	note "Stock Bank 2 rootfs2 (mtd${r2mtd}) hsqs magic=$magic signed_len=$signed_len B (<= 10 MiB OK)"
}

require_confirm() {
	local action="$1"
	local ans

	if [ "$DRY_RUN" -eq 1 ]; then
		return 0
	fi
	if [ "$ASSUME_YES" -eq 1 ]; then
		return 0
	fi
	printf "Proceed with %s? Type YES to continue: " "$action" >&2
	read ans || exit 1
	[ "$ans" = "YES" ] || die "aborted by user"
}

run_cmd() {
	if [ "$DRY_RUN" -eq 1 ]; then
		echo "[DRY-RUN] $*"
		return 0
	fi
	eval "$@"
}

cmd_stock_check() {
	local bank

	require_stock_env
	bank="$(boot-cfg get_bank 2>/dev/null || true)"
	note "Running stock firmware check (cmdline: $(cat /proc/cmdline))"
	note "boot-cfg: $bank"
	check_stock_rootfs2_hsqs
	boot-cfg get_all
}

cmd_stock_dump_part() {
	local n="${1:-}"
	require_stock_env
	case "$n" in
		0)
			die "refusing mtd0 (<1 MiB stock-boot-lo uses Realtek 6-bit HW BCH and panics Stock Linux 3.10 if read from 0)"
			;;
		1|2|3|4|5|6|7|8|9|10|11) ;;
		*)
			die "usage: $0 stock-dump-part <1..11>"
			;;
	esac
	[ -e "/dev/mtdblock${n}" ] || die "/dev/mtdblock${n} not found"
	killall timelycheck 2>/dev/null || :
	exec dd if="/dev/mtdblock${n}" bs=65536 2>/dev/null
}

cmd_stock_backup() {
	die "stock-backup into /tmp is disabled (mtd1..mtd11 total 101 MiB and exceed 64 MiB RAM). Stream each partition directly to your host PC via SSH using 'stock-dump-part <1..11>' as documented in README.md."
}

cmd_stock_stage_prep() {
	require_stock_env
	[ "$BACKUP_CONFIRMED" -eq 1 ] || \
		die "refusing to modify boot-cfg without --backup-confirmed (run stock-backup and copy off device first)"
	check_stock_rootfs2_hsqs
	require_confirm "stock CFG prep (bootrstop=1, cnt=0, maxcnt=255, dual=0, keep bank=0)"

	note "Stopping timelycheck daemon (prevents automatic set_cnt 0 / +0x4c=1 overwrite)..."
	run_cmd "killall timelycheck 2>/dev/null || :"

	note "Configuring CFG (keeping bootbank=0 until OpenWrt is flashed)..."
	run_cmd "boot-cfg set_bootrstop 1"
	run_cmd "boot-cfg set_cnt 0"
	run_cmd "boot-cfg set_boot_max_cnt 255"
	run_cmd "boot-cfg set_fw_dual 0"
	run_cmd "boot-cfg set_bank 0"

	if [ "$DRY_RUN" -eq 0 ]; then
		note "Double-checking boot-cfg get_all (read 1/2):"
		boot-cfg get_all
		note "Double-checking boot-cfg get_all (read 2/2):"
		boot-cfg get_all
	fi
	note "Prep complete. Reboot, hold ESC for <RealTek>, and TFTP RAM-boot OpenWrt installer."
}

cmd_stock_activate_bank2() {
	local l2mtd magic

	require_stock_env
	l2mtd="$(find_mtd_by_name linux2)"
	[ -n "$l2mtd" ] || die "stock linux2 partition not found"

	magic="$(read_hex_u32_be "/dev/mtdblock${l2mtd}" 0)"
	[ "$magic" = "63723663" ] || \
		die "stock mtd${l2mtd} (linux2) does not start with cr6c magic (got '$magic'); install OpenWrt first before activating Bank 2"
	check_stock_rootfs2_hsqs
	require_confirm "switching bootbank=1 (OpenWrt Bank 2, maxcnt=255, dual=0)"

	run_cmd "killall timelycheck 2>/dev/null || :"
	run_cmd "boot-cfg set_bootrstop 1"
	run_cmd "boot-cfg set_cnt 0"
	run_cmd "boot-cfg set_boot_max_cnt 255"
	run_cmd "boot-cfg set_fw_dual 0"
	run_cmd "boot-cfg set_bank 1"

	if [ "$DRY_RUN" -eq 0 ]; then
		note "Verifying boot-cfg get_all:"
		boot-cfg get_all
	fi
	note "Bank 2 activated. Run 'reboot' to boot OpenWrt from flash."
}

require_owrt_env() {
	local compat

	[ -f /proc/device-tree/compatible ] || die "missing /proc/device-tree/compatible"
	compat="$(tr '\0' ' ' < /proc/device-tree/compatible)"
	case " $compat " in
		*" comtrend,jrdu4311 "*) ;;
		*) die "unexpected board compatible: '$compat'" ;;
	esac
	have_cmd rtl819x-sum16 || die "missing /usr/bin/rtl819x-sum16"
	have_cmd sysupgrade || die "missing sysupgrade"
}

check_owrt_partitions() {
	local kmtd umtd smtd cfgmtd kflags uflags sflags cflags ro_cnt part_cnt bad

	kmtd="$(find_mtd_by_name kernel)"
	umtd="$(find_mtd_by_name ubi)"
	smtd="$(find_mtd_by_name stock-rootfs2-stub)"
	cfgmtd="$(find_mtd_by_name stock-cfg)"

	[ -n "$kmtd" ] && [ -n "$umtd" ] && [ -n "$smtd" ] && [ -n "$cfgmtd" ] || \
		die "expected MTD partitions (kernel/ubi/stock-rootfs2-stub/stock-cfg) missing"

	part_cnt="$(grep -c '^mtd[0-9]' /proc/mtd || true)"
	[ "$part_cnt" = "15" ] || die "expected 15 MTD partitions, found $part_cnt"

	ro_cnt=0
	for p in /sys/class/mtd/mtd[0-9]/flags /sys/class/mtd/mtd[0-9][0-9]/flags; do
		[ -f "$p" ] || continue
		case "$p" in */mtd*ro/*) continue ;; esac
		f="$(cat "$p" 2>/dev/null || echo 0)"
		[ $((f & 0x400)) -eq 0 ] && ro_cnt=$((ro_cnt + 1))
	done
	[ "$ro_cnt" = "13" ] || die "expected 13/15 read-only MTD partitions, found $ro_cnt"

	kflags="$(cat "/sys/class/mtd/mtd${kmtd}/flags")"
	uflags="$(cat "/sys/class/mtd/mtd${umtd}/flags")"
	sflags="$(cat "/sys/class/mtd/mtd${smtd}/flags")"
	cflags="$(cat "/sys/class/mtd/mtd${cfgmtd}/flags")"
	[ $((kflags & 0x400)) -ne 0 ] || die "mtd${kmtd} (kernel) is not writable (flags=$kflags)"
	[ $((uflags & 0x400)) -ne 0 ] || die "mtd${umtd} (ubi) is not writable (flags=$uflags)"
	[ $((sflags & 0x400)) -eq 0 ] || die "mtd${smtd} (stock-rootfs2-stub) unexpectedly writable!"
	[ $((cflags & 0x400)) -eq 0 ] || die "mtd${cfgmtd} (stock-cfg) unexpectedly writable!"

	bad="$(cat "/sys/class/mtd/mtd${kmtd}/bad_blocks")"
	[ "$bad" = "0" ] || die "mtd${kmtd} (kernel) has $bad bad blocks; aborting"

	# Verify stock-rootfs2-stub hsqs + sum16 == 0
	local magic len_hex signed_len
	magic="$(read_hex_u32_be "/dev/mtd${smtd}ro" 0)"
	case "$magic" in
		68737173|73717368) ;;
		*) die "mtd${smtd}ro (stock-rootfs2-stub) invalid magic '$magic'" ;;
	esac
	len_hex="$(read_hex_u32_be "/dev/mtd${smtd}ro" 8)"
	signed_len=$((0x$len_hex + 642))
	[ "$signed_len" -gt 642 ] && [ "$signed_len" -le 10485760 ] && [ $((signed_len % 2)) -eq 0 ] || \
		die "mtd${smtd}ro signed length invalid ($signed_len)"
	head -c "$signed_len" "/dev/mtd${smtd}ro" | rtl819x-sum16 "$signed_len" || \
		die "mtd${smtd}ro (stock-rootfs2-stub) sum16 check failed"

	# Check CFG hwbt safety fields
	local hwmagic bank maxcnt cnt dual
	hwmagic="$(read_hex_bytes "/dev/mtd${cfgmtd}ro" 0 4)"
	[ "$hwmagic" = "68776274" ] || die "mtd${cfgmtd}ro missing hwbt magic (got '$hwmagic')"
	bank="$(read_hex_bytes "/dev/mtd${cfgmtd}ro" 8 1)"
	maxcnt="$(read_hex_bytes "/dev/mtd${cfgmtd}ro" 9 1)"
	cnt="$(read_hex_bytes "/dev/mtd${cfgmtd}ro" 10 1)"
	dual="$(read_hex_bytes "/dev/mtd${cfgmtd}ro" 76 1)"
	note "OpenWrt MTD/CFG OK: 13/15 RO, stub hsqs sum16=0, CFG bank=0x$bank maxcnt=0x$maxcnt cnt=0x$cnt dual=0x$dual"
	[ "$dual" = "00" ] || \
		die "CFG unsafe (need dual=0x00; got maxcnt=0x$maxcnt dual=0x$dual). Run stock-stage-prep in stock Linux first."
	if [ "$maxcnt" != "ff" ]; then
		note "NOTE: CFG maxcnt=0x$maxcnt (not 0xff, e.g. 0x0a on stock R1.0.8); dual=0x00 is set so continuing."
	fi
}

cmd_owrt_check() {
	require_owrt_env
	check_owrt_partitions
}

cmd_owrt_install() {
	local img="${1:-}"
	local want_sha="${2:-}"
	local got_sha cfgmtd bank

	[ -n "$img" ] || die "usage: $0 install [--yes] [--dry-run] <sysupgrade.bin> [sha256]"
	[ -f "$img" ] || die "image not found: $img"

	require_owrt_env
	check_owrt_partitions

	if [ -n "$want_sha" ]; then
		got_sha="$(sha256sum "$img" | awk '{print $1}')"
		[ "$got_sha" = "$want_sha" ] || die "SHA-256 mismatch: $got_sha != $want_sha"
		note "Image SHA-256 verified: $got_sha"
	fi

	note "Validating image with sysupgrade -T $img..."
	sysupgrade -T "$img" || die "sysupgrade -T failed"

	cfgmtd="$(find_mtd_by_name stock-cfg)"
	bank="$(read_hex_bytes "/dev/mtd${cfgmtd}ro" 8 1)"

	require_confirm "fresh flash install (ubi mtd9 + kernel mtd7; Bank 1 untouched)"
	if [ "$DRY_RUN" -eq 1 ]; then
		echo "[DRY-RUN] sysupgrade -n $img"
		return 0
	fi

	note "Running sysupgrade -n $img..."
	if [ "$bank" = "00" ]; then
		note "Note: CFG bootbank is 0x00, so after reboot it enters Stock Bank 0; run 'stock-activate-bank2' there to switch bootbank=1."
	fi
	exec sysupgrade -n "$img"
}

usage() {
	cat >&2 <<EOF
usage: $0 <command> [options]

Stock commands (run in Stock Bank 0 Linux):
  stock-check
  stock-dump-part <1..11>
  stock-stage-prep --backup-confirmed [--yes] [--dry-run]
  stock-activate-bank2 [--yes] [--dry-run]

OpenWrt commands (run in RAM-booted OpenWrt):
  check
  install [--yes] [--dry-run] <sysupgrade.bin> [expected_sha256]
EOF
	exit 2
}

[ $# -ge 1 ] || usage
CMD="$1"
shift

ARGS=""
while [ $# -gt 0 ]; do
	case "$1" in
		--dry-run) DRY_RUN=1 ;;
		--yes) ASSUME_YES=1 ;;
		--backup-confirmed) BACKUP_CONFIRMED=1 ;;
		-h|--help) usage ;;
		*) ARGS="$ARGS $1" ;;
	esac
	shift
done
# shellcheck disable=SC2086
set -- $ARGS

case "$CMD" in
	stock-check) cmd_stock_check ;;
	stock-dump-part) cmd_stock_dump_part "$@" ;;
	stock-backup) cmd_stock_backup "$@" ;;
	stock-stage-prep) cmd_stock_stage_prep ;;
	stock-activate-bank2) cmd_stock_activate_bank2 ;;
	check) cmd_owrt_check ;;
	install) cmd_owrt_install "$@" ;;
	*) usage ;;
esac

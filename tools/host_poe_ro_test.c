/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Host unit tests for jrdu-poe-ro whitelist, sysfs adapter resolution,
 * partnum abort gate, endianness decoding, plain-text stability, JSON schema v1,
 * flock serialization/timeout (exit 75), and negative command rejection.
 *
 * Build against a patched OpenWrt tree:
 *   gcc -O2 -Wall -Wextra -Werror -I<openwrt-dir> tools/host_poe_ro_test.c -o /tmp/host_poe_ro_test
 */

#define HOST_UNIT_TEST 1
#include "package/utils/jrdu-poe-ro/src/jrdu-poe-ro.c"

#include <assert.h>
#include <sys/stat.h>
#include <sys/wait.h>

static int failures;

static void check_str(const char *tag, const char *got, const char *want)
{
	if (strcmp(got, want) != 0) {
		fprintf(stderr, "FAIL [%s]: got='%s' want='%s'\n", tag, got, want);
		failures++;
	} else {
		printf("PASS [%s]: %s\n", tag, got);
	}
}

static void check_true(const char *tag, int cond)
{
	if (!cond) {
		fprintf(stderr, "FAIL [%s]\n", tag);
		failures++;
	} else {
		printf("PASS [%s]\n", tag);
	}
}

struct mock_ctx {
	uint16_t partnum;
	uint8_t port_raw;
	int fail_op;
	unsigned int per_op_sleep_us;
	int calls_count;
};

static int mock_read_op(void *vctx, uint8_t op, uint8_t wire[2],
			char *errbuf, size_t errbuf_sz)
{
	struct mock_ctx *ctx = (struct mock_ctx *)vctx;

	if (ctx->per_op_sleep_us > 0)
		poe_sleep_us(ctx->per_op_sleep_us);

	ctx->calls_count++;

	if (ctx->fail_op >= 0 && (int)op == ctx->fail_op) {
		poe_set_err(errbuf, errbuf_sz, "simulated I2C NACK on 0x%02X", op);
		return -EIO;
	}

	switch (op) {
	case 0xB2:
		wire[0] = (uint8_t)(ctx->partnum & 0xFFU);
		wire[1] = (uint8_t)(ctx->partnum >> 8);
		return 0;
	case 0xB0:
		wire[0] = 0x04;
		wire[1] = 0x06;
		return 0;
	case 0xB3:
		wire[0] = 0x17;
		wire[1] = 0x00;
		return 0;
	case 0xAC:
		wire[0] = 0x38;
		wire[1] = 0x1C; /* 28.2188 C */
		return 0;
	case 0xAF:
		wire[0] = 0x03;
		wire[1] = 0x00;
		return 0;
	case 0xB1:
		wire[0] = ctx->port_raw;
		wire[1] = 0x00;
		return 0;
	case 0xB7:
		wire[0] = 0x1E; /* 30 s */
		wire[1] = 0x00;
		return 0;
	case 0xA7:
		wire[0] = 0x48;
		wire[1] = 0x07; /* 1864 mV (P0) */
		return 0;
	case 0xA6:
		wire[0] = 0x49;
		wire[1] = 0x07; /* 1865 mV (P1) */
		return 0;
	case 0xA5:
		wire[0] = 0x4A;
		wire[1] = 0x07; /* 1866 mV (P2) */
		return 0;
	case 0xA4:
		wire[0] = 0x4B;
		wire[1] = 0x07; /* 1867 mV (P3) */
		return 0;
	case 0xA3:
		wire[0] = 0x4C;
		wire[1] = 0x07; /* 1868 mV (P4) */
		return 0;
	case 0xA2:
		wire[0] = 0x4D;
		wire[1] = 0x07; /* 1869 mV (P5) */
		return 0;
	case 0xA1:
		wire[0] = 0xDD;
		wire[1] = 0xCF; /* 53213 mV (P6) */
		return 0;
	case 0xA0:
		wire[0] = 0x00;
		wire[1] = 0x00; /* 0 mV (SYS) */
		return 0;
	case 0xBB:
		wire[0] = 0x37;
		wire[1] = 0x00; /* 55 */
		return 0;
	default:
		if (op >= 0xC0U && op <= 0xC6U) {
			uint16_t v = (uint16_t)(100U + (op - 0xC0U));
			wire[0] = (uint8_t)(v & 0xFFU);
			wire[1] = (uint8_t)(v >> 8);
			return 0;
		}
		if (op >= 0xD0U && op <= 0xD6U) {
			uint16_t v = (uint16_t)(200U + (op - 0xD0U));
			wire[0] = (uint8_t)(v & 0xFFU);
			wire[1] = (uint8_t)(v >> 8);
			return 0;
		}
		poe_set_err(errbuf, errbuf_sz, "unexpected op 0x%02X", op);
		return -EINVAL;
	}
}

static int run_cli_capture(int argc, char **argv, const char *lock_path,
			   unsigned int timeout_ms, struct mock_ctx *ctx,
			   char *out_buf, size_t out_sz)
{
	int pfd[2];
	pid_t pid;
	int status;
	size_t total = 0;

	assert(pipe(pfd) == 0);
	fflush(NULL);
	pid = fork();
	assert(pid >= 0);

	if (pid == 0) {
		int rc;
		close(pfd[0]);
		assert(dup2(pfd[1], STDOUT_FILENO) >= 0);
		close(pfd[1]);
		rc = poe_exec_with_ops(argc, argv, lock_path, timeout_ms, 10000U,
				       mock_read_op, ctx, stdout);
		fflush(stdout);
		_exit(rc);
	}

	close(pfd[1]);
	while (total + 1 < out_sz) {
		ssize_t n = read(pfd[0], out_buf + total, out_sz - 1 - total);
		if (n <= 0)
			break;
		total += (size_t)n;
	}
	out_buf[total] = '\0';
	close(pfd[0]);

	assert(waitpid(pid, &status, 0) == pid);
	return WIFEXITED(status) ? WEXITSTATUS(status) : -1;
}

static void check_json_python(const char *tag, const char *json_str, const char *py_check)
{
	int pfd[2];
	pid_t pid;
	int status;

	assert(pipe(pfd) == 0);
	pid = fork();
	assert(pid >= 0);
	if (pid == 0) {
		close(pfd[1]);
		assert(dup2(pfd[0], STDIN_FILENO) >= 0);
		close(pfd[0]);
		execlp("python3", "python3", "-c", py_check, (char *)NULL);
		_exit(127);
	}
	close(pfd[0]);
	size_t len = strlen(json_str);
	assert(write(pfd[1], json_str, len) == (ssize_t)len);
	close(pfd[1]);
	assert(waitpid(pid, &status, 0) == pid);
	check_true(tag, WIFEXITED(status) && WEXITSTATUS(status) == 0);
}

int main(void)
{
	char out[4096];
	char errbuf[256];
	uint16_t op;
	const struct poe_cmd_desc *d;
	char lockdir[] = "/tmp/host-poe-lock-XXXXXX";
	char lockpath[256];

	assert(mkdtemp(lockdir) != NULL);
	snprintf(lockpath, sizeof(lockpath), "%s/jrdu-poe-ro.lock", lockdir);

	/* 1. Whitelist audit across all 256 opcodes */
	int allowed_cnt = 0;
	for (op = 0; op <= 0xFF; op++) {
		int in_wl = (poe_find_desc_by_op((uint8_t)op) != NULL);
		int expected =
			(op >= 0xA0 && op <= 0xA7) ||
			op == 0xAC || op == 0xAF ||
			(op >= 0xB0 && op <= 0xB3) ||
			op == 0xB7 || op == 0xBB ||
			(op >= 0xC0 && op <= 0xC6) ||
			(op >= 0xD0 && op <= 0xD6);
		if (in_wl != expected) {
			fprintf(stderr, "FAIL [whitelist 0x%02X]: got=%d want=%d\n",
				op, in_wl, expected);
			failures++;
		}
		if (in_wl)
			allowed_cnt++;
	}
	check_true("whitelist_count_30", allowed_cnt == 30);

	/* Explicit excluded opcodes */
	check_true("exclude_0xA9_evt2", poe_find_desc_by_op(0xA9) == NULL);
	check_true("exclude_0xB9_efuse_en", poe_find_desc_by_op(0xB9) == NULL);
	check_true("exclude_0xBA_efuse_dis", poe_find_desc_by_op(0xBA) == NULL);
	check_true("exclude_0xBC_timeshare", poe_find_desc_by_op(0xBC) == NULL);
	check_true("exclude_0xBD_pse_off", poe_find_desc_by_op(0xBD) == NULL);
	for (op = 0x80; op <= 0x8F; op++) {
		char tag[32];
		snprintf(tag, sizeof(tag), "exclude_0x%02X", op);
		check_true(tag, poe_find_desc_by_op((uint8_t)op) == NULL);
	}

	/* 2. Decode cases & per-command endianness */
	{
		uint8_t w_part[2] = { 0x82, 0xBB };
		d = poe_find_desc_by_op(0xB2);
		assert(d && poe_format_value(d, w_part, out, sizeof(out)) == 0);
		check_str("partnum_0xBB82", out, "0xBB82");
		check_true("partnum_gate_ok", poe_u16_le(w_part) == POE_EXPECTED_PARTNUM);

		uint8_t w_bad_part[2] = { 0xBB, 0x82 };
		check_true("partnum_gate_reject_swapped",
			   poe_u16_le(w_bad_part) != POE_EXPECTED_PARTNUM);
	}
	{
		uint8_t w_ver[2] = { 0x04, 0x06 };
		d = poe_find_desc_by_op(0xB0);
		assert(d && poe_format_value(d, w_ver, out, sizeof(out)) == 0);
		check_str("ver_4.6", out, "4.6");
	}
	{
		uint8_t w_mfg[2] = { 0x17, 0x00 };
		d = poe_find_desc_by_op(0xB3);
		assert(d && poe_format_value(d, w_mfg, out, sizeof(out)) == 0);
		check_str("mfg_0x0017", out, "0x0017");
	}
	{
		uint8_t w_tpos[2] = { 0x38, 0x1C };
		d = poe_find_desc_by_op(0xAC);
		assert(d && poe_format_value(d, w_tpos, out, sizeof(out)) == 0);
		check_str("temp_pos_28.2188", out, "28.2188 C (stock 28.14336)");

		uint8_t w_tneg[2] = { 0x40, 0x85 };
		assert(poe_format_value(d, w_tneg, out, sizeof(out)) == 0);
		check_str("temp_neg_-5.2500", out, "-5.2500 C (stock -5.16384)");
	}
	{
		uint8_t w_pg[2] = { 0x03, 0x00 };
		d = poe_find_desc_by_op(0xAF);
		assert(d && poe_format_value(d, w_pg, out, sizeof(out)) == 0);
		check_str("pg_b0", out, "0x03");
	}
	{
		uint8_t w_sup[2] = { 0x06, 0x00 };
		d = poe_find_desc_by_op(0xB1);
		assert(d && poe_format_value(d, w_sup, out, sizeof(out)) == 0);
		check_str("supply_socket7", out, "0x06 (Socket 7 [INFERRED])");

		uint8_t w_int[2] = { 0x1E, 0x00 };
		d = poe_find_desc_by_op(0xB7);
		assert(d && poe_format_value(d, w_int, out, sizeof(out)) == 0);
		check_str("supply_interval_30s", out, "30 s");
	}
	{
		uint8_t w_p6[2] = { 0xDD, 0xCF };
		d = poe_find_desc_by_op(0xA1);
		assert(d && poe_format_value(d, w_p6, out, sizeof(out)) == 0);
		check_str("mv_P6_53213", out, "53213 mV");

		uint8_t w_p0[2] = { 0x48, 0x07 };
		d = poe_find_desc_by_op(0xA7);
		assert(d && poe_format_value(d, w_p0, out, sizeof(out)) == 0);
		check_str("mv_P0_1864", out, "1864 mV");

		uint8_t w_sys[2] = { 0x00, 0x00 };
		d = poe_find_desc_by_op(0xA0);
		assert(d && poe_format_value(d, w_sys, out, sizeof(out)) == 0);
		check_str("mv_SYS_0", out, "0 mV");
	}
	{
		uint8_t w_pf[2] = { 0x63, 0x04 };
		d = poe_find_desc_by_op(0xBB);
		assert(d && poe_format_value(d, w_pf, out, sizeof(out)) == 0);
		check_str("pfcount_0x0463", out, "0x0463 (1123)");
	}
	{
		uint8_t w_dur[2] = { 0x34, 0x12 };
		d = poe_find_desc_by_op(0xC6);
		assert(d && poe_format_value(d, w_dur, out, sizeof(out)) == 0);
		check_str("dur_supply_P6", out, "4660");
		d = poe_find_desc_by_op(0xD0);
		assert(d && poe_format_value(d, w_dur, out, sizeof(out)) == 0);
		check_str("dur_pg_P0", out, "4660");
	}

	/* 3. Rejection of unknown/hex/disallowed subcommand names */
	{
		static const char *const valid_names[] = {
			"partnum", "ver", "mfg", "temp", "pg",
			"supply", "mv", "pfcount", "durations", "status", "all"
		};
		static const char *const bad_names[] = {
			"", "0xB0", "0x48", "0x81", "81", "coldboot",
			"efuse", "scan", "bsl", "ALL", "-h", "write", "--bogus"
		};
		size_t i;

		for (i = 0; i < sizeof(valid_names) / sizeof(valid_names[0]); i++)
			check_true(valid_names[i], poe_is_valid_group(valid_names[i]));
		for (i = 0; i < sizeof(bad_names) / sizeof(bad_names[0]); i++)
			check_true("reject_bad_name", !poe_is_valid_group(bad_names[i]));
	}

	/* 4. Sysfs adapter lookup test */
	{
		char tmpdir[] = "/tmp/host-poe-sysfs-XXXXXX";
		char sub0[256], sub1[256], name0[280], name1[280], devpath[512];
		FILE *f;

		assert(mkdtemp(tmpdir) != NULL);
		snprintf(sub0, sizeof(sub0), "%s/i2c-0", tmpdir);
		snprintf(sub1, sizeof(sub1), "%s/i2c-1", tmpdir);
		assert(mkdir(sub0, 0755) == 0);
		assert(mkdir(sub1, 0755) == 0);
		snprintf(name0, sizeof(name0), "%s/name", sub0);
		snprintf(name1, sizeof(name1), "%s/name", sub1);

		f = fopen(name0, "w");
		assert(f != NULL);
		fprintf(f, "other-bus\n");
		fclose(f);

		f = fopen(name1, "w");
		assert(f != NULL);
		fprintf(f, "i2c-poe\n");
		fclose(f);

		errbuf[0] = '\0';
		check_true("sysfs_resolve_i2c1",
			   poe_find_adapter_dev_err(tmpdir, "/dev", devpath, sizeof(devpath),
						    errbuf, sizeof(errbuf)) == 0);
		check_str("sysfs_devpath", devpath, "/dev/i2c-1");

		unlink(name0);
		unlink(name1);
		rmdir(sub0);
		rmdir(sub1);
		rmdir(tmpdir);
	}

	/* 5. Plain-text output stability (golden comparison) */
	{
		struct mock_ctx ctx = { .partnum = 0xBB82, .port_raw = 0x06, .fail_op = -1 };
		char *argv_part[] = { "jrdu-poe-ro", "partnum", NULL };
		char *argv_all[] = { "jrdu-poe-ro", "all", NULL };
		const char *want_all =
			"0xB2 MCU_PartNum                    raw=[82 bb] 0xBB82\n"
			"0xB0 MCU_fw_ver                     raw=[04 06] 4.6\n"
			"0xB3 MCU_Manufacture                raw=[17 00] 0x0017\n"
			"0xAC Celsius                        raw=[38 1c] 28.2188 C (stock 28.14336)\n"
			"0xAF PowerGood                      raw=[03 00] 0x03\n"
			"0xB1 CurSupplyPort                  raw=[06 00] 0x06 (Socket 7 [INFERRED])\n"
			"0xB7 SupplyChangeInterval           raw=[1e 00] 30 s\n"
			"0xA7 P0_mV (Socket 1)               raw=[48 07] 1864 mV\n"
			"0xA6 P1_mV (Socket 2)               raw=[49 07] 1865 mV\n"
			"0xA5 P2_mV (Socket 3)               raw=[4a 07] 1866 mV\n"
			"0xA4 P3_mV (Socket 4)               raw=[4b 07] 1867 mV\n"
			"0xA3 P4_mV (Socket 5)               raw=[4c 07] 1868 mV\n"
			"0xA2 P5_mV (Socket 6)               raw=[4d 07] 1869 mV\n"
			"0xA1 P6_mV (Socket 7)               raw=[dd cf] 53213 mV\n"
			"0xA0 SYS_mV                         raw=[00 00] 0 mV\n"
			"0xBB PowerFailureCount              raw=[37 00] 0x0037 (55)\n"
			"0xC0 P0_SupplyDuration (Socket 1)   raw=[64 00] 100\n"
			"0xC1 P1_SupplyDuration (Socket 2)   raw=[65 00] 101\n"
			"0xC2 P2_SupplyDuration (Socket 3)   raw=[66 00] 102\n"
			"0xC3 P3_SupplyDuration (Socket 4)   raw=[67 00] 103\n"
			"0xC4 P4_SupplyDuration (Socket 5)   raw=[68 00] 104\n"
			"0xC5 P5_SupplyDuration (Socket 6)   raw=[69 00] 105\n"
			"0xC6 P6_SupplyDuration (Socket 7)   raw=[6a 00] 106\n"
			"0xD0 P0_PwrGoodDuration (Socket 1)  raw=[c8 00] 200\n"
			"0xD1 P1_PwrGoodDuration (Socket 2)  raw=[c9 00] 201\n"
			"0xD2 P2_PwrGoodDuration (Socket 3)  raw=[ca 00] 202\n"
			"0xD3 P3_PwrGoodDuration (Socket 4)  raw=[cb 00] 203\n"
			"0xD4 P4_PwrGoodDuration (Socket 5)  raw=[cc 00] 204\n"
			"0xD5 P5_PwrGoodDuration (Socket 6)  raw=[cd 00] 205\n"
			"0xD6 P6_PwrGoodDuration (Socket 7)  raw=[ce 00] 206\n";

		int rc = run_cli_capture(2, argv_part, lockpath, 2000, &ctx, out, sizeof(out));
		check_true("plain_partnum_rc0", rc == 0);
		check_str("plain_partnum_golden", out,
			  "0xB2 MCU_PartNum                    raw=[82 bb] 0xBB82\n");

		rc = run_cli_capture(2, argv_all, lockpath, 2000, &ctx, out, sizeof(out));
		check_true("plain_all_rc0", rc == 0);
		check_str("plain_all_golden", out, want_all);
	}

	/* 6. JSON contract tests (status vs all, active_port null, error modes) */
	{
		struct mock_ctx ctx = { .partnum = 0xBB82, .port_raw = 0x06, .fail_op = -1 };
		char *argv_status[] = { "jrdu-poe-ro", "--json", "status", NULL };
		char *argv_all[] = { "jrdu-poe-ro", "--json", "all", NULL };

		int rc = run_cli_capture(3, argv_status, lockpath, 2000, &ctx, out, sizeof(out));
		check_true("json_status_rc0", rc == 0);
		check_true("json_status_single_line",
			   strchr(out, '\n') == out + strlen(out) - 1);
		check_json_python("json_status_schema", out,
			"import json, sys\n"
			"d = json.loads(sys.stdin.read())\n"
			"assert d['schema'] == 1 and d['ok'] is True and d['mode'] == 'status'\n"
			"m = d['mcu']\n"
			"assert m['partnum'] == '0xBB82' and m['fw'] == '4.6'\n"
			"assert m['manufacturer'] == '0x0017' and abs(m['temp_c'] - 28.2188) < 1e-4\n"
			"assert m['active_port'] == 7 and m['active_port_raw'] == 6\n"
			"assert m['power_good'] == '0x03' and m['supply_interval_s'] == 30\n"
			"assert m['sys_mv'] == 0 and m['power_fail_count'] == 55\n"
			"s = d['sockets']; assert len(s) == 7\n"
			"for i, x in enumerate(s):\n"
			"  assert x['socket'] == i+1 and x['channel'] == f'P{i}'\n"
			"  assert isinstance(x['mv'], int) and isinstance(x['active'], bool)\n"
			"  assert isinstance(x['raw'], list) and len(x['raw']) == 2\n"
			"  assert 'supply_duration' not in x and 'pg_duration' not in x\n"
			"assert s[6]['active'] is True and s[6]['mv'] == 53213 and s[6]['raw'] == [0xDD, 0xCF]\n"
			"assert all(not x['active'] for x in s[:6])\n");

		rc = run_cli_capture(3, argv_all, lockpath, 2000, &ctx, out, sizeof(out));
		check_true("json_all_rc0", rc == 0);
		check_json_python("json_all_schema", out,
			"import json, sys\n"
			"d = json.loads(sys.stdin.read())\n"
			"assert d['schema'] == 1 and d['ok'] is True and d['mode'] == 'all'\n"
			"for i, x in enumerate(d['sockets']):\n"
			"  assert x['supply_duration'] == 100 + i\n"
			"  assert x['pg_duration'] == 200 + i\n");

		ctx.port_raw = 0xFF;
		rc = run_cli_capture(3, argv_status, lockpath, 2000, &ctx, out, sizeof(out));
		check_true("json_active_null_rc0", rc == 0);
		check_json_python("json_active_null", out,
			"import json, sys\n"
			"d = json.loads(sys.stdin.read())\n"
			"assert d['mcu']['active_port'] is None and d['mcu']['active_port_raw'] == 255\n"
			"assert all(not x['active'] for x in d['sockets'])\n");

		ctx.partnum = 0x1234;
		rc = run_cli_capture(3, argv_status, lockpath, 2000, &ctx, out, sizeof(out));
		check_true("json_mcu_mismatch_rc", rc != 0);
		check_json_python("json_mcu_mismatch", out,
			"import json, sys\n"
			"d = json.loads(sys.stdin.read())\n"
			"assert d['schema'] == 1 and d['ok'] is False and d['error'] == 'mcu_mismatch' and d['code'] != 0\n");

		ctx.partnum = 0xBB82;
		ctx.fail_op = 0xAC;
		rc = run_cli_capture(3, argv_status, lockpath, 2000, &ctx, out, sizeof(out));
		check_true("json_i2c_err_rc", rc != 0);
		check_json_python("json_i2c_err", out,
			"import json, sys\n"
			"d = json.loads(sys.stdin.read())\n"
			"assert d['schema'] == 1 and d['ok'] is False and d['error'] == 'i2c' and d['code'] != 0\n");

		char *argv_bad1[] = { "jrdu-poe-ro", "--json", "0xB0", NULL };
		rc = run_cli_capture(3, argv_bad1, lockpath, 2000, &ctx, out, sizeof(out));
		check_true("json_usage_hex_rc2", rc == 2);
		check_json_python("json_usage_hex", out,
			"import json, sys\n"
			"d = json.loads(sys.stdin.read())\n"
			"assert d['schema'] == 1 and d['ok'] is False and d['error'] == 'usage' and d['code'] == 2\n");

		char *argv_bad2[] = { "jrdu-poe-ro", "--json", "partnum", "0x48", NULL };
		rc = run_cli_capture(4, argv_bad2, lockpath, 2000, &ctx, out, sizeof(out));
		check_true("json_usage_extra_rc2", rc == 2);
		check_json_python("json_usage_extra", out,
			"import json, sys\n"
			"d = json.loads(sys.stdin.read())\n"
			"assert d['schema'] == 1 and d['ok'] is False and d['error'] == 'usage'\n");
	}

	/* 7. flock serialization and exit-75 busy timeout */
	{
		struct mock_ctx slow_ctx = {
			.partnum = 0xBB82, .port_raw = 0x06, .fail_op = -1,
			.per_op_sleep_us = 25000U
		};
		struct mock_ctx fast_ctx = { .partnum = 0xBB82, .port_raw = 0x06, .fail_op = -1 };
		int p1[2], p2[2];
		pid_t c1, c2;
		int st1, st2;
		char buf1[4096], buf2[4096];
		ssize_t n1, n2;

		assert(pipe(p1) == 0 && pipe(p2) == 0);
		fflush(NULL);
		c1 = fork();
		assert(c1 >= 0);
		if (c1 == 0) {
			char *av[] = { "jrdu-poe-ro", "--json", "status", NULL };
			int rc;
			close(p1[0]); close(p2[0]); close(p2[1]);
			assert(dup2(p1[1], STDOUT_FILENO) >= 0);
			close(p1[1]);
			rc = poe_exec_with_ops(3, av, lockpath, 3000, 20000U,
					       mock_read_op, &slow_ctx, stdout);
			fflush(stdout);
			_exit(rc);
		}
		poe_sleep_us(50000U);
		c2 = fork();
		assert(c2 >= 0);
		if (c2 == 0) {
			char *av[] = { "jrdu-poe-ro", "--json", "status", NULL };
			int rc;
			close(p2[0]); close(p1[0]); close(p1[1]);
			assert(dup2(p2[1], STDOUT_FILENO) >= 0);
			close(p2[1]);
			rc = poe_exec_with_ops(3, av, lockpath, 3000, 20000U,
					       mock_read_op, &fast_ctx, stdout);
			fflush(stdout);
			_exit(rc);
		}
		close(p1[1]); close(p2[1]);
		n1 = read(p1[0], buf1, sizeof(buf1) - 1);
		n2 = read(p2[0], buf2, sizeof(buf2) - 1);
		buf1[n1 > 0 ? n1 : 0] = '\0';
		buf2[n2 > 0 ? n2 : 0] = '\0';
		close(p1[0]); close(p2[0]);
		assert(waitpid(c1, &st1, 0) == c1);
		assert(waitpid(c2, &st2, 0) == c2);
		check_true("flock_wait_c1_ok", WIFEXITED(st1) && WEXITSTATUS(st1) == 0);
		check_true("flock_wait_c2_ok", WIFEXITED(st2) && WEXITSTATUS(st2) == 0);
		check_json_python("flock_c1_valid_json", buf1,
			"import json, sys; assert json.loads(sys.stdin.read())['ok'] is True");
		check_json_python("flock_c2_valid_json", buf2,
			"import json, sys; assert json.loads(sys.stdin.read())['ok'] is True");

		pid_t holder = fork();
		assert(holder >= 0);
		if (holder == 0) {
			int lfd = open(lockpath, O_CREAT | O_RDWR, 0600);
			assert(lfd >= 0);
			assert(flock(lfd, LOCK_EX | LOCK_NB) == 0);
			poe_sleep_us(400000U);
			_exit(0);
		}
		poe_sleep_us(50000U);

		char *argv_busy_json[] = { "jrdu-poe-ro", "--json", "all", NULL };
		int rc_busy = run_cli_capture(3, argv_busy_json, lockpath, 120U,
					      &fast_ctx, out, sizeof(out));
		check_true("flock_timeout_json_rc75", rc_busy == 75);
		check_json_python("flock_timeout_json_body", out,
			"import json, sys\n"
			"d = json.loads(sys.stdin.read())\n"
			"assert d['schema'] == 1 and d['ok'] is False and d['error'] == 'busy' and d['code'] == 75\n");

		char *argv_busy_plain[] = { "jrdu-poe-ro", "partnum", NULL };
		rc_busy = run_cli_capture(2, argv_busy_plain, lockpath, 80U,
					  &fast_ctx, out, sizeof(out));
		check_true("flock_timeout_plain_rc75", rc_busy == 75);
		check_true("flock_timeout_plain_no_stdout", out[0] == '\0');

		assert(waitpid(holder, &st1, 0) == holder);
	}

	unlink(lockpath);
	rmdir(lockdir);

	printf("Summary: %d failures\n", failures);
	return failures ? 1 : 0;
}

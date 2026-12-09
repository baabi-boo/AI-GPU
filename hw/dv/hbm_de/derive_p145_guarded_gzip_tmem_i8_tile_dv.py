#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Project exact P144 mounted DV into P145 without cloning the guarded source model."""

import argparse
import hashlib
import json
from pathlib import Path

BOARD = "tb_guarded_gzip_tmem_i8_tile_top.sv"
DRIVER = "tb_guarded_gzip_tmem_i8_tile.cpp"
INPUT_BOARD = ("2b168e2eda43b8700baadce58cbe99249adea333", "ab8f6161e98e069ed7ef3e161e9e4acbd397eb14f8e582bfe20779a0517e9a14")
INPUT_CPP = ("db542e95517852f7c535c0368cfcedeff3cec093", "ed4e185ddfceaa80238f1c3a4da4f195c1c5fadf40fef4b77158bde4904957f9")


def metadata(data):
    return {
        "bytes": len(data),
        "git_blob": hashlib.sha1(f"blob {len(data)}\0".encode("ascii") + data).hexdigest(),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


class Edits:
    def __init__(self, data, pin):
        m = metadata(data)
        if (m["git_blob"], m["sha256"]) != pin:
            raise ValueError("not the exact P144 mounted board or driver input")
        self.before = data
        self.current = data.decode("ascii")
        self.inverse = []

    def replace(self, old, new, count=1):
        if not old or not new or self.current.count(old) != count or new == old:
            raise ValueError(f"stale/ambiguous anchor {old[:100]!r}")
        self.current = self.current.replace(old, new)
        self.inverse.append((new, old, count))

    def span(self, start, next_start, new):
        if self.current.count(start) != 1 or self.current.count(next_start) != 1:
            raise ValueError(f"nonunique region {start!r} through {next_start!r}")
        first = self.current.index(start)
        last = self.current.index(next_start, first + len(start))
        self.replace(self.current[first:last], new)

    def finish(self):
        restored = self.current
        for new, old, count in reversed(self.inverse):
            if restored.count(new) != count:
                raise ValueError("nonunique inverse")
            restored = restored.replace(new, old)
        if restored.encode("ascii") != self.before:
            raise ValueError("inverse failed to reproduce exact P144 input")
        return self.current.encode("ascii"), len(self.inverse)


BOARD_PORTS = """    input  wire         compute_cmd_valid,
    output wire         compute_cmd_ready,
    input  wire [7:0]   compute_cmd_tag,
    input  wire         ld_terminal_allow,
    input  wire         array_terminal_allow,
    output wire         tile_rsp_valid,
    input  wire         tile_rsp_ready,
    output wire [7:0]   tile_rsp_tag,
    output wire [1:0]   tile_rsp_status,
    output wire [31:0]  tile_rsp_data [4][4],
    output wire [4:0]   tile_rsp_flags,
    output wire         tile_rsp_ld_paid,
    output wire [2:0]   tile_rsp_ld_status,
    output wire         tile_rsp_ld_ecc_ce,
    output wire         tile_rsp_ld_ecc_ue,

    output wire         owner_compute_take,
    output wire         owner_ld_take,
    output wire         owner_ld_pay,
    output wire         owner_uop_take,
    output wire         owner_array_pay,
    output wire         owner_tile_pay,
    output wire         uop_valid,
    output wire         uop_ready,
    output wire [7:0]   uop_id,
    output wire [7:0]   uop_step_k,
    output wire [3:0]   uop_step_m,
    output wire [3:0]   uop_step_n,
    output wire [4:0]   uop_fmt_a,
    output wire [4:0]   uop_fmt_b,
    output wire [4:0]   uop_fmt_d,
    output wire [1:0]   uop_scale_fmt,
    output wire [2:0]   uop_rm,
    output wire [2:0]   uop_act,
    output wire         uop_first_k,
    output wire         uop_last_k,
    output wire         uop_accum_en,
    output wire         uop_bias_en,
    output wire         uop_sparse_en,
    output wire         uop_int_saturate,
    output wire [31:0]  uop_clamp_min,
    output wire [31:0]  uop_clamp_max,
    output wire         uop_aux_nonzero,
    output wire [31:0]  uop_a [4][8],
    output wire [31:0]  uop_b [4][8],
    output wire         array_out_valid,
    output wire         array_out_ready,
    output wire [7:0]   array_out_tag,
    output wire [4:0]   array_out_flags,
    output wire [31:0]  array_out_data [4][4],
    output wire [71:0]  bank2_ram_read_codeword,
    output wire [71:0]  bank2_decoder_codeword,
    output wire         bank2_read_bypass,

"""

BOARD_SAMPLES = """    // All vectors below observe production pins or actual owned child edges.
    wire [3:0][3:0][31:0] tile_native_data;
    wire VX_tcu_v2_pkg::tcu_v2_fp_flags_t tile_native_flags;
    wire VX_tmem_pkg::tmem_status_e tile_native_ld_status;
    assign tile_rsp_flags = tile_native_flags;
    assign tile_rsp_ld_status = tile_native_ld_status;
    assign ld_valid = u_dut.ld_valid;
    assign ld_ready = u_dut.ld_ready;
    assign ld_tag = u_dut.ld_tag;
    assign ld_row = u_dut.u_import.u_tmem.ld_desc_row_base;
    assign ld_col = u_dut.u_import.u_tmem.ld_desc_col_base;
    assign ld_rsp_valid = u_dut.ld_rsp_valid;
    assign ld_rsp_ready = u_dut.ld_rsp_ready;
    assign ld_rsp_tag = u_dut.ld_rsp_tag;
    assign ld_native_status = u_dut.ld_rsp_status;
    assign ld_data = u_dut.ld_rsp_data;
    assign ld_rsp_lane_mask = u_dut.ld_rsp_lane_mask;
    assign ld_rsp_last = u_dut.ld_rsp_last;
    assign ld_rsp_ecc_ce = u_dut.ld_rsp_ecc_ce;
    assign ld_rsp_ecc_ue = u_dut.ld_rsp_ecc_ue;
    assign owner_compute_take = u_dut.u_consumer.cmd_take;
    assign owner_ld_take = u_dut.u_consumer.ld_take;
    assign owner_ld_pay = u_dut.u_consumer.ld_pay;
    assign owner_uop_take = u_dut.u_consumer.uop_take;
    assign owner_array_pay = u_dut.u_consumer.array_pay;
    assign owner_tile_pay = u_dut.u_consumer.rsp_pay;
    assign uop_valid = u_dut.uop_valid;
    assign uop_ready = u_dut.uop_ready;
    assign uop_id = u_dut.uop_in.desc_id;
    assign uop_step_k = u_dut.uop_in.step_k;
    assign uop_step_m = u_dut.uop_in.step_m;
    assign uop_step_n = u_dut.uop_in.step_n;
    assign uop_fmt_a = u_dut.uop_in.fmt_a;
    assign uop_fmt_b = u_dut.uop_in.fmt_b;
    assign uop_fmt_d = u_dut.uop_in.fmt_d;
    assign uop_scale_fmt = u_dut.uop_in.scale_fmt;
    assign uop_rm = u_dut.uop_in.rm;
    assign uop_act = u_dut.uop_in.act;
    assign uop_first_k = u_dut.uop_in.is_first_k;
    assign uop_last_k = u_dut.uop_in.is_last_k;
    assign uop_accum_en = u_dut.uop_in.accum_en;
    assign uop_bias_en = u_dut.uop_in.bias_en;
    assign uop_sparse_en = u_dut.uop_in.sparse_en;
    assign uop_int_saturate = u_dut.uop_in.int_saturate;
    assign uop_clamp_min = u_dut.uop_in.clamp_min_fp32;
    assign uop_clamp_max = u_dut.uop_in.clamp_max_fp32;
    assign uop_aux_nonzero = (|u_dut.scale_a_in) || (|u_dut.scale_b_in)
                          || (|u_dut.c_tile_in) || (|u_dut.bias_in);
    assign array_out_valid = u_dut.array_out_valid;
    assign array_out_ready = u_dut.array_out_ready;
    assign array_out_tag = u_dut.array_out_tag;
    assign array_out_flags = u_dut.array_out_flags;
    assign bank2_ram_read_codeword =
        u_dut.u_import.u_tmem.u_bank_array.g_tmem_banks[2].u_sram_bank.ram_a_rd_codeword;
    assign bank2_decoder_codeword =
        u_dut.u_import.u_tmem.u_bank_array.g_tmem_banks[2].u_sram_bank.dec_a_codeword_in;
    assign bank2_read_bypass =
        u_dut.u_import.u_tmem.u_bank_array.g_tmem_banks[2].u_sram_bank.rd_a_bypass_q;
    for (genvar m = 0; m < 4; ++m) begin : g_tile_rows
        for (genvar n = 0; n < 4; ++n) begin : g_tile_columns
            assign tile_rsp_data[m][n] = tile_native_data[m][n];
            assign array_out_data[m][n] = u_dut.array_out_data[m][n];
        end
        for (genvar k = 0; k < 8; ++k) begin : g_tile_k
            assign uop_a[m][k] = u_dut.a_tile_in[m][32*k +: 32];
            assign uop_b[m][k] = u_dut.b_tile_in[m][32*k +: 32];
        end
    end

"""

BOARD_BIND = """    VX_dxa_v2_guarded_gzip_tmem_i8_tile_top u_dut (
"""
BOARD_BIND_PINS = """        .published, .protocol_fault, .compute_cmd_valid, .compute_cmd_ready, .compute_cmd_tag,
        .ld_terminal_allow, .array_terminal_allow,
        .tile_rsp_valid, .tile_rsp_ready, .tile_rsp_tag, .tile_rsp_status, .tile_rsp_data(tile_native_data),
        .tile_rsp_flags(tile_native_flags), .tile_rsp_ld_paid, .tile_rsp_ld_status(tile_native_ld_status),
        .tile_rsp_ld_ecc_ce, .tile_rsp_ld_ecc_ue,
"""
BOARD_OLD_BIND_PINS = """        .published, .protocol_fault, .ld_valid, .ld_ready, .ld_tag, .ld_row, .ld_col,
        .ld_rsp_valid, .ld_rsp_ready, .ld_rsp_tag, .ld_rsp_status(ld_native_status), .ld_rsp_data(ld_data),
        .ld_rsp_lane_mask, .ld_rsp_last, .ld_rsp_ecc_ce, .ld_rsp_ecc_ue,
"""


def board(data):
    p = Edits(data, INPUT_BOARD)
    p.replace("""// Verification-only passive shell for the optional production gzip->TMEM top.
// The PHY inputs are the normal external modeled memory boundary. All TMEM
// writer, allocator, source/codec, and SRAM observations below are read-only.
module tb_guarded_gzip_tmem_top (
""", """// Verification-only passive shell for the optional gzip/TMEM/INT8 tile composition.
// Original allocator, source/codec, SRAM, and new stock array probes are read-only.
module tb_guarded_gzip_tmem_i8_tile_top (
""")
    p.replace("u_dut.", "u_dut.u_import.", 117)
    for old, new in (
        ("input  wire         ld_valid", "output wire         ld_valid"),
        ("input  wire [7:0]   ld_tag", "output wire [7:0]   ld_tag"),
        ("input  wire [6:0]   ld_row", "output wire [6:0]   ld_row"),
        ("input  wire [8:0]   ld_col", "output wire [8:0]   ld_col"),
        ("input  wire         ld_rsp_ready", "output wire         ld_rsp_ready"),
    ):
        p.replace(old, new)
    p.replace("    output wire [1:0]   guard_protocol_fault,",
              BOARD_PORTS + "    output wire [1:0]   guard_protocol_fault,")
    p.span("    VX_dxa_v2_guarded_gzip_tmem_top #(\n", "        .clk, .reset, .cmd_valid,", BOARD_SAMPLES + BOARD_BIND)
    p.replace(BOARD_OLD_BIND_PINS, BOARD_BIND_PINS)
    return p.finish()

CPP_FIELDS = """    unsigned compute_take_at = never, ld_take_at = never, ld_pay_at = never;
    unsigned ld_read_mask = 0, ld_return_mask = 0, ld_held = 0;
    unsigned ld_bank_reads = 0, ld_bank_returns = 0, bank2_seen = 0, read_bound_changes = 0;
    unsigned uop_take_at = never, array_offer_at = never, array_pay_at = never, array_held = 0;
    unsigned tile_offer_at = never, tile_pay_at = never, tile_held = 0;
    unsigned denied_compute_samples = 0, second_compute_held = 0;
    std::array<std::array<int, 4>, 4> golden_tile{};
    std::array<std::array<Word, 4>, 4> received_tile{};
    bool old_public_held = false, old_ld_held = false, old_array_held = false, old_tile_held = false;

"""
CPP_GOLDEN = """    Quad read_word(unsigned bank) const {
        return lane_words[bank] ^ ((read_bound() && bank == 2) ? Quad(1) << 24 : Quad(0));
    }
    Word raw_operand(unsigned bank, unsigned k) const {
        return Word((read_word(bank) >> (8 * k)) & 0xffu);
    }
    static std::int64_t signed_tile_word(Word raw) {
        return raw < 0x80000000u ? std::int64_t(raw) : std::int64_t(raw) - 0x100000000ll;
    }
    static int sign_i8(Word raw) {
        return raw < 128 ? int(raw) : int(raw) - 256;
    }
    void verify_products() {
        const std::array<std::array<int, 4>, 4> original{{
            {{12300, -23252, -10932, 38764}}, {{17452, -3252, -23188, -5748}},
            {{-23988, 17260, 12172, -21076}}, {{-9364, -18804, 9388, 9420}},
        }};
        const std::array<int, 4> changed_row{{-23952, 17368, 12096, -21080}};
        for (unsigned m = 0; m < 4; ++m) {
            for (unsigned n = 0; n < 4; ++n) {
                int sum = 0;
                for (unsigned k = 0; k < 8; ++k)
                    sum += sign_i8(raw_operand(m, k)) * sign_i8(raw_operand(4 + n, k));
                golden_tile[m][n] = sum;
                need(sum == (read_bound() && m == 2 ? changed_row[n] : original[m][n]),
                    "independent signed eight-product oracle or row/column geometry changed");
                if (m == 2 && read_bound())
                    need(sum - original[m][n] == sign_i8(raw_operand(4 + n, 3)),
                        "Bank 2 controlled byte delta must change only its own exact matrix row");
            }
        }
        need(sign_i8(raw_operand(2, 3)) == (read_bound() ? -107 : -108),
            "independent selected signed scalar crossing is incorrect");
    }

"""
CPP_LOAD_COMPUTE = """    void compute_flow() {
        const bool compute_take = d.compute_cmd_valid && d.compute_cmd_ready;
        const bool ld_take = d.ld_valid && d.ld_ready;
        const bool ld_pay = d.ld_rsp_valid && d.ld_rsp_ready;
        const bool uop_take = d.uop_valid && d.uop_ready;
        const bool array_pay = d.array_out_valid && d.array_out_ready;
        const bool tile_pay = d.tile_rsp_valid && d.tile_rsp_ready;
        need(d.owner_compute_take == compute_take && d.owner_ld_take == ld_take && d.owner_ld_pay == ld_pay
            && d.owner_uop_take == uop_take && d.owner_array_pay == array_pay && d.owner_tile_pay == tile_pay,
            "consumer's owned stage payments differ from real adjacent handshakes");
        need(ld_take == bool(d.native_ld_valid && d.native_ld_ready),
            "consumer LD did not pass directly to actual allocated TMEM descriptor");
        if (!d.published) {
            need(!d.compute_cmd_ready && !d.ld_valid && !d.native_ld_valid && !d.ld_rsp_valid
                && !d.uop_valid && !d.array_out_valid && !d.tile_rsp_valid,
                "unpaid or CRC-failed import leaked computation or a TMEM consumer");
            if (d.compute_cmd_valid) ++denied_compute_samples;
        }
        if (before(tile_pay_at) && d.compute_cmd_valid) {
            need(d.compute_cmd_tag == denied_tag && !d.compute_cmd_ready && !d.ld_valid
                && !d.uop_valid && !d.tile_rsp_valid, "a second compute rose from the retired one-shot record");
            ++second_compute_held;
        }
        if (compute_take) {
            need(!bad_crc() && before(public_pay_at) && d.published && compute_take_at == never
                && d.compute_cmd_tag == compute_tag, "compute accepted without distinct prior paid import or duplicate tag");
            compute_take_at = cycles;
        }

        if (d.ld_valid || d.native_ld_valid) {
            need(before(compute_take_at) && ld_take_at == never && d.published && d.ld_valid
                && d.native_ld_valid && d.native_ld_region == 1 && d.native_ld_warp == 2
                && d.native_ld_rows == 1 && d.native_ld_cols == lane_count && d.native_ld_elem_bytes == 3
                && !d.native_ld_col_major && d.ld_col == 0 && d.ld_row == stock_row && d.ld_tag == compute_tag,
                "true consumer descriptor changed fixed row/column/format/allocation identity");
            if (ld_take) ld_take_at = cycles;
        }

        const unsigned reads = d.tmem_sram_ld_read;
        const unsigned returns = d.tmem_sram_ld_return;
        need(((reads | returns) & ~bank_mask) == 0 && !(reads & ld_read_mask) && !(returns & ld_return_mask),
            "actual physical TMEM demand used unexpected or repeated banks");
        need((returns & ~ld_read_mask) == 0, "real TMEM decoder return before its actual bank read");
        if (reads || returns)
            need(before(ld_take_at), "physical SRAM demand lacked older true consumer descriptor");
        for (unsigned b = 0; b < lane_count; ++b) {
            if (bit(reads, b)) {
                need(d.tmem_sram_ld_addr[b] == stock_row * 8, "native SRAM demand addressed the wrong retained row");
                ++ld_bank_reads;
            }
            if (bit(returns, b)) {
                need(!bit(d.tmem_sram_ld_ce | d.tmem_sram_ld_ue, b) && d.tmem_sram_ld_data[b] == read_word(b),
                    "actual bank decoder returned wrong operand or unexpected ECC classification");
                ++ld_bank_returns;
            }
        }
        if (bit(returns, 2)) {
            const auto raw = unpack<9>(d.bank2_ram_read_codeword);
            const auto into_decoder = unpack<9>(d.bank2_decoder_codeword);
            auto controlled = lane_codes[2];
            if (read_bound()) { controlled[3] ^= Byte{1}; controlled[8] ^= Byte{0x46}; }
            const bool changed = raw != into_decoder;
            need(!d.bank2_read_bypass && raw == lane_codes[2] && into_decoder == controlled
                && into_decoder == local_hsiao(read_word(2)) && changed == read_bound(),
                "selected physical RAM return versus Port A decoder proof failed exact one-site valid-codeword contrast");
            ++bank2_seen;
            read_bound_changes += unsigned(changed);
        }
        ld_read_mask |= reads;
        ld_return_mask |= returns;

        if (old_ld_held) need(d.ld_rsp_valid, "held authentic TMEM load result withdrew");
        if (d.ld_rsp_valid) {
            need(before(ld_take_at) && ld_pay_at == never && ld_return_mask == bank_mask && ld_read_mask == bank_mask
                && d.ld_rsp_tag == compute_tag && d.native_ld_rsp_warp == 2 && d.ld_rsp_status == 0
                && d.ld_rsp_lane_mask == bank_mask && d.ld_rsp_last && !d.ld_rsp_ecc_ce && !d.ld_rsp_ecc_ue,
                "authentic exact clean TMEM terminal did not depend on its eight physical reads");
            for (unsigned b = 0; b < lane_count; ++b)
                need(d.ld_rsp_data[b] == read_word(b), "held TMEM operand changed exact lane contents");
            need(bool(d.ld_rsp_ready) == bool(d.ld_terminal_allow), "actual TMEM terminal permit not honored");
            if (ld_pay) ld_pay_at = cycles;
            else ++ld_held;
        }
        old_ld_held = d.ld_rsp_valid && !d.ld_rsp_ready;
        if (d.uop_valid) {
            need(before(ld_pay_at) && uop_take_at == never && d.uop_id == compute_tag
                && d.uop_fmt_a == 17 && d.uop_fmt_b == 17 && d.uop_fmt_d == 16
                && d.uop_step_m == 0 && d.uop_step_n == 0 && d.uop_step_k == 0 && d.uop_first_k && d.uop_last_k
                && !d.uop_scale_fmt && !d.uop_rm && !d.uop_act && !d.uop_accum_en && !d.uop_bias_en
                && !d.uop_sparse_en && !d.uop_int_saturate && !d.uop_clamp_min && !d.uop_clamp_max
                && !d.uop_aux_nonzero,
                "real stock array offer did not follow paid owned read with exact bounded signed micro-op");
            for (unsigned l = 0; l < 4; ++l) {
                for (unsigned k = 0; k < 8; ++k)
                    need(d.uop_a[l][k] == raw_operand(l, k) && d.uop_b[l][k] == raw_operand(l + 4, k),
                        "actual stock tile operands do not come from paid TMEM words in independent row/column order");
            }
            if (uop_take) uop_take_at = cycles;
        }

        if (old_array_held) need(d.array_out_valid, "held stock array output withdrew");
        if (d.array_out_valid) {
            need(before(uop_take_at) && array_pay_at == never && d.array_out_tag == compute_tag && d.array_out_flags == 0,
                "stock array terminal before exact owned issue or with wrong tag/flags");
            if (array_offer_at == never) array_offer_at = cycles;
            for (unsigned m = 0; m < 4; ++m)
                for (unsigned n = 0; n < 4; ++n)
                    need(d.array_out_data[m][n] == Word(golden_tile[m][n]),
                        "true Wave14 signed array result differs from independent integer GEMM");
            need(bool(d.array_out_ready) == bool(d.array_terminal_allow), "actual stock array terminal permit not honored");
            if (array_pay) array_pay_at = cycles;
            else ++array_held;
        }
        old_array_held = d.array_out_valid && !d.array_out_ready;
        if (old_tile_held) need(d.tile_rsp_valid, "held public compute result withdrew");
        if (d.tile_rsp_valid) {
            need(before(array_pay_at) && tile_pay_at == never && d.tile_rsp_tag == compute_tag && d.tile_rsp_status == 0
                && d.tile_rsp_flags == 0 && d.tile_rsp_ld_paid && d.tile_rsp_ld_status == 0
                && !d.tile_rsp_ld_ecc_ce && !d.tile_rsp_ld_ecc_ue,
                "public compute failed exact prior native settlement or changed receipt diagnostics");
            if (tile_offer_at == never) tile_offer_at = cycles;
            for (unsigned m = 0; m < 4; ++m) {
                for (unsigned n = 0; n < 4; ++n) {
                    need(d.tile_rsp_data[m][n] == Word(golden_tile[m][n]),
                        "held public exact Stock Wave14 signed matrix differs from paid output");
                    if (tile_pay) received_tile[m][n] = d.tile_rsp_data[m][n];
                }
            }
            if (tile_pay) tile_pay_at = cycles;
            else ++tile_held;
        }
        old_tile_held = d.tile_rsp_valid && !d.tile_rsp_ready;
    }

"""
CPP_DRIVE = """        until([&] { return public_offer_at != never; }, "expected checked import result never offered");
        ticks(hold);
        need(compute_take_at == never && !d.compute_cmd_ready && !d.native_ld_valid,
            "held unpaid original publication unlocked the separate compute command");
        d.rsp_ready = 1;
        until([&] { return public_pay_at != never; }, "checked import offered but never truly paid");
        d.rsp_ready = 0;
        need(public_held >= hold, "genuine prior import did not stay held");
        if (bad_crc()) {
            ticks(2 * hold);
            need(!d.published && !d.compute_cmd_ready && !d.native_ld_valid && !d.ld_rsp_valid && !d.uop_valid
                && !d.array_out_valid && !d.tile_rsp_valid && compute_take_at == never && ld_take_at == never
                && ld_pay_at == never && uop_take_at == never && array_pay_at == never && tile_pay_at == never
                && ld_bank_reads == 0 && physical_writes == 0 && bank2_seen == 0,
                "authentic readable CRC failure reached TMEM or unqualified computation");
        } else {
            until([&] { return compute_take_at != never; }, "separate compute after paid import did not accept");
            d.compute_cmd_valid = 0;
            until([&] { return ld_held != 0; }, "actual TMEM operand did not reach held offered return");
            ticks(hold);
            need(ld_held >= hold && ld_pay_at == never && uop_take_at == never && !d.uop_valid,
                "a still-unpaid actual TMEM operand escaped toward array");
            d.ld_terminal_allow = 1;
            until([&] { return ld_pay_at != never; }, "actual held TMEM operand failed to pay");
            until([&] { return array_offer_at != never; }, "unchanged actual Wave14 array never offered result");
            ticks(hold);
            need(array_held >= hold && array_pay_at == never && tile_offer_at == never && !d.tile_rsp_valid,
                "a still-unpaid actual stock array result escaped outward");
            d.array_terminal_allow = 1;
            until([&] { return array_pay_at != never; }, "unchanged actual array result never paid");
            until([&] { return tile_offer_at != never; }, "checked public result did not follow paid array");
            ticks(hold);
            d.tile_rsp_ready = 1;
            until([&] { return tile_pay_at != never; }, "verified exact public tile never paid");
            d.tile_rsp_ready = 0;
            need(tile_held >= hold && ld_bank_reads == lane_count && ld_bank_returns == lane_count
                && bank2_seen == 1 && read_bound_changes == unsigned(read_bound()) && physical_writes == lane_count,
                "actual selected decoder witness, single real LD, held exact tile or no extra storage writes missing");
            d.compute_cmd_tag = denied_tag;
            d.compute_cmd_valid = 1;
            ticks(hold);
            need(second_compute_held >= hold, "later distinct held command was not denied by the one-shot profile");
        }

"""
CPP_REPORT = """            << " compute_blocked=" << denied_compute_samples
            << " compute_at=" << report_cycle(compute_take_at) << " ld_take_at=" << report_cycle(ld_take_at)
            << " ld_pay_at=" << report_cycle(ld_pay_at) << " ld_held=" << ld_held
            << " ld_bank_reads=" << ld_bank_reads << " ld_bank_returns=" << ld_bank_returns
            << " selected_bank_read=" << bank2_seen << " selected_read_bound_changes=" << read_bound_changes
            << " uop_take_at=" << report_cycle(uop_take_at) << " array_offer_at=" << report_cycle(array_offer_at)
            << " array_pay_at=" << report_cycle(array_pay_at) << " array_held=" << array_held
            << " tile_offer_at=" << report_cycle(tile_offer_at) << " tile_pay_at=" << report_cycle(tile_pay_at)
            << " tile_held=" << tile_held << " second_compute_held=" << second_compute_held
            << " tile00=" << signed_tile_word(received_tile[0][0]) << " tile20=" << signed_tile_word(received_tile[2][0])
            << " tile21=" << signed_tile_word(received_tile[2][1]) << " tile22=" << signed_tile_word(received_tile[2][2])
            << " tile23=" << signed_tile_word(received_tile[2][3]) << '\\n';
"""

def driver(data):
    p = Edits(data, INPUT_CPP)
    p.replace("""// One admitted 64-byte stored gzip member per coordinated reset. Independent
// checked frame bytes and modeled PHY completions witness the original source;
// a separate per-bank ledger checks actual protected TMEM SRAM, not ST ACK.
#include "Vtb_guarded_gzip_tmem_top.h"
""", """// One checked 64-byte stored gzip record feeding one exact signed 4x4x8 tile.
// Preserve the real guarded data/allocator/write ledger, then independently
// check actual native SRAM read, paid child terminals and unchanged arithmetic.
#include "Vtb_guarded_gzip_tmem_i8_tile_top.h"
""")
    p.replace("    Vtb_guarded_gzip_tmem_top d;", "    Vtb_guarded_gzip_tmem_i8_tile_top d;")
    p.replace("constexpr unsigned bank_mask = 0xff, withheld_bank = 0x80;",
              "constexpr unsigned bank_mask = 0xff, compute_tag = 0x41, denied_tag = 0x42;")
    p.replace("constexpr unsigned hold = 8, missing_hold = 40, cap = 2500;",
              "constexpr unsigned hold = 8, cap = 2500;")
    p.replace("enum class Mode { Mounted, BadCrc, MissingCommit };",
              "enum class Mode { Mounted, BadCrc, ReadBound };")
    p.span("    unsigned ld_take_at =", "    bool bad_crc()", CPP_FIELDS)
    p.replace("    bool missing() const { return mode == Mode::MissingCommit; }",
              "    bool read_bound() const { return mode == Mode::ReadBound; }")
    p.replace("    void update_phy_response() {", CPP_GOLDEN + "    void update_phy_response() {")
    p.replace("""        need(d.import_commit_valid == (writes & ~(missing() ? withheld_bank : 0u)),
            "the checked owner observation differs from real full-bank writes beyond selected DV cut");
""", """        need(d.import_commit_valid == writes,
            "the checked import owner's observation differs from actual full-bank writes");
""")
    p.replace("""            need(!missing() && before(record_pay_at) && public_pay_at == never && d.rsp_tag == tag()
                && d.rsp_status == (bad_crc() ? 1u : 0u), "public import result before true checked outcome, or missing observation was credited");
""", """            need(before(record_pay_at) && public_pay_at == never && d.rsp_tag == tag()
                && d.rsp_status == (bad_crc() ? 1u : 0u), "public import result preceded true checked outcome");
""")
    p.span("    void local_load() {", "    void tick() {", CPP_LOAD_COMPUTE)
    p.replace("            local_load();", "            compute_flow();")
    p.replace("    explicit Sim(Mode run) : mode(run) { setup_fixture(); }",
              "    explicit Sim(Mode run) : mode(run) { setup_fixture(); verify_products(); }")
    p.span("        d.rsp_ready = 0;\n        d.ld_valid = 0;\n", "        d.phy_cmd_ready = 3;",
           """        d.rsp_ready = 0;
        d.compute_cmd_valid = 0;
        d.compute_cmd_tag = compute_tag;
        d.ld_terminal_allow = 0;
        d.array_terminal_allow = 0;
        d.tile_rsp_ready = 0;
""")
    p.replace("        d.ld_valid = 1; // Held unchanged until genuine later pay, or end of negative run.",
              "        d.compute_cmd_valid = 1; // Held until real authorized pay or end of CRC negative.")
    p.span("        if (missing()) {", "        // The deliberately denied consumer keeps", CPP_DRIVE)
    p.replace("            && denied_ld_samples >= hold && reader[0] < 0", "            && denied_compute_samples >= hold && reader[0] < 0")
    p.replace('        const char* suffix = bad_crc() ? "bad_crc" : missing() ? "missing_bank_commit" : "mounted";',
              '        const char* suffix = bad_crc() ? "bad_crc" : read_bound() ? "read_bound" : "mounted";')
    p.replace('        std::cout << "PASS guarded_gzip_tmem_" << suffix',
              '        std::cout << "PASS guarded_gzip_tmem_i8_tile_" << suffix')
    p.span('            << " ld_blocked="', "    }\n};\n} // namespace", CPP_REPORT)
    p.replace('        else if (argc == 2 && std::string(argv[1]) == "--missing-bank-commit") mode = Mode::MissingCommit;',
              '        else if (argc == 2 && std::string(argv[1]) == "--read-bound") mode = Mode::ReadBound;')
    p.replace('        else if (argc != 1) throw std::runtime_error("usage: [--bad-crc|--missing-bank-commit]");',
              '        else if (argc != 1) throw std::runtime_error("usage: [--bad-crc|--read-bound]");')
    p.replace('        std::cerr << "FAIL guarded_gzip_tmem: "', '        std::cerr << "FAIL guarded_gzip_tmem_i8_tile: "')
    return p.finish()


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--board-source", required=True, type=Path)
    args.add_argument("--cpp-source", required=True, type=Path)
    where = args.add_mutually_exclusive_group(required=True)
    where.add_argument("--out-dir", type=Path)
    where.add_argument("--check", action="store_true")
    cfg = args.parse_args()
    try:
        b_in, d_in = cfg.board_source.read_bytes(), cfg.cpp_source.read_bytes()
        b_out, b_edits = board(b_in)
        d_out, d_edits = driver(d_in)
        if cfg.out_dir is not None:
            cfg.out_dir.mkdir(parents=False, exist_ok=False)
            for n, data in ((BOARD, b_out), (DRIVER, d_out)):
                with (cfg.out_dir / n).open("xb") as file:
                    file.write(data)
    except (ValueError, OSError) as exc:
        args.exit(1, f"P145 mounted fixture: {exc}\n")
    print(json.dumps({
        "format_version": 1, "inverse_verified": True,
        "sources": {"board": metadata(b_in), "driver": metadata(d_in)},
        "artifacts": {
            BOARD: dict(metadata(b_out), edits=b_edits),
            DRIVER: dict(metadata(d_out), edits=d_edits),
        },
    }, sort_keys=True))


if __name__ == "__main__":
    main()

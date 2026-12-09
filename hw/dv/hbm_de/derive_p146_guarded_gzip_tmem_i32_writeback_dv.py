#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Derive the P146 mounted fixture from the exact successful P145 fixture."""

import argparse
import hashlib
import json
from pathlib import Path

IN_BOARD = "78643e910e3bfd226bd3e27a07731d880ff1049caa3cccda6b4f2c35acc8f743"
IN_CPP = "2a446000552d0966e22b68384d5576a144f1dcbe69e93f9f7d10c66ac66a0a12"
BOARD = "tb_guarded_gzip_tmem_i32_writeback_top.sv"
CPP = "tb_guarded_gzip_tmem_i32_writeback.cpp"


def pin(data):
    return dict(bytes=len(data), sha256=hashlib.sha256(data).hexdigest(),
                git_blob=hashlib.sha1(f"blob {len(data)}\0".encode("ascii") + data).hexdigest())


class Projection:
    def __init__(self, raw, sha):
        if pin(raw)["sha256"] != sha:
            raise ValueError("not the exact measured P145 source")
        self.before = raw
        self.t = raw.decode("ascii")
        self.edits = []

    def replace(self, old, new, count=1):
        if not old or not new or old == new or self.t.count(old) != count:
            raise ValueError(f"anchor changed or is ambiguous: {old[:99]!r}")
        self.t = self.t.replace(old, new)
        self.edits.append((new, old, count))

    def splice(self, start, end, new):
        if self.t.count(start) != 1 or self.t.count(end) != 1:
            raise ValueError(f"region changed: {start!r} to {end!r}")
        i = self.t.index(start)
        j = self.t.index(end, i + len(start))
        self.replace(self.t[i:j], new)

    def finish(self):
        inv = self.t
        for new, old, count in reversed(self.edits):
            if inv.count(new) != count:
                raise ValueError("ambiguous reverse edit")
            inv = inv.replace(new, old)
        if inv.encode("ascii") != self.before:
            raise ValueError("inverse did not recover the exact source")
        return self.t.encode("ascii"), len(self.edits)


NEW_PINS = """    input  wire         tile_terminal_allow,
    output wire         result_valid,
    input  wire         result_ready,
    output wire [7:0]   result_tag,
    output wire [1:0]   result_status,
    output wire         result_tile_paid,
    output wire [1:0]   result_tile_status,
    output wire [4:0]   result_tile_flags,
    output wire         result_tmem_paid,
    output wire [2:0]   result_tmem_status,
    output wire [7:0]   result_write_mask,
    output wire         result_access,
    input  wire         result_ld_valid,
    output wire         result_ld_ready,
    input  wire [7:0]   result_ld_tag,
    output wire         result_ld_rsp_valid,
    input  wire         result_ld_rsp_ready,
    output wire [7:0]   result_ld_rsp_tag,
    output wire [2:0]   result_ld_rsp_status,
    output wire [63:0]  result_ld_rsp_data [8],
    output wire [7:0]   result_ld_rsp_lane_mask,
    output wire         result_ld_rsp_last,
    output wire         result_ld_rsp_ecc_ce,
    output wire         result_ld_rsp_ecc_ue,

    output wire [1:0]   route_store_phase,
    output wire         route_st_inflight,
    output wire         route_st_owner,
    output wire         route_ld_inflight,
    output wire         route_ld_owner,
    output wire [1:0]   route_ld_taken,
    output wire [1:0]   owner_st_valid,
    output wire [1:0]   owner_st_ready,
    output wire [1:0]   owner_ack_valid,
    output wire [1:0]   owner_ack_ready,
    output wire [31:0]  routed_commit_valid [2],
    output wire [1:0]   owner_ld_valid,
    output wire [1:0]   owner_ld_ready,
    output wire [1:0]   owner_ld_rsp_valid,
    output wire [1:0]   owner_ld_rsp_ready,
    output wire [7:0]   stock_load_tag,
    output wire [6:0]   stock_load_row,
    output wire [8:0]   stock_load_col,
    output wire         stock_load_rsp_valid,
    output wire         stock_load_rsp_ready,

    output wire         wb_begin_pay,
    output wire         wb_tile_pay,
    output wire         wb_store_pay,
    output wire         wb_ack_pay,
    output wire         wb_result_pay,
    output wire [31:0]  wb_commit_valid,
    output wire [7:0]   wb_commit_take,
    output wire [7:0]   wb_commit_mask,
    output wire         wb_ack_paid,
"""

RESULT_WIRES = """    wire VX_tcu_v2_pkg::tcu_v2_fp_flags_t native_result_tile_flags;
    wire VX_tmem_pkg::tmem_status_e native_result_tmem_status, native_result_ld_status;
    wire [7:0][63:0] native_result_load_data;
    assign result_tile_flags = native_result_tile_flags;
    assign result_tmem_status = native_result_tmem_status;
    assign result_ld_rsp_status = native_result_ld_status;

    assign route_store_phase = u_dut.u_router.store_phase_q;
    assign route_st_inflight = u_dut.u_router.store_inflight_q;
    assign route_st_owner = u_dut.u_router.store_owner_q;
    assign route_ld_inflight = u_dut.u_router.ld_inflight_q;
    assign route_ld_owner = u_dut.u_router.ld_owner_q;
    assign route_ld_taken = u_dut.u_router.ld_taken_q;
    assign owner_st_valid = u_dut.owner_st_valid;
    assign owner_st_ready = u_dut.owner_st_ready;
    assign owner_ack_valid = u_dut.owner_st_ack_valid;
    assign owner_ack_ready = u_dut.owner_st_ack_ready;
    assign routed_commit_valid[0] = u_dut.owner_commit[0].valid;
    assign routed_commit_valid[1] = u_dut.owner_commit[1].valid;
    assign owner_ld_valid = u_dut.owner_ld_valid;
    assign owner_ld_ready = u_dut.owner_ld_ready;
    assign owner_ld_rsp_valid = u_dut.owner_ld_rsp_valid;
    assign owner_ld_rsp_ready = u_dut.owner_ld_rsp_ready;
    assign stock_load_tag = u_dut.stock_ld.tag;
    assign stock_load_row = u_dut.stock_ld.row;
    assign stock_load_col = u_dut.stock_ld.col;
    assign stock_load_rsp_valid = u_dut.stock_ld_rsp_valid;
    assign stock_load_rsp_ready = u_dut.stock_ld_rsp_ready;
    assign wb_begin_pay = u_dut.u_writeback.begin_take;
    assign wb_tile_pay = u_dut.u_writeback.tile_pay;
    assign wb_store_pay = u_dut.u_writeback.store_take;
    assign wb_ack_pay = u_dut.u_writeback.ack_take;
    assign wb_result_pay = u_dut.u_writeback.result_take;
    assign wb_commit_valid = u_dut.u_writeback.full_write_commit_valid;
    assign wb_commit_take = u_dut.u_writeback.write_take;
    assign wb_commit_mask = u_dut.u_writeback.write_mask_q;
    assign wb_ack_paid = u_dut.u_writeback.ack_paid_q;
"""
RESULT_PORTMAP = """        .ld_terminal_allow, .array_terminal_allow, .tile_terminal_allow,
        .result_valid, .result_ready, .result_tag, .result_status,
        .result_tile_paid, .result_tile_status, .result_tile_flags(native_result_tile_flags),
        .result_tmem_paid, .result_tmem_status(native_result_tmem_status), .result_write_mask, .result_access,
        .result_ld_valid, .result_ld_ready, .result_ld_tag, .result_ld_rsp_valid, .result_ld_rsp_ready,
        .result_ld_rsp_tag, .result_ld_rsp_status(native_result_ld_status), .result_ld_rsp_data(native_result_load_data),
        .result_ld_rsp_lane_mask, .result_ld_rsp_last, .result_ld_rsp_ecc_ce, .result_ld_rsp_ecc_ue,
"""


def board(data):
    d = Projection(data, IN_BOARD)
    d.replace("tb_guarded_gzip_tmem_i8_tile_top", "tb_guarded_gzip_tmem_i32_writeback_top")
    d.replace("VX_dxa_v2_guarded_gzip_tmem_i8_tile_top", "VX_dxa_v2_guarded_gzip_tmem_i32_writeback_top")
    d.replace("    input  wire         tile_rsp_ready,", "    output wire         tile_rsp_ready,")
    d.splice("    output wire [71:0]  bank2_ram_read_codeword,\n",
             "    output wire [1:0]   guard_protocol_fault,", NEW_PINS + "\n")
    for old, new in (
        ("u_dut.u_import.u_tmem.", "u_dut.u_tmem."),
        ("u_dut.u_import.u_record.", "u_dut.u_record."),
        ("u_dut.u_import.u_import.", "u_dut.u_import."),
    ):
        d.replace(old, new, d.t.count(old))
    d.splice("    wire [3:0][3:0][31:0] tile_native_data;", "    assign owner_compute_take", RESULT_WIRES + """
    assign ld_valid = u_dut.owner_ld_valid[0];
    assign ld_ready = u_dut.owner_ld_ready[0];
    assign ld_tag = u_dut.owner_ld[0].tag;
    assign ld_row = u_dut.owner_ld[0].row;
    assign ld_col = u_dut.owner_ld[0].col;
    assign ld_rsp_valid = u_dut.owner_ld_rsp_valid[0];
    assign ld_rsp_ready = u_dut.owner_ld_rsp_ready[0];
    assign ld_rsp_tag = u_dut.owner_ld_rsp[0].tag;
    assign ld_native_status = u_dut.owner_ld_rsp[0].status;
    assign ld_data = u_dut.owner_ld_rsp[0].data;
    assign ld_rsp_lane_mask = u_dut.owner_ld_rsp[0].lane_mask;
    assign ld_rsp_last = u_dut.owner_ld_rsp[0].last;
    assign ld_rsp_ecc_ce = u_dut.owner_ld_rsp[0].ecc_ce;
    assign ld_rsp_ecc_ue = u_dut.owner_ld_rsp[0].ecc_ue;
    assign tile_rsp_valid = u_dut.tile_rsp_valid;
    assign tile_rsp_ready = u_dut.tile_rsp_ready;
    assign tile_rsp_tag = u_dut.tile_rsp_tag;
    assign tile_rsp_status = u_dut.tile_rsp_status;
    assign tile_rsp_flags = u_dut.tile_rsp_flags;
    assign tile_rsp_ld_paid = u_dut.tile_rsp_ld_paid;
    assign tile_rsp_ld_status = u_dut.tile_rsp_ld_status;
    assign tile_rsp_ld_ecc_ce = u_dut.tile_rsp_ld_ecc_ce;
    assign tile_rsp_ld_ecc_ue = u_dut.tile_rsp_ld_ecc_ue;
""")
    d.splice("    assign bank2_ram_read_codeword =", "    for (genvar m = 0;", "    // Phase-local stock array observations.\n")
    d.replace("assign tile_rsp_data[m][n] = tile_native_data[m][n];",
              "assign tile_rsp_data[m][n] = u_dut.tile_rsp_data[m][n];")
    d.splice("        .ld_terminal_allow, .array_terminal_allow,\n", "        .guard_req_valid,", RESULT_PORTMAP)
    d.replace("    output wire [71:0]  raw_adjacent_row [8],", """    output wire [71:0]  raw_result_row [8],
    output wire [71:0]  raw_adjacent_row [8],
    output wire [71:0]  raw_result_neighbor_bank,""")
    d.replace("""            assign raw_adjacent_row[b] = u_dut.u_tmem.u_bank_array.g_tmem_banks[b].u_sram_bank.u_sram_port_a.ram[32];""",
              """            assign raw_result_row[b] = u_dut.u_tmem.u_bank_array.g_tmem_banks[b].u_sram_bank.u_sram_port_a.ram[32];
            assign raw_adjacent_row[b] = u_dut.u_tmem.u_bank_array.g_tmem_banks[b].u_sram_bank.u_sram_port_a.ram[40];
            assign result_ld_rsp_data[b] = native_result_load_data[b];""")
    d.replace("""    assign raw_neighbor_bank = u_dut.u_tmem.u_bank_array.g_tmem_banks[8].u_sram_bank.u_sram_port_a.ram[24];""",
              """    assign raw_neighbor_bank = u_dut.u_tmem.u_bank_array.g_tmem_banks[8].u_sram_bank.u_sram_port_a.ram[24];
    assign raw_result_neighbor_bank = u_dut.u_tmem.u_bank_array.g_tmem_banks[8].u_sram_bank.u_sram_port_a.ram[32];""")
    return d.finish()

STORE_LEDGER = """struct StoreLedger {
    unsigned take = never, ack = never, first_bank = never, last_bank = never;
    unsigned mask = 0, booked = 0, writes = 0;
};

class Sim {"""
WRITEBACK_FIELDS = """    std::array<StoreLedger, 2> stores{};
    std::array<Quad, lane_count> result_words{};
    std::array<TmemCode, lane_count> result_codes{};
    unsigned public_offer_at = never, public_pay_at = never, public_held = 0;
    unsigned compute_take_at = never, ld_take_at = never, ld_pay_at = never;
    std::array<unsigned, 2> ld_read_mask{}, ld_return_mask{}, ld_bank_reads{}, ld_bank_returns{};
    unsigned ld_held = 0, uop_take_at = never, array_offer_at = never, array_pay_at = never, array_held = 0;
    unsigned tile_offer_at = never, tile_pay_at = never, tile_held = 0;
    unsigned result_offer_at = never, result_pay_at = never, result_held = 0;
    unsigned result_ld_take_at = never, result_ld_offer_at = never, result_ld_pay_at = never, result_ld_held = 0;
    unsigned denied_compute_samples = 0, second_compute_held = 0, denied_result_ld = 0, second_result_ld = 0;
    std::array<std::array<int, 4>, 4> golden_tile{};
    std::array<std::array<Word, 4>, 4> received_tile{};
    Word result_sentinel = 0;
    bool old_public_held = false, old_ld_held = false, old_array_held = false, old_tile_held = false;
    bool old_result_held = false, old_result_ld_held = false;

"""

NEW_SRAM = """    void raw_sram() {
        for (unsigned b = 0; b < lane_count; ++b) {
            need(unpack<9>(d.raw_target_row[b]) == (bit(stores[0].mask, b) ? lane_codes[b] : TmemCode{}),
                "same TMEM input row3 changed beyond its real preserved import writes");
            need(unpack<9>(d.raw_result_row[b]) == (bit(stores[1].mask, b) ? result_codes[b] : TmemCode{})
                && unpack<9>(d.raw_adjacent_row[b]) == TmemCode{},
                "same TMEM row4 codeword incorrect or untouched adjacent row5 changed");
        }
        need(unpack<9>(d.raw_neighbor_bank) == TmemCode{} && unpack<9>(d.raw_result_neighbor_bank) == TmemCode{},
            "real neighbor-bank raw SRAM changed");
    }

"""

NEW_GOLDEN = """    Quad read_word(unsigned bank) const { return lane_words[bank]; }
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
        constexpr std::array<std::array<int, 4>, 4> golden{{
            {{12300, -23252, -10932, 38764}}, {{17452, -3252, -23188, -5748}},
            {{-23988, 17260, 12172, -21076}}, {{-9364, -18804, 9388, 9420}},
        }};
        for (unsigned m = 0; m < 4; ++m) {
            for (unsigned n = 0; n < 4; ++n) {
                int sum = 0;
                for (unsigned k = 0; k < 8; ++k)
                    sum += sign_i8(raw_operand(m, k)) * sign_i8(raw_operand(4 + n, k));
                golden_tile[m][n] = sum;
                need(sum == golden[m][n], "independent signed stock matrix or operand ordering changed");
            }
            for (unsigned p = 0; p < 2; ++p)
                result_words[2*m+p] = Quad(Word(golden_tile[m][2*p])) | (Quad(Word(golden_tile[m][2*p+1])) << 32);
        }
        constexpr std::array<Byte, lane_count> expected_parity{{0x20, 0xab, 0xf3, 0xd1, 0xf7, 0x08, 0xed, 0x9a}};
        for (unsigned b = 0; b < lane_count; ++b) {
            result_codes[b] = local_hsiao(result_words[b]);
            need(result_codes[b][8] == expected_parity[b] && result_words[b] != lane_words[b],
                "independent result row parity changed or result mirroring could be vacuous");
        }
        need(result_words[5] == 0xffffadac00002f8cull && signed_tile_word(Word(result_words[5] >> 32)) == -21076,
            "exact neighboring signed result sentinel geometry changed");
    }

"""

NEW_STORE = """    void store_and_commit() {
        raw_sram(); // Raw protected words still precede this edge's real writes.
        const unsigned phase = before(result_pay_at) ? 2u : (!bad_crc() && before(public_pay_at)) ? 1u : 0u;
        const bool old_owned = before(stores[0].take) && !before(public_pay_at);
        const bool new_owned = before(stores[1].take) && !before(result_pay_at);
        need(d.route_store_phase == phase && !(old_owned && new_owned)
            && bool(d.route_st_inflight) == (old_owned || new_owned)
            && (!d.route_st_inflight || bool(d.route_st_owner) == new_owned),
            "shared store owner did not remain registered through true public retirement");
        need(d.import_commit_mask == stores[0].booked && bool(d.import_ack_paid) == before(stores[0].ack)
            && d.wb_commit_mask == stores[1].booked && bool(d.wb_ack_paid) == before(stores[1].ack),
            "registered writer proof differs from preceding accepted native observations");
        need((d.owner_st_valid & ~3u) == 0 && (d.owner_st_ready & ~3u) == 0,
            "invalid store mux owner mask width");
        const unsigned owner_req = d.owner_st_valid & d.owner_st_ready;
        need(bool(d.st_req_valid && d.st_req_ready) == (owner_req != 0)
            && (owner_req == 0 || (phase < 2 && owner_req == (1u << phase)))
            && bool(d.wb_store_pay) == (owner_req == 2),
            "physical descriptor acceptance not the single matching routed owner");
        if (bit(d.owner_st_valid, 1))
            need(before(tile_pay_at), "result writer offered store before actually consuming the held stock computed tile");
        if (d.st_req_valid) {
            need(!bad_crc() && phase < 2 && bit(d.owner_st_valid, phase) && stores[phase].take == never
                && (phase == 0 ? before(record_pay_at) : before(tile_pay_at))
                && d.st_req_tag == (phase == 0 ? tag() : compute_tag) && d.st_req_region_id == 1 && d.st_req_warp_id == 2
                && d.st_req_row_base == stock_row + phase && d.st_req_col_base == 0
                && d.st_req_num_rows == 1 && d.st_req_num_cols == lane_count
                && !d.st_req_col_major && !d.st_req_cell32_mode && d.st_req_last,
                "actual shared stock ST lost bounded tag/geometry or escaped its true producer");
            for (unsigned b = 0; b < lane_count; ++b)
                need(d.st_req_be[b] == 0xff && d.st_req_data[b] == (phase == 0 ? lane_words[b] : result_words[b]),
                    "actual complete store changed row-major payload or full word byte enables");
            if (d.st_req_ready) stores[phase].take = cycles;
        }

        const unsigned writer = d.route_st_owner ? 1u : 0u;
        const unsigned selected = d.route_st_inflight ? 1u << writer : 0u;
        const bool ack_take = d.st_ack_valid && d.st_ack_ready;
        need(d.owner_ack_valid == (d.st_ack_valid ? selected : 0u)
            && (d.owner_ack_valid & d.owner_ack_ready) == (ack_take ? selected : 0u)
            && bool(d.wb_ack_pay) == (ack_take && writer == 1),
            "genuine stock ACK crossed writer ownership or disappeared from its paid route");
        if (d.st_ack_valid) {
            auto& st = stores[writer];
            need(!bad_crc() && d.route_st_inflight && before(st.take) && st.ack == never
                && d.st_ack_tag == (writer == 0 ? tag() : compute_tag) && d.st_ack_warp_id == 2 && d.st_ack_status == 0,
                "stock ACK not owned by the earlier exact matching write");
            if (ack_take) st.ack = cycles;
        }

        const unsigned writes = d.tmem_sram_write;
        need(d.full_write_commit_valid == writes && (writes & ~bank_mask) == 0
            && (writes == 0 || (d.route_st_inflight && before(stores[writer].take)))
            && d.routed_commit_valid[0] == ((selected & 1) ? writes : 0)
            && d.routed_commit_valid[1] == ((selected & 2) ? writes : 0),
            "same physical SRAM write did not cross only its registered owner route or wrong bank");
        const unsigned expected_wb_view = d.routed_commit_valid[1] & ~(missing_result() ? hidden_bank : 0u);
        need(d.import_commit_valid == d.routed_commit_valid[0] && d.import_commit_take == d.import_commit_valid
            && d.wb_commit_valid == expected_wb_view && d.wb_commit_take == expected_wb_view,
            "original import receipt changed or result writer lost more than one selected DV observation");
        if (writes) {
            auto& st = stores[writer];
            need(!bad_crc() && (writes & st.mask) == 0, "an actual protected write repeated a bank");
            if (st.first_bank == never) st.first_bank = cycles;
            st.last_bank = cycles;
            for (unsigned b = 0; b < lane_count; ++b) {
                if (!bit(writes, b)) continue;
                need(d.full_write_commit_addr[b] == (stock_row + writer) * 8
                    && d.tmem_sram_write_addr[b] == (stock_row + writer) * 8
                    && d.full_write_commit_data[b] == (writer == 0 ? lane_words[b] : result_words[b])
                    && unpack<9>(d.tmem_sram_write_code[b]) == (writer == 0 ? lane_codes[b] : result_codes[b]),
                    "winning write pulse did not update the exact real protected word of its own row");
                ++st.writes;
            }
            st.mask |= writes;
        }
        for (unsigned b = 0; b < lane_count; ++b)
            if (!bit(writes, b))
                need(d.full_write_commit_addr[b] == 0 && d.full_write_commit_data[b] == 0,
                    "inactive actual final SRAM export did not suppress address/data");
        stores[0].booked |= d.import_commit_take;
        stores[1].booked |= d.wb_commit_take;
    }

"""

NEW_READ = """    void compute_flow() {
        const bool compute_take = d.compute_cmd_valid && d.compute_cmd_ready;
        const bool ld_take = d.ld_valid && d.ld_ready;
        const bool ld_pay = d.ld_rsp_valid && d.ld_rsp_ready;
        const bool remote_take = d.result_ld_valid && d.result_ld_ready;
        const bool remote_pay = d.result_ld_rsp_valid && d.result_ld_rsp_ready;
        const bool uop_take = d.uop_valid && d.uop_ready;
        const bool array_pay = d.array_out_valid && d.array_out_ready;
        const bool tile_pay = d.tile_rsp_valid && d.tile_rsp_ready;
        need(d.owner_compute_take == compute_take && d.wb_begin_pay == compute_take
            && d.owner_ld_take == ld_take && d.owner_ld_pay == ld_pay && d.owner_uop_take == uop_take
            && d.owner_array_pay == array_pay && d.owner_tile_pay == tile_pay && d.wb_tile_pay == tile_pay,
            "accepted independent compute/LD/array/private tile edges did not match their real producers and sinks");
        need(d.owner_ld_valid == (unsigned(d.ld_valid) | (unsigned(d.result_ld_valid) << 1))
            && d.owner_ld_ready == (unsigned(d.ld_ready) | (unsigned(d.result_ld_ready) << 1))
            && d.owner_ld_rsp_ready == (unsigned(d.ld_rsp_ready) | (unsigned(d.result_ld_rsp_ready) << 1)),
            "routed LD endpoints differ from their actual child or public pins");
        need(!(ld_take && remote_take) && (ld_take || remote_take) == bool(d.native_ld_valid && d.native_ld_ready),
            "stock descriptor accepted without exactly one legitimate routed read");
        need(!(ld_pay && remote_pay) && (ld_pay || remote_pay) == bool(d.stock_load_rsp_valid && d.stock_load_rsp_ready),
            "stock load response paid without exactly one legitimate routed read owner");
        const bool op_owed = before(ld_take_at) && !before(ld_pay_at);
        const bool result_owed = before(result_ld_take_at) && !before(result_ld_pay_at);
        need(d.route_ld_taken == (unsigned(before(ld_take_at)) | (unsigned(before(result_ld_take_at)) << 1))
            && bool(d.route_ld_inflight) == (op_owed || result_owed)
            && !(op_owed && result_owed) && (!d.route_ld_inflight || bool(d.route_ld_owner) == result_owed),
            "shared TMEM read route changed registered owner or invented a took bit");
        const unsigned who = d.route_ld_owner ? 1u : 0u;
        const unsigned routed_rsp = d.stock_load_rsp_valid ? (1u << who) : 0u;
        need((!d.stock_load_rsp_valid || d.route_ld_inflight) && d.owner_ld_rsp_valid == routed_rsp
            && d.owner_ld_rsp_valid == (unsigned(d.ld_rsp_valid) | (unsigned(d.result_ld_rsp_valid) << 1)),
            "the shared lower read result appeared on the wrong or an unowned route");

        if (!d.published) {
            need(!d.compute_cmd_ready && !d.ld_valid && !d.native_ld_valid && !d.ld_rsp_valid
                && !d.uop_valid && !d.array_out_valid && !d.tile_rsp_valid,
                "unpaid or CRC-failed import leaked the true operand or compute");
            if (d.compute_cmd_valid) ++denied_compute_samples;
        }
        if (before(tile_pay_at) && d.compute_cmd_valid) {
            need(d.compute_cmd_tag == denied_tag && !d.compute_cmd_ready && !d.ld_valid && !d.uop_valid,
                "a second compute rose from the retired one-shot record");
            ++second_compute_held;
        }
        if (compute_take) {
            need(!bad_crc() && before(public_pay_at) && d.published && compute_take_at == never
                && d.compute_cmd_tag == compute_tag, "compute accepted without distinct prior paid import or duplicate tag");
            compute_take_at = cycles;
        }

        if (!d.result_access) {
            need(!d.result_ld_ready && !d.result_ld_rsp_valid,
                "unpaid or failed writeback allowed an external read or response");
            if (d.result_ld_valid) ++denied_result_ld;
        }
        if (before(result_ld_pay_at) && d.result_ld_valid) {
            need(d.result_ld_tag == retry_read_tag && !d.result_ld_ready && !d.native_ld_valid,
                "a second external result read escaped one-shot checked access");
            ++second_result_ld;
        }
        if (d.ld_valid || d.native_ld_valid) {
            if (d.ld_valid)
                need(before(compute_take_at) && ld_take_at == never && d.published && d.native_ld_valid
                    && d.ld_col == 0 && d.ld_row == stock_row && d.ld_tag == compute_tag,
                    "true operand descriptor changed fixed row-3 allocation identity");
            if (d.native_ld_valid) {
                const bool result_head = d.stock_load_row == result_row;
                need(d.native_ld_region == 1 && d.native_ld_warp == 2 && d.native_ld_rows == 1
                    && d.native_ld_cols == lane_count && d.native_ld_elem_bytes == 3 && !d.native_ld_col_major
                    && d.stock_load_col == 0, "actual native TMEM descriptor changed allocation/geometry");
                if (result_head)
                    need(before(result_pay_at) && d.result_access && d.result_ld_valid && !d.ld_valid
                        && result_ld_take_at == never && d.stock_load_tag == read_tag_result && d.result_ld_tag == read_tag_result,
                        "actual row4 descriptor offered before checked output or not owned");
                else
                    need(d.stock_load_row == stock_row && d.stock_load_tag == compute_tag && d.ld_valid
                        && ld_take_at == never, "native TMEM loaded a foreign row or tag");
            }
            if (ld_take) ld_take_at = cycles;
            if (remote_take) result_ld_take_at = cycles;
        }

        const unsigned reads = d.tmem_sram_ld_read;
        const unsigned returns = d.tmem_sram_ld_return;
        if (reads || returns)
            need(d.route_ld_inflight && (who == 0 ? before(ld_take_at) : before(result_ld_take_at)),
                "real physical read or return lacked an earlier proper shared descriptor");
        need(((reads | returns) & ~bank_mask) == 0 && !(reads & ld_read_mask[who]) && !(returns & ld_return_mask[who])
            && (returns & ~ld_read_mask[who]) == 0, "native SRAM returned before actual read or repeated a physical bank");
        for (unsigned b = 0; b < lane_count; ++b) {
            if (bit(reads, b)) {
                need(d.tmem_sram_ld_addr[b] == (stock_row + who) * 8, "true physical read addressed wrong owner's row");
                ++ld_bank_reads[who];
            }
            if (bit(returns, b)) {
                need(!bit(d.tmem_sram_ld_ce | d.tmem_sram_ld_ue, b)
                    && d.tmem_sram_ld_data[b] == (who == 0 ? lane_words[b] : result_words[b]),
                    "actual protected word returned wrong owned payload or unearned ECC");
                ++ld_bank_returns[who];
            }
        }
        ld_read_mask[who] |= reads;
        ld_return_mask[who] |= returns;

        if (old_ld_held) need(d.ld_rsp_valid, "held authentic operand withdrew");
        if (d.ld_rsp_valid) {
            need(before(ld_take_at) && ld_pay_at == never && ld_return_mask[0] == bank_mask && ld_read_mask[0] == bank_mask
                && d.ld_rsp_tag == compute_tag && d.native_ld_rsp_warp == 2 && d.ld_rsp_status == 0
                && d.ld_rsp_lane_mask == bank_mask && d.ld_rsp_last && !d.ld_rsp_ecc_ce && !d.ld_rsp_ecc_ue,
                "authentic held operand not backed by eight real same-row reads");
            for (unsigned b = 0; b < lane_count; ++b)
                need(d.ld_rsp_data[b] == lane_words[b], "held authentic operand changed a word");
            need(bool(d.ld_rsp_ready) == bool(d.ld_terminal_allow), "actual operand terminal permit not honored");
            if (ld_pay) ld_pay_at = cycles;
            else ++ld_held;
        }
        old_ld_held = d.ld_rsp_valid && !d.ld_rsp_ready;
"""
NEW_TILE = """        if (old_tile_held) need(d.tile_rsp_valid, "genuinely held private computed tile withdrew");
        if (d.tile_rsp_valid) {
            need(before(array_pay_at) && tile_pay_at == never && d.tile_rsp_tag == compute_tag && d.tile_rsp_status == 0
                && d.tile_rsp_flags == 0 && d.tile_rsp_ld_paid && d.tile_rsp_ld_status == 0
                && !d.tile_rsp_ld_ecc_ce && !d.tile_rsp_ld_ecc_ue
                && bool(d.tile_rsp_ready) == bool(d.tile_terminal_allow),
                "private checked compute receipt lost paid stock evidence or terminal gating");
            if (tile_offer_at == never) tile_offer_at = cycles;
            for (unsigned m = 0; m < 4; ++m) {
                for (unsigned n = 0; n < 4; ++n) {
                    need(d.tile_rsp_data[m][n] == Word(golden_tile[m][n]), "held producer tile changed a cell before writeback");
                    if (tile_pay) received_tile[m][n] = d.tile_rsp_data[m][n];
                }
            }
            if (tile_pay) tile_pay_at = cycles;
            else ++tile_held;
        }
        old_tile_held = d.tile_rsp_valid && !d.tile_rsp_ready;

        if (old_result_ld_held) need(d.result_ld_rsp_valid, "held actual row4 result load withdrew");
        if (d.result_ld_rsp_valid) {
            need(before(result_ld_take_at) && result_ld_pay_at == never
                && ld_return_mask[1] == bank_mask && ld_read_mask[1] == bank_mask && d.native_ld_rsp_warp == 2
                && d.result_ld_rsp_tag == read_tag_result && d.result_ld_rsp_status == 0
                && d.result_ld_rsp_lane_mask == bank_mask && d.result_ld_rsp_last
                && !d.result_ld_rsp_ecc_ce && !d.result_ld_rsp_ecc_ue, "real row4 public LD escaped without its exact native terminal");
            if (result_ld_offer_at == never) result_ld_offer_at = cycles;
            for (unsigned b = 0; b < lane_count; ++b)
                need(d.result_ld_rsp_data[b] == result_words[b], "held separate result LD lost actual row-major word");
            if (remote_pay) {
                result_ld_pay_at = cycles;
                result_sentinel = Word(d.result_ld_rsp_data[5] >> 32);
            } else {
                ++result_ld_held;
            }
        }
        old_result_ld_held = d.result_ld_rsp_valid && !d.result_ld_rsp_ready;
    }

    void writeback_result() {
        const auto& wb = stores[1];
        const bool pay = d.result_valid && d.result_ready;
        need(bool(d.result_access) == before(result_pay_at) && d.wb_result_pay == pay,
            "row4 access must follow an earlier paid held result, not a raw protocol flag");
        if (old_result_held) need(d.result_valid, "held P146 checked writeback result withdrew");
        if (d.result_valid) {
            need(!bad_crc() && !missing_result() && before(tile_pay_at) && before(wb.ack) && before(wb.last_bank)
                && result_pay_at == never && wb.mask == bank_mask && wb.booked == bank_mask
                && d.result_tag == compute_tag && d.result_status == 0 && d.result_tile_paid && d.result_tile_status == 0
                && d.result_tile_flags == 0 && d.result_tmem_paid && d.result_tmem_status == 0 && d.result_write_mask == bank_mask,
                "writeback publication before exact private tile and separate paid ACK plus eight actual protected words");
            if (result_offer_at == never) result_offer_at = cycles;
            if (pay) {
                need(!d.result_ld_ready && !d.native_ld_valid, "same-edge paid result prematurely enabled actual result read");
                result_pay_at = cycles;
            } else {
                ++result_held;
            }
        }
        old_result_held = d.result_valid && !d.result_ready;
    }

"""

NEW_RUN = """        if (bad_crc()) {
            ticks(2 * hold);
            need(!d.published && !d.compute_cmd_ready && !d.native_ld_valid && !d.ld_rsp_valid && !d.uop_valid
                && !d.array_out_valid && !d.tile_rsp_valid && !d.result_valid && !d.result_access
                && !d.result_ld_ready && !d.result_ld_rsp_valid && compute_take_at == never
                && ld_take_at == never && ld_pay_at == never && uop_take_at == never && array_pay_at == never
                && tile_pay_at == never && result_ld_take_at == never && result_offer_at == never
                && stores[0].writes == 0 && stores[1].writes == 0 && ld_bank_reads[0] == 0 && ld_bank_reads[1] == 0,
                "readable full-frame bad CRC reached a store, actual computation or a result consumer");
        } else {
            until([&] { return compute_take_at != never; }, "distinct compute after paid import did not accept");
            d.compute_cmd_valid = 0;
            until([&] { return ld_held != 0; }, "actual TMEM read did not expose an owned held operand");
            ticks(hold);
            need(ld_held >= hold && ld_pay_at == never && uop_take_at == never && !d.uop_valid,
                "an unpaid authentic TMEM operand escaped toward the unchanged array");
            d.ld_terminal_allow = 1;
            until([&] { return ld_pay_at != never; }, "actual held row3 operand never paid");
            until([&] { return array_offer_at != never; }, "unchanged stock Wave14 array never offered its tile");
            ticks(hold);
            need(array_held >= hold && array_pay_at == never && tile_offer_at == never && !d.tile_rsp_valid
                && !bit(d.owner_st_valid, 1), "unpaid stock array output caused premature result capture/store");
            d.array_terminal_allow = 1;
            until([&] { return array_pay_at != never; }, "unchanged actual stock array output never paid");
            until([&] { return tile_offer_at != never; }, "private computed tile did not follow paid actual array");
            ticks(hold);
            need(tile_held >= hold && tile_pay_at == never && stores[1].take == never
                && !bit(d.owner_st_valid, 1) && !d.st_req_valid,
                "unpaid held typed private tile started the new writeback");
            d.tile_terminal_allow = 1;
            until([&] { return tile_pay_at != never; }, "actual paid private compute never reached writeback");
            d.tile_terminal_allow = 0;
            const auto& out = stores[1];
            until([&] { return out.ack != never && out.mask == bank_mask
                && out.booked == (missing_result() ? bank_mask & ~hidden_bank : bank_mask); },
                "actual exact accepted result ST, all row4 writes, distinct ACK and routed observation did not reconcile");
            need(stores[0].writes == lane_count && out.writes == lane_count
                && ld_bank_reads[0] == lane_count && ld_bank_returns[0] == lane_count,
                "original true import/operand or actual later result write accounting changed");
            if (missing_result()) {
                ticks(cut_hold);
                need(result_offer_at == never && result_pay_at == never && !d.result_access && !d.result_ld_ready
                    && !d.result_ld_rsp_valid && result_ld_take_at == never && ld_bank_reads[1] == 0
                    && out.mask == bank_mask && out.booked == (bank_mask & ~hidden_bank),
                    "omitted branch1 observation authorized result or hid a physical write");
            } else {
                until([&] { return result_offer_at != never; }, "fully verified real result store never exposed public receipt");
                ticks(hold);
                need(result_held >= hold && result_pay_at == never && !d.result_access && !d.result_ld_ready
                    && result_ld_take_at == never, "a held unpaid real writeback receipt authorized result access");
                d.result_ready = 1;
                until([&] { return result_pay_at != never; }, "actual held output receipt never paid");
                d.result_ready = 0;
                until([&] { return result_ld_take_at != never; }, "later held result LD did not accept on the real route");
                d.result_ld_valid = 0;
                until([&] { return result_ld_offer_at != never; }, "actual row4 load never produced typed data");
                ticks(hold);
                d.result_ld_rsp_ready = 1;
                until([&] { return result_ld_pay_at != never; }, "held authentic row4 load never paid");
                d.result_ld_rsp_ready = 0;
                need(result_ld_held >= hold && ld_bank_reads[1] == lane_count && ld_bank_returns[1] == lane_count
                    && signed_tile_word(result_sentinel) == -21076,
                    "real row4 held read/physical debt or its independent signed sentinel changed");
                d.compute_cmd_tag = denied_tag;
                d.compute_cmd_valid = 1;
                d.result_ld_tag = retry_read_tag;
                d.result_ld_valid = 1;
                ticks(hold);
                need(second_compute_held >= hold && second_result_ld >= hold,
                    "later independently held offers did not prove one-shot behavior");
            }
        }

"""
NEW_REPORT = """            << " import_store_at=" << report_cycle(stores[0].take) << " import_ack_at=" << report_cycle(stores[0].ack)
            << " import_first_bank_at=" << report_cycle(stores[0].first_bank)
            << " import_last_bank_at=" << report_cycle(stores[0].last_bank)
            << " import_writes=" << stores[0].writes << " import_raw_mask=" << stores[0].mask
            << " import_booked_mask=" << stores[0].booked << " import_offer_at=" << report_cycle(public_offer_at)
            << " import_pay_at=" << report_cycle(public_pay_at) << " import_held=" << public_held
            << " compute_blocked=" << denied_compute_samples << " compute_at=" << report_cycle(compute_take_at)
            << " operand_ld_take_at=" << report_cycle(ld_take_at) << " operand_ld_pay_at=" << report_cycle(ld_pay_at)
            << " operand_ld_held=" << ld_held << " operand_bank_reads=" << ld_bank_reads[0]
            << " operand_bank_returns=" << ld_bank_returns[0]
            << " uop_at=" << report_cycle(uop_take_at) << " array_offer_at=" << report_cycle(array_offer_at)
            << " array_pay_at=" << report_cycle(array_pay_at) << " array_held=" << array_held
            << " private_tile_offer_at=" << report_cycle(tile_offer_at)
            << " private_tile_pay_at=" << report_cycle(tile_pay_at) << " private_tile_held=" << tile_held
            << " wb_store_at=" << report_cycle(stores[1].take) << " wb_ack_at=" << report_cycle(stores[1].ack)
            << " wb_first_bank_at=" << report_cycle(stores[1].first_bank) << " wb_last_bank_at=" << report_cycle(stores[1].last_bank)
            << " wb_writes=" << stores[1].writes << " wb_raw_mask=" << stores[1].mask << " wb_booked_mask=" << stores[1].booked
            << " result_offer_at=" << report_cycle(result_offer_at) << " result_pay_at=" << report_cycle(result_pay_at)
            << " result_held=" << result_held << " result_ld_blocked=" << denied_result_ld
            << " result_ld_at=" << report_cycle(result_ld_take_at) << " result_ld_offer_at=" << report_cycle(result_ld_offer_at)
            << " result_ld_pay_at=" << report_cycle(result_ld_pay_at) << " result_ld_held=" << result_ld_held
            << " result_bank_reads=" << ld_bank_reads[1] << " result_bank_returns=" << ld_bank_returns[1]
            << " same_tmem_writes=" << (stores[0].writes + stores[1].writes)
            << " compute_retry_held=" << second_compute_held << " result_ld_retry_held=" << second_result_ld
            << " array_sentinel=" << signed_tile_word(received_tile[2][3])
            << " result_sentinel=" << signed_tile_word(result_sentinel)
            << " cut_hold=" << (missing_result() ? cut_hold : 0) << '\\n';
"""


def driver(data):
    d = Projection(data, IN_CPP)
    d.replace("Vtb_guarded_gzip_tmem_i8_tile_top", "Vtb_guarded_gzip_tmem_i32_writeback_top", 2)
    d.replace("""// One checked 64-byte stored gzip record feeding one exact signed 4x4x8 tile.
// Preserve the real guarded data/allocator/write ledger, then independently
// check actual native SRAM read, paid child terminals and unchanged arithmetic.
""", """// One guarded gzip import, unchanged signed 4x4x8 computation, then a separate
// verified result store and later readback on the same physical-model TMEM.
""")
    d.replace("constexpr unsigned stock_row = 3, adjacent_row = 4, lane_count = 8;",
              "constexpr unsigned stock_row = 3, result_row = 4, adjacent_row = 5, lane_count = 8;")
    d.replace("static_assert(stock_row * 8 == 24 && adjacent_row * 8 == 32);",
              "static_assert(stock_row * 8 == 24 && result_row * 8 == 32 && adjacent_row * 8 == 40);")
    d.replace("constexpr unsigned bank_mask = 0xff, compute_tag = 0x41, denied_tag = 0x42;",
              "constexpr unsigned bank_mask = 0xff, hidden_bank = 0x80, compute_tag = 0x41, denied_tag = 0x42,\n"
              "                   read_tag_result = 0x58, retry_read_tag = 0x59;")
    d.replace("constexpr unsigned hold = 8, cap = 2500;", "constexpr unsigned hold = 8, cut_hold = 40, cap = 2500;")
    d.replace("enum class Mode { Mounted, BadCrc, ReadBound };", "enum class Mode { Mounted, BadCrc, MissingResultCommit };")
    d.replace("class Sim {", STORE_LEDGER)
    d.splice("    unsigned store_take_at = never,", "    bool bad_crc()", WRITEBACK_FIELDS)
    d.replace("    bool read_bound() const { return mode == Mode::ReadBound; }",
              "    bool missing_result() const { return mode == Mode::MissingResultCommit; }")
    d.replace('+ ", bank_mask=" + std::to_string(committed) + ", observed=" + std::to_string(delivered) + ")");',
              '+ ", result_bank_mask=" + std::to_string(stores[1].mask) + ", observed=" + std::to_string(stores[1].booked) + ")");')
    d.splice("    Quad read_word(", "    void update_phy_response()", NEW_GOLDEN)
    d.splice("    void raw_sram() {", "    void allocation() {", NEW_SRAM)
    d.splice("    void store_and_commit() {", "    void public_result() {", NEW_STORE)
    d.replace("""                need(store_take_at == never && store_ack_at == never && committed == 0 && delivered == 0
                    && !d.st_req_valid, "real readable bad CRC reached TMEM or claimed commit");
            } else {
                need(before(store_ack_at) && before(last_commit_at) && committed == bank_mask
                    && delivered == bank_mask && physical_writes == lane_count,
""", """                need(stores[0].take == never && stores[0].ack == never && stores[0].mask == 0 && stores[0].booked == 0
                    && !d.st_req_valid, "real readable bad CRC reached TMEM or claimed commit");
            } else {
                need(before(stores[0].ack) && before(stores[0].last_bank) && stores[0].mask == bank_mask
                    && stores[0].booked == bank_mask && stores[0].writes == lane_count,
""")
    d.splice("    void compute_flow() {", "        if (d.uop_valid) {", NEW_READ)
    d.splice("        if (old_tile_held)", "    void tick() {", NEW_TILE)
    d.replace("            compute_flow();", "            compute_flow();\n            writeback_result();")
    d.replace("""        d.array_terminal_allow = 0;
        d.tile_rsp_ready = 0;
        d.phy_cmd_ready = 3;
""", """        d.array_terminal_allow = 0;
        d.tile_terminal_allow = 0;
        d.result_ready = 0;
        d.result_ld_valid = 0;
        d.result_ld_tag = read_tag_result;
        d.result_ld_rsp_ready = 0;
        d.phy_cmd_ready = 3;
""")
    d.replace("        d.compute_cmd_valid = 1; // Held until real authorized pay or end of CRC negative.",
              "        d.compute_cmd_valid = 1; // Held until real authorized pay or end of CRC negative.\n"
              "        d.result_ld_valid = 1;    // A genuine immutable early offer to the new outward gate.")
    d.splice("        if (bad_crc()) {\n            ticks(2 * hold);",
             "        // The deliberately denied consumer keeps", NEW_RUN)
    d.replace('        const char* suffix = bad_crc() ? "bad_crc" : read_bound() ? "read_bound" : "mounted";',
              '        const char* suffix = bad_crc() ? "bad_crc" : missing_result() ? "missing_result_commit" : "mounted";')
    d.replace('        std::cout << "PASS guarded_gzip_tmem_i8_tile_" << suffix',
              '        std::cout << "PASS guarded_gzip_tmem_i32_writeback_" << suffix')
    d.splice('            << " store_at="', "    }\n};\n} // namespace", NEW_REPORT)
    d.replace('        else if (argc == 2 && std::string(argv[1]) == "--read-bound") mode = Mode::ReadBound;',
              '        else if (argc == 2 && std::string(argv[1]) == "--missing-result-commit") mode = Mode::MissingResultCommit;')
    d.replace('usage: [--bad-crc|--read-bound]', 'usage: [--bad-crc|--missing-result-commit]')
    d.replace('        std::cerr << "FAIL guarded_gzip_tmem_i8_tile: "', '        std::cerr << "FAIL guarded_gzip_tmem_i32_writeback: "')
    return d.finish()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--board-source", type=Path, required=True)
    cli.add_argument("--cpp-source", type=Path, required=True)
    dest = cli.add_mutually_exclusive_group(required=True)
    dest.add_argument("--out-dir", type=Path)
    dest.add_argument("--check", action="store_true")
    opt = cli.parse_args()
    try:
        baseline_b, baseline_c = opt.board_source.read_bytes(), opt.cpp_source.read_bytes()
        b, bn = board(baseline_b)
        c, cn = driver(baseline_c)
        if opt.out_dir is not None:
            opt.out_dir.mkdir(parents=False, exist_ok=False)
            for n, data in ((BOARD, b), (CPP, c)):
                with (opt.out_dir / n).open("xb") as file:
                    file.write(data)
    except (OSError, ValueError) as exc:
        cli.exit(1, f"P146 mounted fixture: {exc}\n")
    print(json.dumps({"format_version": 1, "inverse_verified": True, "sources": {
          "board": pin(baseline_b), "driver": pin(baseline_c)}, "artifacts": {
          BOARD: dict(pin(b), edits=bn), CPP: dict(pin(c), edits=cn)}}, sort_keys=True))


if __name__ == "__main__":
    main()

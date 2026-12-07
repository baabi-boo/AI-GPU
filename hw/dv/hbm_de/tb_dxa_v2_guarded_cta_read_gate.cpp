// SPDX-License-Identifier: Apache-2.0
#include "Vtb_dxa_v2_guarded_cta_read_gate_top.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Byte = std::uint8_t;
using Word = std::uint32_t;
using Row = std::array<Byte, 32>;
using Beat = std::array<Byte, 64>;
using Code = std::array<Byte, 72>;
constexpr unsigned ctas = 3, rows = 128, selected = 5, unselected = 2;
constexpr unsigned gate_ok = 0, no_context = 1, bad_span = 2, cancelled = 3, already = 5;
constexpr unsigned max_cycles = 12000, max_wait = 2400, read_tag = 0xd0;
constexpr Word fixed_base = 0x23d, dynamic_base = 0x32d, tail_addr = 0x340, direct_base = 0x4c0;
constexpr std::array<Byte, 12> fixed_frame{0x33, 0xac, 0x3f, 0xc4, 0x89, 0x0b, 0x3f, 0x54, 0x8a, 0xdc, 0x02, 0x00};
constexpr std::array<Byte, 20> trailing_frame{0x0d, 0x83, 0x05, 0x09, 0x00, 0x00, 0x00, 0x80, 0xb6, 0xf9, 0x7f, 0x94,
                                              0x11, 0xb8, 0xbb, 0xbb, 0xbb, 0xbb, 0x60, 0xa7};
constexpr Row direct_payload{0x19,0xe3,0x5d,0x02,0xf2,0x8c,0x07,0xb1,0x6e,0x34,0xf8,0x60,0x9d,0x53,0x00,0xc7,
                             0xc3,0x3a,0x11,0x8f,0x5e,0x24,0x97,0x69,0x2d,0xc9,0x71,0x4a,0xb6,0x88,0x13,0xec};
// Byte-ordered independent SECDED media, including non-payload sentinels.
// Beats 8/9/12/13 use the previously libz-verified raw DEFLATE fixtures;
// beat 19 is a separate direct copy, not decoded from the DUT or from a media return.
constexpr std::array<unsigned, 5> media_beats{8, 9, 12, 13, 19};
constexpr std::array<const char*, 5> media_literals{
    "bf66a290cda854b0b8746eb381ef8a7692fcbaf79c3281ec08f4a071ff8d23a3ce2ad6e4"
    "2644fe4c4520cca8a9ed4cef5d6702ee8aed2255d86e3964806c91e3ddc9ff1bc60ceb1f",
    "289c71e10f9522b78101a02b99debb67835e933314aab0dd39e582583b05bb92ff1bc7c6"
    "0c8076447411fd990bc78867555633dfbb4f099150e62855b1ddf3c29941f70a7793ffb7",
    "b667a092c9ac5034307d6fb183eb8e721674b3f69e3085e80c702878fe8f21a7ca2e526c"
    "2f45fc4e4124c82c21e54deddf6346c3e082c700008000a06d7ebf28190277eeeeee2e30",
    "bfaa388af89d41251257ab299bdabf6307d69a3216a8b4d93d610a513a07b996fb1f434e"
    "058174467015f91d83ce8965575237db3fc7009052e42c51b5597bcb9843f50e73977b3f",
    "4c31bc4b803ce3c1d87ac6061f58e714406317ac2762a317c9e5b4e792394e922de284f6"
    "c58e6b594e2bc7a3ff0e867a486c09e581bbc09f4dfb126f8be7070b975cea304da9c543"
};

enum class Kind { direct, fixed, tail, preflight };
struct Case {
    const char* name;
    Kind kind;
    unsigned tag, dst, offset0, offset2;
    constexpr bool success() const { return kind == Kind::direct || kind == Kind::fixed; }
    constexpr bool compressed() const { return kind == Kind::fixed || kind == Kind::tail; }
    constexpr bool armed() const { return kind != Kind::preflight; }
    constexpr Word src() const {
        return kind == Kind::fixed ? fixed_base : kind == Kind::tail ? dynamic_base : direct_base;
    }
    constexpr unsigned input_bytes() const { return kind == Kind::fixed ? 12 : kind == Kind::tail ? 20 : 0; }
    constexpr unsigned reads() const { return kind == Kind::direct ? 8 : kind == Kind::fixed ? 4 : kind == Kind::tail ? 5 : 0; }
    constexpr unsigned outcome() const { return success() ? 0 : armed() ? 2 : 1; }
    constexpr unsigned status() const { return success() ? 0 : armed() ? 5 : 1; }
    constexpr unsigned codec() const { return kind == Kind::tail ? 2 : 0; }
    constexpr unsigned committed(unsigned q) const { return armed() && (selected & (1u << q)) ? 32 : 0; }
};
constexpr std::array<Case, 5> cases{{
    {"direct", Kind::direct, 0x35, 0x060, 24, 8},
    {"fixed", Kind::fixed, 0x5a, 0x160,  8, 24},
    {"late-tail", Kind::tail, 0xd3, 0x260,  0, 16},
    {"preflight", Kind::preflight, 0x6e, 0x360,  8, 16},
    {"direct-refill", Kind::direct, 0xa6, 0x460, 16, 0}
}};

struct Slice { Word addr; unsigned size; };
Slice slice(const Case& c, unsigned i) {
    constexpr std::array<Slice, 4> fixed{{{0x23d, 1}, {0x23e, 2}, {0x240, 8}, {0x248, 1}}};
    constexpr std::array<Slice, 5> tail{{{0x32d, 1}, {0x32e, 2}, {0x330, 8}, {0x338, 8}, {tail_addr, 1}}};
    if (c.kind == Kind::fixed) return fixed.at(i);
    if (c.kind == Kind::tail) return tail.at(i);
    if (c.kind == Kind::direct && i < 8) return {c.src() + 4*i, 4};
    throw std::runtime_error("nonexistent source slice");
}

Byte memory_byte(Word addr) {
    if (addr >= fixed_base && addr - fixed_base < fixed_frame.size()) return fixed_frame[addr - fixed_base];
    if (addr >= dynamic_base && addr - dynamic_base < trailing_frame.size()) return trailing_frame[addr - dynamic_base];
    if (addr >= direct_base && addr - direct_base < direct_payload.size()) return direct_payload[addr - direct_base];
    return static_cast<Byte>((addr * 113u) ^ (addr >> 4) ^ 0x47u);
}
Beat media_data(unsigned beat) {
    Beat bytes{};
    for (unsigned i = 0; i < bytes.size(); ++i) bytes[i] = memory_byte(beat * 64 + i);
    return bytes;
}
std::uint64_t expected_slice(Slice s) {
    std::uint64_t value = 0;
    for (unsigned i = 0; i < s.size; ++i) value |= std::uint64_t(memory_byte(s.addr + i)) << (8*i);
    return value;
}
Row expected_payload(Kind kind) {
    if (kind == Kind::direct) return direct_payload;
    if (kind == Kind::preflight) throw std::runtime_error("preflight must not have DMA payload");
    Row out{};
    if (kind == Kind::fixed) {
        constexpr std::array<Byte, 4> motif{0x31, 0x7f, 0xc2, 0x09};
        for (unsigned i = 0; i < 28; ++i) out[i] = motif[i % 4];
        out[28] = 0xe1; out[29] = 0x22; out[30] = 0x59; out[31] = 0xb4;
    } else {
        for (unsigned i = 0; i < 29; ++i) out[i] = (i & 1) ? 0xff : 0x41;
        out[29] = 0x41; out[30] = 0x41; out[31] = 0xff;
    }
    return out;
}
std::uint64_t expected_word(const Case& c, unsigned off) {
    const Row bytes = expected_payload(c.kind);
    std::uint64_t value = 0;
    for (unsigned i = 0; i < 8; ++i) value |= std::uint64_t(bytes.at(off + i)) << (8*i);
    return value;
}

unsigned nibble(char c) {
    if (c >= '0' && c <= '9') return unsigned(c - '0');
    if (c >= 'a' && c <= 'f') return unsigned(c - 'a') + 10;
    throw std::runtime_error("invalid literal codeword");
}

Code code_from_hex(const char* hex) {
    Code out{};
    for (unsigned i = 0; i < out.size(); ++i)
        out[i] = static_cast<Byte>((nibble(hex[2*i]) << 4) | nibble(hex[2*i+1]));
    if (hex[2*out.size()] != '\0')
        throw std::runtime_error("extra media code bytes");
    return out;
}

template <unsigned N, typename Wide>
std::array<Byte, N> unpack(const Wide& wide) {
    std::array<Byte, N> bytes{};
    for (unsigned b = 0; b < N; ++b)
        bytes[b] = static_cast<Byte>(wide[b / 4] >> (8*(b % 4)));
    return bytes;
}

template <unsigned N, typename Wide>
void pack(Wide& wide, const std::array<Byte, N>& bytes) {
    static_assert(N % 4 == 0);
    for (unsigned w = 0; w < N / 4; ++w) {
        wide[w] = 0;
        for (unsigned b = 0; b < 4; ++b)
            wide[w] |= Word(bytes[4*w + b]) << (8*b);
    }
}

struct PendingPhy {
    unsigned order, token, due, beat;
    bool tail;
};
struct OwnedRow {
    unsigned cta, row;
    Word strobe;
    Row bytes;
    bool landed = false;
};
struct StockResult {
    unsigned accepted, responded, tag = 0, mask = 0;
    Row bytes{};
};
struct GateOp {
    unsigned job, user, offset, status;
    bool requested = false, sent_lsu = false, paid_lsu = false, offered = false;
};
struct Progress {
    unsigned arm = 0, src_req = 0, src_rsp = 0, guard_req = 0, guard_rsp = 0, phy_req = 0, phy_rsp = 0;
    unsigned ingress = 0, writes = 0, commits = 0, done = 0, retire = 0, recipients = 0, agg = 0;
    std::array<unsigned, ctas> committed_bytes{};
};
struct Totals {
    unsigned launches = 0, arms = 0, done = 0, retire = 0, cta = 0, agg = 0, released = 0, auto_closed = 0;
    unsigned src = 0, source_bytes = 0, guard = 0, phy = 0, phy_returns = 0;
    unsigned ingress = 0, dma = 0, commits = 0, written = 0, seed = 0, raw_reads = 0;
    unsigned gate_req = 0, gate_rsp = 0, gate_lsu = 0, gate_lsu_rsp = 0;
    unsigned gate_hold = 0, early_cta2 = 0, cta_hold = 0, agg_hold = 0, release_hold = 0;
    unsigned tail_held = 0, tail_ack = 0, tail_raw_reads = 0, queued = 0;
    std::array<unsigned, 2> lane{};
    std::array<unsigned, 5> beats{};
    std::array<unsigned, 6> gate_status{};
};

class Bench {
public:
    Bench() {
        for (unsigned n = 0; n < media_literals.size(); ++n)
            backing[n] = code_from_hex(media_literals[n]);
        dut.clk = 0;
        dut.reset = 1;
        dut.cmd_valid = dut.cmd_tag = dut.cmd_source_base = dut.cmd_lmem_base = 0;
        dut.cmd_rank = 1;
        dut.cmd_elem_log2 = 2;
        dut.cmd_shape = dut.cmd_extent = 8;
        dut.cmd_origin = dut.cmd_oob_fill = 0;
        dut.cmd_strides[0] = 4;
        for (unsigned i = 1; i < 5; ++i) dut.cmd_strides[i] = 0;
        dut.cmd_cta_mask = selected;
        dut.cmd_expected_bytes = 32;
        dut.cmd_swizzle = dut.cmd_im2col = dut.cmd_batch = dut.cmd_step = dut.cmd_dilation = dut.cmd_pad = 0;
        dut.cmd_decompress = dut.cmd_codec = dut.cmd_input_bytes = 0;
        dut.inject_wrong_echo = dut.inject_rsp_op = dut.inject_rsp_tag = 0;
        dut.cta_ready = unselected;
        dut.agg_ready = 0;
        dut.gate_req_valid = dut.gate_rsp_ready = dut.gate_release_valid = dut.gate_release_tag = 0;
        for (unsigned q = 0; q < ctas; ++q)
            dut.gate_req_job_tag[q] = dut.gate_req_tag[q] = dut.gate_req_offset[q] = 0;
        dut.lsu_valid = dut.lsu_write = dut.lsu_row = dut.lsu_tag = dut.lsu_rsp_ready = 0;
        pack<32>(dut.lsu_wdata, Row{});
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned ch = 0; ch < 2; ++ch) {
            dut.phy_cpl_token[ch] = 0;
            pack<72>(dut.phy_cpl_rcode[ch], Code{});
        }
        for (unsigned n = 0; n < 4; ++n) {
            dut.clk = 0; dut.eval();
            dut.clk = 1; dut.eval();
        }
        dut.clk = 0;
        dut.reset = 0;
        dut.eval();
    }

    void run() {
        for (const auto& c : cases)
            for (unsigned q = 0; q < ctas; ++q)
                for (unsigned row = c.dst/32 - 1; row <= c.dst/32 + 1; ++row) {
                    auto& bytes = image[q][row];
                    for (unsigned b = 0; b < bytes.size(); ++b)
                        bytes[b] = static_cast<Byte>((57*q + 19*row + 13*b) ^ 0xa5);
                    raw_request(q, row, true, bytes);
                    ++total.seed;
                }
        offer(0);
        for (unsigned i = 0; i < cases.size(); ++i) {
            wait([&] { return active == &cases[i]; }, "next exact joined owner never launched");
            if (i + 1 < cases.size()) offer(i + 1);
            if (cases[i].success()) run_success(i == 0);
            else if (cases[i].kind == Kind::tail) run_tail();
            else run_preflight();
            verify(!active && no_gate_debt(), "job did not safely close before next joined launch");
        }
        for (const auto& c : cases)
            for (unsigned q = 0; q < ctas; ++q)
                for (unsigned row = c.dst/32 - 1; row <= c.dst/32 + 1; ++row)
                    raw_read(q, row);
        hold(5);
        verify_totals();
    }

    void report() const {
        std::cout << "PASS dxa_v2_guarded_cta_read_gate checks=" << checks << " cycles=" << cycles
                  << " launches=" << total.launches << " arms=" << total.arms << " done=" << total.done
                  << " retires=" << total.retire << " cta_events=" << total.cta << " aggregates=" << total.agg
                  << " releases=" << total.released << " auto_closed=" << total.auto_closed << " queued=" << total.queued
                  << " source_reads=" << total.src << " source_bytes=" << total.source_bytes
                  << " guard_reads=" << total.guard << " phy_reads=" << total.phy << " phy_returns=" << total.phy_returns
                  << " lane0=" << total.lane[0] << " lane1=" << total.lane[1]
                  << " ingress=" << total.ingress << " dma=" << total.dma << " commits=" << total.commits
                  << " written_lanes=" << total.written << " seeds=" << total.seed << " raw_reads=" << total.raw_reads
                  << " gate_requests=" << total.gate_req << " gate_responses=" << total.gate_rsp
                  << " lsu_reads=" << total.gate_lsu << " lsu_returns=" << total.gate_lsu_rsp
                  << " ok=" << total.gate_status[0] << " wrong_context=" << total.gate_status[1]
                  << " bad_span=" << total.gate_status[2] << " cancelled=" << total.gate_status[3]
                  << " protocol=" << total.gate_status[4] << " already=" << total.gate_status[5]
                  << " cta2_before_sibling=" << total.early_cta2 << " gate_hold=" << total.gate_hold
                  << " cta_hold=" << total.cta_hold << " agg_hold=" << total.agg_hold << " release_hold=" << total.release_hold
                  << " tail_hold=" << total.tail_held << " tail_ack=" << total.tail_ack << " tail_raw_reads=" << total.tail_raw_reads << '\n';
    }

private:
    Vtb_dxa_v2_guarded_cta_read_gate_top dut;
    std::array<Code, media_literals.size()> backing{};
    std::array<std::array<Row, rows>, ctas> image{};
    std::array<std::optional<PendingPhy>, 2> pending{};
    std::array<std::optional<GateOp>, ctas> gate{};
    std::optional<OwnedRow> row_op;
    const Case* active = nullptr;
    const Case* queued = nullptr;
    Progress p{};
    Totals total{};
    unsigned checks = 0, cycles = 0, raw_tag = 0;

    void verify(bool good, const char* why) {
        ++checks;
        if (!good)
            throw std::runtime_error(std::string(active ? active->name : "idle") + ": " + why +
                " at cycle " + std::to_string(cycles) + ", source/PHY/commit " +
                std::to_string(p.src_rsp) + "/" + std::to_string(p.phy_rsp) + "/" + std::to_string(p.commits));
    }
    template <typename Ready>
    void wait(Ready ready, const char* why) {
        for (unsigned n = 0; n < max_wait && !ready(); ++n) tick();
        verify(ready(), why);
    }
    void hold(unsigned n) { while (n--) tick(); }
    bool no_gate_debt() const { return !gate[0] && !gate[1] && !gate[2]; }

    void offer(unsigned i) {
        verify(!queued && !dut.cmd_valid, "host changed a queued owner");
        queued = &cases.at(i);
        dut.cmd_tag = queued->tag;
        dut.cmd_source_base = queued->src();
        dut.cmd_lmem_base = queued->dst;
        dut.cmd_extent = queued->armed() ? 8u : 0u;
        dut.cmd_decompress = queued->compressed();
        dut.cmd_codec = queued->compressed() ? 2 : 0;
        dut.cmd_input_bytes = queued->input_bytes();
        dut.cmd_valid = 1;
    }

    void gate_offer(unsigned q, unsigned job, unsigned offset, unsigned status) {
        const unsigned bit = 1u << q;
        verify(active && !gate[q] && !(dut.gate_req_valid & bit), "read offer replaced existing CTA-local debt");
        // Reuse user-tag values across different owners; the command/job tag
        // and mapped CTA (not a globally unique LSU tag) carry ownership.
        const unsigned user = 0x80 + 2*q + unsigned(status == already);
        gate[q] = GateOp{job, user, offset, status};
        dut.gate_req_job_tag[q] = job;
        dut.gate_req_tag[q] = user;
        dut.gate_req_offset[q] = offset;
        dut.gate_req_valid |= bit;
    }
    void gate_offer_pair(unsigned status) {
        gate_offer(0, active->tag, active->offset0, status);
        gate_offer(2, active->tag, active->offset2, status);
        wait([&] { return gate[0]->requested && gate[2]->requested; }, "selected early read requests not both accepted");
    }
    void hold_gate(unsigned mask, unsigned clocks) {
        wait([&] { return (dut.gate_rsp_valid & mask) == mask; }, "expected CTA read result not offered");
        for (unsigned n = 0; n < clocks; ++n) {
            tick();
            verify((dut.gate_rsp_valid & mask) == mask, "a held CTA read result withdrew before a consumer took it");
        }
    }
    void take_gate(unsigned mask) {
        dut.gate_rsp_ready = mask;
        tick();
        dut.gate_rsp_ready = 0;
        for (unsigned q = 0; q < ctas; ++q)
            if (mask & (1u << q))
                verify(!gate[q], "held result did not transfer exactly to the selected consumer");
    }
    void reject(unsigned q, unsigned job, unsigned offset, unsigned status) {
        const unsigned bit = 1u << q;
        gate_offer(q, job, offset, status);
        hold_gate(bit, 3);
        take_gate(bit);
    }
    void accept_cta(unsigned bit) {
        dut.cta_ready = unselected | bit;
        tick();
        dut.cta_ready = unselected;
        verify((p.recipients & bit) == bit, "host did not take the real typed CTA mailbox");
    }
    void accept_aggregate() {
        dut.agg_ready = 1;
        tick();
        dut.agg_ready = 0;
        verify(p.agg == 1, "host did not take the exact matching typed aggregate");
    }
    void run_success(bool exercise_rejections) {
        if (exercise_rejections) {
            reject(0, active->tag ^ 0x10, active->offset0, no_context);
            reject(1, active->tag, 0, no_context);
            reject(0, active->tag, 32, bad_span); // first byte outside 32 committed bytes
        }
        gate_offer_pair(gate_ok);
        verify(!p.done && !p.recipients && !dut.gate_lsu_valid,
               "early legal read offer was not staged before genuine selected completion");
        wait([&] { return dut.cta_valid == selected; }, "successful real typed sparse CTA events missing");
        hold(4);
        verify(!dut.gate_lsu_valid && !dut.gate_rsp_valid && !dut.agg_valid,
               "a held unaccepted successful CTA event authorized local reads");

        accept_cta(4); // CTA2 accepts; CTA0 deliberately still holds its original exact event.
        hold_gate(4, 5);
        verify(p.recipients == 4 && dut.cta_valid == 1 && !dut.agg_valid && !(dut.gate_rsp_valid & 1),
               "one selected CTA read depended on the sibling or leaked to the unready owner");
        take_gate(4);
        if (exercise_rejections)
            reject(2, active->tag, active->offset2, already);

        accept_cta(1);
        hold_gate(1, 3);
        wait([&] { return bool(dut.agg_valid); }, "success aggregate did not follow both CTA transfers");
        hold(4);
        accept_aggregate();

        // The service retired its aggregate, but the joined owner must still
        // protect the live stock response until consumption AND real release.
        dut.gate_release_valid = 1;
        hold_gate(1, 5);
        verify(!dut.gate_release_ready && !dut.cmd_ready, "release/refill crossed a live actual stock read response");
        take_gate(1);
        wait([&] { return bool(dut.gate_release_ready); }, "successful lease never permitted its exact release");
        verify(!dut.cmd_ready, "joined owner refilled on a same-edge release");
        tick();
        dut.gate_release_valid = 0;
    }
    void run_tail() {
        gate_offer_pair(cancelled);
        wait([&] { return p.commits == 16 && p.phy_req == 5; }, "real late tail/complete-LMEM prefix witness missing");
        verify(pending[1] && pending[1]->tail && !pending[1]->due && p.phy_rsp == 4 && p.src_rsp == 4 &&
               !p.done && !p.retire && !dut.cta_valid && !dut.agg_valid && !dut.gate_rsp_valid &&
               !dut.gate_lsu_valid, "late-tail fixture was not withheld after actual writes before typed result");
        raw_read(0, active->dst/32);
        raw_read(2, active->dst/32);
        total.tail_raw_reads += 2;
        hold(8);
        verify(pending[1] && pending[1]->tail && !pending[1]->due && !p.done && p.commits == 16 &&
               !dut.gate_rsp_valid, "independent stock readbacks or hold did not precede actual tail acknowledgment");
        pending[1]->due = cycles + 1;
        wait([&] { return dut.cta_valid == selected; }, "failed transfer did not retain selected physical-write prefix");
        hold(4);
        verify(!dut.gate_rsp_valid && !dut.gate_lsu_valid, "failed mailbox offer decided a read before actual typed take");
        accept_cta(4);
        hold_gate(4, 5);
        verify(dut.cta_valid == 1 && !dut.agg_valid && !(dut.gate_rsp_valid & 1),
               "typed failure was not independently observed for the accepted CTA only");
        take_gate(4);
        accept_cta(1);
        hold_gate(1, 4);
        wait([&] { return bool(dut.agg_valid); }, "full-prefix failure aggregate missing");
        accept_aggregate();
        hold_gate(1, 5);
        verify(!dut.cmd_ready, "aggregate failure lost a held local cancellation");
        take_gate(1);
    }
    void run_preflight() {
        gate_offer_pair(cancelled);
        wait([&] { return bool(dut.agg_valid); }, "no-arm preflight aggregate not offered");
        hold(7);
        verify(!p.arm && !p.recipients && !dut.cta_valid && !dut.gate_rsp_valid && !dut.gate_lsu_valid,
               "preflight cancellation authorized or resolved from aggregate VALID without acceptance");
        accept_aggregate();
        hold_gate(selected, 5);
        take_gate(4);
        hold_gate(1, 4);
        verify(!dut.cmd_ready, "next launch bypassed held preflight cancellation");
        take_gate(1);
    }

    void observe_gate(unsigned& request_fire, unsigned& result_fire) {
        request_fire = dut.gate_req_valid & dut.gate_req_ready;
        result_fire = dut.gate_rsp_valid & dut.gate_rsp_ready;
        for (unsigned q = 0; q < ctas; ++q) {
            const unsigned bit = 1u << q;
            const bool reply = dut.gate_rsp_valid & bit;
            const bool stock_reply = dut.gate_lsu_rsp_valid & bit;
            if (!gate[q]) {
                verify(!((dut.gate_req_valid | dut.gate_lsu_valid | dut.gate_lsu_rsp_valid | dut.gate_rsp_valid) & bit),
                       "unowned or unselected CTA offered an LSU request or response");
                continue;
            }
            auto& s = *gate[q];
            verify(active && bool(dut.gate_req_valid & bit) == !s.requested,
                   "CTA request did not retain exactly one true acceptance");
            if (!s.requested)
                verify(dut.gate_req_job_tag[q] == s.job && dut.gate_req_tag[q] == s.user &&
                       dut.gate_req_offset[q] == s.offset, "host request changed before actual acceptance");
            if (s.offered)
                verify(reply, "held CTA read result lost VALID before its true transfer");
            if (dut.gate_lsu_valid & bit) {
                verify(s.requested && s.status == gate_ok && active->success() && (p.recipients & bit),
                       "stock LSU request escaped before its accepted successful CTA event");
                verify(!s.sent_lsu && !s.paid_lsu && !(dut.gate_lsu_write & bit) &&
                       dut.gate_lsu_word[q] == (active->dst + s.offset)/8 &&
                       dut.gate_lsu_mask[q] == 1 && dut.gate_lsu_tag[q] == s.user,
                       "gate did not offer exactly one correctly addressed read on the real scalar stock LSU port");
                if (dut.gate_lsu_ready & bit) {
                    s.sent_lsu = true;
                    ++total.gate_lsu;
                }
            }
            if (stock_reply) {
                verify(s.requested && s.status == gate_ok && s.sent_lsu && !s.paid_lsu && reply &&
                       bool(dut.gate_lsu_rsp_ready & bit) == bool(dut.gate_rsp_ready & bit),
                       "stock LSU response was swallowed, fabricated or released ahead of the consumer");
            }
            if (reply) {
                verify(s.requested && dut.gate_rsp_job_tag[q] == s.job &&
                       dut.gate_rsp_tag[q] == s.user && dut.gate_rsp_status[q] == s.status,
                       "typed CTA gate result changed job, user identity or exact expected disposition");
                if (s.status == gate_ok) {
                    verify(s.sent_lsu && !s.paid_lsu && stock_reply && (p.recipients & bit) &&
                           dut.gate_rsp_data[q] == expected_word(*active, s.offset),
                           "held successful gate data did not come from the real exact in-span stock word");
                } else {
                    verify(!s.sent_lsu && !stock_reply && dut.gate_rsp_data[q] == 0,
                           "rejected/cancelled read exposed bytes or touched stock LSU");
                    if (s.status == cancelled)
                        verify(active->kind == Kind::preflight ? p.agg == 1 :
                               active->kind == Kind::tail && (p.recipients & bit),
                               "cancelled read retired ahead of actual typed failure for the matching CTA/job");
                }
                if (result_fire & bit) {
                    ++total.gate_rsp;
                    ++total.gate_status[s.status];
                    if (s.status == gate_ok) {
                        verify(dut.gate_lsu_rsp_ready & bit, "successful consumer transfer did not retire actual stock LSU");
                        s.paid_lsu = true;
                        ++total.gate_lsu_rsp;
                        if (q == 2) {
                            verify(p.recipients == 4 && dut.cta_valid == 1 && !dut.agg_valid,
                                   "CTA2 actual result did not precede held CTA0/aggregate");
                            ++total.early_cta2;
                        }
                    }
                } else {
                    s.offered = true;
                    ++total.gate_hold;
                }
            }
            if (request_fire & bit) {
                verify(!s.requested && !reply && !stock_reply, "new gate request bypassed retained ownership");
                s.requested = true;
                ++total.gate_req;
            }
        }
    }

    OwnedRow expected_row(unsigned ordinal) const {
        const unsigned elem = ordinal / 2;
        const unsigned addr = active->dst + 4*elem;
        const unsigned off = addr % 32;
        const auto bytes = expected_payload(active->kind);
        OwnedRow row{(ordinal % 2) * 2, addr / 32, Word{0xf} << off, {}, false};
        for (unsigned i = 0; i < 4; ++i) row.bytes[off + i] = bytes[elem*4 + i];
        return row;
    }
    void observe_deliveries() {
        const unsigned visible = dut.cta_valid;
        if (visible) {
            verify(active && active->armed() && p.retire == 1 && !p.agg && visible == (selected & ~p.recipients),
                   "CTA mailbox offer preceded true receiver retirement or repeated a recipient");
            for (unsigned q = 0; q < ctas; ++q) {
                const unsigned bit = 1u << q;
                if (!(visible & bit)) continue;
                verify(dut.cta_tag[q] == active->tag && dut.cta_outcome[q] == active->outcome() &&
                       dut.cta_bytes[q] == active->committed(q), "held physical CTA identity/outcome/commit count differs");
                if (dut.cta_ready & bit) {
                    p.recipients |= bit;
                    ++total.cta;
                } else {
                    ++total.cta_hold;
                }
            }
        }
        if (!dut.agg_valid) return;
        verify(active && p.retire == 1 && !p.agg && !visible && p.recipients == (active->armed() ? selected : 0),
               "typed aggregate bypassed actual independent CTA transfer or invented a preflight event");
        verify(dut.agg_tag == active->tag && dut.agg_cta_mask == selected && dut.agg_notified_mask == p.recipients &&
               dut.agg_outcome == active->outcome() && dut.agg_status == active->status() &&
               dut.agg_codec_status == active->codec(),
               "true aggregate hid raw tail failure or changed typed diagnostic/owner");
        for (unsigned q = 0; q < ctas; ++q)
            verify(dut.agg_bytes[q] == active->committed(q), "typed aggregate invented or rolled back real bytes");
        if (dut.agg_ready) {
            ++p.agg;
            ++total.agg;
        } else {
            ++total.agg_hold;
        }
    }
    void observe_terminals() {
        verify(bool(dut.expect_fire) == bool(dut.expect_valid && dut.expect_ready) &&
               bool(dut.done_fire) == bool(dut.done_valid && dut.done_ready) &&
               bool(dut.retire_fire) == bool(dut.retire_valid && dut.retire_ready), "passive tap differs from real handshake");
        if (dut.retire_valid) {
            verify(active && p.done == 1 && !p.retire && dut.retire_tag == active->tag &&
                   dut.retire_cta_mask == selected && dut.retire_outcome == active->outcome() &&
                   dut.retire_status == active->status() && dut.retire_codec_status == active->codec(),
                   "typed completion receiver did not preserve the actual engine outcome");
            for (unsigned q = 0; q < ctas; ++q)
                verify(dut.retire_bytes[q] == active->committed(q), "receiver invented bytes");
            if (dut.retire_fire) {
                ++p.retire;
                ++total.retire;
            }
        }
        if (dut.done_valid) {
            verify(active && p.arm == unsigned(active->armed()) && !p.done && !row_op && !pending[0] && !pending[1] &&
                   p.src_req == active->reads() && p.src_rsp == active->reads() &&
                   p.guard_req == active->reads() && p.guard_rsp == active->reads() &&
                   p.phy_req == active->reads() && p.phy_rsp == active->reads() &&
                   p.ingress == 16*unsigned(active->armed()) && p.writes == p.ingress && p.commits == p.ingress,
                   "engine terminal escaped genuinely accepted native/stock debt");
            verify(dut.done_tag == active->tag && dut.done_cta_mask == selected &&
                   dut.done_status == active->status() && dut.done_codec_status == active->codec(),
                   "raw tail did not produce actual DE_ERROR/SIZE, or valid/preflight status changed");
            for (unsigned q = 0; q < ctas; ++q)
                verify(dut.done_bytes[q] == active->committed(q) && p.committed_bytes[q] == active->committed(q),
                       "debt paid for an uncommitted selected byte");
            if (dut.done_fire) {
                ++p.done;
                ++total.done;
            }
        }
        if (dut.expect_valid) {
            verify(active && active->armed() && !p.arm && dut.expect_tag == active->tag &&
                   dut.expect_cta_mask == selected && dut.expect_bytes == 32,
                   "actual expect did not reserve the exact sparse descriptor");
            if (dut.expect_fire) {
                ++p.arm;
                ++total.arms;
            }
        }
    }
    void observe_stock() {
        const unsigned fire = dut.bank_valid & dut.bank_ready;
        verify(fire == dut.bank_fire, "DMA accepted edge was not actual stock bank fire");
        for (unsigned q = 0; q < ctas; ++q)
            if (!(fire & (1u << q)))
                verify(!dut.bank_write_mask[q], "unselected or stalled stock bank enabled a write");

        if (dut.commit_valid) {
            verify(active && row_op && row_op->landed && !dut.commit_error && dut.commit_id == row_op->cta &&
                   !dut.ingress_valid && !dut.bank_valid, "CTA commit did not follow an earlier actual bank write");
            if (dut.commit_ready) {
                p.committed_bytes[row_op->cta] += 4;
                ++p.commits;
                ++total.commits;
                row_op.reset();
            }
        }
        if (dut.bank_valid) {
            verify(active && row_op && !row_op->landed, "unowned, duplicate or unselected stock DMA offer");
            auto& row = *row_op;
            const unsigned q = row.cta;
            verify(dut.bank_valid == (1u << q) && dut.bank_row[q] == row.row && dut.bank_strb[q] == row.strobe &&
                   unpack<32>(dut.bank_data[q]) == row.bytes, "real selected bank row, byte lanes or data differ");
            if (fire) {
                unsigned mask = 0;
                for (unsigned i = 0; i < row.bytes.size(); ++i)
                    if (row.strobe & (Word{1} << i)) {
                        image[q][row.row][i] = row.bytes[i];
                        mask |= 1u << (i / 8);
                        ++total.written;
                    }
                verify(mask && !(mask & (mask - 1)) && dut.bank_write_mask[q] == mask,
                       "actual bank write mask differs from independent packed data mask");
                row.landed = true;
                ++p.writes;
                ++total.dma;
            }
        }
        if (dut.ingress_valid) {
            verify(active && p.arm && p.src_rsp && !row_op && p.ingress < 16,
                   "outbound row offered before actual source or beyond complete payload");
            const auto row = expected_row(p.ingress);
            verify(dut.ingress_id == row.cta && dut.ingress_row == row.row && dut.ingress_strb == row.strobe &&
                   unpack<32>(dut.ingress_data) == row.bytes, "real copied/decoded data and row did not match the independent oracle");
            if (dut.ingress_ready) {
                row_op = row;
                ++p.ingress;
                ++total.ingress;
            }
        }
    }

    void observe_source() {
        verify(bool(dut.service_read_pending) == (p.guard_req != p.guard_rsp),
               "guard source debt did not track actual accepted read/return");
        if (dut.src_rsp_valid) {
            const unsigned i = p.src_rsp;
            verify(active && i < active->reads() && i < p.guard_rsp && i < p.src_req &&
                   !dut.src_rsp_error && !dut.src_rsp_corrected &&
                   dut.src_rsp_data == expected_slice(slice(*active, i)),
                   "real byte source alignment, endian payload or diagnostic differs");
            if (dut.src_rsp_ready) {
                total.source_bytes += slice(*active, i).size;
                ++p.src_rsp;
            }
        }
        if (dut.guard_rsp_valid) {
            const unsigned i = p.guard_rsp;
            verify(active && i < active->reads() && i < p.phy_rsp && i < p.guard_req &&
                   dut.guard_rsp_op == 0 && !dut.guard_rsp_write && dut.guard_rsp_tag == read_tag &&
                   !dut.guard_rsp_error && !dut.guard_rsp_corrected &&
                   unpack<64>(dut.guard_rsp_data) == media_data(slice(*active, i).addr >> 6),
                   "guard did not return actual decoded data from the provisioned physical beat");
            if (dut.guard_rsp_ready) ++p.guard_rsp;
        }
        if (dut.guard_req_valid) {
            const unsigned i = p.guard_req;
            verify(active && i < active->reads() && i < p.src_req && dut.guard_req_op == 0 &&
                   dut.guard_req_tag == read_tag && dut.guard_req_strobe == 0 &&
                   unpack<64>(dut.guard_req_data) == Beat{} &&
                   dut.guard_req_beat == (slice(*active, i).addr >> 6),
                   "guard offered a wrong-address, extra or write transaction");
            if (dut.guard_req_ready) {
                ++p.guard_req;
                ++total.guard;
            }
        }
        if (dut.src_valid) {
            const unsigned i = p.src_req;
            verify(active && p.arm && i < active->reads() && dut.src_addr == slice(*active, i).addr &&
                   (1u << dut.src_size) == slice(*active, i).size, "real source request outside exact descriptor/feeder slices");
            if (dut.src_ready) {
                ++p.src_req;
                ++total.src;
            }
        }
    }
    static unsigned media_index(unsigned beat) {
        for (unsigned i = 0; i < media_beats.size(); ++i)
            if (media_beats[i] == beat) return i;
        throw std::runtime_error("physical READ requested unprovisioned fixture beat");
    }
    void observe_phy() {
        for (unsigned ch = 0; ch < 2; ++ch) {
            const unsigned bit = 1u << ch;
            if (pending[ch] && pending[ch]->tail && (!pending[ch]->due || cycles < pending[ch]->due)) {
                verify(active && active->kind == Kind::tail && p.phy_rsp == 4 && p.guard_rsp == 4 && p.src_rsp == 4 &&
                       !dut.done_valid && !dut.retire_valid && !dut.cta_valid && !dut.agg_valid &&
                       !dut.gate_lsu_valid && !dut.gate_rsp_valid,
                       "real held tail permitted a premature completion, CTA gate or consume");
                total.tail_held += unsigned(p.commits == 16);
            }
            if (dut.phy_cpl_valid & dut.phy_cpl_ready & bit) {
                verify(active && pending[ch] && pending[ch]->order == p.phy_rsp &&
                       dut.phy_cpl_token[ch] == pending[ch]->token && !(dut.phy_cpl_error & bit),
                       "actual matched clean PHY acknowledgment not owed");
                if (pending[ch]->tail) {
                    verify(ch == 1 && pending[ch]->beat == 13 && p.commits == 16 && p.writes == 16 &&
                           total.tail_raw_reads == 2 && total.tail_held >= 8 && !dut.done_valid,
                           "true clean tail response did not follow sixteen real writes and readbacks");
                    ++total.tail_ack;
                }
                pending[ch].reset();
                ++p.phy_rsp;
                ++total.phy_returns;
            }
            if (!(dut.phy_cmd_valid & bit)) continue;
            verify(dut.phy_cmd_op[ch] != 3, "read-only input proof offered a physical WRITE");
            if (dut.phy_cmd_op[ch] != 2) continue;
            const unsigned i = p.phy_req;
            const Word beat = (((Word(dut.phy_cmd_row[ch]) * 8 + dut.phy_cmd_bank[ch]) * 64 +
                                dut.phy_cmd_col[ch]) * 2) + ch;
            verify(active && i < active->reads() && i < p.guard_req && beat == (slice(*active, i).addr >> 6),
                   "actual physical READ offer had wrong channel/beat or exceeded owned source debt");
            if (dut.phy_cmd_ready & bit) {
                verify(!pending[ch], "active matching native token overwritten");
                const bool tail = active->kind == Kind::tail && i == 4;
                pending[ch] = PendingPhy{i, dut.phy_cmd_token[ch], tail ? 0 : cycles + 3 + i % 3, beat, tail};
                ++p.phy_req;
                ++total.phy;
                ++total.beats[media_index(beat)];
                ++total.lane[ch];
            }
        }
    }
    void drive_phy() {
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned ch = 0; ch < 2; ++ch) {
            const unsigned bit = 1u << ch;
            if ((cycles + 2*ch) % 5 != 1) dut.phy_cmd_ready |= bit;
            if (pending[ch] && pending[ch]->due && pending[ch]->due <= cycles) {
                dut.phy_cpl_valid |= bit;
                dut.phy_cpl_token[ch] = pending[ch]->token;
                pack<72>(dut.phy_cpl_rcode[ch], backing[media_index(pending[ch]->beat)]);
            }
        }
    }

    StockResult tick() {
        verify(cycles < max_cycles, "fixed read-gate workload exceeded cycle cap");
        dut.clk = 0;
        drive_phy();
        dut.eval();
        verify(!dut.inject_wrong_echo_fire && !dut.service_read_poison &&
               !dut.service_guard_protocol_fault && !dut.receiver_protocol_fault && !dut.dispatch_protocol_fault &&
               !dut.guard_protocol_fault && !dut.phy_protocol_fault && !dut.refresh_overdue &&
               !dut.hbm_corrected_pulse && !dut.gate_protocol_fault,
               "real ordinary cases or typed rejects raised a protocol/media diagnostic");
        const bool launch = dut.cmd_valid && dut.cmd_ready;
        const bool release = dut.gate_release_valid && dut.gate_release_ready;
        verify(bool(dut.cmd_valid) == (queued != nullptr) && bool(dut.launch_fire) == launch &&
               bool(dut.engine_launch_fire) == launch, "joined admission did not match actual engine/service launch");
        if (queued)
            verify(dut.cmd_tag == queued->tag && dut.cmd_source_base == queued->src() && dut.cmd_lmem_base == queued->dst &&
                   dut.cmd_extent == (queued->armed() ? 8u : 0u) && dut.cmd_input_bytes == queued->input_bytes(),
                   "queued real descriptor moved under backpressure");
        if (active)
            verify(!dut.cmd_ready && !launch, "next job bypassed live stock-read ownership or true release");
        if (dut.gate_release_valid) {
            const bool eligible = active && active->success() && p.agg && no_gate_debt();
            verify(active && dut.gate_release_tag == active->tag && bool(dut.gate_release_ready) == eligible && !launch,
                   "release accepted before successful aggregate and drained gated LSU/receipt");
            if (!release) ++total.release_hold;
        }

        unsigned gate_req_fire = 0, gate_rsp_fire = 0;
        observe_gate(gate_req_fire, gate_rsp_fire);
        observe_deliveries();
        observe_terminals();
        observe_stock();
        observe_source();
        observe_phy();

        StockResult sample{unsigned(dut.lsu_valid & dut.lsu_ready), unsigned(dut.lsu_rsp_valid & dut.lsu_rsp_ready)};
        for (unsigned q = 0; q < ctas; ++q)
            if (sample.responded & (1u << q)) {
                verify(sample.responded == (1u << q), "ambiguous independent stock block1 response");
                sample.tag = dut.lsu_rsp_tag[q];
                sample.mask = dut.lsu_rsp_mask[q];
                sample.bytes = unpack<32>(dut.lsu_rsp_data[q]);
            }
        dut.clk = 1;
        dut.eval();
        ++cycles;
        dut.gate_req_valid &= ~gate_req_fire;
        for (unsigned q = 0; q < ctas; ++q)
            if (gate_rsp_fire & (1u << q)) gate[q].reset();
        const bool closes_failed = active && !active->success() && p.agg && no_gate_debt();
        if (release || closes_failed) {
            total.released += unsigned(release);
            total.auto_closed += unsigned(closes_failed);
            total.queued += unsigned(queued != nullptr);
            active = nullptr;
        }
        if (launch) {
            verify(!active && queued && no_gate_debt() && !row_op && !pending[0] && !pending[1],
                   "actual launch overlapped unresolved source/stock/consumer ownership");
            active = queued;
            queued = nullptr;
            p = {};
            dut.cmd_valid = 0;
            dut.gate_release_tag = active->tag;
            ++total.launches;
        }
        return sample;
    }

    unsigned raw_request(unsigned q, unsigned row, bool write, const Row& bytes) {
        const unsigned bit = 1u << q;
        const unsigned tag = raw_tag++ & 255u;
        dut.lsu_valid = bit;
        dut.lsu_write = write;
        dut.lsu_row = row;
        dut.lsu_tag = tag;
        pack<32>(dut.lsu_wdata, bytes);
        for (unsigned n = 0; n < 120; ++n)
            if (tick().accepted == bit) {
                dut.lsu_valid = 0;
                return tag;
            }
        verify(false, "independent stock block1 request did not transfer");
        return 0;
    }
    void raw_read(unsigned q, unsigned row) {
        const unsigned tag = raw_request(q, row, false, Row{});
        const unsigned bit = 1u << q;
        wait([&] { return bool(dut.lsu_rsp_valid & bit); }, "true stock block1 response absent");
        dut.lsu_rsp_ready = bit;
        const auto rsp = tick();
        dut.lsu_rsp_ready = 0;
        verify(rsp.responded == bit && rsp.tag == tag && rsp.mask == 0xf && rsp.bytes == image[q][row],
               "independent real stock payload/neighbor/unselected sentinel differs");
        ++total.raw_reads;
    }
    void verify_totals() {
        verify(!active && !queued && no_gate_debt() && !row_op && !pending[0] && !pending[1] &&
               total.launches == 5 && total.arms == 4 && total.done == 5 && total.retire == 5 &&
               total.cta == 8 && total.agg == 5 && total.released == 3 && total.auto_closed == 2 && total.queued == 4,
               "accepted typed owner/CTA/aggregate/release workload differs");
        verify(total.src == 25 && total.source_bytes == 96 && total.guard == 25 &&
               total.phy == 25 && total.phy_returns == 25 && total.lane == std::array<unsigned,2>{6,19} &&
               total.beats == std::array<unsigned,5>{2,2,4,1,16},
               "model did not exercise the exact real source, guard and physical-medium workload");
        verify(total.ingress == 64 && total.dma == 64 && total.commits == 64 && total.written == 256 &&
               total.seed == 45 && total.raw_reads == 47 && total.tail_ack == 1 &&
               total.tail_raw_reads == 2 && total.tail_held >= 8,
               "real stock writes, untouched neighbors or tail-causal readbacks differ");
        verify(total.gate_req == 14 && total.gate_rsp == 14 && total.gate_lsu == 6 && total.gate_lsu_rsp == 6 &&
               total.gate_status == std::array<unsigned,6>{6,2,1,4,0,1} &&
               total.early_cta2 == 3 && total.gate_hold >= 50 && total.cta_hold >= 25 &&
               total.agg_hold >= 19 && total.release_hold >= 15,
               "independent CTA consume, no-read cancels, typed rejects or true release hold workload differs");
    }
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Bench bench;
        bench.run();
        bench.report();
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "test_dxa_v2_guarded_cta_read_gate: " << e.what() << '\n';
        return 1;
    }
}

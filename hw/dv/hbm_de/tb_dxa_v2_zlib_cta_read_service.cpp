// SPDX-License-Identifier: Apache-2.0
#include "Vtb_dxa_v2_zlib_cta_read_service_top.h"
#include <verilated.h>
#include <array>
#include <cstdint>
#include <initializer_list>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Byte = std::uint8_t;
using Word = std::uint32_t;
using Row = std::array<Byte,32>;
using Beat = std::array<Byte,64>;
using Code = std::array<Byte,72>;
constexpr unsigned mask = 5, unused_cta = 2, read_tag = 0xd0, max_cycles = 12000;
constexpr unsigned out_bytes = 96, frame_bytes = 107, ok = 0, cancelled = 3;
constexpr Word src = 0x259, window_start = 0x240, window_end = 0x300, tail = 0x2c0;
constexpr std::array<Word,16> reads{0x259,0x25a,0x25c,0x260,0x268,0x270,0x278,0x280,
                                    0x288,0x290,0x298,0x2a0,0x2a8,0x2b0,0x2b8,tail};
constexpr std::array<Byte,7> header{0x78,0x01,0x01,0x60,0,0x9f,0xff};
constexpr std::array<Byte,4> checksum{0xbc,0xf8,0x30,0xb1};
constexpr std::array<unsigned,18> seen_rows{8,9,10,11,12,13,16,17,18,19,20,21,24,25,26,27,28,29};
constexpr std::array<unsigned,3> offsets{4,0,84};
// Exact independent P21 clean and readable bad-Adler SECDED literals.
constexpr std::array<const char*,4> media{
    "95a23a88fc9945a11a5eaa2b99debb67835e933314aab0dd39e5825a8b2fa00018c0e77f"
    "cf226e174193e537940627778053a5f789384cab600965b7c91b5c06a069927789db2d00",
    "c4a4721b499bed3f2486297b045badff11c8c42d648d6dbfd123ec0e226d967f91e3b590"
    "cf26761f51a3f587b48cab7f8863b5c79958ccaf68117587d9abfc06a4719a4799ebbd20",
    "6b0b1f26ecbb67835e95a23a88fc9945a11a583b05bb92ff1bc7c6933314aab0dd39e582"
    "c78867555633dfbb4f0c8076447411fd990bc29941f70a7793ffb7099150e62855b1ddf3",
    "e18b1f06ecbb6783de95a23a88fc9945a11a583b05bb92ff1bc7c6933314aab0dd39e582"
    "c78867555633dfbb4f0c8076447411fd990bc29941f70a7793ffb7099150e62855b1ddf3"
};
enum class Mode { BadAdler, BadWindow, Good };
struct Job {
    const char* name;
    Mode mode;
    unsigned tag, dst;
    constexpr bool good() const { return mode == Mode::Good; }
    constexpr bool wrong_adler() const { return mode == Mode::BadAdler; }
    constexpr bool armed() const { return mode != Mode::BadWindow; }
    constexpr Word window() const { return armed() ? window_end : tail; }
    constexpr unsigned outcome() const { return good() ? 0 : armed() ? 2 : 1; }
    constexpr unsigned status() const { return good() ? 0 : armed() ? 5 : 1; }
    constexpr unsigned source_status() const { return good() ? 0 : armed() ? 5 : 2; }
    constexpr unsigned codec() const { return wrong_adler() ? 5 : 0; }
    constexpr unsigned reads_expected() const { return armed() ? reads.size() : 0; }
    constexpr unsigned committed(unsigned q) const { return armed() && (mask & (1u << q)) ? out_bytes : 0; }
};
constexpr std::array<Job,3> jobs{{{"bad-adler",Mode::BadAdler,0xe2,0x23c},
                                 {"bad-window",Mode::BadWindow,0x41,0x33c},
                                 {"good",Mode::Good,0xb9,0x13c}}};
constexpr Byte plain(unsigned i) { return static_cast<Byte>((73u*i + 0x29u) & 255u); }
std::uint64_t stock_word(unsigned i) {
    std::uint64_t word = 0;
    for (unsigned b = 0; b < 8; ++b) word |= std::uint64_t(plain(i+b)) << (b*8);
    return word;
}
Byte wire_byte(Word a, bool bad) {
    if (a < src || a - src >= frame_bytes) return static_cast<Byte>((a*113u) ^ (a>>4) ^ 0x47u);
    unsigned i = a - src;
    if (i < header.size()) return header.at(i);
    i -= header.size();
    if (i < out_bytes) return plain(i);
    return checksum.at(i-out_bytes) ^ unsigned(bad && i == out_bytes+3);
}
Beat wire_beat(Word beat, bool bad) {
    Beat bytes{};
    for (unsigned b = 0; b < bytes.size(); ++b) bytes[b] = wire_byte(beat*64+b,bad);
    return bytes;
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


struct Token { unsigned order, beat, token, due; };
struct StockSample { unsigned accepted, retired, tag = 0, mask = 0; Row data{}; };
struct Read {
    unsigned tag;
    bool accepted = false, sent = false, held = false;
};
struct Progress {
    unsigned source_start = 0, expect = 0, source_finish = 0, done = 0, ctas = 0, agg = 0;
    unsigned guard_req = 0, guard_rsp = 0, phy_req = 0, phy_rsp = 0, writes = 0, causal = 0, tail_hold = 0;
    std::array<unsigned,3> committed{};
};
struct Counts {
    unsigned launch = 0, source_start = 0, expect = 0, source_finish = 0, done = 0, cta = 0, agg = 0;
    unsigned release = 0, auto_close = 0, queued = 0, cta_hold = 0, agg_hold = 0;
    unsigned guard_req = 0, guard_rsp = 0, phy_req = 0, phy_rsp = 0, writes = 0, written = 0;
    unsigned seeds = 0, reads = 0, causal = 0, tail_retire = 0, tail_hold = 0;
    unsigned gate_req = 0, gate_rsp = 0, gate_reads = 0, gate_returns = 0, cancels = 0, legal = 0;
    unsigned early_cta2 = 0, cta_cancel = 0, agg_cancel = 0, gate_hold = 0, release_hold = 0;
    std::array<unsigned,2> lane{};
    std::array<unsigned,3> beat{};
};

class Bench {
public:
    Bench() {
        for (unsigned i = 0; i < media.size(); ++i) codes[i] = code_from_hex(media[i]);
        verify(stock_word(4) == 0x4c03ba7128df964dULL && stock_word(84) == 0x1cd38a41f8af661dULL,
               "independent selected stock words changed");
        dut.clk = 0;
        dut.reset = 1;
        dut.cmd_valid = dut.cmd_tag = dut.cmd_cta_mask = dut.cmd_lmem_base = dut.cmd_output_bytes = 0;
        dut.cmd_source_base = dut.cmd_source_window_base = dut.cmd_source_window_end = dut.cmd_input_bytes = 0;
        dut.cta_ready = unused_cta;
        dut.agg_ready = 0;
        dut.gate_req_valid = dut.gate_rsp_ready = dut.gate_release_valid = dut.gate_release_tag = 0;
        for (unsigned q = 0; q < 3; ++q)
            dut.gate_req_job_tag[q] = dut.gate_req_tag[q] = dut.gate_req_offset[q] = 0;
        dut.lsu_valid = dut.lsu_write = dut.lsu_row = dut.lsu_tag = dut.lsu_rsp_ready = 0;
        pack<32>(dut.lsu_wdata,Row{});
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned c = 0; c < 2; ++c) {
            dut.phy_cpl_token[c] = 0;
            pack<72>(dut.phy_cpl_rcode[c],Code{});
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
        for (unsigned q = 0; q < 3; ++q)
            for (unsigned row : seen_rows) {
                auto& data = memory[q][row];
                for (unsigned b = 0; b < data.size(); ++b)
                    data[b] = static_cast<Byte>((29*q + 67*row + 13*b) ^ 0x5d);
                block1(q,row,true,data);
                ++total.seeds;
            }
        offer(0);
        for (unsigned i = 0; i < jobs.size(); ++i) {
            wait([&] { return current == &jobs[i]; }, "next joint real owner did not accept");
            if (i + 1 < jobs.size()) offer(i+1);
            issue_reads();
            if (current->wrong_adler()) bad_adler();
            else if (!current->armed()) bad_window();
            else good();
            verify(!current && no_reads(), "owner was not properly drained before any refill");
        }
        for (unsigned q = 0; q < 3; ++q)
            for (unsigned row : seen_rows) read_block1(q,row);
        hold(4);
        totals();
    }
    void report() const {
        std::cout << "PASS dxa_v2_zlib_cta_read_service checks=" << checks << " cycles=" << cycles
                  << " launches=" << total.launch << " source_launches=" << total.source_start
                  << " source_retires=" << total.source_finish << " expects=" << total.expect << " done=" << total.done
                  << " cta_events=" << total.cta << " aggregates=" << total.agg
                  << " explicit_release=" << total.release << " auto_closed=" << total.auto_close << " queued=" << total.queued
                  << " guard_reads=" << total.guard_req << " guard_returns=" << total.guard_rsp
                  << " phy_reads=" << total.phy_req << " phy_returns=" << total.phy_rsp
                  << " lane0=" << total.lane[0] << " lane1=" << total.lane[1]
                  << " beat9=" << total.beat[0] << " beat10=" << total.beat[1] << " beat11=" << total.beat[2]
                  << " stock_writes=" << total.writes << " written_lanes=" << total.written
                  << " seeds=" << total.seeds << " block1_reads=" << total.reads << " causal_reads=" << total.causal
                  << " held_trailer_acks=" << total.tail_retire << " trailer_hold=" << total.tail_hold
                  << " gate_requests=" << total.gate_req << " gate_responses=" << total.gate_rsp
                  << " gated_stock_reads=" << total.gate_reads << " gated_stock_returns=" << total.gate_returns
                  << " cancelled=" << total.cancels << " legal=" << total.legal << " cta2_before_sibling=" << total.early_cta2
                  << " cta_cancel=" << total.cta_cancel << " agg_cancel=" << total.agg_cancel
                  << " gate_hold=" << total.gate_hold << " release_hold=" << total.release_hold
                  << " cta_hold=" << total.cta_hold << " agg_hold=" << total.agg_hold << '\n';
    }

private:
    Vtb_dxa_v2_zlib_cta_read_service_top dut;
    std::array<Code,4> codes{};
    std::array<std::array<Row,128>,3> memory{};
    std::array<std::optional<Token>,2> flight{};
    std::array<std::optional<Read>,3> gate{};
    const Job* current = nullptr;
    const Job* waiting = nullptr;
    Progress p{};
    Counts total{};
    unsigned cycles = 0, checks = 0, raw_tag = 0, held_cta = 0;
    bool held_agg = false;

    void verify(bool ok, const char* why) {
        ++checks;
        if (!ok) throw std::runtime_error(std::string(current ? current->name : "idle") + ": " + why +
            " at cycle " + std::to_string(cycles) + ", guard/PHY/stock " +
            std::to_string(p.guard_rsp) + "/" + std::to_string(p.phy_rsp) + "/" + std::to_string(p.writes));
    }
    template <typename Ready> void wait(Ready f, const char* why) {
        for (unsigned n = 0; n < 3200 && !f(); ++n) tick();
        verify(f(), why);
    }
    void hold(unsigned n) { while (n--) tick(); }
    bool no_reads() const { return !gate[0] && !gate[1] && !gate[2]; }
    unsigned code_index(unsigned beat) const {
        if (beat == 9 || beat == 10) return beat - 9;
        if (beat == 11) return current->wrong_adler() ? 3 : 2;
        throw std::runtime_error("unprovisioned physical backing beat");
    }
    void offer(unsigned i) {
        verify(!waiting && !dut.cmd_valid, "host replaced queued command");
        waiting = &jobs.at(i);
        dut.cmd_valid = 1;
        dut.cmd_tag = waiting->tag;
        dut.cmd_cta_mask = mask;
        dut.cmd_lmem_base = waiting->dst;
        dut.cmd_output_bytes = out_bytes;
        dut.cmd_source_base = src;
        dut.cmd_source_window_base = window_start;
        dut.cmd_source_window_end = waiting->window();
        dut.cmd_input_bytes = frame_bytes;
    }
    void issue_reads() {
        verify(current && no_reads(), "previous lease still has local gated work");
        for (unsigned q : {0u,2u}) {
            const unsigned tag = 0x80 + 0x11*q;
            gate[q] = Read{tag};
            dut.gate_req_job_tag[q] = current->tag;
            dut.gate_req_tag[q] = tag;
            dut.gate_req_offset[q] = offsets[q];
        }
        dut.gate_req_valid = mask;
        wait([&] { return gate[0]->accepted && gate[2]->accepted; },
             "both selected lease-relative requests were not staged before typed completion");
    }
    void accept_cta(unsigned bit) {
        dut.cta_ready = unused_cta | bit;
        tick();
        dut.cta_ready = unused_cta;
        verify((p.ctas & bit) == bit, "selected actual typed CTA did not accept");
    }
    void accept_agg() {
        wait([&] { return bool(dut.agg_valid); }, "typed aggregate not offered");
        hold(8);
        dut.agg_ready = 1;
        tick();
        dut.agg_ready = 0;
        verify(p.agg == 1, "real aggregate did not accept");
    }
    void hold_gate(unsigned bits, unsigned n) {
        wait([&] { return (dut.gate_rsp_valid & bits) == bits; }, "required gated terminal not offered");
        hold(n);
        verify((dut.gate_rsp_valid & bits) == bits, "gated result dropped before its real take");
    }
    void take_gate(unsigned bit) {
        dut.gate_rsp_ready = bit;
        tick();
        dut.gate_rsp_ready = 0;
        verify(bit == 1 ? !gate[0] : !gate[2], "real gated response did not retire selected request");
    }

    void bad_adler() {
        wait([&] { return p.writes == 8 && flight[1] && flight[1]->beat == 11; },
             "readable bad Adler was not outstanding after full actual provisional stock writes");
        verify(flight[1]->due == 0 && p.phy_rsp == 15 && p.guard_rsp == 15 &&
               !p.source_finish && !dut.cta_valid && !dut.agg_valid && !dut.gate_rsp_valid,
               "proof did not retain the true checksum-only token before any typed outcome");
        for (unsigned q : {0u,2u})
            for (unsigned row = current->dst/32; row < current->dst/32 + 4; ++row) {
                read_block1(q,row);
                ++p.causal;
                ++total.causal;
            }
        hold(8);
        verify(flight[1] && !flight[1]->due && p.causal == 8 && !p.source_finish,
               "independent real stock readbacks did not precede the readable bad checksum");
        flight[1]->due = cycles + 1;

        wait([&] { return dut.cta_valid == mask; }, "actual full-count FAILED CTA records not present");
        hold(4);
        verify(!dut.gate_rsp_valid && !dut.gate_lsu_valid,
               "mere typed failed CTA offer resolved or exposed a gated read");
        accept_cta(4);
        hold_gate(4,5);
        verify(dut.cta_valid == 1 && !dut.agg_valid && !(dut.gate_rsp_valid & 1),
               "CTA2 cancellation was not independent of the held failed sibling");
        take_gate(4);
        accept_cta(1);
        hold_gate(1,4);
        accept_agg();
        hold_gate(1,5);
        take_gate(1);
    }
    void bad_window() {
        wait([&] { return bool(dut.agg_valid); }, "true no-arm source preflight aggregate missing");
        hold(7);
        verify(!p.expect && !p.writes && !dut.cta_valid && !dut.gate_lsu_valid && !dut.gate_rsp_valid,
               "unaccepted no-arm preflight aggregate resolved pending reads or offered real stock work");
        accept_agg();
        hold_gate(mask,4);
        take_gate(4);
        hold_gate(1,4);
        take_gate(1);
    }
    void good() {
        wait([&] { return dut.cta_valid == mask; }, "actual success did not offer both typed CTAs");
        hold(4);
        verify(!dut.gate_lsu_valid && !dut.gate_rsp_valid, "unaccepted success offered a stock read");
        accept_cta(4);
        hold_gate(4,5);
        verify(dut.cta_valid == 1 && !dut.agg_valid && !(dut.gate_rsp_valid & 1),
               "authorized CTA2 real word waited for, or leaked to, still-held CTA0");
        take_gate(4);
        accept_cta(1);
        hold_gate(1,4);
        accept_agg();

        dut.gate_release_valid = 1;
        hold_gate(1,6);
        verify(!dut.gate_release_ready && !dut.cmd_ready, "trusted release crossed a held actual gated stock response");
        take_gate(1);
        wait([&] { return bool(dut.gate_release_ready); }, "drained successful owner did not permit real release");
        tick();
        dut.gate_release_valid = 0;
    }

    void observe_gate(unsigned& requests, unsigned& responses) {
        requests = dut.gate_req_valid & dut.gate_req_ready;
        responses = dut.gate_rsp_valid & dut.gate_rsp_ready;
        for (unsigned q = 0; q < 3; ++q) {
            const unsigned bit = 1u << q;
            const bool valid = dut.gate_rsp_valid & bit;
            const bool stock_valid = dut.gate_lsu_rsp_valid & bit;
            if (!gate[q]) {
                verify(!((dut.gate_req_valid | dut.gate_lsu_valid | dut.gate_lsu_rsp_valid | dut.gate_rsp_valid) & bit),
                       "unselected/unowned CTA offered gated work");
                continue;
            }
            auto& read = *gate[q];
            verify(current && bool(dut.gate_req_valid & bit) == !read.accepted, "request changed before real gate admission");
            if (!read.accepted)
                verify(dut.gate_req_job_tag[q] == current->tag && dut.gate_req_tag[q] == read.tag &&
                       dut.gate_req_offset[q] == offsets[q], "pending gate identity or offset changed");
            if (read.held)
                verify(valid, "held gated read result withdrew VALID");
            if (dut.gate_lsu_valid & bit) {
                verify(read.accepted && current->good() && (p.ctas & bit),
                       "actual gated LSU READ offered before an accepted successful CTA event");
                verify(!read.sent && !(dut.gate_lsu_write & bit) && dut.gate_lsu_mask[q] == 1 &&
                       dut.gate_lsu_tag[q] == read.tag && dut.gate_lsu_word[q] == (current->dst + offsets[q])/8,
                       "real selected LSU offer changed scalar word/address/mask or duplicated debt");
                if (dut.gate_lsu_ready & bit) {
                    read.sent = true;
                    ++total.gate_reads;
                }
            }
            if (stock_valid)
                verify(read.accepted && read.sent && current->good() && valid &&
                       bool(dut.gate_lsu_rsp_ready & bit) == bool(dut.gate_rsp_ready & bit),
                       "gated response was not backed by the same held real stock LSU receipt");
            if (valid) {
                verify(read.accepted && dut.gate_rsp_job_tag[q] == current->tag && dut.gate_rsp_tag[q] == read.tag,
                       "gated result changed accepted job/client-tag identity");
                if (current->good()) {
                    verify(dut.gate_rsp_status[q] == ok && read.sent && stock_valid && (p.ctas & bit) &&
                           dut.gate_rsp_data[q] == stock_word(offsets[q]),
                           "authorized real stock LSU result did not carry the exact selected word");
                } else {
                    verify(dut.gate_rsp_status[q] == cancelled && !read.sent && !stock_valid && !dut.gate_rsp_data[q],
                           "failed owner exposed provisional stock bytes or altered cancellation");
                    verify(current->armed() ? bool(p.ctas & bit) : p.agg == 1,
                           "gated cancellation preceded its true matching failed CTA/aggregate acceptance");
                }
                if (responses & bit) {
                    ++total.gate_rsp;
                    if (current->good()) {
                        verify(dut.gate_lsu_rsp_ready & bit, "gated read took result without paying real stock receipt");
                        ++total.legal;
                        ++total.gate_returns;
                        if (q == 2) {
                            verify(p.ctas == 4 && dut.cta_valid == 1 && !dut.agg_valid,
                                   "actual CTA2 read did not finish independently of CTA0 and aggregate");
                            ++total.early_cta2;
                        }
                    } else {
                        ++total.cancels;
                        if (current->armed()) ++total.cta_cancel;
                        else ++total.agg_cancel;
                    }
                } else {
                    read.held = true;
                    ++total.gate_hold;
                }
            }
            if (requests & bit) {
                verify(!read.accepted && !valid && !stock_valid, "duplicate related gate admission");
                read.accepted = true;
                ++total.gate_req;
            }
        }
    }

    void observe_lifecycle() {
        if (dut.source_launch_fire) {
            verify(current && !p.source_start, "no live matching service owner for the nested source launch");
            ++p.source_start; ++total.source_start;
        }
        if (dut.expect_fire) {
            verify(current && current->armed() && p.source_start && p.guard_req == 1 && !p.expect,
                   "typed expectation did not follow first real guarded read, or preflight armed");
            ++p.expect; ++total.expect;
        }
        if (dut.source_retire_fire) {
            verify(current && p.source_start == 1 && !p.source_finish && p.phy_rsp == current->reads_expected() &&
                   p.guard_rsp == current->reads_expected() && !flight[0] && !flight[1],
                   "actual nested source terminal escaped owned guarded media debt");
            if (current->wrong_adler())
                verify(p.writes == 8 && p.causal == 8 && p.tail_hold >= 8,
                       "failed full-prefix source retired before genuinely read provisional stock bytes");
            ++p.source_finish; ++total.source_finish;
        }
        if (dut.done_fire) {
            verify(current && p.source_finish == 1 && !p.done && p.expect == unsigned(current->armed()) &&
                   p.writes == 8u*unsigned(current->armed()), "typed terminal escaped real source/stock debt");
            ++p.done; ++total.done;
        }
    }
    void observe_delivery() {
        const unsigned visible = dut.cta_valid;
        verify((visible & held_cta) == held_cta && (!held_agg || dut.agg_valid),
               "held typed CTA/aggregate withdrew before real acceptance");
        held_cta = visible & ~dut.cta_ready;
        held_agg = dut.agg_valid && !dut.agg_ready;
        if (visible)
            verify(current && current->armed() && p.done && !p.agg && visible == (mask & ~p.ctas),
                   "typed CTA offered before terminal or replayed after its real take");
        for (unsigned q = 0; q < 3; ++q) if (visible & (1u << q)) {
            const unsigned bit = 1u << q;
            verify(dut.cta_tag[q] == current->tag && dut.cta_outcome[q] == current->outcome() &&
                   dut.cta_bytes[q] == current->committed(q),
                   "actual CTA changed type, owner or full committed count independent of usability");
            if (dut.cta_ready & bit) { p.ctas |= bit; ++total.cta; }
            else ++total.cta_hold;
        }
        if (!dut.agg_valid) return;
        verify(current && p.done == 1 && !p.agg && !visible && p.ctas == (current->armed() ? mask : 0) &&
               dut.agg_tag == current->tag && dut.agg_cta_mask == mask && dut.agg_notified_mask == p.ctas &&
               dut.agg_outcome == current->outcome() && dut.agg_status == current->status() &&
               dut.agg_codec_status == current->codec(), "actual aggregate changed typed/correlated owner lifetime");
        verify(dut.agg_source_valid && dut.agg_source_status == current->source_status() &&
               dut.agg_zlib_status == current->codec() && !dut.agg_raw_error && !dut.agg_source_corrected &&
               dut.agg_source_transferred_bytes == (current->armed() ? out_bytes : 0),
               "real source fields hid readable BAD_ADLER or no-arm source-window diagnostic");
        for (unsigned q = 0; q < 3; ++q)
            verify(dut.agg_bytes[q] == current->committed(q) && p.committed[q] == current->committed(q),
                   "reported stock committed count differed from accepted stock write bytes");
        if (dut.agg_ready) {
            ++p.agg; ++total.agg;
            total.queued += unsigned(waiting != nullptr);
        } else ++total.agg_hold;
    }

    void observe_banks() {
        constexpr std::array<Word,4> strobe{0xf0000000u,0xffffffffu,0xffffffffu,0x0fffffffu};
        const unsigned fire = dut.bank_valid & dut.bank_ready;
        verify(fire == dut.bank_fire, "stock monitor was not actual accepted bank edge");
        if (dut.bank_valid)
            verify(current && current->armed() && p.expect && p.guard_rsp && !p.done && p.writes < 8 &&
                   dut.bank_valid == ((p.writes & 1u) ? 4u : 1u),
                   "unexpected provisional stock bank offer or physical ownership");
        for (unsigned q = 0; q < 3; ++q) {
            const unsigned bit = 1u << q;
            if (!(fire & bit)) verify(!dut.bank_write_mask[q], "unaccepted bank made a write");
            if (!(dut.bank_valid & bit)) continue;
            const unsigned ordinal = p.writes/2, row = dut.bank_row[q];
            verify(ordinal < strobe.size() && row == current->dst/32 + ordinal && dut.bank_strb[q] == strobe[ordinal],
                   "wrong physical row/strobe in real provisional store");
            const auto data = unpack<32>(dut.bank_data[q]);
            unsigned enables = 0, count = 0;
            for (unsigned b = 0; b < data.size(); ++b) if (strobe[ordinal] & (Word{1} << b)) {
                const unsigned offset = 32*row + b - current->dst;
                verify(offset < out_bytes && data[b] == plain(offset), "actual stocking byte differs from known stored member");
                if (fire & bit) memory[q][row][b] = plain(offset);
                enables |= 1u << (b/8);
                ++count;
            }
            if (fire & bit) {
                verify(dut.bank_write_mask[q] == enables, "actual stock bank enables differ from checked bytes");
                p.committed[q] += count;
                ++p.writes; ++total.writes; total.written += count;
            }
        }
    }
    void observe_guard() {
        if (dut.guard_rsp_valid) {
            const unsigned i = p.guard_rsp;
            verify(current && i < current->reads_expected() && i < p.phy_rsp && i < p.guard_req &&
                   dut.guard_rsp_op == 0 && dut.guard_rsp_tag == read_tag && !dut.guard_rsp_error &&
                   !dut.guard_rsp_corrected && unpack<64>(dut.guard_rsp_data) == wire_beat(reads[i] >> 6,current->wrong_adler()),
                   "real guard did not return independently provisioned readable PHY bytes/status");
            if (dut.guard_rsp_ready) { ++p.guard_rsp; ++total.guard_rsp; }
        }
        if (!dut.guard_req_valid) return;
        const unsigned i = p.guard_req;
        verify(current && current->armed() && p.source_start && i < current->reads_expected() &&
               dut.guard_req_op == 0 && dut.guard_req_tag == read_tag && dut.guard_req_beat == (reads[i] >> 6) &&
               dut.guard_req_strobe == 0 && unpack<64>(dut.guard_req_data) == Beat{},
               "source preflight or wrong debt offered guarded physical media");
        if (dut.guard_req_ready) { ++p.guard_req; ++total.guard_req; }
    }
    void drive_phy() {
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < 2; ++lane) {
            const unsigned bit = 1u << lane;
            if ((cycles + 2*lane) % 5 != 1) dut.phy_cmd_ready |= bit;
            if (!flight[lane] || !flight[lane]->due || flight[lane]->due > cycles) continue;
            dut.phy_cpl_valid |= bit;
            dut.phy_cpl_token[lane] = flight[lane]->token;
            pack<72>(dut.phy_cpl_rcode[lane], codes[code_index(flight[lane]->beat)]);
        }
    }
    void observe_phy() {
        for (unsigned lane = 0; lane < 2; ++lane) {
            const unsigned bit = 1u << lane;
            if (flight[lane] && flight[lane]->beat == 11 && !flight[lane]->due) {
                verify(current && current->wrong_adler() && p.phy_rsp == 15 && p.guard_rsp == 15 &&
                       !p.source_finish && !p.done && !dut.cta_valid && !dut.agg_valid &&
                       !dut.gate_lsu_valid && !dut.gate_rsp_valid,
                       "holding the true bad-Adler token failed to bound all real typed/gated work");
                if (p.writes == 8) { ++p.tail_hold; ++total.tail_hold; }
            }
            if (dut.phy_cpl_valid & dut.phy_cpl_ready & bit) {
                verify(current && flight[lane] && flight[lane]->order == p.phy_rsp &&
                       dut.phy_cpl_token[lane] == flight[lane]->token && !(dut.phy_cpl_error & bit) &&
                       unpack<72>(dut.phy_cpl_rcode[lane]) == codes[code_index(flight[lane]->beat)],
                       "actual PHY token/status/canonical codeword changed");
                if (current->wrong_adler() && flight[lane]->beat == 11) {
                    verify(lane == 1 && p.writes == 8 && p.causal == 8 && p.tail_hold >= 8 && !p.source_finish,
                           "actual readable bad Adler arrived before independent full stock witness");
                    ++total.tail_retire;
                }
                flight[lane].reset();
                ++p.phy_rsp; ++total.phy_rsp;
            }
            if (!(dut.phy_cmd_valid & bit)) continue;
            verify(dut.phy_cmd_op[lane] != 3, "guarded input issued unexpected physical WRITE");
            if (dut.phy_cmd_op[lane] != 2) continue;
            const unsigned i = p.phy_req;
            const Word beat = (((Word(dut.phy_cmd_row[lane]) * 8 + dut.phy_cmd_bank[lane]) * 64 +
                                dut.phy_cmd_col[lane]) * 2) + lane;
            verify(current && i < current->reads_expected() && i < p.guard_req && !flight[lane] && beat == (reads[i] >> 6),
                   "actual PHY READ offer violated owned beat, lane, preflight or token debt");
            if (dut.phy_cmd_ready & bit) {
                const bool hold_bad = current->wrong_adler() && beat == 11;
                flight[lane] = Token{i,beat,dut.phy_cmd_token[lane],hold_bad ? 0u : cycles+3+i%3};
                ++p.phy_req; ++total.phy_req; ++total.lane[lane]; ++total.beat.at(beat-9);
            }
        }
    }
    StockSample tick() {
        verify(cycles < max_cycles, "fixed directed gate/codec model exceeded watchdog");
        dut.clk = 0;
        drive_phy();
        dut.eval();
        verify(!dut.service_guard_protocol_fault && !dut.receiver_protocol_fault && !dut.dispatch_protocol_fault &&
               !dut.store_protocol_fault && !dut.guard_protocol_fault && !dut.phy_protocol_fault &&
               !dut.refresh_overdue && !dut.gate_protocol_fault,
               "ordinary readable Adler failure or source preflight raised unrelated diagnostics");
        const bool launch = dut.cmd_valid && dut.cmd_ready;
        const bool release = dut.gate_release_valid && dut.gate_release_ready;
        verify(bool(dut.cmd_valid) == (waiting != nullptr) && bool(dut.launch_fire) == launch,
               "true shared launch disagreed with valid/ready");
        if (waiting)
            verify(dut.cmd_tag == waiting->tag && dut.cmd_lmem_base == waiting->dst &&
                   dut.cmd_cta_mask == mask && dut.cmd_source_base == src &&
                   dut.cmd_source_window_base == window_start && dut.cmd_source_window_end == waiting->window() &&
                   dut.cmd_input_bytes == frame_bytes && dut.cmd_output_bytes == out_bytes,
                   "waiting descriptor changed before actual joint launch");
        if (current)
            verify(!dut.cmd_ready && !launch, "next command refilled before owned gate closure/trusted release");
        if (dut.gate_release_valid) {
            const bool release_safe = current && current->good() && p.agg && no_reads();
            verify(current && dut.gate_release_tag == current->tag && bool(dut.gate_release_ready) == release_safe && !launch,
                   "trusted release accepted before good aggregate plus drained actual gated read");
            if (!release) ++total.release_hold;
        }

        unsigned gate_requests = 0, gate_responses = 0;
        observe_gate(gate_requests,gate_responses);
        observe_lifecycle(); observe_delivery(); observe_banks(); observe_guard(); observe_phy();

        StockSample s{unsigned(dut.lsu_valid & dut.lsu_ready),unsigned(dut.lsu_rsp_valid & dut.lsu_rsp_ready)};
        for (unsigned q = 0; q < 3; ++q) if (s.retired & (1u << q)) {
            verify(s.retired == (1u << q), "unexpected simultaneous independent block1 responses");
            s.tag = dut.lsu_rsp_tag[q];
            s.mask = dut.lsu_rsp_mask[q];
            s.data = unpack<32>(dut.lsu_rsp_data[q]);
        }
        dut.clk = 1;
        dut.eval();
        ++cycles;
        dut.gate_req_valid &= ~gate_requests;
        for (unsigned q = 0; q < 3; ++q) if (gate_responses & (1u << q)) gate[q].reset();
        const bool auto_closed = current && !current->good() && p.agg && no_reads();
        if (release || auto_closed) {
            total.release += unsigned(release);
            total.auto_close += unsigned(auto_closed);
            current = nullptr;
        }
        if (launch) {
            verify(!current && waiting && no_reads() && !flight[0] && !flight[1],
                   "true launch overlapped previous owner, routed consumer or physical token");
            current = waiting; waiting = nullptr; p = {};
            dut.cmd_valid = 0;
            dut.gate_release_tag = current->tag;
            ++total.launch;
        }
        return s;
    }
    unsigned block1(unsigned q, unsigned row, bool wr, const Row& bytes) {
        const unsigned bit = 1u << q, tag = raw_tag++ & 255u;
        dut.lsu_valid = bit;
        dut.lsu_write = wr;
        dut.lsu_row = row;
        dut.lsu_tag = tag;
        pack<32>(dut.lsu_wdata,bytes);
        for (unsigned n = 0; n < 120; ++n) if (tick().accepted == bit) {
            dut.lsu_valid = 0;
            return tag;
        }
        verify(false, "independent actual stock block1 request did not transfer");
        return 0;
    }
    void read_block1(unsigned q, unsigned row) {
        const unsigned tag = block1(q,row,false,Row{}), bit = 1u << q;
        wait([&] { return bool(dut.lsu_rsp_valid & bit); }, "independent real stock block1 reply missing");
        dut.lsu_rsp_ready = bit;
        const auto s = tick();
        dut.lsu_rsp_ready = 0;
        verify(s.retired == bit && s.tag == tag && s.mask == 0xf && s.data == memory[q][row],
               "independent real bank readback changed provisional bytes or sentinel");
        ++total.reads;
    }
    void totals() {
        verify(!current && !waiting && no_reads() && !flight[0] && !flight[1] &&
               total.launch == 3 && total.source_start == 3 && total.source_finish == 3 && total.expect == 2 &&
               total.done == 3 && total.cta == 4 && total.agg == 3 && total.release == 1 &&
               total.auto_close == 2 && total.queued == 2 && total.cta_hold >= 24 && total.agg_hold >= 24,
               "exact typed owner and release workload differs");
        verify(total.guard_req == 32 && total.guard_rsp == 32 && total.phy_req == 32 && total.phy_rsp == 32 &&
               total.lane == std::array<unsigned,2>{16,16} && total.beat == std::array<unsigned,3>{14,16,2} &&
               total.writes == 16 && total.written == 384 && total.seeds == 54 && total.reads == 62 &&
               total.causal == 8 && total.tail_retire == 1 && total.tail_hold >= 8,
               "media/real bank evidence did not match exact good and failed fixtures");
        verify(total.gate_req == 6 && total.gate_rsp == 6 && total.gate_reads == 2 && total.gate_returns == 2 &&
               total.cancels == 4 && total.legal == 2 && total.cta_cancel == 2 && total.agg_cancel == 2 &&
               total.early_cta2 == 1 && total.gate_hold >= 48 && total.release_hold >= 6,
               "true authorized read, typed cancellation or independently held release coverage differs");
    }
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc,argv);
    try {
        Bench bench;
        bench.run();
        bench.report();
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "test_dxa_v2_zlib_cta_read_service: " << error.what() << '\n';
        return 1;
    }
}

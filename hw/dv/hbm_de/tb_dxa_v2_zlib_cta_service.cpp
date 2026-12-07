// SPDX-License-Identifier: Apache-2.0
#include "Vtb_dxa_v2_zlib_cta_service_top.h"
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
constexpr unsigned ctas = 3, rows = 128, mask = 5, peer = 2, read_tag = 0xd0;
constexpr unsigned plain_size = 96, frame_size = 107, max_cycles = 15000, wait_cycles = 3200;
constexpr Word source_base = 0x259, source_window_base = 0x240, source_window_end = 0x300, trailer_addr = 0x2c0;
constexpr std::array<Byte, 7> header{0x78, 0x01, 0x01, 0x60, 0x00, 0x9f, 0xff};
constexpr std::array<Byte, 4> adler{0xbc, 0xf8, 0x30, 0xb1};
constexpr std::array<Word, 16> source_slices{
    0x259, 0x25a, 0x25c, 0x260, 0x268, 0x270, 0x278, 0x280,
    0x288, 0x290, 0x298, 0x2a0, 0x2a8, 0x2b0, 0x2b8, trailer_addr
};
// Separate independent SECDED literals for clean beats 9/10/11 and the
// legally encoded beat 11 containing only one different Adler byte.
constexpr std::array<const char*, 4> codes{
    "95a23a88fc9945a11a5eaa2b99debb67835e933314aab0dd39e5825a8b2fa00018c0e77f"
    "cf226e174193e537940627778053a5f789384cab600965b7c91b5c06a069927789db2d00",
    "c4a4721b499bed3f2486297b045badff11c8c42d648d6dbfd123ec0e226d967f91e3b590"
    "cf26761f51a3f587b48cab7f8863b5c79958ccaf68117587d9abfc06a4719a4799ebbd20",
    "6b0b1f26ecbb67835e95a23a88fc9945a11a583b05bb92ff1bc7c6933314aab0dd39e582"
    "c78867555633dfbb4f0c8076447411fd990bc29941f70a7793ffb7099150e62855b1ddf3",
    "e18b1f06ecbb6783de95a23a88fc9945a11a583b05bb92ff1bc7c6933314aab0dd39e582"
    "c78867555633dfbb4f0c8076447411fd990bc29941f70a7793ffb7099150e62855b1ddf3"
};

enum class Kind { Good, BadAdler, BadDestination, BadWindow };
struct Case {
    const char* name;
    Kind kind;
    unsigned tag, dst;
    constexpr bool transfers() const { return kind == Kind::Good || kind == Kind::BadAdler; }
    constexpr bool source_valid() const { return kind != Kind::BadDestination; }
    constexpr Word window_end() const { return kind == Kind::BadWindow ? trailer_addr : source_window_end; }
    constexpr unsigned outcome() const { return kind == Kind::Good ? 0 : transfers() ? 2 : 1; }
    constexpr unsigned status() const { return kind == Kind::Good ? 0 : transfers() ? 5 : 1; }
    constexpr unsigned codec() const { return kind == Kind::BadAdler ? 5 : 0; }
    constexpr unsigned source_status() const { return kind == Kind::BadWindow ? 2 : codec(); }
    constexpr unsigned delivered() const { return transfers() ? mask : 0; }
    constexpr unsigned committed(unsigned q) const { return delivered() & (1u << q) ? plain_size : 0; }
    constexpr unsigned rows_expected(unsigned q) const { return committed(q) ? 4 : 0; }
    constexpr unsigned reads() const { return transfers() ? source_slices.size() : 0; }
};
constexpr std::array<Case, 4> cases{{
    {"good-stored-member", Kind::Good, 0x32, 0x13c},
    {"readable-bad-adler", Kind::BadAdler, 0xb6, 0x23c},
    {"bad-destination", Kind::BadDestination, 0x5d, 0xfe0},
    {"bad-source-window", Kind::BadWindow, 0x9a, 0x33c},
}};
constexpr std::array<unsigned, 21> observed_rows{
    8,9,10,11,12,13, 16,17,18,19,20,21, 0,126,127, 24,25,26,27,28,29
};

constexpr Byte payload(unsigned i) { return static_cast<Byte>((73u*i + 0x29u) & 255u); }
Byte frame_byte(unsigned i, bool bad) {
    if (i < header.size()) return header.at(i);
    i -= header.size();
    if (i < plain_size) return payload(i);
    i -= plain_size;
    return adler.at(i) ^ unsigned(bad && i == adler.size() - 1);
}
Byte backing_byte(Word addr, bool bad) {
    if (addr >= source_base && addr - source_base < frame_size)
        return frame_byte(addr - source_base, bad);
    return static_cast<Byte>((addr * 113u) ^ (addr >> 4) ^ 0x47u);
}
Beat expected_beat(unsigned beat, bool bad) {
    Beat data{};
    for (unsigned i = 0; i < data.size(); ++i) data[i] = backing_byte(beat * 64u + i, bad);
    return data;
}
unsigned code_index(unsigned beat, bool bad) {
    if (beat == 9 || beat == 10) return beat - 9;
    if (beat == 11) return bad ? 3 : 2;
    throw std::runtime_error("modeled media CAS outside provisioned backing");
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
    unsigned ordinal, beat, token, due;
};
struct StockRsp {
    unsigned requests, replies, tag = 0, lanes = 0;
    Row bytes{};
};
struct Progress {
    unsigned guard_req = 0, guard_rsp = 0, phy_req = 0, phy_rsp = 0, recipients = 0, agg = 0;
    unsigned rows_total = 0, causal = 0, adler_hold = 0;
    unsigned source_started = 0, source_retired = 0, expect = 0, done = 0;
    std::array<unsigned, ctas> stock_rows{}, stock_bytes{};
};
struct Totals {
    unsigned launch = 0, cta_events = 0, aggregates = 0, good = 0, bad_adler = 0, preflight = 0, queued = 0;
    unsigned guard = 0, guard_returns = 0, phy = 0, phy_returns = 0, trailer_ack = 0, trailer_hold = 0;
    unsigned source_launch = 0, source_retire = 0, expect = 0, done = 0;
    unsigned writes = 0, written = 0, seeds = 0, readbacks = 0, causal = 0, cta_hold = 0, agg_hold = 0;
    std::array<unsigned, 2> lanes{};
    std::array<unsigned, 3> beat_reads{}, rows_by_cta{}, cta_by_id{};
};

class Bench {
public:
    Bench() {
        for (unsigned i = 0; i < codes.size(); ++i) code[i] = code_from_hex(codes[i]);
        unsigned s1 = 1, s2 = 0;
        for (unsigned i = 0; i < plain_size; ++i) {
            s1 = (s1 + payload(i)) % 65521u;
            s2 = (s2 + s1) % 65521u;
        }
        verify(s1 == 0x30b1 && s2 == 0xbcf8, "independent 96-byte payload does not have the stored-member Adler");
        verify(source_base + header.size() + plain_size == trailer_addr && source_base + frame_size == trailer_addr + 4 &&
               frame_byte(frame_size - 1, false) == 0xb1 && frame_byte(frame_size - 1, true) == 0xb0,
               "readable corrupt fixture differs outside the intended Adler trailer");
        for (unsigned i = 0; i < frame_size - 1; ++i)
            verify(frame_byte(i, false) == frame_byte(i, true), "error case changed the real DEFLATE body");
        for (unsigned i = 0; i < source_slices.size(); ++i) {
            const Word current = source_slices[i];
            const Word next = i + 1 < source_slices.size() ? source_slices[i + 1] : source_base + frame_size;
            const unsigned bytes = next - current;
            verify(bytes > 0 && bytes <= 8 && !(bytes & (bytes - 1)) && current % bytes == 0,
                   "independent aligned source slice plan is malformed");
        }
        dut.clk = 0;
        dut.reset = 1;
        dut.cmd_valid = dut.cmd_tag = dut.cmd_cta_mask = 0;
        dut.cmd_source_base = dut.cmd_source_window_base = dut.cmd_source_window_end = dut.cmd_input_bytes = 0;
        dut.cmd_lmem_base = dut.cmd_output_bytes = 0;
        dut.cta_ready = peer;
        dut.agg_ready = 0;
        dut.lsu_valid = dut.lsu_write = dut.lsu_row = dut.lsu_tag = dut.lsu_rsp_ready = 0;
        pack<32>(dut.lsu_wdata, Row{});
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < 2; ++lane) {
            dut.phy_cpl_token[lane] = 0;
            pack<72>(dut.phy_cpl_rcode[lane], Code{});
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
        for (unsigned q = 0; q < ctas; ++q)
            for (const auto row : observed_rows) {
                auto& data = image[q][row];
                for (unsigned b = 0; b < data.size(); ++b)
                    data[b] = static_cast<Byte>((29*q + 67*row + 13*b) ^ 0x5d);
                stock_request(q, row, true, data);
                ++total.seeds;
            }
        offer(0);
        for (unsigned i = 0; i < cases.size(); ++i) {
            wait([&] { return active == &cases[i]; }, "next owner did not launch");
            if (i + 1 < cases.size()) offer(i + 1);
            if (active->transfers()) {
                prove_delayed_checksum();
                wait([&] { return dut.cta_valid == mask; }, "expected both real armed CTA results");
                hold(5);
                const unsigned first = (i & 1u) ? 1u : 4u;
                accept_cta(first);
                hold(6);
                verify(dut.cta_valid == (mask & ~first) && !dut.agg_valid,
                       "held CTA sibling was dropped or a premature aggregate was offered");
                accept_cta(mask & ~first);
            }
            wait([&] { return bool(dut.agg_valid); }, "owned typed aggregate never became visible");
            for (unsigned n = 0; n < 8; ++n) {
                tick();
                verify(dut.agg_valid, "held aggregate withdrew before actual consumer acceptance");
            }
            dut.agg_ready = 1;
            tick();
            dut.agg_ready = 0;
            verify(!active && total.aggregates == i + 1, "actual aggregate did not retire exactly one matching owner");
        }
        for (unsigned q = 0; q < ctas; ++q)
            for (const auto row : observed_rows)
                read_stock(q, row);
        hold(4);
        verify_totals();
    }

    void report() const {
        std::cout << "PASS dxa_v2_zlib_cta_service checks=" << checks << " cycles=" << cycles
                  << " launches=" << total.launch << " source_launches=" << total.source_launch
                  << " source_retires=" << total.source_retire << " expects=" << total.expect << " done=" << total.done
                  << " cta_events=" << total.cta_events << " aggregates=" << total.aggregates
                  << " success=" << total.good << " bad_adler=" << total.bad_adler << " preflight=" << total.preflight
                  << " queued=" << total.queued << " guard_reads=" << total.guard << " guard_returns=" << total.guard_returns
                  << " phy_reads=" << total.phy << " phy_returns=" << total.phy_returns
                  << " lane0=" << total.lanes[0] << " lane1=" << total.lanes[1]
                  << " beat9=" << total.beat_reads[0] << " beat10=" << total.beat_reads[1] << " beat11=" << total.beat_reads[2]
                  << " stock_writes=" << total.writes << " written_lanes=" << total.written
                  << " cta0_writes=" << total.rows_by_cta[0] << " cta1_writes=" << total.rows_by_cta[1]
                  << " cta2_writes=" << total.rows_by_cta[2] << " seeds=" << total.seeds
                  << " raw_reads=" << total.readbacks << " causal_reads=" << total.causal
                  << " trailer_acks=" << total.trailer_ack << " post_commit_tail_hold=" << total.trailer_hold
                  << " cta_hold=" << total.cta_hold << " agg_hold=" << total.agg_hold << '\n';
    }

private:
    Vtb_dxa_v2_zlib_cta_service_top dut;
    std::array<Code, codes.size()> code{};
    std::array<std::array<Row, rows>, ctas> image{};
    std::array<std::optional<PendingPhy>, 2> pending{};
    const Case* active = nullptr;
    const Case* queued = nullptr;
    Progress p{};
    Totals total{};
    unsigned checks = 0, cycles = 0, raw_tag = 0;
    bool cta_was_held[ctas]{};
    bool agg_was_held = false;

    void verify(bool good, const char* why) {
        ++checks;
        if (!good)
            throw std::runtime_error(std::string(active ? active->name : "idle") + ": " + why +
                " at cycle " + std::to_string(cycles) + ", guard/PHY/writes " +
                std::to_string(p.guard_rsp) + "/" + std::to_string(p.phy_rsp) + "/" + std::to_string(p.rows_total));
    }
    template <typename Ready>
    void wait(Ready ready, const char* why) {
        for (unsigned n = 0; n < wait_cycles && !ready(); ++n) tick();
        verify(ready(), why);
    }
    void hold(unsigned n) { while (n--) tick(); }
    void offer(unsigned i) {
        verify(!queued && !dut.cmd_valid, "host replaced a pending owner");
        queued = &cases.at(i);
        dut.cmd_valid = 1;
        dut.cmd_tag = queued->tag;
        dut.cmd_cta_mask = mask;
        dut.cmd_source_base = source_base;
        dut.cmd_source_window_base = source_window_base;
        dut.cmd_source_window_end = queued->window_end();
        dut.cmd_input_bytes = frame_size;
        dut.cmd_lmem_base = queued->dst;
        dut.cmd_output_bytes = plain_size;
    }
    void accept_cta(unsigned submask) {
        dut.cta_ready = peer | submask;
        tick();
        dut.cta_ready = peer;
        verify((p.recipients & submask) == submask, "actual typed CTA record did not transfer to chosen mailbox");
    }

    void prove_delayed_checksum() {
        wait([&] { return p.rows_total == 8 && p.phy_req == source_slices.size(); },
             "the pure Adler physical token and all selected bank writes were not independently owed/accepted");
        verify(active && active->transfers() && pending[1] && pending[1]->beat == 11 && pending[1]->due == 0 &&
               p.expect == 1 && p.phy_rsp == 15 && p.guard_rsp == 15 && !p.source_retired && !p.done &&
               !dut.cta_valid && !dut.agg_valid, "Adler visibility was not caused solely by the held real media token");
        for (const unsigned q : {0u, 2u})
            for (unsigned row = active->dst / 32; row < active->dst / 32 + 4; ++row) {
                read_stock(q, row);
                ++p.causal;
                ++total.causal;
            }
        hold(8);
        verify(pending[1] && pending[1]->beat == 11 && !pending[1]->due && p.phy_rsp == 15 &&
               p.rows_total == 8 && !p.source_retired && !p.done && !dut.cta_valid && !dut.agg_valid,
               "provisional stock data was not read under the unpaid Adler token before any typed terminal");
        pending[1]->due = cycles + 1;
    }
    void observe_lifecycle() {
        if (dut.source_launch_fire) {
            verify(active && active->source_valid() && !p.source_started && !p.source_retired && !p.done,
                   "the guarded zlib child was launched without a permitted destination or more than once");
            ++p.source_started;
            ++total.source_launch;
        }
        if (dut.expect_fire) {
            verify(active && active->transfers() && p.source_started == 1 && p.guard_req == 1 &&
                   !p.expect && !p.source_retired && !p.done,
                   "CTA reservation did not follow the first real owned guarded READ, or preflight armed");
            ++p.expect;
            ++total.expect;
        }
        if (dut.source_retire_fire) {
            verify(active && active->source_valid() && p.source_started == 1 && !p.source_retired && !p.done &&
                   p.guard_req == active->reads() && p.guard_rsp == active->reads() &&
                   p.phy_req == active->reads() && p.phy_rsp == active->reads(),
                   "nested zlib source retired before actual owned backing input drained");
            if (active->transfers())
                verify(p.rows_total == 8 && p.causal == 8 && p.adler_hold >= 8 && !pending[0] && !pending[1],
                       "true source retirement preceded Adler-backed stock proof");
            else
                verify(!p.rows_total && !p.expect, "real source BAD_SPAN was not a no-arm media-free preflight");
            ++p.source_retired;
            ++total.source_retire;
        }
        if (dut.done_fire) {
            verify(active && !p.done && p.source_started == unsigned(active->source_valid()) &&
                   p.source_retired == p.source_started && p.expect == unsigned(active->transfers()) &&
                   p.rows_total == 8u * unsigned(active->transfers()),
                   "engine-independent typed terminal escaped real guarded source/stock debt");
            ++p.done;
            ++total.done;
        }
    }
    void observe_delivery() {
        const unsigned visible = dut.cta_valid;
        if (visible)
            verify(active && active->transfers() && p.done && !p.agg && visible == (mask & ~p.recipients),
                   "typed CTA offer went past accepted engine-independent terminal or replayed a mailbox");
        for (unsigned q = 0; q < ctas; ++q) {
            const unsigned bit = 1u << q;
            if (cta_was_held[q])
                verify(visible & bit, "held typed CTA event withdrew before acceptance");
            cta_was_held[q] = (visible & bit) && !(dut.cta_ready & bit);
            if (!(visible & bit)) continue;
            verify(dut.cta_tag[q] == active->tag && dut.cta_outcome[q] == active->outcome() &&
                   dut.cta_bytes[q] == active->committed(q),
                   "typed CTA mailbox lost actual tag/status or committed byte count");
            if (dut.cta_ready & bit) {
                p.recipients |= bit;
                ++total.cta_events;
                ++total.cta_by_id[q];
            } else {
                ++total.cta_hold;
            }
        }
        if (agg_was_held)
            verify(dut.agg_valid, "held aggregate withdrew before actual transfer");
        agg_was_held = dut.agg_valid && !dut.agg_ready;
        if (!dut.agg_valid) return;
        verify(active && p.done == 1 && !p.agg && !visible && p.recipients == active->delivered(),
               "typed aggregate appeared before the actual owned terminal and all required CTA handshakes");
        verify(dut.agg_tag == active->tag && dut.agg_cta_mask == mask && dut.agg_notified_mask == active->delivered() &&
               dut.agg_outcome == active->outcome() && dut.agg_status == active->status() &&
               dut.agg_codec_status == active->codec(),
               "aggregate hid actual BAD_ADLER or changed matching raw/typed status");
        verify(bool(dut.agg_source_valid) == active->source_valid() && dut.agg_source_status == active->source_status() &&
               dut.agg_zlib_status == active->codec() && dut.agg_raw_error == 0 &&
               dut.agg_source_transferred_bytes == (active->transfers() ? plain_size : 0) && !dut.agg_source_corrected,
               "source receipt did not reflect the real successful/failed zlib child or absent local preflight");
        for (unsigned q = 0; q < ctas; ++q)
            verify(dut.agg_bytes[q] == active->committed(q) && p.stock_bytes[q] == active->committed(q) &&
                   p.stock_rows[q] == active->rows_expected(q),
                   "aggregate changed completed physical stock write count or implied rollback");
        if (dut.agg_ready) {
            ++p.agg;
            ++total.aggregates;
            total.good += unsigned(active->kind == Kind::Good);
            total.bad_adler += unsigned(active->kind == Kind::BadAdler);
            total.preflight += unsigned(!active->transfers());
            total.queued += unsigned(queued != nullptr);
        } else {
            ++total.agg_hold;
        }
    }
    void observe_stock() {
        constexpr std::array<Word, 4> strobes{0xf0000000u, 0xffffffffu, 0xffffffffu, 0x0fffffffu};
        const unsigned fire = dut.bank_valid & dut.bank_ready;
        verify(dut.bank_fire == fire, "DMA handshakes did not match actual stock write edges");
        if (dut.bank_valid)
            verify(active && active->transfers() && p.expect && !p.done && p.guard_rsp &&
                   p.rows_total < 8 && dut.bank_valid == (p.rows_total & 1u ? 4u : 1u),
                   "bank offer was early/repeated or out of the true sparse CTA row-write order");
        for (unsigned q = 0; q < ctas; ++q) {
            const unsigned bit = 1u << q;
            if (!(fire & bit))
                verify(dut.bank_write_mask[q] == 0, "a nonaccepted stock row enabled real bank writes");
            if (!(dut.bank_valid & bit)) continue;
            const unsigned slot = p.stock_rows[q];
            verify(slot < 4 && dut.bank_row[q] == active->dst / 32 + slot &&
                   dut.bank_strb[q] == strobes[slot],
                   "actual stock row address or exact contained first/middle/final byte strobes differ");
            const auto bytes = unpack<32>(dut.bank_data[q]);
            const unsigned row = dut.bank_row[q];
            unsigned enables = 0, nbytes = 0;
            for (unsigned b = 0; b < bytes.size(); ++b)
                if (strobes[slot] & (Word{1} << b)) {
                    const unsigned index = row*32 + b - active->dst;
                    verify(index < plain_size && bytes[b] == payload(index),
                           "actual provisional row payload differs from independent decoded stored member");
                    if (fire & bit) image[q][row][b] = payload(index);
                    enables |= 1u << (b / 8);
                    ++nbytes;
                }
            if (fire & bit) {
                verify(dut.bank_write_mask[q] == enables && nbytes, "true per-bank write enables disagree with byte strobe");
                ++p.stock_rows[q];
                ++p.rows_total;
                p.stock_bytes[q] += nbytes;
                ++total.writes;
                ++total.rows_by_cta[q];
                total.written += nbytes;
            }
        }
    }
    void observe_guard() {
        if (dut.guard_rsp_valid) {
            const unsigned i = p.guard_rsp;
            verify(active && active->transfers() && i < active->reads() && i < p.phy_rsp && i < p.guard_req &&
                   dut.guard_rsp_tag == read_tag && dut.guard_rsp_op == 0 &&
                   !dut.guard_rsp_error && !dut.guard_rsp_corrected &&
                   unpack<64>(dut.guard_rsp_data) == expected_beat(source_slices[i] >> 6, active->kind == Kind::BadAdler),
                   "guard payload/status or ownership did not come from real PHY success and independently seeded media");
            if (dut.guard_rsp_ready) {
                ++p.guard_rsp;
                ++total.guard_returns;
            }
        }
        if (dut.guard_req_valid) {
            const unsigned i = p.guard_req;
            verify(active && active->transfers() && p.source_started && i < active->reads() &&
                   dut.guard_req_tag == read_tag && dut.guard_req_op == 0 && dut.guard_req_strobe == 0 &&
                   unpack<64>(dut.guard_req_data) == Beat{} && dut.guard_req_beat == (source_slices[i] >> 6),
                   "source offered a nonfixture guarded READ, WRITE, or preflight media operation");
            if (dut.guard_req_ready) {
                ++p.guard_req;
                ++total.guard;
            }
        }
    }

    void drive_phy() {
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < 2; ++lane) {
            const unsigned bit = 1u << lane;
            if ((cycles + 2*lane) % 5 != 1) dut.phy_cmd_ready |= bit;
            if (pending[lane] && pending[lane]->due && pending[lane]->due <= cycles) {
                dut.phy_cpl_valid |= bit;
                dut.phy_cpl_token[lane] = pending[lane]->token;
                pack<72>(dut.phy_cpl_rcode[lane], code[code_index(pending[lane]->beat, active->kind == Kind::BadAdler)]);
            }
        }
    }
    void observe_phy() {
        for (unsigned lane = 0; lane < 2; ++lane) {
            const unsigned bit = 1u << lane;
            if (pending[lane] && pending[lane]->beat == 11 &&
                (!pending[lane]->due || cycles < pending[lane]->due)) {
                verify(active && active->transfers() && lane == 1 && p.phy_rsp == 15 && p.guard_rsp == 15 &&
                       !dut.source_retire_fire && !dut.done_fire && !dut.cta_valid && !dut.agg_valid,
                       "owned pure Adler PHY token still held but source/terminal/mailbox proceeded");
                if (p.rows_total == 8) {
                    ++p.adler_hold;
                    ++total.trailer_hold;
                }
            }
            if (dut.phy_cpl_valid & dut.phy_cpl_ready & bit) {
                verify(active && pending[lane] && pending[lane]->ordinal == p.phy_rsp &&
                       dut.phy_cpl_token[lane] == pending[lane]->token && !(dut.phy_cpl_error & bit) &&
                       unpack<72>(dut.phy_cpl_rcode[lane]) ==
                           code[code_index(pending[lane]->beat, active->kind == Kind::BadAdler)],
                       "actual PHY retirement did not use the exact matched clean encoded backing token");
                if (pending[lane]->beat == 11) {
                    verify(lane == 1 && p.rows_total == 8 && p.causal == 8 && p.adler_hold >= 8 &&
                           !p.source_retired && !p.done && !dut.cta_valid && !dut.agg_valid,
                           "real Adler token did not retire after all provisional stock writes and causal readbacks");
                    ++total.trailer_ack;
                }
                pending[lane].reset();
                ++p.phy_rsp;
                ++total.phy_returns;
            }
            if (!(dut.phy_cmd_valid & bit)) continue;
            verify(dut.phy_cmd_op[lane] != 3, "guarded source unexpectedly offered a HBM WRITE");
            if (dut.phy_cmd_op[lane] != 2) continue;
            const unsigned i = p.phy_req;
            const Word beat = (((Word(dut.phy_cmd_row[lane]) * 8 + dut.phy_cmd_bank[lane]) * 64 +
                                dut.phy_cmd_col[lane]) * 2) + lane;
            verify(active && active->transfers() && i < active->reads() && i < p.guard_req &&
                   beat == (source_slices[i] >> 6) && !pending[lane] && beat >= 9 && beat <= 11,
                   "actual physical CAS offered extra/wrong channel or replaced a still-held token");
            if (dut.phy_cmd_ready & bit) {
                pending[lane] = PendingPhy{i, beat, dut.phy_cmd_token[lane], beat == 11 ? 0u : cycles + 3 + i % 3};
                ++p.phy_req;
                ++total.phy;
                ++total.lanes[lane];
                ++total.beat_reads[beat - 9];
            }
        }
    }

    StockRsp tick() {
        verify(cycles < max_cycles, "bounded real zlib CTA fixture exceeded model watchdog");
        dut.clk = 0;
        drive_phy();
        dut.eval();
        verify(!dut.service_guard_protocol_fault && !dut.receiver_protocol_fault &&
               !dut.dispatch_protocol_fault && !dut.store_protocol_fault && !dut.guard_protocol_fault &&
               !dut.phy_protocol_fault && !dut.refresh_overdue,
               "legitimate codec/preflight die-local status raised a guard/receiver/store/PHY protocol diagnostic");
        const bool launch = dut.cmd_valid && dut.cmd_ready;
        verify(bool(dut.cmd_valid) == (queued != nullptr) && bool(dut.launch_fire) == launch,
               "public command edge differed from exact joined service launch");
        if (queued)
            verify(dut.cmd_tag == queued->tag && dut.cmd_cta_mask == mask && dut.cmd_source_base == source_base &&
                   dut.cmd_source_window_base == source_window_base && dut.cmd_source_window_end == queued->window_end() &&
                   dut.cmd_input_bytes == frame_size && dut.cmd_lmem_base == queued->dst && dut.cmd_output_bytes == plain_size,
                   "queued descriptor changed while waiting for authentic previous aggregate");
        if (active)
            verify(!dut.cmd_ready && !launch, "next descriptor refilled before actual prior aggregate transfer");

        observe_lifecycle();
        observe_delivery();
        observe_stock();
        observe_guard();
        observe_phy();

        StockRsp rsp{unsigned(dut.lsu_valid & dut.lsu_ready), unsigned(dut.lsu_rsp_valid & dut.lsu_rsp_ready)};
        for (unsigned q = 0; q < ctas; ++q)
            if (rsp.replies & (1u << q)) {
                verify(rsp.replies == (1u << q), "unexpected simultaneous independent stock replies");
                rsp.tag = dut.lsu_rsp_tag[q];
                rsp.lanes = dut.lsu_rsp_mask[q];
                rsp.bytes = unpack<32>(dut.lsu_rsp_data[q]);
            }
        dut.clk = 1;
        dut.eval();
        ++cycles;
        if (active && p.agg) active = nullptr;
        if (launch) {
            verify(!active && queued && !pending[0] && !pending[1],
                   "launch overlapped true previous owner or media responses");
            active = queued;
            queued = nullptr;
            p = {};
            dut.cmd_valid = 0;
            ++total.launch;
        }
        return rsp;
    }

    unsigned stock_request(unsigned q, unsigned row, bool write, const Row& bytes) {
        const unsigned bit = 1u << q;
        const unsigned tag = raw_tag++ & 255u;
        dut.lsu_valid = bit;
        dut.lsu_write = write;
        dut.lsu_row = row;
        dut.lsu_tag = tag;
        pack<32>(dut.lsu_wdata, bytes);
        for (unsigned n = 0; n < 120; ++n)
            if (tick().requests == bit) {
                dut.lsu_valid = 0;
                return tag;
            }
        verify(false, "independent real stock LSU request did not transfer");
        return 0;
    }
    void read_stock(unsigned q, unsigned row) {
        const unsigned tag = stock_request(q, row, false, Row{});
        const unsigned bit = 1u << q;
        wait([&] { return bool(dut.lsu_rsp_valid & bit); }, "independent actual stock payload not presented");
        dut.lsu_rsp_ready = bit;
        const auto rsp = tick();
        dut.lsu_rsp_ready = 0;
        verify(rsp.replies == bit && rsp.tag == tag && rsp.lanes == 0xf && rsp.bytes == image[q][row],
               "physical stock LSU bytes, untouched neighbor, unselected CTA or memory-boundary canary differs");
        ++total.readbacks;
    }
    void verify_totals() {
        verify(!active && !queued && !pending[0] && !pending[1] &&
               total.launch == 4 && total.source_launch == 3 && total.source_retire == 3 &&
               total.expect == 2 && total.done == 4 && total.cta_events == 4 &&
               total.cta_by_id == std::array<unsigned, 3>{2,0,2} && total.aggregates == 4 &&
               total.good == 1 && total.bad_adler == 1 && total.preflight == 2 && total.queued == 3 &&
               total.cta_hold >= 32 && total.agg_hold >= 32,
               "actual required typed owners, source/preflight terminals or hold counters differ");
        verify(total.guard == 32 && total.guard_returns == 32 && total.phy == 32 && total.phy_returns == 32 &&
               total.lanes == std::array<unsigned, 2>{16,16} && total.beat_reads == std::array<unsigned, 3>{14,16,2} &&
               total.trailer_ack == 2 && total.trailer_hold >= 16,
               "the real dual-lane aligned guarded media/trailer workload differs");
        verify(total.writes == 16 && total.written == 384 && total.rows_by_cta == std::array<unsigned, 3>{8,0,8} &&
               total.seeds == 63 && total.readbacks == 79 && total.causal == 16,
               "actual full valid and failed-provisional stock writes/readbacks differed");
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
    } catch (const std::exception& error) {
        std::cerr << "test_dxa_v2_zlib_cta_service: " << error.what() << '\n';
        return 1;
    }
}

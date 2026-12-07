// SPDX-License-Identifier: Apache-2.0
#include "Vtb_dxa_v2_zlib_cta_service_top.h"
#include <verilated.h>
#include <array>
#include <cstdint>
#include <iostream>
#include <initializer_list>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Byte = std::uint8_t;
using Word = std::uint32_t;
using Row = std::array<Byte,32>;
using Beat = std::array<Byte,64>;
using Code = std::array<Byte,72>;
constexpr unsigned selected = 5, unselected = 2, read_tag = 0xd0, fail_index = 11;
constexpr unsigned frame_size = 107, output_size = 96, held_drain_cycles = 128, max_cycles = 10000;
constexpr Word source = 0x259, begin_window = 0x240, end_window = 0x300;
constexpr std::array<Word,16> reads{0x259,0x25a,0x25c,0x260,0x268,0x270,0x278,0x280,
                                    0x288,0x290,0x298,0x2a0,0x2a8,0x2b0,0x2b8,0x2c0};
static_assert(reads[fail_index] - source - 7 == 64);
constexpr std::array<unsigned,12> witness_rows{8,9,10,11,12,13,16,17,18,19,20,21};
constexpr std::array<Byte,7> envelope_open{0x78,0x01,0x01,0x60,0x00,0x9f,0xff};
constexpr std::array<Byte,4> checksum{0xbc,0xf8,0x30,0xb1};
// P21's already verified clean encoded backing, low wire byte first.
// Even the failed READ returns the ordinary clean codeword with its real
// lane/token and error bit. This test never corrupts an encoded word.
constexpr std::array<const char*,3> media{
    "95a23a88fc9945a11a5eaa2b99debb67835e933314aab0dd39e5825a8b2fa00018c0e77f"
    "cf226e174193e537940627778053a5f789384cab600965b7c91b5c06a069927789db2d00",
    "c4a4721b499bed3f2486297b045badff11c8c42d648d6dbfd123ec0e226d967f91e3b590"
    "cf26761f51a3f587b48cab7f8863b5c79958ccaf68117587d9abfc06a4719a4799ebbd20",
    "6b0b1f26ecbb67835e95a23a88fc9945a11a583b05bb92ff1bc7c6933314aab0dd39e582"
    "c78867555633dfbb4f0c8076447411fd990bc29941f70a7793ffb7099150e62855b1ddf3"
};
struct Job {
    const char* name;
    unsigned tag, dst;
    bool fail;
    constexpr unsigned rd_budget() const { return fail ? fail_index + 1 : reads.size(); }
    constexpr unsigned source_bytes() const { return fail ? 64 : output_size; }
    constexpr unsigned committed() const { return fail ? 36 : output_size; }
    constexpr unsigned stock_rows() const { return fail ? 2 : 4; }
    constexpr unsigned status() const { return fail ? 3 : 0; }
    constexpr unsigned outcome() const { return fail ? 2 : 0; }
};
constexpr std::array<Job,2> jobs{{{"matched-media-error",0x45,0x13c,true},
                                 {"fresh-good-recovery",0xb7,0x23c,false}}};

constexpr Byte plain(unsigned i) { return static_cast<Byte>((73u*i + 0x29u) & 255u); }
Byte media_byte(Word a) {
    if (a < source || a - source >= frame_size) return static_cast<Byte>((a * 113u) ^ (a >> 4) ^ 0x47u);
    unsigned i = a - source;
    if (i < envelope_open.size()) return envelope_open.at(i);
    i -= envelope_open.size();
    return i < output_size ? plain(i) : checksum.at(i - output_size);
}
Beat media_data(Word beat) {
    Beat out{};
    for (unsigned b = 0; b < out.size(); ++b) out[b] = media_byte(beat*64u+b);
    return out;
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


struct Flight { unsigned ordinal, beat, token, due; };
struct StockSample { unsigned request, response, tag = 0, mask = 0; Row data{}; };
struct Live {
    unsigned source_start = 0, initial_expect = 0, source_finish = 0, done = 0, ctas = 0, agg = 0;
    unsigned guard_req = 0, guard_rsp = 0, phy_req = 0, phy_rsp = 0, phy_error = 0, guard_error = 0;
    unsigned banks = 0, causal = 0, hold_after_writes = 0;
    std::array<unsigned,3> bank_rows{}, committed{};
};
struct Counts {
    unsigned commands = 0, source_started = 0, source_finished = 0, expectations = 0, done = 0, aggregates = 0;
    unsigned ctas = 0, good = 0, failed = 0, queued = 0, cta_hold = 0, agg_hold = 0;
    unsigned guard_req = 0, guard_rsp = 0, guard_error = 0, phy_req = 0, phy_rsp = 0, phy_error = 0;
    unsigned banks = 0, lanes_written = 0, seeded = 0, stock_reads = 0, causal = 0, fail_hold = 0;
    std::array<unsigned,2> lane{};
    std::array<unsigned,3> beats{};
};

class Bench {
public:
    Bench() {
        for (unsigned i = 0; i < media.size(); ++i) backing[i] = code_from_hex(media[i]);
        verify(media_byte(reads[fail_index]-1) == 0x20 && media_byte(reads[fail_index]) == 0x69,
               "fault slice is not immediately after exactly 64 known raw bytes");
        dut.clk = 0;
        dut.reset = 1;
        dut.cmd_valid = dut.cmd_tag = dut.cmd_cta_mask = 0;
        dut.cmd_source_base = dut.cmd_source_window_base = dut.cmd_source_window_end = 0;
        dut.cmd_input_bytes = dut.cmd_output_bytes = dut.cmd_lmem_base = 0;
        dut.cta_ready = unselected;
        dut.agg_ready = 0;
        dut.lsu_valid = dut.lsu_write = dut.lsu_row = dut.lsu_tag = dut.lsu_rsp_ready = 0;
        pack<32>(dut.lsu_wdata, Row{});
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned i = 0; i < 2; ++i) {
            dut.phy_cpl_token[i] = 0;
            pack<72>(dut.phy_cpl_rcode[i], Code{});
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
        for (unsigned q = 0; q < memory.size(); ++q)
            for (unsigned row : witness_rows) {
                auto& bytes = memory[q][row];
                for (unsigned b = 0; b < bytes.size(); ++b)
                    bytes[b] = static_cast<Byte>((29*q + 67*row + 13*b) ^ 0x5d);
                stock_request(q,row,true,bytes);
                ++total.seeded;
            }
        offer(0);
        wait([&] { return current == &jobs[0]; }, "first live owner not accepted");
        offer(1); // Remains offered through error, independent CTA holds and aggregate hold.
        hold_fault();
        complete_held();
        wait([&] { return current == &jobs[1]; }, "fresh job did not launch after failed owner retired");
        complete_held(); // No shared reset: exercise the actual drained child again.
        for (unsigned q = 0; q < memory.size(); ++q)
            for (unsigned row : witness_rows) read_stock(q,row);
        hold(4);
        totals();
    }

    void report() const {
        std::cout << "PASS dxa_v2_zlib_cta_media_fault checks=" << checks << " cycles=" << cycles
                  << " launches=" << total.commands << " source_launches=" << total.source_started
                  << " source_retires=" << total.source_finished << " expects=" << total.expectations << " done=" << total.done
                  << " cta_events=" << total.ctas << " aggregates=" << total.aggregates
                  << " failed=" << total.failed << " recovered=" << total.good << " queued=" << total.queued
                  << " guard_reads=" << total.guard_req << " guard_returns=" << total.guard_rsp << " guard_errors=" << total.guard_error
                  << " phy_reads=" << total.phy_req << " phy_returns=" << total.phy_rsp << " phy_errors=" << total.phy_error
                  << " lane0=" << total.lane[0] << " lane1=" << total.lane[1]
                  << " beat9=" << total.beats[0] << " beat10=" << total.beats[1] << " beat11=" << total.beats[2]
                  << " stock_writes=" << total.banks << " written_lanes=" << total.lanes_written
                  << " seeds=" << total.seeded << " stock_reads=" << total.stock_reads << " causal_reads=" << total.causal
                  << " media_hold=" << total.fail_hold << " cta_hold=" << total.cta_hold << " agg_hold=" << total.agg_hold << '\n';
    }

private:
    Vtb_dxa_v2_zlib_cta_service_top dut;
    std::array<Code,3> backing{};
    std::array<std::array<Row,128>,3> memory{};
    std::array<std::optional<Flight>,2> phy{};
    const Job* current = nullptr;
    const Job* waiting = nullptr;
    Live p{};
    Counts total{};
    unsigned cycles = 0, checks = 0, lsu_tag = 0, held_ctas = 0;
    bool held_agg = false;

    void verify(bool ok, const char* why) {
        ++checks;
        if (!ok) throw std::runtime_error(std::string(current ? current->name : "idle") + ": " + why +
            " at cycle " + std::to_string(cycles) + ", guard/PHY/stock " +
            std::to_string(p.guard_rsp) + "/" + std::to_string(p.phy_rsp) + "/" + std::to_string(p.banks));
    }
    template <typename Ready> void wait(Ready ready, const char* why) {
        for (unsigned n = 0; n < 2800 && !ready(); ++n) tick();
        verify(ready(), why);
    }
    void hold(unsigned n) { while (n--) tick(); }
    void offer(unsigned i) {
        verify(!waiting && !dut.cmd_valid, "host replaced an unaccepted descriptor");
        waiting = &jobs.at(i);
        dut.cmd_valid = 1;
        dut.cmd_cta_mask = selected;
        dut.cmd_tag = waiting->tag;
        dut.cmd_lmem_base = waiting->dst;
        dut.cmd_output_bytes = output_size;
        dut.cmd_source_base = source;
        dut.cmd_source_window_base = begin_window;
        dut.cmd_source_window_end = end_window;
        dut.cmd_input_bytes = frame_size;
    }
    bool fault_held() const { return phy[0] && phy[0]->ordinal == fail_index && !phy[0]->due; }
    void hold_fault() {
        wait([&] { return fault_held() && p.banks == 4; }, "physical 12th READ and complete earlier stock rows did not overlap");
        verify(p.guard_req == 12 && p.guard_rsp == 11 && p.phy_req == 12 && p.phy_rsp == 11 &&
               p.committed == std::array<unsigned,3>{36,0,36} &&
               !p.source_finish && !p.done && !dut.cta_valid && !dut.agg_valid,
               "real matched error token was not pending after exactly the durable first two rows");
        for (unsigned q : {0u,2u})
            for (unsigned row : {9u,10u,11u}) {
                read_stock(q,row);
                ++p.causal;
                ++total.causal;
            }
        // No further input can enter with this token owed. Leave time for
        // all previously fetched body bytes to drain into the partial row.
        // The exact 64-byte count is checked on the real typed source receipt.
        hold(held_drain_cycles);
        verify(fault_held() && p.guard_req == 12 && p.phy_rsp == 11 && p.banks == 4 &&
               !p.source_finish && !p.done, "held READ produced terminal, new input or extra stock writes");
        phy[0]->due = cycles + 1;
    }
    void complete_held() {
        wait([&] { return dut.cta_valid == selected; }, "actual owned typed CTA receipts missing");
        hold(4);
        dut.cta_ready = unselected | 4u;
        tick();
        dut.cta_ready = unselected;
        verify(p.ctas == 4 && dut.cta_valid == 1 && !dut.agg_valid, "sibling CTA did not independently remain held");
        hold(5);
        dut.cta_ready = unselected | 1u;
        tick();
        dut.cta_ready = unselected;
        wait([&] { return bool(dut.agg_valid); }, "owned aggregate missing after held CTA deliveries");
        hold(8);
        dut.agg_ready = 1;
        tick();
        dut.agg_ready = 0;
        verify(!current && p.agg == 1, "actual aggregate did not close exactly the held owner");
    }

    void check_lifecycle() {
        if (dut.source_launch_fire) {
            verify(current && !p.source_start, "unowned or duplicate real source launch");
            ++p.source_start; ++total.source_started;
        }
        if (dut.expect_fire) {
            verify(current && p.source_start && p.guard_req == 1 && !p.initial_expect,
                   "typed CTA expectation did not come from first actual guarded READ");
            ++p.initial_expect; ++total.expectations;
        }
        if (dut.source_retire_fire) {
            verify(current && p.source_start && !p.source_finish && p.initial_expect &&
                   p.guard_req == current->rd_budget() && p.guard_rsp == p.guard_req && p.phy_rsp == p.guard_req &&
                   p.guard_error == unsigned(current->fail) && p.phy_error == p.guard_error &&
                   !phy[0] && !phy[1] && (!current->fail || p.banks == 4),
                   "child retired before matching real media or the failed owner's selected stock prefix");
            ++p.source_finish; ++total.source_finished;
        }
        if (dut.done_fire) {
            verify(current && p.source_finish == 1 && !p.done && p.banks == 2*current->stock_rows(),
                   "typed store completion escaped the real drained nested source or outstanding stock writes");
            ++p.done; ++total.done;
        }
    }
    void check_delivery() {
        const unsigned show = dut.cta_valid;
        verify((show & held_ctas) == held_ctas && (!held_agg || dut.agg_valid),
               "held CTA or aggregate result withdrew before its real transfer");
        held_ctas = show & ~dut.cta_ready;
        held_agg = dut.agg_valid && !dut.agg_ready;
        if (show)
            verify(current && p.done == 1 && !p.agg && show == (selected & ~p.ctas),
                   "mailbox returned before true owned terminal or repeated a recipient");
        for (unsigned q = 0; q < 3; ++q) {
            const unsigned bit = 1u << q;
            if (!(show & bit)) continue;
            verify(dut.cta_tag[q] == current->tag && dut.cta_outcome[q] == current->outcome(),
                   "mailbox did not preserve matching typed media failure or clean retry");
            verify(dut.cta_bytes[q] == current->committed(),
                   "typed CTA durable count replaced actual committed bytes with a provisional or fabricated prefix");
            if (dut.cta_ready & bit) { p.ctas |= bit; ++total.ctas; }
            else ++total.cta_hold;
        }
        if (!dut.agg_valid) return;
        verify(current && p.done == 1 && !p.agg && !show && p.ctas == selected &&
               dut.agg_tag == current->tag && dut.agg_cta_mask == selected && dut.agg_notified_mask == selected &&
               dut.agg_outcome == current->outcome() && dut.agg_status == current->status() &&
               dut.agg_codec_status == 0, "aggregate hid genuine GMEM_ERROR or changed complete clean identity");
        verify(dut.agg_source_valid && dut.agg_source_status == current->status() && !dut.agg_zlib_status &&
               !dut.agg_raw_error && !dut.agg_source_corrected && dut.agg_source_transferred_bytes == current->source_bytes(),
               "actual child receipt did not report exactly 64 provisional bytes on media error or full 96 after recovery");
        for (unsigned q = 0; q < 3; ++q) {
            const unsigned expected = (selected & (1u << q)) ? current->committed() : 0;
            verify(dut.agg_bytes[q] == expected && p.committed[q] == expected,
                   "aggregate prefix did not match the true selected stock write debt");
        }
        if (dut.agg_ready) {
            ++p.agg; ++total.aggregates;
            total.good += unsigned(!current->fail); total.failed += unsigned(current->fail);
            total.queued += unsigned(waiting != nullptr);
        } else ++total.agg_hold;
    }
    void check_banks() {
        constexpr std::array<Word,4> strobes{0xf0000000u,0xffffffffu,0xffffffffu,0x0fffffffu};
        const unsigned fire = dut.bank_valid & dut.bank_ready;
        verify(fire == dut.bank_fire, "stock write monitor is not its actual accepted bank edge");
        if (dut.bank_valid)
            verify(current && p.initial_expect && !p.done && (!current->fail || !p.source_finish) &&
                   p.banks < 2 * current->stock_rows() && dut.bank_valid == ((p.banks & 1u) ? 4u : 1u),
                   "stock offered a new row after failure or leaked an unsealed partial row");
        for (unsigned q = 0; q < 3; ++q) {
            const unsigned bit = 1u << q;
            if (!(fire & bit))
                verify(!dut.bank_write_mask[q], "unselected/unaccepted lane enabled a bank write");
            if (!(dut.bank_valid & bit)) continue;
            const unsigned ordinal = p.bank_rows[q], row = dut.bank_row[q];
            verify(ordinal < current->stock_rows() && row == current->dst/32 + ordinal &&
                   dut.bank_strb[q] == strobes[ordinal], "actual stock row/address/strobe mismatch");
            const auto bytes = unpack<32>(dut.bank_data[q]);
            unsigned enables = 0, count = 0;
            for (unsigned b = 0; b < bytes.size(); ++b) if (strobes[ordinal] & (Word{1} << b)) {
                const unsigned offset = row*32 + b - current->dst;
                verify(offset < current->committed() && bytes[b] == plain(offset),
                       "physical row bytes differ from independent durable prefix");
                enables |= 1u << (b/8);
                ++count;
                if (fire & bit) memory[q][row][b] = plain(offset);
            }
            if (fire & bit) {
                verify(dut.bank_write_mask[q] == enables, "actual byte strobes and bank grants disagree");
                ++p.bank_rows[q]; ++p.banks; ++total.banks;
                p.committed[q] += count; total.lanes_written += count;
            }
        }
    }
    void check_guard() {
        if (dut.guard_rsp_valid) {
            const unsigned i = p.guard_rsp;
            verify(current && i < current->rd_budget() && i < p.phy_rsp && i < p.guard_req &&
                   dut.guard_rsp_op == 0 && dut.guard_rsp_tag == read_tag && !dut.guard_rsp_corrected,
                   "guard changed the actual owned READ identity or flagged unexpected ECC correction");
            const bool error = current->fail && i == fail_index;
            verify(bool(dut.guard_rsp_error) == error && unpack<64>(dut.guard_rsp_data) ==
                   (error ? Beat{} : media_data(reads[i] >> 6)),
                   "matching physical media error was not delivered as a zero-data owned guard error");
            if (dut.guard_rsp_ready) {
                ++p.guard_rsp; ++total.guard_rsp;
                p.guard_error += unsigned(error); total.guard_error += unsigned(error);
            }
        }
        if (!dut.guard_req_valid) return;
        const unsigned i = p.guard_req;
        verify(current && p.source_start && !p.source_finish && i < current->rd_budget(),
               "source offered a later guard READ while its failed token was held or after terminal");
        verify(dut.guard_req_op == 0 && dut.guard_req_tag == read_tag &&
               dut.guard_req_beat == (reads[i] >> 6) && dut.guard_req_strobe == 0 &&
               unpack<64>(dut.guard_req_data) == Beat{}, "guard offered wrong physical beat, tag, or not a pure READ");
        if (dut.guard_req_ready) { ++p.guard_req; ++total.guard_req; }
    }
    void drive_phy() {
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned c = 0; c < 2; ++c) {
            const unsigned bit = 1u << c;
            if ((cycles + 2*c) % 5 != 1) dut.phy_cmd_ready |= bit;
            if (!phy[c] || !phy[c]->due || phy[c]->due > cycles) continue;
            dut.phy_cpl_valid |= bit;
            if (current->fail && phy[c]->ordinal == fail_index) dut.phy_cpl_error |= bit;
            dut.phy_cpl_token[c] = phy[c]->token;
            pack<72>(dut.phy_cpl_rcode[c], backing.at(phy[c]->beat - 9));
        }
    }
    void check_phy() {
        if (fault_held() && p.banks == 4) {
            verify(p.phy_req == 12 && p.phy_rsp == 11 && p.guard_req == 12 && p.guard_rsp == 11 &&
                   !p.source_finish && !p.done && !dut.bank_valid && !dut.cta_valid && !dut.agg_valid,
                   "held genuine error token allowed media/stock/consumer work past the owned prefix");
            ++p.hold_after_writes; ++total.fail_hold;
        }
        for (unsigned c = 0; c < 2; ++c) {
            const unsigned bit = 1u << c;
            if (dut.phy_cpl_valid & dut.phy_cpl_ready & bit) {
                verify(current && phy[c] && phy[c]->ordinal == p.phy_rsp && dut.phy_cpl_token[c] == phy[c]->token &&
                       unpack<72>(dut.phy_cpl_rcode[c]) == backing.at(phy[c]->beat - 9),
                       "actual PHY token/clean encoded data mismatch");
                const bool error = current->fail && phy[c]->ordinal == fail_index;
                verify(bool(dut.phy_cpl_error & bit) == error, "genuine media error moved to wrong accepted token/lane");
                if (error)
                    verify(c == 0 && phy[c]->beat == 10 && p.causal == 6 && p.hold_after_writes >= held_drain_cycles &&
                           p.committed == std::array<unsigned,3>{36,0,36} && !p.source_finish && !p.done,
                           "actual matched error did not follow committed prefix and independent held sentinel readbacks");
                phy[c].reset();
                ++p.phy_rsp; ++total.phy_rsp;
                p.phy_error += unsigned(error); total.phy_error += unsigned(error);
            }
            if (!(dut.phy_cmd_valid & bit)) continue;
            verify(dut.phy_cmd_op[c] != 3, "real input source unexpectedly offered PHYSICAL WRITE");
            if (dut.phy_cmd_op[c] != 2) continue;
            const unsigned i = p.phy_req;
            const Word beat = (((Word(dut.phy_cmd_row[c]) * 8 + dut.phy_cmd_bank[c]) * 64 + dut.phy_cmd_col[c]) * 2) + c;
            verify(current && i < current->rd_budget() && i < p.guard_req && !phy[c] && beat == (reads[i] >> 6),
                   "actual PHY READ was late, extra, misrouted or overlapped owed token");
            if (dut.phy_cmd_ready & bit) {
                phy[c] = Flight{i,beat,dut.phy_cmd_token[c],current->fail && i == fail_index ? 0u : cycles+3+i%3};
                ++p.phy_req; ++total.phy_req; ++total.lane[c]; ++total.beats.at(beat-9);
            }
        }
    }

    StockSample tick() {
        verify(cycles < max_cycles, "fixed media error/recovery workload exceeded cycle cap");
        dut.clk = 0;
        drive_phy();
        dut.eval();
        verify(!dut.service_guard_protocol_fault && !dut.receiver_protocol_fault && !dut.dispatch_protocol_fault &&
               !dut.store_protocol_fault && !dut.guard_protocol_fault && !dut.phy_protocol_fault && !dut.refresh_overdue,
               "real matched media failure raised an unrelated protocol or PHY fault");
        const bool launch = dut.cmd_valid && dut.cmd_ready;
        verify(bool(dut.cmd_valid) == (waiting != nullptr) && bool(dut.launch_fire) == launch,
               "external command did not match true joined launch");
        if (waiting)
            verify(dut.cmd_tag == waiting->tag && dut.cmd_lmem_base == waiting->dst &&
                   dut.cmd_cta_mask == selected && dut.cmd_source_base == source &&
                   dut.cmd_source_window_base == begin_window && dut.cmd_source_window_end == end_window &&
                   dut.cmd_input_bytes == frame_size && dut.cmd_output_bytes == output_size,
                   "queued job changed before actual acceptance");
        if (current)
            verify(!dut.cmd_ready && !launch, "new command refilled while prior held failure/CTA debt was live");
        check_lifecycle();
        check_delivery();
        check_banks();
        check_guard();
        check_phy();

        StockSample s{unsigned(dut.lsu_valid & dut.lsu_ready),unsigned(dut.lsu_rsp_valid & dut.lsu_rsp_ready)};
        for (unsigned q = 0; q < 3; ++q) if (s.response & (1u << q)) {
            verify(s.response == (1u << q), "unexpected simultaneous stock read receipts");
            s.tag = dut.lsu_rsp_tag[q];
            s.mask = dut.lsu_rsp_mask[q];
            s.data = unpack<32>(dut.lsu_rsp_data[q]);
        }
        dut.clk = 1;
        dut.eval();
        ++cycles;
        if (current && p.agg) current = nullptr;
        if (launch) {
            verify(!current && waiting && !phy[0] && !phy[1],
                   "true next launch overlapped unresolved owner/physical token");
            current = waiting; waiting = nullptr; p = {};
            dut.cmd_valid = 0;
            ++total.commands;
        }
        return s;
    }
    unsigned stock_request(unsigned q, unsigned row, bool wr, const Row& data) {
        const unsigned bit = 1u << q, tag = lsu_tag++ & 255u;
        dut.lsu_valid = bit;
        dut.lsu_write = wr;
        dut.lsu_row = row;
        dut.lsu_tag = tag;
        pack<32>(dut.lsu_wdata,data);
        for (unsigned n = 0; n < 120; ++n) if (tick().request == bit) {
            dut.lsu_valid = 0;
            return tag;
        }
        verify(false, "independent real LSU request never accepted");
        return 0;
    }
    void read_stock(unsigned q, unsigned row) {
        const unsigned tag = stock_request(q,row,false,Row{}), bit = 1u << q;
        wait([&] { return bool(dut.lsu_rsp_valid & bit); }, "real stock row readback did not materialize");
        dut.lsu_rsp_ready = bit;
        const auto s = tick();
        dut.lsu_rsp_ready = 0;
        verify(s.response == bit && s.tag == tag && s.mask == 15 && s.data == memory[q][row],
               "physical LSU readback changed durable bytes, the staged row sentinel or the unselected CTA");
        ++total.stock_reads;
    }
    void totals() {
        verify(!current && !waiting && !phy[0] && !phy[1] && !held_ctas && !held_agg &&
               total.commands == 2 && total.source_started == 2 && total.source_finished == 2 &&
               total.expectations == 2 && total.done == 2 && total.ctas == 4 && total.aggregates == 2 &&
               total.failed == 1 && total.good == 1 && total.queued == 1 &&
               total.cta_hold >= 26 && total.agg_hold >= 16,
               "real typed media failure and fresh full recovery workload differs");
        verify(total.guard_req == 28 && total.guard_rsp == 28 && total.guard_error == 1 &&
               total.phy_req == 28 && total.phy_rsp == 28 && total.phy_error == 1 &&
               total.lane == std::array<unsigned,2>{13,15} && total.beats == std::array<unsigned,3>{14,13,1},
               "actual guard/PHY accepted counts did not match a single real 12th-slice failure and later full read");
        verify(total.banks == 12 && total.lanes_written == 264 && total.seeded == 36 &&
               total.stock_reads == 42 && total.causal == 6 && total.fail_hold >= held_drain_cycles,
               "actual stock prefix or independent sentinel/held-failure readback workload differs");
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
        std::cerr << "test_dxa_v2_zlib_cta_media_fault: " << error.what() << '\n';
        return 1;
    }
}

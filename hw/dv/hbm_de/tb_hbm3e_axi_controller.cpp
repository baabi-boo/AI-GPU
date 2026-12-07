// SPDX-License-Identifier: Apache-2.0
#include "Vtb_hbm3e_axi_controller_top.h"
#include "verilated.h"

#include <array>
#include <cstdint>
#include <deque>
#include <iostream>
#include <map>
#include <optional>
#include <set>
#include <stdexcept>
#include <vector>

namespace {
enum Op { ACT, PRE, RD, WR, REF };
using Beat = std::array<uint32_t, 16>;
using Code = std::array<uint32_t, 18>;
constexpr unsigned beat_bytes = 64;
constexpr uint64_t full_strobe = ~uint64_t{0};

Beat pattern(unsigned n) {
    Beat b{};
    for (unsigned i = 0; i < b.size(); ++i)
        b[i] = (0x217c772du * (n + 1)) ^ (0xeec5c04bu * (i + 7));
    return b;
}
struct Address {
    unsigned first, id, beats;
};
struct Write {
    Beat data;
    bool last;
    uint64_t strobe = full_strobe;
};
struct R {
    unsigned id, status;
    bool last;
    Beat data;
    bool operator==(const R& b) const {
        return id == b.id && status == b.status && last == b.last && data == b.data;
    }
};
struct B {
    unsigned id, status;
    unsigned min_w_transfer, min_phy_ack;
    bool operator==(const B& b) const { return id == b.id && status == b.status; }
};
struct Completion {
    unsigned token, due;
    bool error, write;
    Code code;
};
struct Events { bool aw, ar, w; };

class Test {
public:
    Test() {
        dut.reset = 1;
        step();
        dut.reset = 0;
        cycle = 0;
    }

    Events step(std::optional<Address> aw = {}, std::optional<Address> ar = {},
                std::optional<Write> w = {}, unsigned phy_ready = 3,
                bool rready = true, bool bready = true) {
        dut.clk = 0;
        dut.s_awvalid = aw.has_value();
        dut.s_arvalid = ar.has_value();
        dut.s_wvalid = w.has_value();
        dut.s_rready = rready;
        dut.s_bready = bready;
        dut.phy_cmd_ready = phy_ready;
        dut.phy_cpl_valid = 0;
        dut.phy_cpl_error = 0;
        if (aw) {
            dut.s_awaddr = aw->first * beat_bytes;
            dut.s_awid = aw->id;
            dut.s_awlen = aw->beats - 1;
            dut.s_awsize = 6;
            dut.s_awburst = 1;
            dut.s_awlock = 0;
        }
        if (ar) {
            dut.s_araddr = ar->first * beat_bytes;
            dut.s_arid = ar->id;
            dut.s_arlen = ar->beats - 1;
            dut.s_arsize = 6;
            dut.s_arburst = 1;
            dut.s_arlock = 0;
        }
        if (w) {
            dut.s_wlast = w->last;
            dut.s_wstrb = w->strobe;
            for (unsigned i = 0; i < w->data.size(); ++i)
                dut.s_wdata[i] = w->data[i];
        }

        for (unsigned c = 0; c < 2; ++c) {
            if (!pending[c].empty() && pending[c].front().due <= cycle) {
                const auto& x = pending[c].front();
                dut.phy_cpl_valid |= 1u << c;
                if (x.error) dut.phy_cpl_error |= 1u << c;
                dut.phy_cpl_token[c] = x.token;
                for (unsigned i = 0; i < x.code.size(); ++i)
                    dut.phy_cpl_rcode[c][i] = x.code[i];
            }
        }
        dut.eval();
        if (!dut.reset) {
            check(!dut.native_protocol_fault && !dut.phy_protocol_fault && !dut.refresh_overdue,
                  "unexpected transport/execution fault");
            if (dut.native_corrected) ++corrected_beats;
            for (unsigned c = 0; c < 2; ++c) {
                if (dut.phy_cpl_valid & dut.phy_cpl_ready & (1u << c)) {
                    if (pending[c].front().write) ++ack_writes;
                    pending[c].pop_front();
                    ++returns[c];
                }
                if (dut.phy_cmd_valid & phy_ready & (1u << c)) consume_phy_command(c);
            }
            observe_responses();
        }
        const Events accepted{dut.s_awvalid && dut.s_awready, dut.s_arvalid && dut.s_arready,
                              dut.s_wvalid && dut.s_wready};
        if (accepted.w) ++write_transfers;
        dut.clk = 1;
        dut.eval();
        ++cycle;
        return accepted;
    }

    void aw(const Address& a) {
        for (unsigned i = 0; i < 1000; ++i)
            if (step(a).aw) return;
        check(false, "AW did not progress");
    }
    void ar(const Address& a) {
        for (unsigned i = 0; i < 1000; ++i)
            if (step({}, a).ar) return;
        check(false, "AR did not progress");
    }
    void write(const Write& w, bool hold_responses = false) {
        for (unsigned i = 0; i < 3000; ++i)
            if (step({}, {}, w, i % 3 == 0 ? 1 : 3, !hold_responses, !hold_responses).w) return;
        check(false, "W did not progress");
    }
    void drain() {
        for (unsigned i = 0; i < 10000 && live(); ++i)
            step({}, {}, {}, i % 4 == 1 ? 2 : 3, i % 5 != 1, i % 3 != 0);
        check(!live(), "integration never drained");
        for (unsigned i = 0; i < 6; ++i) step();
    }
    bool live() const {
        return !r_expected.empty() || !b_expected.empty() || !rd_commands.empty()
            || !wr_commands.empty() || !pending[0].empty() || !pending[1].empty();
    }
    void check(bool pass, const char* description) {
        ++checks;
        if (!pass)
            throw std::runtime_error("cycle " + std::to_string(cycle) + ": " + description);
    }
    void expect_read(const Address& a, const std::vector<Beat>& data, const std::vector<unsigned>& status) {
        check(data.size() == a.beats && status.size() == a.beats, "malformed test oracle");
        for (unsigned i = 0; i < a.beats; ++i) {
            rd_commands.push_back(a.first + i);
            r_expected.push_back({a.id, status[i], i + 1 == a.beats, data[i]});
        }
    }
    void expect_write(const Address& a, unsigned phy_beats, unsigned status) {
        check(phy_beats <= a.beats, "malformed test oracle");
        for (unsigned i = 0; i < phy_beats; ++i) wr_commands.push_back(a.first + i);
        b_expected.push_back({a.id, status, write_transfers + a.beats, ack_writes + phy_beats});
    }

    Vtb_hbm3e_axi_controller_top dut;
    unsigned cycle = 0, checks = 0, reads = 0, writes = 0;
    unsigned write_transfers = 0, ack_writes = 0, corrected_beats = 0;
    std::array<unsigned, 2> rd_cas{}, wr_cas{}, returns{};
    std::map<unsigned, std::vector<unsigned>> read_flips;
    std::set<unsigned> read_errors, write_errors;

private:
    std::deque<unsigned> rd_commands, wr_commands;
    std::deque<R> r_expected;
    std::deque<B> b_expected;
    std::array<std::array<std::optional<unsigned>, 8>, 2> rows;
    std::array<std::deque<Completion>, 2> pending;
    std::map<unsigned, Code> memory;
    std::optional<R> hold_r;
    std::optional<B> hold_b;

    void consume_phy_command(unsigned c) {
        const unsigned bank = dut.phy_cmd_bank[c];
        const unsigned row = dut.phy_cmd_row[c];
        const unsigned op = dut.phy_cmd_op[c];
        check(bank < 8 && op <= REF, "invalid PHY command");
        auto& opened = rows[c][bank];
        if (op == ACT) {
            check(!opened, "activate on open bank");
            opened = row;
        } else if (op == PRE) {
            check(opened.has_value(), "precharge on closed bank");
            opened.reset();
        } else if (op == REF) {
            check(!opened, "refresh on open bank");
        } else {
            check(opened && *opened == row, "column op targeted wrong row");
            const unsigned beat = (((row * 8 + bank) * 64 + dut.phy_cmd_col[c]) * 2) + c;
            const bool write = op == WR;
            auto& expected = write ? wr_commands : rd_commands;
            check(!expected.empty() && expected.front() == beat, "column address/direction/burst order mismatch");
            expected.pop_front();
            bool error = false;
            Code cw{};
            if (write) {
                ++wr_cas[c];
                error = write_errors.count(beat);
                // PHY test model stores the wire codeword without any decode
                // or favorable assumptions regarding bit order or ECC.
                if (!error)
                    for (unsigned i = 0; i < cw.size(); ++i) memory[beat][i] = dut.phy_cmd_wcode[c][i];
            } else {
                ++rd_cas[c];
                error = read_errors.count(beat);
                check(memory.count(beat) == 1, "read before initialized PHY storage");
                cw = memory.at(beat);
                if (auto it = read_flips.find(beat); it != read_flips.end())
                    for (auto bit : it->second) cw.at(bit / 32) ^= uint32_t{1} << (bit % 32);
            }
            pending[c].push_back({dut.phy_cmd_token[c], cycle + (c == 0 ? 13u : 4u), error, write, cw});
        }
    }

    void observe_responses() {
        if (dut.s_rvalid) {
            R r{dut.s_rid, dut.s_rresp, dut.s_rlast != 0, {}};
            for (unsigned i = 0; i < r.data.size(); ++i) r.data[i] = dut.s_rdata[i];
            check(!r_expected.empty() && r == r_expected.front(), "R identity, order, result or RLAST mismatch");
            if (hold_r) check(r == *hold_r, "R changed under backpressure");
            if (dut.s_rready) {
                ++reads;
                r_expected.pop_front();
                hold_r.reset();
            } else hold_r = r;
        } else check(!hold_r, "RVALID lost under backpressure");

        if (dut.s_bvalid) {
            B b{dut.s_bid, dut.s_bresp, 0, 0};
            check(!b_expected.empty() && b == b_expected.front(), "B identity or status mismatch");
            check(ack_writes >= b_expected.front().min_phy_ack
                  && write_transfers >= b_expected.front().min_w_transfer, "premature B before W drainage/PHY completion");
            if (hold_b) check(b == *hold_b, "B changed under backpressure");
            if (dut.s_bready) {
                ++writes;
                b_expected.pop_front();
                hold_b.reset();
            } else hold_b = b;
        } else check(!hold_b, "BVALID lost under backpressure");
    }
};
}

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Test t;
        const Address seed{0x400, 5, 4};
        std::vector<Beat> initial;
        for (unsigned i = 0; i < seed.beats; ++i) initial.push_back(pattern(100 + i));
        t.expect_write(seed, 4, 0);
        t.aw(seed);
        for (unsigned i = 0; i < seed.beats; ++i) t.write({initial[i], i == 3});
        t.drain();

        // Different channels and independent read/write directions: hold
        // channel 0's commands while an odd-address write advances on channel 1.
        const Address concurrent_read{seed.first, 22, 4};
        const Address concurrent_write{0x501, 129, 4};
        t.expect_read(concurrent_read, initial, {0, 0, 0, 0});
        t.expect_write(concurrent_write, 4, 0);
        auto both = t.step(concurrent_write, concurrent_read, {}, 2, false, false);
        t.check(both.aw && both.ar, "AXI header channels were coupled");
        t.check(t.step({}, {}, Write{pattern(200), false}, 2, false, false).w, "first W did not stage");
        auto before_rd0 = t.rd_cas[0];
        auto before_wr1 = t.wr_cas[1];
        for (unsigned i = 0; i < 45; ++i) t.step({}, {}, {}, 2, false, false);
        t.check(t.rd_cas[0] == before_rd0 && t.wr_cas[1] > before_wr1,
                "channel 1 did not progress with stalled channel 0");
        for (unsigned i = 1; i < concurrent_write.beats; ++i)
            t.write({pattern(200 + i), i == 3}, true);
        for (unsigned i = 0; i < 45; ++i) t.step({}, {}, {}, 3, false, false);
        t.check(t.dut.s_rvalid && t.dut.s_bvalid, "bus responses were not independently held");
        t.drain();

        // Full-width data recovered through the actual ECC decoder, followed by
        // an isolated double bit error and a separate PHY return error.
        const Address readback{concurrent_write.first, 36, 4};
        t.read_flips[readback.first] = {2 * 72 + 16};
        t.read_flips[readback.first + 1] = {6 * 72 + 13, 6 * 72 + 50};
        t.read_errors.insert(readback.first + 2);
        t.expect_read(readback, {pattern(200), {}, {}, pattern(203)}, {0, 2, 2, 0});
        t.ar(readback);
        t.drain();
        t.check(t.corrected_beats == 1, "exactly one native read should have reported ECC correction");

        // B must wait for the real ERR from PHY and then the remaining W data
        // beat must drain without another memory write.
        const Address failed{0x600, 45, 3};
        t.write_errors.insert(failed.first + 1);
        t.expect_write(failed, 2, 2);
        t.aw(failed);
        for (unsigned i = 0; i < failed.beats; ++i) t.write({pattern(300 + i), i == 2});
        t.drain();

        // Nonzero partial strobes still cannot cause any memory command.
        const Address partial{seed.first, 47, 1};
        t.expect_write(partial, 0, 2);
        t.aw(partial);
        t.write({pattern(999), true, 1});
        t.drain();
        const Address recheck{seed.first, 48, 1};
        t.expect_read(recheck, {initial[0]}, {0});
        t.ar(recheck);
        t.drain();
        t.check(t.rd_cas[0] > 0 && t.rd_cas[1] > 0 && t.wr_cas[0] > 0 && t.wr_cas[1] > 0,
                "one PHY channel did not perform both operation directions");
        std::cout << "PASS hbm3e_axi_controller checks=" << t.checks
                  << " r_beats=" << t.reads << " b_responses=" << t.writes
                  << " phy_returns_ch0=" << t.returns[0] << " phy_returns_ch1=" << t.returns[1]
                  << " corrected=" << t.corrected_beats << '\n';
        t.dut.final();
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}

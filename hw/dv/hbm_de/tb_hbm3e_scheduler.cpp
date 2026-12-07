// SPDX-License-Identifier: Apache-2.0
#include "VVX_hbm3e_scheduler.h"
#include "verilated.h"

#include <array>
#include <cstdint>
#include <deque>
#include <iostream>
#include <optional>
#include <random>
#include <stdexcept>
#include <tuple>

namespace {
constexpr unsigned banks = 8;
constexpr unsigned groups = 4;
constexpr int rcd = 8, rp = 8, ras = 20, faw = 24, refi = 384, rfc = 36;
constexpr int rrds = 4, rrdl = 6, ccds = 2, ccdl = 4, rtp = 6, wr = 10;
constexpr int wtr = 8, rtw = 6;
constexpr int ancient = -1000;
enum Op { ACT, PRE, RD, WR, REF };
struct Request {
    unsigned bank, row, col, tag;
    bool write;
};
struct Bank {
    int activate = ancient, precharge = ancient, refresh = ancient;
    int read = ancient, write = ancient;
    std::optional<unsigned> row;
    std::deque<Request> pending;
    unsigned refresh_count = 0;
    std::optional<int> second_refresh;
};

class Test {
public:
    Test() {
        dut.reset = 1;
        dut.req_valid = 0;
        dut.cmd_ready = 1;
        step();
        dut.reset = 0;
        cycle = 0;
    }

    bool step(std::optional<Request> request = {}, bool ready = true) {
        dut.clk = 0;
        dut.req_valid = request.has_value();
        dut.cmd_ready = ready;
        if (request) {
            dut.req_bank = request->bank;
            dut.req_row = request->row;
            dut.req_col = request->col;
            dut.req_tag = request->tag;
            dut.req_write = request->write;
        }
        dut.eval();
        bool accepted = dut.req_valid && dut.req_ready;
        auto payload = std::make_tuple(dut.cmd_op, dut.cmd_bank, dut.cmd_row,
                                       dut.cmd_col, dut.cmd_tag);
        if (stalled) {
            check(dut.cmd_valid && payload == *stalled, "stalled command changed");
        }
        stalled.reset();
        if (!dut.reset && dut.cmd_valid) {
            if (ready)
                command();
            else
                stalled = payload;
        }
        if (accepted) {
            bank.at(request->bank).pending.push_back(*request);
            ++requests;
        }
        dut.clk = 1;
        dut.eval();
        ++cycle;
        return accepted;
    }

    void drain() {
        for (int i = 0; i < 5000 && requests != responses; ++i)
            step();
        check(requests == responses, "request loss or starvation");
    }

    void push(Request request) {
        for (int i = 0; i < 5000; ++i)
            if (step(request)) return;
        check(false, "request never accepted");
    }

    void check(bool result, const char* message) {
        ++checks;
        if (!result)
            throw std::runtime_error("cycle " + std::to_string(cycle) + ": " + message);
    }

    VVX_hbm3e_scheduler dut;
    std::array<Bank, banks> bank;
    unsigned requests = 0, responses = 0, checks = 0;
    std::array<unsigned, 5> operations{};
    int cycle = 0;
    std::optional<unsigned> first_read;

private:
    using Payload = std::tuple<uint8_t, uint8_t, uint16_t, uint8_t, uint8_t>;
    std::optional<Payload> stalled;
    std::array<int, groups> activate_group{ancient, ancient, ancient, ancient};
    std::array<int, groups> cas_group{ancient, ancient, ancient, ancient};
    std::deque<int> activates;
    int last_activate = ancient, last_cas = ancient;
    int last_read = ancient, last_write = ancient;

    void command() {
        unsigned id = dut.cmd_bank;
        check(id < banks, "invalid bank");
        auto& b = bank[id];
        auto group = id % groups;
        check(dut.cmd_op < operations.size(), "invalid command");
        ++operations[dut.cmd_op];
        if (dut.cmd_op == ACT) {
            check(!b.row, "ACT on open bank");
            check(cycle - b.precharge >= rp && cycle - b.refresh >= rfc, "ACT bank fence");
            check(cycle - last_activate >= rrds, "tRRD_S");
            check(cycle - activate_group[group] >= rrdl, "tRRD_L");
            while (!activates.empty() && cycle - activates.front() >= faw)
                activates.pop_front();
            check(activates.size() < 4, "tFAW");
            activates.push_back(cycle);
            last_activate = activate_group[group] = b.activate = cycle;
            b.row = dut.cmd_row;
        } else if (dut.cmd_op == PRE) {
            check(b.row.has_value(), "PRE on closed bank");
            check(cycle - b.activate >= ras, "tRAS");
            check(cycle - b.read >= rtp && cycle - b.write >= wr, "PRE recovery");
            b.row.reset();
            b.precharge = cycle;
        } else if (dut.cmd_op == REF) {
            check(!b.row && cycle - b.precharge >= rp && cycle - b.refresh >= rfc,
                  "REF on unready bank");
            int due = (static_cast<int>(id) + 1) * (refi / banks)
                      + static_cast<int>(b.refresh_count) * refi;
            check(cycle >= due, "REF before due cycle");
            ++b.refresh_count;
            if (b.refresh_count == 2)
                b.second_refresh = cycle;
            b.refresh = cycle;
        } else {
            bool write = dut.cmd_op == WR;
            check(b.row && *b.row == dut.cmd_row, "CAS row mismatch");
            check(cycle - b.activate >= rcd, "tRCD");
            check(cycle - last_cas >= ccds && cycle - cas_group[group] >= ccdl, "tCCD");
            check(write ? cycle - last_read >= rtw : cycle - last_write >= wtr, "CAS turnaround");
            check(!b.pending.empty(), "unexpected or duplicate CAS");
            const auto req = b.pending.front();
            check(req.row == dut.cmd_row && req.col == dut.cmd_col && req.tag == dut.cmd_tag
                && req.write == write, "CAS payload or same-bank ordering");
            b.pending.pop_front();
            last_cas = cas_group[group] = cycle;
            if (write)
                b.write = last_write = cycle;
            else {
                b.read = last_read = cycle;
                if (!first_read) first_read = dut.cmd_tag;
            }
            ++responses;
        }
    }
};
}

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Test test;
        test.push({0, 9, 0, 0, false});
        test.drain();
        test.first_read.reset();
        // Accumulate a different-bank miss then a ready hit behind a stalled
        // unrelated command. The registered command still must not be replaced.
        test.step(Request{7, 1, 0, 1, false}, false);
        test.step(Request{1, 4, 1, 2, false}, false);
        test.step(Request{0, 9, 2, 3, false}, false);
        test.drain();
        test.check(test.first_read == 3, "ready row hit did not win");
        std::mt19937 rng(0xb216);
        std::optional<Request> pending;
        unsigned generated = 0;
        for (int i = 0; i < 18000; ++i) {
            if (!pending && rng() % 5 != 0)
                pending = Request{unsigned(rng() % banks), unsigned(rng() % 7),
                                  unsigned(rng() % 64), generated++ % 256, (rng() & 1) != 0};
            if (test.step(pending, rng() % 7 >= 2))
                pending.reset();
        }
        if (pending) test.push(*pending);
        test.drain();
        for (int i = 0; i < 2 * refi; ++i) test.step();
        test.check(!test.dut.refresh_overdue, "unexpected deadline miss");
        for (const auto& b : test.bank)
            test.check(b.refresh_count > 30, "refresh missing on a bank");
        for (auto count : test.operations)
            test.check(count > 100, "command class not exercised");

        // Tighten the progress contract: a full read stream can otherwise
        // continuously renew the read-to-write turn-around fence even when
        // the write is the oldest, is beyond AGE_LIMIT, and has an open row.
        Test pressure;
        for (unsigned b = 0; b < banks; ++b)
            pressure.push({b, 3, 5, b, false});
        unsigned next = 0;
        auto offer_read = [&] {
            if (pressure.step(Request{next % (banks - 1) + 1, 3, 5, next % 230, false}))
                ++next;
        };
        while (pressure.cycle < 100)
            offer_read();
        pressure.push({0, 3, 5, 240, true});
        const int write_accepted = pressure.cycle;
        while (pressure.operations[WR] == 0 && pressure.cycle - write_accepted < 4 * refi)
            offer_read();
        pressure.check(pressure.operations[WR] == 1 && !pressure.dut.refresh_overdue,
                       "oldest write starved under continuous read traffic");
        pressure.check(pressure.operations[RD] > 25, "read-pressure setup did not sustain CAS traffic");
        pressure.drain();
        pressure.dut.final();

        // Service an old obligation on the final edge before its replacement
        // becomes eligible. The accepted REF cannot satisfy both due events.
        Test boundary;
        const int first_last_edge = (refi / banks) + refi - 1;
        for (int i = 0; i < first_last_edge; ++i)
            boundary.step({}, false);
        boundary.step();
        boundary.check(boundary.bank[0].refresh == first_last_edge && !boundary.dut.refresh_overdue,
                       "coincident refresh did not cover the old obligation on time");
        for (int i = 0; i < rfc + 12; ++i)
            boundary.step();
        boundary.check(boundary.bank[0].second_refresh.has_value()
                       && *boundary.bank[0].second_refresh - first_last_edge >= rfc
                       && !boundary.dut.refresh_overdue,
                       "new deadline on the old REF edge was lost or violated tRFC");
        boundary.dut.final();

        // Prolonged PHY backpressure cannot stop the scheduler's refresh
        // budget; this case must visibly flag that service is no longer valid.
        for (int i = 0; i < 3 * refi; ++i) test.step({}, false);
        test.check(test.dut.refresh_overdue, "refresh deadline failure not reported");
        std::cout << "PASS hbm3e_scheduler checks=" << test.checks + pressure.checks + boundary.checks
                  << " requests=" << test.requests << " responses=" << test.responses
                  << " act=" << test.operations[ACT] << " pre=" << test.operations[PRE]
                  << " rd=" << test.operations[RD] << " wr=" << test.operations[WR]
                  << " ref=" << test.operations[REF] << '\n';
        test.dut.final();
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}

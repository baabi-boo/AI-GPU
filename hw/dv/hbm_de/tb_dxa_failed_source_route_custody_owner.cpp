// SPDX-License-Identifier: Apache-2.0
// Model the adjacent binder/lender signals while exercising the real P127 owner.
#include "VVX_dxa_failed_source_route_custody_owner.h"
#include "verilated.h"

#include <array>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string_view>

namespace {
using Word = std::uint32_t;
using Scope = std::array<Word, 9>;
using Tags = std::array<Word, 3>;
using Lenders = std::array<Word, 3>;

template <typename Bus, typename Record>
void put(Bus& bus, const Record& words) {
    for (std::size_t i = 0; i < words.size(); ++i)
        bus[i] = words[i];
}
template <typename Bus, typename Record>
bool same(const Bus& bus, const Record& words) {
    for (std::size_t i = 0; i < words.size(); ++i)
        if (bus[i] != words[i])
            return false;
    return true;
}

constexpr Tags predecessor{0xf8, 0x199, 0xe771ff11};
constexpr Scope shape{0x3280, 0x3200, 0x10081, 0x100a1, 0x3100, 0x3080, 0x100, 0x20, 1};
constexpr Lenders lenders{
    3u | (15u << 2) | (2u << 6) | (1u << 10) | (0x10u << 12),
    0x20u << 12, 3u << 12
};

struct Case {
    VerilatedContext context;
    VVX_dxa_failed_source_route_custody_owner dut{&context};
    unsigned cycles = 0;
    unsigned checks = 0;

    void check(bool cond, std::string_view name) {
        ++checks;
        if (!cond)
            throw std::runtime_error("cycle " + std::to_string(cycles) + ": " + std::string(name));
    }
    void sample() {
        dut.clk = 0;
        dut.eval();
    }
    void step() {
        sample();
        dut.clk = 1;
        dut.eval();
        ++cycles;
        sample();
    }
    Case() {
        dut.reset = 1;
        dut.binder_receipt_paid = 0;
        dut.binder_receipt_status = 0;
        dut.binder_receipt_before_parked = 1;
        dut.binder_receipt_after_failed = 1;
        dut.binder_and_stock_retained = 1;
        dut.selector_failed = 0;
        dut.current_safe = 0;
        dut.hard_fault = 0;
        dut.cmd_valid = 0;
        dut.cmd_tag = 0x83;
        dut.lower_ready = 0;
        dut.ack_valid = 0;
        dut.ack_before_live = 1;
        dut.ack_after_failed = 1;
        dut.ack_status = 0;
        dut.result_ready = 0;
        put(dut.actual_scope, shape);
        put(dut.actual_lenders, lenders);
        put(dut.binder_receipt_tags, predecessor);
        put(dut.binder_receipt_identity,
            std::array<Word, 7>{shape[2],shape[3],shape[4],shape[5],shape[6],shape[7],shape[8]});
        put(dut.cmd_prior_tags, predecessor);
        put(dut.cmd_scope, shape);
        put(dut.ack_scope, shape);
        step();
        dut.reset = 0;
        sample();
    }
    void never_grant() {
        check(!dut.cmd_ready && !dut.lower_apply && !dut.ack_ready && !dut.result_valid, "unexpected permission");
    }
    void book() {
        dut.binder_receipt_paid = 1;
        sample();
        check(!dut.cmd_ready && !dut.lower_apply && !dut.ack_ready, "same-edge early command");
        step();
        dut.binder_receipt_paid = 0;
        dut.current_safe = 1;
        sample();
        check(dut.cmd_ready && dut.busy && !dut.fault && !dut.lower_apply, "authorized subsequent command absent");
    }
    void accept() {
        dut.cmd_valid = 1;
        sample();
        check(dut.cmd_ready && !dut.lower_apply, "command and lower application overlapped");
        step();
        dut.cmd_valid = 0;
        sample();
    }
    void apply() {
        dut.lower_ready = 1;
        sample();
        check(dut.lower_apply && same(dut.lower_scope, shape) && !dut.ack_ready, "bad lower application scope");
        step();
        check(!dut.lower_apply && !dut.ack_ready && !dut.result_valid, "apply replay/premature result");
    }
    void observe() {
        dut.selector_failed = 1;
        sample();
        check(!dut.ack_ready && !dut.result_valid, "unobserved failed state enabled payment");
        step();
    }
    void final(unsigned status) {
        check(dut.result_valid && dut.result_status == status && dut.result_tag == 0x83, "wrong public result");
        check(bool(dut.result_before_live) == (status == 0) &&
              bool(dut.result_after_failed) == (status == 0), "wrong public transition semantics");
    }
};

template <typename F>
void test(F run, unsigned& checks, unsigned& cycles, unsigned& cases) {
    Case c;
    run(c);
    checks += c.checks;
    cycles += c.cycles;
    ++cases;
}
}
int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    unsigned checks = 0, cycles = 0, cases = 0;
    const auto run = [&](auto fn) { test(fn, checks, cycles, cases); };
    try {
        run([](Case& c) {
            c.dut.cmd_valid = c.dut.lower_ready = 1;
            for (unsigned i = 0; i < 7; ++i) { c.never_grant(); c.step(); }
            c.dut.lower_ready = 0;
            c.book(); c.accept();
            c.check(!c.dut.lower_apply, "lower unavailable");
            c.apply(); c.observe();
            c.dut.ack_valid = 1; c.sample();
            c.check(c.dut.ack_ready && !c.dut.result_valid, "owed checked ACK not payable");
            c.step();
            c.dut.ack_valid = 0; c.dut.hard_fault = 1; c.dut.selector_failed = 0;
            c.dut.actual_scope[0] ^= 1u; c.sample();
            for (unsigned i = 0; i < 8; ++i) {
                c.final(0);
                c.check(same(c.dut.result_scope, shape) && same(c.dut.result_prior_tags, predecessor),
                        "held typed result changed");
                c.step();
            }
            c.dut.result_ready = 1; c.step(); c.never_grant();
        });
        for (unsigned status : {1u, 2u, 3u}) run([=](Case& c) {
            c.dut.binder_receipt_paid = 1; c.dut.binder_receipt_status = static_cast<CData>(status);
            c.step();
            c.dut.binder_receipt_paid = 0; c.dut.current_safe = c.dut.lower_ready = c.dut.cmd_valid = 1;
            c.sample();
            for (unsigned i = 0; i < 4; ++i) { c.never_grant(); c.step(); }
            c.check(!c.dut.fault && !c.dut.stopped, "rejected predecessor falsely diagnosed");
        });
        for (unsigned i = 0; i < 7; ++i) run([=](Case& c) {
            c.dut.binder_receipt_identity[i] ^= 1u;
            c.dut.binder_receipt_paid = 1; c.sample(); c.never_grant(); c.step();
            c.check(c.dut.fault && c.dut.stopped, "mismatched paid successful identity not rejected");
        });
        for (unsigned i = 0; i < shape.size() + predecessor.size(); ++i) run([=](Case& c) {
            c.book();
            if (i < shape.size()) c.dut.cmd_scope[i] ^= 1u;
            else c.dut.cmd_prior_tags[i-shape.size()] ^= 1u;
            c.accept(); c.final(1);
            c.check(!c.dut.lower_apply && !c.dut.ack_ready, "denied command leaked execution");
        });
        for (unsigned i = 0; i < 5; ++i) run([=](Case& c) {
            c.book(); c.accept(); c.apply(); c.observe();
            c.dut.ack_valid = 1;
            switch (i) {
            case 0: c.dut.ack_scope[1] ^= 1u; break;
            case 1: c.dut.ack_before_live = 0; break;
            case 2: c.dut.ack_after_failed = 0; break;
            case 3: c.dut.ack_status = 1; break;
            case 4: c.dut.actual_lenders[0] ^= 1u; break; // real retained peer record drift
            default: break;
            }
            c.sample(); c.never_grant(); c.step();
            c.check(c.dut.fault && c.dut.stopped, "bad ACK or peer drift not permanently fenced");
        });
        run([](Case& c) {
            c.book(); c.accept(); c.apply(); c.observe();
            c.dut.ack_valid = 1; c.dut.current_safe = 0; c.sample(); c.never_grant();
            c.step();
            c.check(c.dut.stopped && c.dut.selector_failed, "late fault undid prior external state");
        });
        std::cout << "PASS p127_route_custody_owner cases=" << cases << " checks=" << checks
                  << " cycles=" << cycles << '\n';
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}

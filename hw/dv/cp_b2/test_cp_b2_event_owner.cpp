// SPDX-License-Identifier: Apache-2.0
#include "Vtb_cp_b2_event_owner.h"
#include "verilated.h"

#include <array>
#include <cstdint>
#include <deque>
#include <iostream>
#include <map>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace {

using u64 = std::uint64_t;
constexpr unsigned clients = 2;
constexpr std::uint8_t sentinel = 0xd3;

struct Job {
    unsigned client;
    u64 address;
    u64 value;
};

struct Transfer {
    Job job;
    bool aw = false;
    bool w = false;
    bool b = false;
};

struct Ready {
    bool dispatch = true;
    bool aw = true;
    bool w = true;
    bool b = true;
    unsigned responses = 3;
};

class Bench {
public:
    Bench() { reset(); }

    Job enqueue(unsigned client) {
        const auto sequence = ++next_job;
        Job job{client, 0x1000 + 64 * sequence,
                0x1023456789abcdefULL ^ (0x0101090f01f00107ULL * sequence)};
        queued.at(client).push_back(job);
        memory[job.address].fill(sentinel);
        return job;
    }

    void reset() {
        cancelled += active.has_value();
        for (const auto& r : pending)
            dropped_results += r.has_value();
        dut.clk = 0;
        dut.reset = 1;
        dut.dispatch_allow = 0;
        dut.awready = 0;
        dut.wready = 0;
        dut.bvalid = 0;
        dut.req_valid = 0;
        dut.rsp_ready = 0;
        dut.eval();
        check(!dut.req_ready && !dut.rsp_valid && !dut.event_offer, "reset exposed ownership");
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.reset = 0;
        active.reset();
        held_offer.reset();
        pending = {};
        queued = {};
        aw_stalled = false;
        w_stalled = false;
    }

    void tick(Ready ready = {}) {
        dut.clk = 0;
        dut.req_valid = 0;
        for (unsigned c = 0; c < clients; ++c) {
            if (!queued[c].empty()) {
                const auto& job = queued[c].front();
                dut.req_valid |= 1u << c;
                dut.req_addr[c] = job.address;
                dut.req_value[c] = job.value;
            }
        }
        dut.dispatch_allow = ready.dispatch;
        dut.awready = ready.aw;
        dut.wready = ready.w;
        dut.bvalid = ready.b && active && active->w && !active->b;
        dut.rsp_ready = ready.responses;
        dut.eval();

        unsigned expected_rsp = 0;
        for (unsigned c = 0; c < clients; ++c) {
            if (pending[c])
                expected_rsp |= 1u << c;
        }
        check(dut.rsp_valid == expected_rsp, "completion not held or routed to the accepted owner");
        for (unsigned c = 0; c < clients; ++c) {
            if (pending[c] && (ready.responses & (1u << c))) {
                expect_memory(*pending[c]);
                pending[c].reset();
                ++responses;
            } else if (pending[c]) {
                ++held_rsp_cycles;
            }
        }

        if (held_offer) {
            check(dut.event_offer && held_offer->first == dut.event_addr &&
                  held_offer->second == dut.event_value, "held resource offer changed");
        }
        if (dut.event_offer && !ready.dispatch) {
            held_offer.emplace(dut.event_addr, dut.event_value);
            ++offer_stall_cycles;
        } else {
            held_offer.reset();
        }

        const auto accepted = static_cast<unsigned>(dut.req_valid & dut.req_ready);
        check(accepted == dut.req_ready, "granted an inactive queue");
        check((accepted != 0) == (dut.event_offer && ready.dispatch),
              "queue grant and stock resource acceptance differ");
        if (accepted) {
            check(accepted == 1 || accepted == 2, "multiple accepted owners");
            check(!active, "accepted a second job while the stock resource was occupied");
            const unsigned c = accepted == 1 ? 0 : 1;
            check(!(expected_rsp & (1u << c)), "reused an owner with an unconsumed completion");
            const auto job = queued[c].front();
            check(job.address == dut.event_addr && job.value == dut.event_value,
                  "resource offer did not identify accepted owner");
            active = Transfer{job};
            queued[c].pop_front();
            accepted_order.push_back(c);
        }

        check(!dut.arvalid && !dut.rready, "ordinary EVENT_SIGNAL attempted a read");
        if (aw_stalled)
            check(dut.awvalid, "stock AW dropped while held");
        if (w_stalled)
            check(dut.wvalid, "stock W dropped while held");
        aw_stalled = dut.awvalid && !ready.aw;
        w_stalled = dut.wvalid && !ready.w;
        if (dut.awvalid) {
            check(active && !active->aw && dut.awaddr == active->job.address &&
                  dut.awsize == 3 && dut.awlen == 0 && dut.awburst == 1,
                  "stock event address/shape not attributable to the accepted job");
            if (ready.aw)
                active->aw = true;
        }
        if (dut.wvalid) {
            check(active && active->aw && !active->w, "stock W without a unique accepted AW");
            const auto actual = (u64{dut.wdata[1]} << 32) | dut.wdata[0];
            check(actual == active->job.value && dut.wstrb == 0xff && dut.wlast,
                  "wrong event payload or byte strobes");
            for (unsigned w = 2; w < 16; ++w)
                check(dut.wdata[w] == 0, "stock event drove unexpected upper data");
            if (ready.w) {
                auto& line = memory.at(active->job.address);
                for (unsigned i = 0; i < 64; ++i) {
                    if (dut.wstrb & (u64{1} << i))
                        line[i] = static_cast<std::uint8_t>(dut.wdata[i / 4] >> (8 * (i % 4)));
                }
                active->w = true;
                ++writes;
            }
        }
        if (dut.bready && !dut.bvalid)
            ++b_stall_cycles;
        if (dut.bready && dut.bvalid) {
            check(active && active->w && !active->b, "unexpected stock write acknowledgment");
            active->b = true;
            ++axi_acks;
        }
        if (dut.event_done) {
            check(active && active->aw && active->w && active->b,
                  "stock completion preceded its physical AXI handshake");
            const auto c = active->job.client;
            check(!pending[c], "stock result overwrote a pending completion");
            pending[c] = active->job;
            active.reset();
            ++stock_done;
        }

        dut.clk = 1;
        dut.eval();
        ++cycles;
    }

    bool idle() const {
        return !active && !held_offer && !pending[0] && !pending[1] &&
               queued[0].empty() && queued[1].empty();
    }

    bool response_pending(unsigned c) const { return pending.at(c).has_value(); }
    bool awaiting_b() const { return active && active->w && !active->b; }
    bool offer_held() const { return held_offer.has_value(); }

    template <typename Predicate>
    void wait_for(Predicate predicate, Ready ready, const char* description) {
        for (unsigned i = 0; i < 300 && !predicate(); ++i)
            tick(ready);
        check(predicate(), description);
    }

    void check(bool condition, const char* description) {
        ++checks;
        if (!condition)
            throw std::runtime_error(std::string(description) + " at cycle " + std::to_string(cycles));
    }

    void expect_memory(const Job& job) {
        const auto& line = memory.at(job.address);
        for (unsigned i = 0; i < 64; ++i) {
            const auto expected = i < 8 ? static_cast<std::uint8_t>(job.value >> (8 * i)) : sentinel;
            check(line[i] == expected, "event write payload or adjacent bytes differ");
        }
    }

    std::vector<unsigned> accepted_order;
    unsigned checks = 0, writes = 0, axi_acks = 0, stock_done = 0, responses = 0;
    unsigned offer_stall_cycles = 0, b_stall_cycles = 0, held_rsp_cycles = 0;
    unsigned cancelled = 0, dropped_results = 0;

private:
    Vtb_cp_b2_event_owner dut;
    std::array<std::deque<Job>, clients> queued;
    std::array<std::optional<Job>, clients> pending;
    std::optional<Transfer> active;
    std::optional<std::pair<u64, u64>> held_offer;
    std::map<u64, std::array<std::uint8_t, 64>> memory;
    unsigned cycles = 0, next_job = 0;
    bool aw_stalled = false, w_stalled = false;
};

void check_contended_stalls(Bench& bench) {
    bench.enqueue(1);
    Ready blocked_offer;
    blocked_offer.dispatch = false;
    bench.wait_for([&] { return bench.offer_held(); }, blocked_offer, "first offer was not held");
    for (unsigned i = 0; i < 3; ++i)
        bench.enqueue(0);
    bench.enqueue(1);
    for (unsigned i = 0; i < 9; ++i)
        bench.tick(blocked_offer);
    bench.check(bench.accepted_order.empty(), "queue grant escaped before dispatch");

    Ready hold_b;
    hold_b.b = false;
    hold_b.responses = 1;    // client 1 will not take its completion yet
    bench.wait_for([&] { return bench.awaiting_b(); }, hold_b, "first EVENT_SIGNAL did not reach B");
    for (unsigned i = 0; i < 15; ++i)
        bench.tick(hold_b);
    bench.check(bench.accepted_order == std::vector<unsigned>{1} &&
                bench.stock_done == 0 && bench.responses == 0,
                "held offer was displaced or an in-flight result escaped");

    Ready hold_client;
    hold_client.responses = 1;
    bench.wait_for([&] { return bench.responses == 3; }, hold_client,
                   "stalled client blocked independent accepted work");
    bench.check(bench.response_pending(1) &&
                bench.accepted_order == (std::vector<unsigned>{1, 0, 0, 0}),
                "stalled completion did not reserve exactly its own client");
    bench.wait_for([&] { return bench.idle(); }, {}, "held completion/next job never drained");
    bench.check(bench.accepted_order == (std::vector<unsigned>{1, 0, 0, 0, 1}),
                "client was lost after consuming its held completion");
}

void check_sustained_round_robin(Bench& bench) {
    const auto start = bench.accepted_order.size();
    for (unsigned i = 0; i < 32; ++i) {
        bench.enqueue(0);
        bench.enqueue(1);
    }
    for (unsigned i = 0; i < 2000 && !bench.idle(); ++i)
        bench.tick(Ready{i % 7 != 2, i % 5 != 1, i % 3 == 1, i % 6 == 2, 3});
    bench.check(bench.idle() && bench.accepted_order.size() == start + 64,
                "contended stock traffic did not drain exactly");
    for (std::size_t i = start + 1; i < bench.accepted_order.size(); ++i)
        bench.check(bench.accepted_order[i] != bench.accepted_order[i - 1],
                    "round-robin service did not alternate eligible clients");
}

void check_rotation_after_idle(Bench& bench) {
    bench.enqueue(0);
    bench.wait_for([&] { return bench.idle(); }, {}, "rotation setup did not drain");
    const auto start = bench.accepted_order.size();
    bench.enqueue(0);
    bench.enqueue(1);
    bench.wait_for([&] { return bench.idle(); }, {}, "idle-gap contenders did not drain");
    bench.check(bench.accepted_order.size() == start + 2 &&
                bench.accepted_order[start] == 1 && bench.accepted_order[start + 1] == 0,
                "simultaneously eligible clients got fixed priority after an idle gap");
}

void check_coordinated_reset(Bench& bench) {
    const auto completed = bench.enqueue(0);
    Ready hold_first;
    hold_first.responses = 2;
    bench.wait_for([&] { return bench.response_pending(0); }, hold_first,
                   "reset setup did not retain a terminal result");
    const auto written = bench.enqueue(1);
    Ready hold_second;
    hold_second.responses = 2;
    hold_second.b = false;
    bench.wait_for([&] { return bench.awaiting_b(); }, hold_second,
                   "reset setup did not retain a physical transfer");
    bench.reset();  // modeled AXI sink drops the pending return with the real stock unit
    for (unsigned i = 0; i < 12; ++i)
        bench.tick();
    bench.expect_memory(completed);
    bench.expect_memory(written);  // reset does not roll back an accepted W
    bench.enqueue(0);
    bench.enqueue(1);
    bench.wait_for([&] { return bench.idle(); }, {}, "fresh post-reset traffic did not drain");
}

} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Bench bench;
        check_contended_stalls(bench);
        check_sustained_round_robin(bench);
        check_rotation_after_idle(bench);
        check_coordinated_reset(bench);
        bench.check(bench.accepted_order.size() == 76 && bench.writes == 76 &&
                    bench.axi_acks == 75 && bench.stock_done == 75 && bench.responses == 74 &&
                    bench.cancelled == 1 && bench.dropped_results == 1,
                    "terminal positive/reset coverage differs");
        std::cout << "PASS cp_b2_event_owner checks=" << bench.checks
                  << " accepted=" << bench.accepted_order.size()
                  << " writes=" << bench.writes << " acks=" << bench.axi_acks
                  << " stock_done=" << bench.stock_done << " responses=" << bench.responses
                  << " held_offer=" << bench.offer_stall_cycles
                  << " held_axi_b=" << bench.b_stall_cycles << " held_rsp=" << bench.held_rsp_cycles
                  << " reset_cancelled=" << bench.cancelled
                  << " reset_pending=" << bench.dropped_results << '\n';
    } catch (const std::exception& error) {
        std::cerr << "test_cp_b2_event_owner: " << error.what() << '\n';
        return 1;
    }
}

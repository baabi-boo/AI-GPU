// SPDX-License-Identifier: Apache-2.0
#include "Vtb_cp_b2_completion_observer.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <deque>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using u64 = std::uint64_t;
constexpr unsigned writer_id = 21;
constexpr unsigned accepted_capacity = 5;

enum class Control { normal, wrong_second_bid, unaligned_base };
struct Job {
    unsigned path;
    unsigned qid;
    unsigned generation;
    u64 sequence;
    u64 base;
    std::array<unsigned, 2> response;
    Control control;
};

struct Offer {
    Job captured;
    unsigned live_generation;
    u64 live_base;
    unsigned sampled = 0;
};

struct BusWrite {
    unsigned id;
    bool data_seen = false;
    unsigned response_cycle = 0;
};

class Bench {
public:
    void check(bool condition, const char* message) {
        ++checks;
        if (!condition)
            throw std::runtime_error(std::string(message) + " at cycle " + std::to_string(cycle));
    }

    void coordinated_reset(std::array<unsigned, 2> new_qids, bool cancel_pair = false) {
        check(!offer[0] && !offer[1], "unexpected open retire offer during fixture reset");
        check(debt.size() == (cancel_pair ? 1u : 0u), "unexpected completion debt at fixture reset");
        if (cancel_pair) {
            check(second_ready(), "cancellation did not hold a real second response opportunity");
            ++cancelled;
        }
        debt.clear();
        line.reset();
        leg = 0;
        expected_fault = false;
        watermark = {};
        qids = new_qids;
        dut.clk = 0;
        dut.reset = 1;
        dut.source_valid = 0;
        dut.axi_awready = dut.axi_wready = dut.axi_bvalid = 0;
        dut.axi_bresp = dut.axi_bid = 0;
        for (unsigned path = 0; path < 2; ++path) {
            dut.source_qid[path] = qids[path];
            dut.source_gen[path] = 0;
            dut.source_seqnum[path] = dut.source_base[path] = 0;
        }
        dut.eval();
        dut.clk = 1;
        dut.eval();
        check(!dut.axi_awvalid && !dut.axi_wvalid && !dut.axi_bready && !dut.source_ready,
              "stock writer still offers work after coordinated reset");
        check_watermarks(0);
        dut.clk = 0;
        dut.reset = 0;
        dut.eval();
        ++cycle;
    }

    void post(unsigned path, unsigned generation, u64 sequence, u64 base,
              std::array<unsigned, 2> response = {0, 0}, Control control = Control::normal) {
        check(path < 2 && !offer[path], "fixture overlapped two pending offers on one source");
        const Job j{path, qids[path], generation, sequence, base, response, control};
        offer[path] = Offer{j, generation, base};
    }

    void retarget_pending(unsigned path, unsigned generation, u64 base) {
        check(offer[path] && offer[path]->sampled &&
              generation != offer[path]->captured.generation && base != offer[path]->captured.base,
              "fixture did not change both live inputs behind a captured offer");
        offer[path]->live_generation = generation;
        offer[path]->live_base = base;
        ++retargets;
    }

    void wait_writes(unsigned count) {
        wait_for([&] { return paired == count && debt.empty() && !offer[0] && !offer[1]; },
                 "stock writer did not drain its independently accepted pairs");
    }

    template <typename Predicate>
    void wait_for(Predicate predicate, const char* message) {
        for (unsigned n = 0; n < 400 && !predicate(); ++n)
            tick();
        check(predicate(), message);
    }

    void ticks(unsigned count) {
        for (unsigned n = 0; n < count; ++n)
            tick();
    }

    bool second_ready() const {
        return leg == 1 && line && line->data_seen && cycle >= line->response_cycle;
    }

    void tick() {
        dut.clk = 0;
        dut.source_valid = 0;
        for (unsigned path = 0; path < 2; ++path) {
            if (offer[path]) {
                const Offer& o = *offer[path];
                dut.source_valid |= 1u << path;
                dut.source_qid[path] = o.captured.qid;
                dut.source_gen[path] = o.live_generation;
                dut.source_seqnum[path] = o.captured.sequence;
                dut.source_base[path] = o.live_base;
            }
        }
        dut.axi_awready = !hold_aw && cycle % 5 != 1;
        dut.axi_wready = !hold_w && cycle % 7 != 2;
        const bool reply_due = line && line->data_seen && cycle >= line->response_cycle;
        const bool reply = reply_due && !hold_b[leg];
        dut.axi_bvalid = reply;
        dut.axi_bresp = reply ? debt.front().response[leg] : 0;
        const bool wrong_id = reply && leg == 1 && debt.front().control == Control::wrong_second_bid;
        dut.axi_bid = reply ? line->id ^ static_cast<unsigned>(wrong_id) : 0;
        dut.eval();

        const unsigned ready = dut.source_ready;
        check(ready <= 2 && (ready & dut.source_valid) == ready,
              "stock acceptance was not one real producer handshake");
        const unsigned taking = ready == 1 ? 0 : 1;
        const bool take = ready != 0;
        if (take)
            check(offer[taking] && offer[taking]->sampled > 0,
                  "writer accepted a retire without a prior valid sample");

        const bool aw = dut.axi_awvalid && dut.axi_awready;
        const bool w = dut.axi_wvalid && dut.axi_wready;
        const bool b = dut.axi_bvalid && dut.axi_bready;
        check(unsigned(aw) + unsigned(w) + unsigned(b) <= 1,
              "stock writer violated serialized bus handshake order");
        if (dut.axi_awvalid) {
            check(!line && !debt.empty(), "stock AW did not have an accepted queue");
            const Job& j = debt.front();
            check(dut.axi_awaddr == j.base + 64 * leg && dut.axi_awid == writer_id &&
                  dut.axi_awlen == 0 && dut.axi_awsize == 6 && dut.axi_awburst == 1,
                  "real completion AW differs from captured base or single full-line shape");
            if (aw) {
                if (j.control == Control::unaligned_base && leg == 0)
                    correlate_fault();
                line = BusWrite{dut.axi_awid};
                ++addresses;
            } else {
                ++aw_wait;
            }
        }
        if (dut.axi_wvalid) {
            check(line && !line->data_seen && !debt.empty(), "stock W lacked an accepted AW");
            const auto seq = debt.front().sequence;
            check(dut.axi_wdata[0] == static_cast<std::uint32_t>(seq) &&
                  dut.axi_wdata[1] == static_cast<std::uint32_t>(seq >> 32) &&
                  dut.axi_wstrb == ~u64{0} && dut.axi_wlast,
                  "real completion W lost sequence bits or legal strobes/last");
            for (unsigned word = 2; word < 16; ++word)
                check(dut.axi_wdata[word] == 0, "real completion W had nonzero line padding");
            if (w) {
                line->data_seen = true;
                line->response_cycle = cycle + 2 + leg;
                ++writes;
            } else {
                ++w_wait;
            }
        }
        if (dut.axi_bready) {
            check(line && line->data_seen && !debt.empty(), "stock B ready lacked an accepted line");
            if (!b)
                ++b_wait[leg];
        }
        unsigned update = 0;
        if (b) {
            ++responses;
            line.reset();
            if (wrong_id)
                correlate_fault();
            if (leg == 0) {
                leg = 1;
            } else {
                leg = 0;
                const Job finished = debt.front();
                debt.pop_front();
                ++paired;
                if (take)
                    ++simultaneous;
                if (!expected_fault) {
                    watermark[finished.path] = finished;
                    update = 1u << finished.path;
                    ++reports;
                    if (finished.response[0] || finished.response[1])
                        ++errors;
                }
            }
        }
        if (take) {
            debt.push_back(offer[taking]->captured);
            ++accepted;
            if (debt.size() == accepted_capacity)
                ++full_debt;
        }
        check(debt.size() <= accepted_capacity, "stock accepted more than FIFO plus active debt");
        if (debt.size() == accepted_capacity)
            for (unsigned path = 0; path < 2; ++path)
                if (offer[path] && offer[path]->sampled && !(ready & (1u << path)))
                    ++blocked_offer;
        for (auto& o : offer)
            if (o)
                ++o->sampled;

        dut.clk = 1;
        dut.eval();
        check_watermarks(update);
        if (take)
            offer[taking].reset();
        ++cycle;
    }

    std::array<bool, 2> hold_b{};
    bool hold_aw = false, hold_w = false;
    unsigned checks = 0, cycle = 0, accepted = 0, addresses = 0, writes = 0, responses = 0;
    unsigned paired = 0, reports = 0, errors = 0, retargets = 0, simultaneous = 0, full_debt = 0;
    unsigned aw_wait = 0, w_wait = 0, blocked_offer = 0, faults = 0, cancelled = 0;
    std::array<unsigned, 2> b_wait{};

private:
    Vtb_cp_b2_completion_observer dut;
    std::array<unsigned, 2> qids{};
    std::array<std::optional<Offer>, 2> offer;
    std::array<std::optional<Job>, 2> watermark;
    std::deque<Job> debt;
    std::optional<BusWrite> line;
    unsigned leg = 0;
    bool expected_fault = false;

    void correlate_fault() {
        if (!expected_fault)
            ++faults;
        expected_fault = true;
    }

    void check_watermarks(unsigned update) {
        check(bool(dut.observer_fault) == expected_fault, "observer correlation fault differs");
        check(dut.watermark_update == update, "unexpected, early or misrouted watermark update");
        unsigned valid = 0, ok = 0;
        for (unsigned path = 0; path < 2; ++path) {
            const auto& wanted = watermark[path];
            if (wanted && !expected_fault) {
                valid |= 1u << path;
                if (wanted->response[0] == 0 && wanted->response[1] == 0)
                    ok |= 1u << path;
            }
            check(dut.watermark_qid[path] == (wanted ? wanted->qid : 0) &&
                  dut.watermark_gen[path] == (wanted ? wanted->generation : 0) &&
                  dut.watermark_seqnum[path] == (wanted ? wanted->sequence : 0) &&
                  dut.watermark_first_bresp[path] == (wanted ? wanted->response[0] : 0) &&
                  dut.watermark_second_bresp[path] == (wanted ? wanted->response[1] : 0),
                  "held watermark fields differ from the accepted retire and paired responses");
        }
        check(dut.watermark_valid == valid && dut.watermark_ok == ok,
              "wrong watermark trust or success bits for paired BRESP");
    }
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Bench b;
        b.coordinated_reset({59, 60});
        b.hold_aw = b.hold_w = true;
        b.hold_b = {true, true};
        constexpr u64 same_seq = 0xd201037fa0000042ULL;
        b.post(0, 9, same_seq, 0x100001000ULL, {2, 0});
        b.post(1, 173, same_seq, 0x200001000ULL, {0, 3});
        b.wait_for([&] { return b.accepted == 2 && b.aw_wait >= 4; },
                   "simultaneous sources or held AW not covered");
        b.hold_aw = false;
        b.wait_for([&] { return b.w_wait >= 5; }, "held W not covered");
        b.hold_w = false;
        b.wait_for([&] { return b.writes == 1; }, "first real W missing");
        b.post(0, 12, same_seq + 1, 0x100002000ULL);
        b.post(1, 184, same_seq + 1, 0x200002000ULL, {1, 2});
        b.wait_for([&] { return b.accepted == 4; }, "writer did not fill before held B");
        b.post(0, 13, same_seq + 2, 0x100003000ULL);
        b.wait_for([&] { return b.accepted == 5; }, "writer never reached full accepted debt");
        b.post(1, 212, same_seq + 2, 0x200003000ULL);
        b.tick();
        b.retarget_pending(1, 245, 0x900003000ULL);
        b.ticks(7);
        b.check(b.accepted == 5 && b.reports == 0 && b.blocked_offer >= 7,
                "held primary B failed to leave a true captured unaccepted offer");
        b.hold_b[0] = false;
        b.wait_for([&] { return b.second_ready(); }, "first shove did not reach its delayed B");
        b.ticks(5);
        b.check(b.reports == 0 && b.responses == 1, "first B did not remain nonterminal");
        b.hold_b[1] = false;
        b.wait_writes(6);
        b.ticks(12);

        b.hold_b[1] = true;
        b.post(0, 17, same_seq + 3, 0x100004000ULL);
        b.wait_for([&] { return b.second_ready(); }, "second B setup did not reach due cycle");
        b.post(1, 213, same_seq + 3, 0x200004000ULL);
        b.tick();
        const auto old_overlap = b.simultaneous;
        b.hold_b[1] = false;
        b.tick();
        b.check(b.simultaneous == old_overlap + 1, "new retire was not accepted on the same final B edge");
        b.wait_writes(8);

        b.hold_b[1] = true;
        b.post(0, 18, same_seq + 4, 0x100005000ULL);
        b.wait_for([&] { return b.second_ready(); }, "missing in-flight second B for coordinated reset");
        b.coordinated_reset({0, 63}, true);
        b.hold_b[1] = false;
        b.post(1, 2, 1, 0x300000000ULL);
        b.wait_writes(9);

        b.post(0, 3, 2, 0x300001000ULL, {0, 0}, Control::wrong_second_bid);
        b.wait_writes(10);
        b.post(1, 2, 3, 0x300002000ULL);
        b.wait_writes(11);
        b.ticks(5);
        b.check(b.faults == 1 && b.reports == 9, "wrong BID or subsequent good pair was misreported");

        b.coordinated_reset({0, 63});
        b.post(0, 4, 3, 0x300003040ULL + 1, {0, 0}, Control::unaligned_base);
        b.wait_writes(12);
        b.check(b.faults == 2 && b.reports == 9, "misaligned completion base was reported");
        b.coordinated_reset({0, 63});
        b.post(0, 5, 4, 0xffffffffffffff80ULL);
        b.wait_writes(13);
        b.ticks(8);

        b.check(b.accepted == 14 && b.addresses == 28 && b.writes == 28 &&
                b.responses == 27 && b.paired == 13 && b.reports == 10 && b.errors == 3 &&
                b.retargets == 1 && b.faults == 2 && b.cancelled == 1 &&
                b.full_debt > 0 && b.simultaneous > 0 && b.aw_wait >= 4 && b.w_wait >= 5 &&
                b.b_wait[0] > 0 && b.b_wait[1] > 0,
                "did not meet directed accept, write, result and stall coverage");
        std::cout << "PASS cp_b2_completion_observer checks=" << b.checks << " cycles=" << b.cycle
                  << " accepted=" << b.accepted << " aw=" << b.addresses
                  << " w=" << b.writes << " b=" << b.responses << " paired=" << b.paired
                  << " reports=" << b.reports << " errors=" << b.errors
                  << " retargets=" << b.retargets << " simultaneous=" << b.simultaneous
                  << " full_debt=" << b.full_debt << " blocked_offer=" << b.blocked_offer
                  << " aw_hold=" << b.aw_wait << " w_hold=" << b.w_wait
                  << " first_b_hold=" << b.b_wait[0] << " second_b_hold=" << b.b_wait[1]
                  << " faults=" << b.faults << " cancelled=" << b.cancelled << '\n';
    } catch (const std::exception& e) {
        std::cerr << "test_cp_b2_completion_observer: " << e.what() << '\n';
        return 1;
    }
}

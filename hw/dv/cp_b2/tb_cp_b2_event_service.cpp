// SPDX-License-Identifier: Apache-2.0
#include "Vtb_cp_b2_event_service_top.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <iostream>
#include <stdexcept>
#include <string>

namespace {
using Byte = std::uint8_t;
using Word = std::uint32_t;
using Value = std::uint64_t;
using Line = std::array<Byte, 64>;
constexpr Value line_base = 0x0000000212345600ULL;
constexpr Value target = 0x91c2e3f47715a6b8ULL, old_value = 0x0123456789abcdefULL;
constexpr Value limit_value = 0x0f1e2d3c4b5a6978ULL, read_error_value = 0x88ee07d7baad439dULL;
constexpr Value protocol_value = 0x04d4ab7ee0012cf6ULL, write_error_value = 0xe7d9a3bf6c2d5018ULL;
constexpr unsigned tid = 0x15, signal = 8, wait_opcode = 9, eq = 0, ge = 1, gt = 2;
constexpr unsigned okay = 0, bad_command = 1, exhausted = 2, read_error = 3, write_error = 4, protocol_error = 5;
constexpr unsigned axi_okay = 0, slverr = 2, max_cycles = 4096;
constexpr std::array<Value, 8> pre_words{
    target, 0xf3b8a482139d5ec0ULL, limit_value, read_error_value,
    0xc3a2607df49b51e6ULL, old_value, protocol_value, 0x67452301efcdab89ULL
};

enum Job : unsigned {
    Waiting, Signaling, WriteFail, ReadFail, PollLimit, LocalReject, Malformed, NumJobs
};
struct Result {
    unsigned status, raw, polls;
    Value observed;
};
struct Cmd {
    unsigned client, opcode, compare, max_polls, offset;
    Value value;
    Result expected;
    Value address() const { return line_base + offset; }
};
constexpr std::array<Cmd, NumJobs> cmds{{
    {0, wait_opcode, ge, 2, 0x28, target, {okay, axi_okay, 2, target}},
    {1, signal, eq, 0, 0x28, target, {okay, axi_okay, 0, 0}},
    {1, signal, eq, 0, 0x38, write_error_value, {write_error, slverr, 0, 0}},
    {0, wait_opcode, eq, 2, 0x18, read_error_value, {read_error, slverr, 1, 0}},
    {0, wait_opcode, gt, 2, 0x10, limit_value, {exhausted, axi_okay, 2, limit_value}},
    {1, wait_opcode, eq, 0, 0x10, limit_value, {bad_command, 0, 0, 0}},
    {0, wait_opcode, eq, 2, 0x30, protocol_value, {protocol_error, axi_okay, 1, 0}}
}};

// Independent expected physical order, not inferred from the DUT arbiter.
// Both a satisfied final poll and a final miss reach the same 2-poll limit.
struct Attempt {
    Job job;
    bool write;
    unsigned raw;
    bool yields;
    Value read_value;
};
constexpr std::array<Attempt, 8> attempts{{
    {Waiting, false, axi_okay, true, old_value},
    {Signaling, true, axi_okay, false, 0},
    {Waiting, false, axi_okay, false, target},
    {WriteFail, true, slverr, false, 0},
    {ReadFail, false, slverr, false, read_error_value},
    {PollLimit, false, axi_okay, true, limit_value},
    {PollLimit, false, axi_okay, false, limit_value},
    {Malformed, false, axi_okay, false, protocol_value}
}};

Line initial_line() {
    Line out{};
    for (unsigned lane = 0; lane < pre_words.size(); ++lane)
        for (unsigned b = 0; b < 8; ++b)
            out[8*lane + b] = static_cast<Byte>(pre_words[lane] >> (8*b));
    return out;
}

Value select_word(const Line& data, unsigned offset) {
    Value out = 0;
    for (unsigned b = 0; b < 8; ++b)
        out |= Value(data[offset+b]) << (8*b);
    return out;
}

Line independent_write(const Cmd& cmd) {
    Line data{};
    for (unsigned b = 0; b < 8; ++b)
        data[cmd.offset + b] = static_cast<Byte>(cmd.value >> (8*b));
    return data;
}

template <typename Wide>
Line unpack(const Wide& packed) {
    Line data{};
    for (unsigned b = 0; b < data.size(); ++b)
        data[b] = static_cast<Byte>(packed[b/4] >> (8*(b%4)));
    return data;
}

template <typename Wide>
void pack(Wide& packed, const Line& data) {
    for (unsigned w = 0; w < data.size() / 4; ++w) {
        packed[w] = 0;
        for (unsigned b = 0; b < 4; ++b)
            packed[w] |= Word(data[4*w + b]) << (8*b);
    }
}

struct Slot {
    const Cmd* outstanding = nullptr;
    const Cmd* offered = nullptr;
    unsigned polls = 0;
    bool can_report = false;
};

struct Ledger {
    bool ar = false, aw = false, w = false, suspect = false;
    unsigned accepted_ar = 0, accepted_w = 0, due = 0, injected = 0;
    Line offered_data{}, read_data{};
    Value strobe = 0;
};

struct Totals {
    unsigned jobs = 0, results = 0, ar = 0, aw = 0, w = 0, r = 0, b = 0;
    unsigned true_read = 0, true_write = 0, advances = 0, yields = 0;
    unsigned read_okay = 0, read_slverr = 0, write_okay = 0, write_slverr = 0;
    unsigned wrong_id = 0, nonlast = 0, w_first = 0, aw_hold = 0, b_hold = 0, r_hold = 0;
    unsigned held_results = 0, both_held = 0, peer_progress = 0, next_slot_block = 0, lane_bytes = 0;
    std::array<unsigned, 6> status{};
    std::array<unsigned, 2> client_results{};
};
class Bench {
public:
    Bench() {
        dut.clk = 0;
        dut.reset = 1;
        dut.req_valid = dut.rsp_ready = 0;
        for (unsigned c = 0; c < 2; ++c) {
            dut.req_opcode[c] = dut.req_arg0[c] = dut.req_arg1[c] = dut.req_arg2[c] = 0;
            dut.req_max_polls[c] = 0;
        }
        dut.awready = dut.wready = dut.arready = dut.bvalid = dut.rvalid = 0;
        dut.bid = dut.bresp = dut.rid = dut.rresp = dut.rlast = 0;
        pack(dut.rdata, Line{});
        for (unsigned i = 0; i < 4; ++i) {
            dut.clk = 0;
            dut.eval();
            dut.clk = 1;
            dut.eval();
        }
        dut.clk = 0;
        dut.reset = 0;
        dut.eval();
        verify(dut.req_ready == 3 && !dut.rsp_valid && !dut.protocol_fault,
               "common startup did not yield two free typed slots");
    }

    void run() {
        offer(Waiting);
        wait_for([&] { return step_index == 0 && bus.ar; }, "initial real WAIT AR was not accepted");
        offer(Signaling);
        wait_for([&] { return slots[1].outstanding == &cmds[Signaling]; }, "peer SIGNAL was not accepted during first WAIT poll");
        verify(step_index == 0 && bus.ar && total.true_read == 0,
               "peer was not eligible before genuine first MISS");
        wait_for([&] { return slots[1].can_report; }, "eligible SIGNAL did not finish before next WAIT poll");
        verify(step_index == 2 && total.true_write == 1 && total.yields == 1 && dut.rsp_valid == 2,
               "real B did not produce independently held SIGNAL result");
        offer(WriteFail);  // This descriptor waits behind the held client-1 receipt.
        wait_for([&] { return slots[0].can_report; }, "last real WAIT poll did not match updated lane");
        verify(dut.rsp_valid == 3 && total.peer_progress == 1 && slots[1].offered == &cmds[WriteFail],
               "second WAIT did not progress while SIGNAL result and subsequent request waited independently");
        for (unsigned n = 0; n < 8; ++n)
            tick();
        take(0);
        for (unsigned n = 0; n < 4; ++n)
            tick();
        verify(dut.rsp_valid == 2 && slots[1].offered == &cmds[WriteFail],
               "client 0 consumption disturbed still-held client 1 receipt");
        take(1);
        verify(slots[1].offered == &cmds[WriteFail] && !slots[1].outstanding,
               "new client 1 request refilled on the held result acceptance edge");
        wait_for([&] { return slots[1].outstanding == &cmds[WriteFail] && slots[1].can_report; },
                 "queued SIGNAL error transaction did not terminate normally");
        hold_take(1, 6);
        run_one(ReadFail);
        run_one(PollLimit);
        run_one(LocalReject);
        run_one(Malformed);
        for (unsigned i = 0; i < 4; ++i)
            tick();
        verify_totals();
    }

    void report() const {
        std::cout << "PASS cp_b2_event_service checks=" << checks << " cycles=" << cycles
                  << " jobs=" << total.jobs << " results=" << total.results
                  << " ok=" << total.status[okay] << " bad_command=" << total.status[bad_command]
                  << " wait_exhausted=" << total.status[exhausted] << " read_error=" << total.status[read_error]
                  << " write_error=" << total.status[write_error] << " protocol_error=" << total.status[protocol_error]
                  << " c0=" << total.client_results[0] << " c1=" << total.client_results[1]
                  << " ar=" << total.ar << " aw=" << total.aw << " w=" << total.w
                  << " wire_r=" << total.r << " wire_b=" << total.b
                  << " true_read=" << total.true_read << " true_write=" << total.true_write
                  << " advances=" << total.advances << " yields=" << total.yields
                  << " read_okay=" << total.read_okay << " read_slverr=" << total.read_slverr
                  << " write_okay=" << total.write_okay << " write_slverr=" << total.write_slverr
                  << " wrong_id=" << total.wrong_id << " nonlast=" << total.nonlast
                  << " w_first=" << total.w_first << " aw_hold=" << total.aw_hold
                  << " b_hold=" << total.b_hold << " r_hold=" << total.r_hold
                  << " held_results=" << total.held_results << " both_held=" << total.both_held
                  << " peer_progress=" << total.peer_progress << " next_slot_block=" << total.next_slot_block
                  << " lane_bytes=" << total.lane_bytes << '\n';
    }

private:
    Vtb_cp_b2_event_service_top dut;
    std::array<Slot, 2> slots{};
    const Line initial = initial_line();
    Line backing = initial;
    Ledger bus;
    Totals total;
    unsigned step_index = 0, cycles = 0, checks = 0;
    bool protocol_sticky = false;

    void verify(bool pass, const char* what) {
        ++checks;
        if (!pass)
            throw std::runtime_error(std::string(what) + " at cycle " + std::to_string(cycles) +
                                     ", independent AXI attempt " + std::to_string(step_index));
    }

    template <typename Ready>
    void wait_for(Ready ready, const char* why) {
        for (unsigned n = 0; n < 250 && !ready(); ++n)
            tick();
        verify(ready(), why);
    }

    void offer(Job j) {
        const auto& cmd = cmds[j];
        const unsigned c = cmd.client;
        verify(!slots[c].offered && !(dut.req_valid & (1u << c)),
               "client test replaced an unaccepted command");
        slots[c].offered = &cmd;
        dut.req_opcode[c] = cmd.opcode;
        dut.req_arg0[c] = cmd.address();
        dut.req_arg1[c] = cmd.value;
        dut.req_arg2[c] = cmd.compare;
        dut.req_max_polls[c] = cmd.max_polls;
        dut.req_valid |= 1u << c;
    }

    void take(unsigned c) {
        verify(slots[c].outstanding && slots[c].can_report && (dut.rsp_valid & (1u << c)),
               "no held client result at requested acceptance");
        dut.rsp_ready = 1u << c;
        tick();
        dut.rsp_ready = 0;
        verify(!slots[c].outstanding && !(dut.rsp_valid & (1u << c)),
               "actual typed response did not release exactly its own slot");
    }

    void hold_take(unsigned c, unsigned delay) {
        for (unsigned i = 0; i < delay; ++i) {
            tick();
            verify(dut.rsp_valid & (1u << c), "typed result VALID withdrawn during backpressure");
        }
        take(c);
    }

    void run_one(Job j) {
        const unsigned c = cmds[j].client;
        const unsigned before = step_index;
        offer(j);
        wait_for([&] { return slots[c].outstanding == &cmds[j] && slots[c].can_report; },
                 "typed single-owner event did not complete");
        if (j == LocalReject)
            verify(step_index == before, "zero-budget local reject touched the actual AXI attempt stream");
        hold_take(c, 6);
    }

    void drive_bus() {
        dut.arready = (cycles % 3) != 1;
        dut.wready = 1;
        dut.awready = bus.w && cycles >= bus.accepted_w + 9;
        dut.rvalid = dut.bvalid = 0;
        if (step_index == attempts.size())
            return;
        const auto& at = attempts[step_index];
        if (at.write) {
            if (bus.aw && bus.w && cycles >= bus.due) {
                dut.bvalid = 1;
                dut.bid = tid;
                dut.bresp = at.raw;
            }
            return;
        }
        if (!bus.ar)
            return;
        if (at.job == Malformed) {
            // The two off-contract envelopes and final valid echo are
            // deliberately separate bus transfers on the already owed R.
            constexpr std::array<unsigned, 3> offsets{7, 15, 24};
            if (cycles < bus.accepted_ar + offsets.at(bus.injected))
                return;
            dut.rid = bus.injected == 0 ? tid ^ 1u : tid;
            dut.rlast = bus.injected != 1;
        } else {
            if (cycles < bus.due)
                return;
            dut.rid = tid;
            dut.rlast = 1;
        }
        dut.rvalid = 1;
        dut.rresp = at.raw;
        pack(dut.rdata, bus.read_data);
    }

    void observe_slots() {
        if (dut.rsp_valid == 3 && !dut.rsp_ready)
            ++total.both_held;
        for (unsigned c = 0; c < 2; ++c) {
            auto& s = slots[c];
            const unsigned bit = 1u << c;
            verify(bool(dut.req_valid & bit) == bool(s.offered) &&
                   bool(dut.req_ready & bit) == !s.outstanding &&
                   bool(dut.eligible & bit) == bool(s.outstanding && !s.can_report),
                   "client slot admitted an overwrite/refill or lost WAIT eligibility");
            if (s.offered)
                verify(dut.req_opcode[c] == s.offered->opcode && dut.req_arg0[c] == s.offered->address() &&
                       dut.req_arg1[c] == s.offered->value && dut.req_arg2[c] == s.offered->compare &&
                       dut.req_max_polls[c] == s.offered->max_polls,
                       "held offered descriptor changed");
            if (s.outstanding)
                verify(dut.rsp_polls[c] == s.polls, "poll budget charged before a real matched RLAST");
            const bool visible = dut.rsp_valid & bit;
            verify(visible == s.can_report, "typed result offered without actual attribution or withdrew while held");
            if (!visible)
                continue;
            verify(s.outstanding != nullptr, "unowned visible completion");
            const auto& expected = s.outstanding->expected;
            verify(dut.rsp_status[c] == expected.status && dut.rsp_axi_resp[c] == expected.raw &&
                   dut.rsp_polls[c] == expected.polls && dut.rsp_observed[c] == expected.observed,
                   "typed held status/AXI response/polls/observed lane differs");
            if (s.offered)
                ++total.next_slot_block;
            if (!(dut.rsp_ready & bit))
                ++total.held_results;
        }
    }
    static bool matches(const Cmd& cmd, Value observed) {
        if (cmd.compare == ge) return observed >= cmd.value;
        if (cmd.compare == gt) return observed > cmd.value;
        return observed == cmd.value;
    }

    void check_read_wire(const Cmd& cmd) {
        verify(dut.araddr == cmd.address() && dut.arid == tid && dut.arlen == 0 &&
               dut.arsize == 3 && dut.arburst == 1,
               "actual AR lost original high byte address, fixed ID or narrow burst shape");
    }

    void check_aw_wire(const Cmd& cmd) {
        verify(dut.awaddr == cmd.address() && dut.awid == tid && dut.awlen == 0 &&
               dut.awsize == 3 && dut.awburst == 1,
               "actual AW lost original high byte address, fixed ID or narrow burst shape");
    }

    void check_w_wire(const Cmd& cmd) {
        const Value want_strobe = 0xffULL << cmd.offset;
        verify(dut.wlast && dut.wstrb == want_strobe && unpack(dut.wdata) == independent_write(cmd),
               "actual W data or byte mask escaped the exact addressed nonzero bus lane");
    }

    void observe_bus() {
        const bool ar = dut.arvalid && dut.arready;
        const bool aw = dut.awvalid && dut.awready;
        const bool w = dut.wvalid && dut.wready;
        const bool r = dut.rvalid && dut.rready;
        const bool b = dut.bvalid && dut.bready;
        verify(dut.rready && dut.bready, "dedicated responder channel did not accept accountable echoes");
        verify(bool(dut.ar_seen) == bus.ar && bool(dut.aw_seen) == bus.aw && bool(dut.w_seen) == bus.w &&
               bool(dut.suspect) == bus.suspect && bool(dut.protocol_fault) == protocol_sticky,
               "registered AXI phase debt or sticky diagnostics differs");
        if (step_index == attempts.size()) {
            verify(!dut.arvalid && !dut.awvalid && !dut.wvalid && !r && !b &&
                   !dut.read_owed && !dut.write_owed && !dut.attempt_advance && !dut.poll_yield,
                   "actual AXI traffic continued beyond independently planned terminal attempts");
            return;
        }

        const auto& at = attempts[step_index];
        const auto& cmd = cmds[at.job];
        auto& owner = slots[cmd.client];
        if (dut.arvalid || dut.awvalid || dut.wvalid || dut.read_owed || dut.write_owed || r || b)
            verify(owner.outstanding == &cmd && !owner.can_report && dut.active_owner == cmd.client,
                   "actual AXI offer violated per-owner RR attempt order");
        verify(at.write ? !dut.arvalid : (!dut.awvalid && !dut.wvalid),
               "next WAIT AR offered before the competing SIGNAL reached its real B terminal");

        const bool read_owed = !at.write && (bus.ar || ar);
        const bool write_owed = at.write && (bus.aw || aw) && (bus.w || w);
        const bool read_terminal = read_owed && r && dut.rid == tid && dut.rlast;
        const bool write_terminal = write_owed && b && dut.bid == tid;
        verify(bool(dut.read_owed) == read_owed && bool(dut.write_owed) == write_owed &&
               bool(dut.read_terminal) == read_terminal && bool(dut.write_terminal) == write_terminal &&
               bool(dut.attempt_advance) == (read_terminal || write_terminal) &&
               bool(dut.poll_yield) == (at.yields && read_terminal),
               "true matched terminal, actual RR advance or WAIT miss/yield differs");

        if (bus.ar && !dut.rvalid) {
            verify(!dut.arvalid && !owner.can_report,
                   "poll retried or expired from elapsed clocks while actual R was still owed");
            ++total.r_hold;
        }
        if (bus.w && !bus.aw && !dut.awready) {
            verify(dut.awvalid && !dut.wvalid && !dut.bvalid && !owner.can_report,
                   "actual W-first flight lost stalled AW, duplicated W or completed without AW");
            ++total.aw_hold;
        }
        if (bus.w && bus.aw && !dut.bvalid) {
            verify(!dut.awvalid && !dut.wvalid && !dut.arvalid && !owner.can_report,
                   "SIGNAL yielded, repeated an offer or completed before actual B");
            ++total.b_hold;
        }

        if (dut.arvalid) {
            verify(!bus.ar, "duplicate AR before true terminal");
            check_read_wire(cmd);
        }
        if (dut.awvalid) {
            verify(!bus.aw, "duplicate AW before true terminal");
            check_aw_wire(cmd);
        }
        if (dut.wvalid) {
            verify(!bus.w, "duplicate W before true terminal");
            check_w_wire(cmd);
        }
        if (ar) {
            bus.ar = true;
            bus.accepted_ar = cycles;
            bus.due = cycles + 11;
            // This is a memory snapshot of the real accepted address, not a
            // value read from the event client's output or result.
            const unsigned offset = unsigned(dut.araddr - line_base);
            bus.read_data = backing;
            verify(offset == cmd.offset && select_word(bus.read_data, offset) == at.read_value &&
                   select_word(bus.read_data, 0) == target,
                   "physical read fixture lacks exact selected data or wrong-low-lane success canary");
            if (step_index == 2) {
                verify(slots[1].outstanding == &cmds[Signaling] && slots[1].can_report &&
                       (dut.rsp_valid & 2) && !(dut.rsp_ready & 2),
                       "original WAIT did not have a real retry while peer SIGNAL outcome was held");
                ++total.peer_progress;
            }
            ++total.ar;
        }
        if (w) {
            verify(!bus.aw && !aw, "fixture did not actually accept W before AW");
            bus.w = true;
            bus.accepted_w = cycles;
            bus.offered_data = unpack(dut.wdata);
            bus.strobe = dut.wstrb;
            ++total.w_first;
            ++total.w;
        }
        if (aw) {
            verify(bus.w && cycles >= bus.accepted_w + 9,
                   "real AW did not follow a held independent W acceptance");
            bus.aw = true;
            bus.due = cycles + 11;
            ++total.aw;
        }
        if (r) {
            ++total.r;
            verify(!at.write && bus.ar && dut.rresp == at.raw && unpack(dut.rdata) == bus.read_data,
                   "model read echo escaped exact accepted address/data/response");
            if (!read_terminal) {
                verify(at.job == Malformed && !owner.can_report && bus.injected < 2 && read_owed &&
                       ((bus.injected == 0 && dut.rid == (tid ^ 1u) && dut.rlast) ||
                        (bus.injected == 1 && dut.rid == tid && !dut.rlast)),
                       "test emitted an unplanned unmatched read envelope");
                if (bus.injected == 0) ++total.wrong_id;
                else ++total.nonlast;
                ++bus.injected;
                bus.suspect = true;
                protocol_sticky = true;
            } else {
                if (at.job == Malformed)
                    verify(bus.injected == 2 && bus.suspect && protocol_sticky && matches(cmd, at.read_value),
                           "protocol terminal did not resolve the original owned read after both distinct bad echoes");
                if (at.job == ReadFail)
                    verify(matches(cmd, at.read_value), "actual R error must carry target-matching selected data");
                ++owner.polls;
                if (at.yields)
                    verify(!matches(cmd, at.read_value) && owner.polls < cmd.max_polls,
                           "programmed successful miss would not legitimately yield");
                else if (cmd.expected.status == okay || cmd.expected.status == exhausted)
                    verify(matches(cmd, at.read_value) == (cmd.expected.status == okay) &&
                           owner.polls == cmd.max_polls,
                           "final match-vs-exhaustion oracle did not cross the actual budget boundary");
                ++total.true_read;
                total.read_okay += unsigned(at.raw == axi_okay);
                total.read_slverr += unsigned(at.raw == slverr);
            }
        }
        if (b) {
            ++total.b;
            verify(at.write && write_terminal && bus.aw && bus.w && dut.bresp == at.raw,
                   "real modeled B did not match the true W/AW debt or specified response");
            if (at.raw == axi_okay) {
                for (unsigned byte = 0; byte < backing.size(); ++byte)
                    if ((bus.strobe >> byte) & 1) {
                        backing[byte] = bus.offered_data[byte];
                        ++total.lane_bytes;
                    }
                ++total.write_okay;
            } else {
                // Chosen error-response memory model leaves the line alone;
                // no rollback guarantee is inferred from that policy.
                ++total.write_slverr;
            }
            ++total.true_write;
        }
        if (read_terminal || write_terminal) {
            owner.can_report = !at.yields;
            total.yields += unsigned(at.yields);
            ++total.advances;
            ++step_index;
            bus = {};
        }
    }
    void tick() {
        verify(cycles < max_cycles, "fixture exceeded fixed cycle cap (not a production clock timeout)");
        dut.clk = 0;
        drive_bus();
        dut.eval();
        const unsigned accept = dut.req_valid & dut.req_ready;
        const unsigned consume = dut.rsp_valid & dut.rsp_ready;
        verify(!(accept & consume), "same client refilled while consuming its held result");
        // Inspect client-visible behavior before advancing any same-edge
        // bus completion; only after the edge may that new result be visible.
        observe_slots();
        observe_bus();
        dut.clk = 1;
        dut.eval();
        ++cycles;
        for (unsigned c = 0; c < 2; ++c) {
            auto& s = slots[c];
            const unsigned bit = 1u << c;
            if (accept & bit) {
                verify(!s.outstanding && s.offered, "accepted command without client capacity/offer");
                s.outstanding = s.offered;
                s.offered = nullptr;
                s.polls = 0;
                s.can_report = s.outstanding == &cmds[LocalReject];
                dut.req_valid &= ~bit;
                ++total.jobs;
            }
            if (consume & bit) {
                verify(s.outstanding && s.can_report, "consumed unexpected result");
                ++total.status[s.outstanding->expected.status];
                ++total.client_results[c];
                ++total.results;
                s.outstanding = nullptr;
                s.can_report = false;
            }
        }
    }

    void verify_totals() {
        verify(step_index == attempts.size() && !slots[0].outstanding && !slots[1].outstanding &&
               !slots[0].offered && !slots[1].offered && dut.req_ready == 3 && !dut.rsp_valid &&
               protocol_sticky && dut.protocol_fault, "final wait/write obligations or diagnostic were lost");
        verify(total.jobs == 7 && total.results == 7 && total.client_results == std::array<unsigned, 2>{4, 3} &&
               total.status == std::array<unsigned, 6>{2, 1, 1, 1, 1, 1},
               "typed outcome/recipient workload differs");
        verify(total.ar == 6 && total.aw == 2 && total.w == 2 && total.r == 8 && total.b == 2 &&
               total.true_read == 6 && total.true_write == 2 && total.advances == 8 && total.yields == 2 &&
               total.read_okay == 5 && total.read_slverr == 1 && total.write_okay == 1 && total.write_slverr == 1 &&
               total.wrong_id == 1 && total.nonlast == 1, "actual AXI response/attempt accounting differs");
        verify(total.w_first == 2 && total.aw_hold == 16 && total.b_hold == 20 && total.r_hold >= 70 &&
               total.peer_progress == 1 && total.both_held >= 8 && total.next_slot_block >= 12 &&
               total.lane_bytes == 8, "independent order/backpressure/lane-byte witnesses missing");
        const auto patch = independent_write(cmds[Signaling]);
        for (unsigned i = 0; i < backing.size(); ++i)
            verify(backing[i] == (i >= 40 && i < 48 ? patch[i] : initial[i]),
                   "unselected line sentinel or chosen modeled error-without-commit policy differs");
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
        std::cerr << "test_cp_b2_event_service: " << e.what() << '\n';
        return 1;
    }
}

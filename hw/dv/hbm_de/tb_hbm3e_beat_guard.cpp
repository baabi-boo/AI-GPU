// SPDX-License-Identifier: Apache-2.0
#include "VVX_hbm3e_beat_guard.h"
#include "verilated.h"

#include <algorithm>
#include <array>
#include <cstdint>
#include <deque>
#include <iostream>
#include <map>
#include <optional>
#include <random>
#include <stdexcept>
#include <vector>

namespace {
constexpr unsigned clients = 3, words = 16;
constexpr unsigned every_client = (1u << clients) - 1;
constexpr uint64_t full = ~uint64_t{0};
enum Op { Read, Write, Scrub, Invalid };
enum ReadFault { Clean, Corrected, Uncorrectable, WrongDirection };
using Beat = std::array<uint32_t, words>;

Beat pattern(unsigned seed) {
    Beat a{};
    for (unsigned i = 0; i < words; ++i)
        a[i] = 0x12fef457u * (seed + 1) ^ (0xaac82069u * (i + 3));
    return a;
}
Beat merge(Beat current, const Beat& replacement, uint64_t strobe) {
    for (unsigned byte = 0; byte < words * 4; ++byte) {
        if (((strobe >> byte) & 1u) == 0) continue;
        const unsigned word = byte / 4, shift = byte % 4 * 8;
        const uint32_t select = 0xffu << shift;
        current[word] = (current[word] & ~select) | (replacement[word] & select);
    }
    return current;
}
struct Req {
    unsigned client, tag, beat;
    Op op;
    Beat data = {};
    uint64_t strobe = 0;
    ReadFault read_fault = Clean;
    bool write_error = false;
    unsigned read_delay = 4, write_delay = 4;
    bool wrong_write_direction = false;
    unsigned key() const { return 256 * client + tag; }
};
struct Rsp {
    unsigned client, tag;
    Op op;
    Beat data;
    bool corrected, error;
    bool operator==(const Rsp& r) const {
        return client == r.client && tag == r.tag && op == r.op && data == r.data
            && corrected == r.corrected && error == r.error;
    }
};
struct Cmd {
    unsigned tag, beat;
    bool write;
    Beat data;
    bool operator==(const Cmd& c) const {
        return tag == c.tag && beat == c.beat && write == c.write && data == c.data;
    }
};
struct Active {
    Req req;
    bool needs_write;
    Beat merge_result = {};
    std::optional<unsigned> prior_read_tag;
};
struct Pending {
    Cmd cmd;
    unsigned due;
    Beat sample;
    bool read_corrected, error, wrong_direction, suspect;
};

class Bench {
public:
    Bench() {
        dut.reset = 1;
        tick();
        dut.reset = 0;
        cycles = 0;
    }

    unsigned tick(const std::vector<Req>& offered = {}, bool cmd_ready = true,
                  unsigned response_ready = every_client, bool deliver = true,
                  std::optional<unsigned> stale = {}) {
        dut.clk = 0;
        dut.req_valid = 0;
        dut.rsp_ready = response_ready;
        dut.native_req_ready = cmd_ready;
        dut.native_rsp_valid = 0;
        dut.native_rsp_write = 0;
        dut.native_rsp_error = 0;
        dut.native_rsp_corrected = 0;

        for (const auto& r : offered) {
            check(!(dut.req_valid & (1u << r.client)), "test attempted two ingress packets on one client");
            dut.req_valid |= 1u << r.client;
            dut.req_tag[r.client] = r.tag;
            dut.req_beat[r.client] = r.beat;
            dut.req_op[r.client] = r.op;
            dut.req_strobe[r.client] = r.strobe;
            for (unsigned i = 0; i < words; ++i) dut.req_data[r.client][i] = r.data[i];
        }

        std::optional<unsigned> choice;
        if (deliver && !stale)
            for (unsigned i = 0; i < pending.size(); ++i)
                if (pending[i].due <= cycles) choice = i;

        if (choice) {
            const auto& r = pending[*choice];
            dut.native_rsp_valid = 1;
            dut.native_rsp_tag = r.cmd.tag;
            dut.native_rsp_write = r.cmd.write != r.wrong_direction;
            dut.native_rsp_corrected = r.read_corrected;
            dut.native_rsp_error = r.error;
            for (unsigned i = 0; i < words; ++i) dut.native_rsp_data[i] = r.sample[i];
        } else if (stale) {
            dut.native_rsp_valid = 1;
            dut.native_rsp_tag = *stale;
        }

        dut.eval();
        if (!dut.reset) {
            // Consume old native replies before new command observations
            // only after checking that host output came from an earlier result.
            check_responses();
            if (dut.native_rsp_valid)
                check(dut.native_rsp_ready, "native reply was not consumed");
            if (choice) complete_native(*choice);
            if (dut.native_req_valid) check_native_cmd();
            else check(!held_command, "native valid disappeared while stalled");
        }
        const unsigned admitted = dut.req_ready & dut.req_valid;
        check((admitted & (admitted - 1)) == 0, "guard admitted multiple requests on one arbitration edge");
        for (const auto& r : offered) {
            if (!(admitted & (1u << r.client))) continue;
            check(live.emplace(r.key(), r).second, "client tag accepted twice");
            if (r.op == Scrub) {
                check(!scrub_live, "more than one scrub operation outstanding");
                scrub_live = r.key();
            }
            if (r.op == Invalid || (r.op == Write && r.strobe == 0)) {
                check(!active.count(r.beat) && same_beat[r.beat].empty(), "test local op overlaps another beat owner");
                expected.emplace(r.key(), Rsp{r.client, r.tag, r.op, {}, false, r.op == Invalid});
            } else {
                same_beat[r.beat].push_back(r.key());
            }
            ++accepted;
        }
        dut.clk = 1;
        dut.eval();
        ++cycles;
        return admitted;
    }

    void push(const Req& req, bool deliver = true, unsigned response_ready = every_client) {
        for (unsigned i = 0; i < 4000; ++i)
            if (tick({req}, i % 5 != 1, response_ready, deliver))
                return;
        check(false, "ingress did not progress");
    }
    void drain() {
        for (unsigned i = 0; i < 16000 && !live.empty(); ++i)
            tick({}, i % 5 != 2, i % 3 == 1 ? 5 : 7);
        check(live.empty() && pending.empty() && active.empty(), "transaction lost or starved");
        for (unsigned i = 0; i < 5; ++i) tick();
    }
    void check(bool pass, const char* context) {
        ++checks;
        if (!pass) throw std::runtime_error("cycle " + std::to_string(cycles) + ": " + context);
    }
    bool completed(unsigned client, unsigned tag) const {
        return std::any_of(replies.begin(), replies.end(), [&](const Rsp& r) {
            return r.client == client && r.tag == tag;
        });
    }
    Beat contents(unsigned address) {
        return memory.try_emplace(address, pattern(address + 401)).first->second;
    }
    void wait_for_write(unsigned beat) {
        for (unsigned i = 0; i < 4000; ++i) {
            if (std::any_of(pending.begin(), pending.end(), [&](const Pending& p) {
                return p.cmd.write && p.cmd.beat == beat;
            })) return;
            tick();
        }
        check(false, "test did not reach the held write");
    }

    VVX_hbm3e_beat_guard dut;
    unsigned cycles = 0, checks = 0, accepted = 0, native_reads = 0, native_writes = 0;
    unsigned overlapping_beats = 0, malformed_echoes = 0;
    std::vector<Rsp> replies;
    std::optional<unsigned> last_rmw_read_tag;

private:
    std::map<unsigned, Req> live;
    std::map<unsigned, Rsp> expected;
    std::map<unsigned, std::deque<unsigned>> same_beat;
    std::map<unsigned, Active> active;
    std::vector<Pending> pending;
    std::map<unsigned, Beat> memory;
    std::optional<unsigned> scrub_live;
    std::optional<Cmd> held_command;
    std::array<std::optional<Rsp>, clients> held_responses;

    void check_responses() {
        for (unsigned c = 0; c < clients; ++c) {
            if (dut.rsp_valid & (1u << c)) {
                Rsp r{c, dut.rsp_tag[c], Op(dut.rsp_op[c]), {},
                      bool(dut.rsp_corrected & (1u << c)), bool(dut.rsp_error & (1u << c))};
                for (unsigned i = 0; i < words; ++i) r.data[i] = dut.rsp_data[c][i];
                const unsigned k = 256 * c + r.tag;
                check(expected.count(k) && r == expected.at(k), "early, misrouted, duplicated, or incorrect client response");
                if (held_responses[c])
                    check(r == *held_responses[c], "stalled client response changed");
                if (dut.rsp_ready & (1u << c)) {
                    held_responses[c].reset();
                    if (r.op == Scrub) scrub_live.reset();
                    expected.erase(k);
                    live.erase(k);
                    replies.push_back(r);
                } else held_responses[c] = r;
            } else {
                check(!held_responses[c], "client response valid dropped");
            }
        }
    }
    void check_native_cmd() {
        Cmd cmd{dut.native_req_tag, dut.native_req_beat, dut.native_req_write != 0, {}};
        for (unsigned i = 0; i < words; ++i) cmd.data[i] = dut.native_req_data[i];
        if (held_command)
            check(cmd == *held_command, "held native command changed");
        if (!dut.native_req_ready) {
            held_command = cmd;
            return;
        }
        held_command.reset();

        auto& fifo = same_beat[cmd.beat];
        check(!fifo.empty(), "native command has no accepted request");
        const auto& r = live.at(fifo.front());
        if (!active.count(cmd.beat)) {
            const bool whole_write = r.op == Write && r.strobe == full;
            active.emplace(cmd.beat, Active{r, whole_write, r.data, {}});
        }
        auto& run = active.at(cmd.beat);
        check(run.req.key() == r.key(), "same-beat lock owner changed");
        check(std::none_of(pending.begin(), pending.end(), [&](const Pending& p) {
            return p.cmd.beat == cmd.beat;
        }), "competing beat request crossed the native reservation");
        check(cmd.write == run.needs_write, "native RMW order or scrub phase wrong");
        check(cmd.data == (cmd.write ? run.merge_result : Beat{}), "bad byte merge, write data, or zeroed read payload");
        if (run.prior_read_tag)
            check(*run.prior_read_tag != cmd.tag, "native read and write phases aliased");
        if (cmd.write) ++native_writes;
        else ++native_reads;
        bool corrected = !cmd.write && r.read_fault == Corrected;
        bool error = cmd.write ? r.write_error : r.read_fault == Uncorrectable;
        bool wrong = cmd.write ? r.wrong_write_direction : r.read_fault == WrongDirection;
        pending.push_back({cmd, cycles + (cmd.write ? r.write_delay : r.read_delay),
                           cmd.write ? Beat{} : contents(cmd.beat), corrected, error, wrong, false});
        if (active.size() > 1) ++overlapping_beats;
        if (!cmd.write && r.op == Write) last_rmw_read_tag = cmd.tag;
    }
    void complete_native(unsigned index) {
        if (pending[index].wrong_direction) {
            // A malformed packet is not a physical completion; the actual
            // operation completes many cycles later with a proper echo.
            pending[index].wrong_direction = false;
            pending[index].suspect = true;
            pending[index].due = cycles + 20;
            ++malformed_echoes;
            return;
        }
        const auto p = pending[index];
        pending.erase(pending.begin() + index);
        auto& run = active.at(p.cmd.beat);
        const auto& r = run.req;
        const bool error = p.error || p.suspect;
        if (!p.cmd.write && !error && (r.op == Write || (r.op == Scrub && p.read_corrected))) {
            run.needs_write = true;
            run.prior_read_tag = p.cmd.tag;
            run.merge_result = r.op == Scrub ? p.sample : merge(p.sample, r.data, r.strobe);
            return;
        }
        if (p.cmd.write && !p.error)
            memory[p.cmd.beat] = p.cmd.data;
        const bool was_corrected = !error && (p.read_corrected || (run.prior_read_tag && r.read_fault == Corrected));
        const Beat result = !error && r.op == Read ? p.sample : Beat{};
        check(expected.emplace(r.key(), Rsp{r.client, r.tag, r.op, result, was_corrected, error}).second,
              "terminal native response duplicated");
        same_beat[p.cmd.beat].pop_front();
        active.erase(p.cmd.beat);
    }
};
}

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Bench t;
        // Old full write must actually complete before partial-read capture.
        // Then a different requester reading the same beat sees merged data,
        // while an independent beat must return before the old write.
        const unsigned a = 11, b = 15;
        const Beat initial = pattern(90), replacement = pattern(91);
        const uint64_t alternating = 0x8001223355aa1020ull;
        const auto granted = t.tick({Req{0, 7, a, Write, initial, full, Clean, false, 3, 100},
                                     Req{1, 7, a, Write, replacement, alternating, Corrected},
                                     Req{2, 7, b, Read}});
        t.check(granted == 1, "round-robin admission did not accept the first offered client");
        t.push({1, 7, a, Write, replacement, alternating, Corrected});
        t.push({2, 7, b, Read});
        t.push({2, 8, a, Read});
        for (unsigned i = 0; i < 45; ++i) t.tick();
        t.check(t.completed(2,7) && !t.completed(0,7) && !t.completed(1,7) && !t.completed(2,8),
                "different beat did not progress independently of active write/merge");
        t.drain();
        t.check(t.contents(a) == merge(initial, replacement, alternating), "untouched bytes were not preserved");

        // Two partials to one beat from different clients merge in order.
        const auto first_partial = pattern(99), last_partial = pattern(101);
        const uint64_t m0 = 0x0011ee889922aac0ull, m1 = 0x55aabbaa07400011ull;
        const auto old = t.contents(a);
        t.push({0, 13, a, Write, first_partial, m0, Clean, false, 14, 16});
        t.push({1, 13, a, Write, last_partial, m1});
        for (unsigned i = 0; i < 35; ++i) t.tick({}, true, 6);
        t.check(t.dut.rsp_valid & 1, "first writer response not retained under backpressure");
        t.push({2, 14, a, Read}, true, 6);
        t.drain();
        t.check(t.contents(a) == merge(merge(old, first_partial, m0), last_partial, m1),
                "concurrent partial updates lost one request");

        // Corrected-data scrub may not clobber a following foreground write.
        // One outstanding scrub consumes one slot without starving normals.
        const auto newest = pattern(405);
        t.push({2, 31, a, Scrub, {}, 0, Corrected, false, 18, 23});
        t.push({0, 32, a, Write, newest, full});
        t.check(t.tick({Req{1, 33, b, Scrub}}) == 0, "scrub cap did not hold");
        t.push({1, 34, b, Read});
        t.drain();
        t.check(t.contents(a) == newest, "scrub overwrote a newer foreground write");

        const auto count = t.native_writes;
        t.push({0, 40, a, Write, pattern(500), alternating, Uncorrectable});
        t.push({1, 41, a, Scrub, {}, 0, Uncorrectable});
        t.push({2, 42, a, Read});
        t.drain();
        t.check(t.native_writes == count && t.contents(a) == newest,
                "bad RMW/scrub read caused a destructive rewrite");
        t.push({1, 43, a, Scrub, {}, 0, Corrected, true});
        t.push({0, 44, a, Read});
        t.drain();
        t.check(t.native_writes == count + 1 && t.contents(a) == newest,
                "failed corrected scrub unexpectedly committed");

        // Valid no-op and invalid opcode are native-free and preserve identity.
        const auto after_failed = t.native_writes;
        t.push({0, 50, a, Write, pattern(600), 0});
        t.push({1, 50, a, Invalid});
        t.push({2, 50, a, Scrub});
        t.drain();
        t.check(t.native_writes == after_failed, "no-op/rejected/clean scrub ran a native write");

        std::mt19937 random(0xb216cc);
        for (unsigned i = 0; i < 160; ++i) {
            Op operation = i % 4 == 0 ? Read : Write;
            auto r = Req{unsigned(random() % clients), 64 + i % 160, 55 + unsigned(random() % 7),
                         operation, pattern(900 + i), i % 4 == 1 ? full : alternating,
                         i % 6 == 0 ? Corrected : Clean, false,
                         unsigned(1 + random() % 14), unsigned(1 + random() % 21)};
            t.push(r);
        }
        t.drain();
        t.check(t.overlapping_beats > 100 && !t.dut.protocol_fault, "random stream did not sustain safe parallelism");

        // A delayed duplicate from the READ phase must not discharge the
        // reservation or host response while the merged write is outstanding.
        Bench stale;
        const auto value = stale.contents(a);
        stale.push({0, 90, a, Write, replacement, alternating, Clean, false, 5, 80});
        stale.wait_for_write(a);
        stale.check(stale.last_rmw_read_tag.has_value(), "no prior read tag available");
        stale.push({1, 90, a, Read}, false);
        stale.tick({}, true, every_client, false, stale.last_rmw_read_tag);
        stale.check(stale.dut.protocol_fault && !stale.completed(0,90) && !stale.completed(1,90),
                    "stale read released an active reservation");
        stale.drain();
        stale.check(stale.contents(a) == merge(value, replacement, alternating),
                    "valid write no longer retired after stale read tag");

        Bench bad;
        const auto bad_old = bad.contents(a);
        bad.push({0, 30, a, Write, pattern(703), alternating, WrongDirection});
        bad.push({1, 30, a, Read});
        bad.push({2, 30, b, Read});
        for (unsigned i = 0; i < 16; ++i) bad.tick();
        bad.check(bad.dut.protocol_fault && bad.malformed_echoes == 1 && bad.completed(2, 30)
                  && !bad.completed(0, 30) && !bad.completed(1, 30),
                  "wrong READ echo released its beat or blocked a different beat");
        bad.drain();
        bad.check(bad.dut.protocol_fault && bad.native_writes == 0 && bad.contents(a) == bad_old,
                  "trusted echo after wrong direction allowed a merge/write");

        Bench write_fault;
        const auto intended = pattern(704);
        write_fault.push({0, 30, a, Write, intended, full, Clean, false, 4, 5, true});
        write_fault.push({1, 30, a, Read});
        write_fault.push({2, 30, b, Read});
        for (unsigned i = 0; i < 17; ++i) write_fault.tick();
        write_fault.check(write_fault.dut.protocol_fault && write_fault.malformed_echoes == 1
                          && write_fault.completed(2, 30)
                          && !write_fault.completed(0, 30) && !write_fault.completed(1, 30),
                          "wrong WRITE echo allowed an early completion or blocked an unrelated beat");
        write_fault.drain();
        write_fault.check(write_fault.contents(a) == intended && write_fault.native_writes == 1,
                          "proper WRITE echo failed to release beat to the client read");

        std::cout << "PASS hbm3e_beat_guard checks=" << t.checks + stale.checks + bad.checks + write_fault.checks
                  << " requests=" << t.accepted + stale.accepted + bad.accepted + write_fault.accepted
                  << " native_reads=" << t.native_reads + stale.native_reads + bad.native_reads + write_fault.native_reads
                  << " native_writes=" << t.native_writes + stale.native_writes + bad.native_writes + write_fault.native_writes
                  << " overlapping_beats=" << t.overlapping_beats << '\n';
        t.dut.final();
        stale.dut.final();
        bad.dut.final();
        write_fault.dut.final();
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}

// SPDX-License-Identifier: Apache-2.0
#include "Vtb_cp_b2_signal_queues.h"
#include "verilated.h"

#include <array>
#include <cstdint>
#include <deque>
#include <iostream>
#include <map>
#include <optional>
#include <stdexcept>
#include <string>
#include <vector>

namespace {

using u64 = std::uint64_t;
using Line = std::array<std::uint8_t, 64>;
constexpr std::array<u64, 2> rings{0x100002000ULL, 0x200004000ULL};
constexpr std::array<u64, 2> cmpls{0x300008000ULL, 0x40000a000ULL};
constexpr unsigned line_sentinel = 0xbd;
constexpr unsigned cp_ctrl = 0, cp_caps = 8;
constexpr unsigned q_base(unsigned q) { return 0x100 + 0x40 * q; }

struct Job {
    unsigned q, seq;
    u64 event, value;
};
struct Read {
    Job job;
    unsigned due;
    Line data;
};
struct Write {
    Job job;
    u64 address;
    bool shove;
    bool sent = false;
};
struct Control {
    bool aw, w, b, ar, r, rvalid;
    unsigned bresp, rresp, rdata;
};

u64 read64(const Line& line) {
    u64 value = 0;
    for (unsigned i = 0; i < 8; ++i)
        value |= u64{line[i]} << (8 * i);
    return value;
}

void store64(Line& line, unsigned offset, u64 value) {
    for (unsigned i = 0; i < 8; ++i)
        line[offset + i] = static_cast<std::uint8_t>(value >> (8 * i));
}

class Bench {
public:
    Bench() {
        dut.clk = 0;
        dut.reset = 1;
        dut.ctl_awvalid = dut.ctl_wvalid = dut.ctl_arvalid = 0;
        dut.ctl_bready = dut.ctl_rready = 1;
        dut.ring_arready = dut.ring_rvalid = 0;
        dut.data_awready = dut.data_wready = dut.data_bvalid = 0;
        dut.eval();
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.reset = 0;
        for (const auto address : cmpls) {
            for (const auto offset : {0, 64, 128})
                memory[address + offset].fill(line_sentinel);
        }
    }

    void check(bool condition, const char* message) {
        ++checks;
        if (!condition)
            throw std::runtime_error(std::string(message) + " at cycle " + std::to_string(cycle));
    }

    void add(unsigned q, unsigned seq) {
        const auto event = u64{0x9000} + q * 0x1000 + 64 * seq;
        const u64 value = (0x8192030405060708ULL ^ (0x0101210101030509ULL * seq)) + q;
        auto& line = memory[rings[q] + 64 * ((seq - 1) % 2)];
        line.fill(0);
        line[0] = 0x08; // stock CMD_EVENT_SIGNAL; independent wire encoder
        store64(line, 4, event);
        store64(line, 12, value);
        memory[event].fill(line_sentinel);
        const Job job{q, seq, event, value};
        by_event.emplace(event, job);
        unpublished[q].push_back(job);
    }

    void setup(unsigned q, bool enabled) {
        const auto base = q_base(q);
        write(base + 0x00, static_cast<unsigned>(rings[q]), false);
        write(base + 0x04, static_cast<unsigned>(rings[q] >> 32), true);
        write(base + 0x10, static_cast<unsigned>(cmpls[q]), false);
        write(base + 0x14, static_cast<unsigned>(cmpls[q] >> 32), true);
        write(base + 0x18, 7, false);
        write(base + 0x1c, enabled, true);
    }

    void stage(unsigned q, unsigned tail) { write(q_base(q) + 0x20, tail, q != 0); }

    void publish(unsigned q) {
        // AR is monitored against this independent per-queue publication
        // ledger. Before this call, staged LO cannot make any job fetchable.
        for (const auto& job : unpublished[q])
            posted[q].push_back(job);
        unpublished[q].clear();
        write(q_base(q) + 0x24, 0, q == 0);
    }

    void write(unsigned address, unsigned value, bool w_first) {
        dut.ctl_awaddr = address;
        dut.ctl_wdata = value;
        bool aw = false, w = false;
        for (unsigned t = 0; t < 40; ++t) {
            dut.ctl_awvalid = !aw && (!w_first || w);
            dut.ctl_wvalid = !w && (w_first || aw);
            const auto ct = step();
            aw |= ct.aw;
            w |= ct.w;
            if (ct.b) {
                check(aw && w && ct.bresp == 0, "invalid AXI-Lite write response");
                dut.ctl_awvalid = dut.ctl_wvalid = 0;
                ++doorbell_writes;
                return;
            }
        }
        check(false, "AXI-Lite write did not finish");
    }

    unsigned read(unsigned address) {
        dut.ctl_araddr = address;
        bool ar = false;
        std::optional<unsigned> held;
        unsigned delay = 3;
        for (unsigned t = 0; t < 40; ++t) {
            dut.ctl_arvalid = !ar;
            dut.ctl_rready = delay == 0;
            const auto ct = step();
            ar |= ct.ar;
            if (held)
                check(ct.rvalid && ct.rdata == *held && ct.rresp == 0, "held AXI-Lite read changed");
            if (ct.r) {
                check(ar && ct.rresp == 0, "invalid AXI-Lite read response");
                dut.ctl_arvalid = 0;
                dut.ctl_rready = 1;
                return ct.rdata;
            }
            if (ct.rvalid) {
                held = ct.rdata;
                if (delay) --delay;
            }
        }
        check(false, "AXI-Lite read did not finish");
        return 0;
    }

    void ticks(unsigned n) {
        while (n--) step();
    }

    template <typename Predicate>
    void wait_for(Predicate predicate, const char* message) {
        for (unsigned t = 0; t < 1200 && !predicate(); ++t) step();
        check(predicate(), message);
    }

    bool event_waits_for_b() const { return active[0] && active[0]->sent; }

    std::array<unsigned, 2> fetched{}, event_acks{}, completed{};
    std::array<std::vector<u64>, 2> fetch_addresses;
    std::vector<unsigned> event_order;
    bool hold_event_b = false, hold_completion_b = false;
    unsigned checks = 0, doorbell_writes = 0, completion_acks = 0;
    unsigned event_b_holds = 0, completion_b_holds = 0;

private:
    Vtb_cp_b2_signal_queues dut;
    unsigned cycle = 0;
    std::array<std::deque<Job>, 2> unpublished, posted;
    std::array<std::optional<Read>, 2> read_pending;
    std::array<std::optional<Write>, 2> active;
    std::optional<unsigned> shove_next;
    std::array<unsigned, 2> started{};
    std::map<u64, Job> by_event;
    std::map<u64, Line> memory;

    Control step() {
        dut.clk = 0;
        dut.ring_arready = 0;
        dut.ring_rvalid = 0;
        dut.data_awready = 0;
        dut.data_wready = 0;
        dut.data_bvalid = 0;
        for (unsigned p = 0; p < 2; ++p) {
            const auto bit = 1u << p;
            if (cycle % (3 + p) != p) dut.ring_arready |= bit;
            if (cycle % (4 + p) != p) dut.data_awready |= bit;
            if (cycle % (3 + p) == p) dut.data_wready |= bit;
            if (active[p] && active[p]->sent && !(p == 0 ? hold_event_b : hold_completion_b))
                dut.data_bvalid |= bit;
            if (read_pending[p] && cycle >= read_pending[p]->due) {
                dut.ring_rvalid |= bit;
                for (unsigned w = 0; w < 16; ++w) {
                    std::uint32_t value = 0;
                    for (unsigned b = 0; b < 4; ++b)
                        value |= std::uint32_t{read_pending[p]->data[4 * w + b]} << (8 * b);
                    dut.ring_rdata[p][w] = value;
                }
            }
        }
        dut.eval();

        const Control control{bool(dut.ctl_awvalid && dut.ctl_awready),
                              bool(dut.ctl_wvalid && dut.ctl_wready),
                              bool(dut.ctl_bvalid && dut.ctl_bready),
                              bool(dut.ctl_arvalid && dut.ctl_arready),
                              bool(dut.ctl_rvalid && dut.ctl_rready), bool(dut.ctl_rvalid),
                              dut.ctl_bresp, dut.ctl_rresp, dut.ctl_rdata};
        for (unsigned q = 0; q < 2; ++q) {
            const auto bit = 1u << q;
            if (dut.ring_arvalid & bit) {
                check(!posted[q].empty() && !read_pending[q], "unposted/wrong queue fetch");
                const auto job = posted[q].front();
                const auto address = rings[q] + 64 * ((job.seq - 1) % 2);
                check(dut.ring_araddr[q] == address && dut.ring_arsize[q] == 6 &&
                      dut.ring_arlen[q] == 0 && dut.ring_arburst[q] == 1,
                      "stock ring address/line shape mismatch");
                if (dut.ring_arready & bit) {
                    fetch_addresses[q].push_back(address);
                    posted[q].pop_front();
                    read_pending[q] = Read{job, cycle + 3 + q * 5, memory.at(address)};
                }
            }
            if (dut.ring_rvalid & dut.ring_rready & bit) {
                check(read_pending[q] && read_pending[q]->job.q == q &&
                      read_pending[q]->job.seq == fetched[q] + 1,
                      "read response has no matching ordered queue AR");
                ++fetched[q];
                read_pending[q].reset();
            }
        }

        for (unsigned p = 0; p < 2; ++p) {
            const auto bit = 1u << p;
            if (dut.data_awvalid & bit) {
                check(!active[p] && dut.data_awlen[p] == 0 && dut.data_awburst[p] == 1 &&
                      dut.data_awsize[p] == (p == 0 ? 3 : 6), "unexpected outstanding write/AXI shape");
                const auto addr = dut.data_awaddr[p];
                if (dut.data_awready & bit)
                    p == 0 ? start_event(addr) : start_completion(addr);
            }
            if (dut.data_wvalid & bit) {
                check(active[p] && !active[p]->sent, "write without its address handshake");
                const auto& w = *active[p];
                const auto value = (u64{dut.data_wdata[p][1]} << 32) | dut.data_wdata[p][0];
                check(value == (p == 0 ? w.job.value : w.job.seq) && (dut.data_wlast & bit) &&
                      dut.data_wstrb[p] == (p == 0 ? 0xffULL : ~u64{0}), "wrong event/completion data");
                for (unsigned k = 2; k < 16; ++k)
                    check(dut.data_wdata[p][k] == 0, "unexpected high write lanes");
                if (dut.data_wready & bit) {
                    auto& line = memory.at(w.address);
                    for (unsigned b = 0; b < line.size(); ++b) {
                        if (dut.data_wstrb[p] & (u64{1} << b))
                            line[b] = static_cast<std::uint8_t>(dut.data_wdata[p][b / 4] >> (8 * (b % 4)));
                    }
                    active[p]->sent = true;
                }
            }
            if ((dut.data_bready & bit) && !(dut.data_bvalid & bit))
                ++(p == 0 ? event_b_holds : completion_b_holds);
            if (dut.data_bvalid & dut.data_bready & bit) {
                check(active[p] && active[p]->sent, "write acknowledgment without payload");
                const auto w = *active[p];
                active[p].reset();
                if (p == 0) {
                    check(w.job.seq == event_acks[w.job.q] + 1, "event ack order mismatch");
                    check_event_bytes(w.job);
                    ++event_acks[w.job.q];
                } else {
                    ++completion_acks;
                    if (w.shove) {
                        ++completed[w.job.q];
                        shove_next.reset();
                    } else {
                        check(!shove_next, "another completion already needs its second write");
                        shove_next = w.job.q;
                    }
                }
            }
        }
        dut.clk = 1;
        dut.eval();
        ++cycle;
        return control;
    }

    void start_event(u64 address) {
        const auto it = by_event.find(address);
        check(it != by_event.end(), "event used unknown address");
        const auto job = it->second;
        check(job.seq == started[job.q] + 1 && job.seq <= fetched[job.q],
              "event was duplicated, out of order, or not fetched");
        active[0] = Write{job, address, false};
        ++started[job.q];
        event_order.push_back(job.q);
    }

    void start_completion(u64 address) {
        const bool shove = shove_next.has_value();
        unsigned q = 0;
        if (shove) {
            q = *shove_next;
            check(address == cmpls[q] + 64, "second completion write not routed to its queue");
        } else {
            check(address == cmpls[0] || address == cmpls[1], "unknown completion destination");
            q = address == cmpls[0] ? 0 : 1;
        }
        const auto seq = completed[q] + 1;
        check(event_acks[q] >= seq, "queue completed before real event B acknowledgment");
        active[1] = Write{Job{q, seq, 0, 0}, address, shove};
    }

    void check_event_bytes(const Job& job) {
        const auto& line = memory.at(job.event);
        check(read64(line) == job.value, "event value not in modeled memory");
        for (unsigned b = 8; b < line.size(); ++b)
            check(line[b] == line_sentinel, "event overwrote adjacent bytes");
    }

public:
    void check_terminal(unsigned n) {
        for (unsigned q = 0; q < 2; ++q) {
            check(event_acks[q] == n && completed[q] == n, "wrong terminal count");
            check(read(q_base(q) + 0x28) == n, "stock Q_SEQNUM mismatch");
            check(read64(memory.at(cmpls[q])) == n && read64(memory.at(cmpls[q] + 64)) == n,
                  "modeled completion lines do not carry the post-retire sequence");
            for (std::size_t i = 0; i < 64; ++i) {
                check(memory.at(cmpls[q] + 128)[i] == line_sentinel, "completion clobbered neighbor");
                if (i >= 8)
                    check(memory.at(cmpls[q])[i] == 0 && memory.at(cmpls[q] + 64)[i] == 0,
                          "completion line padding differs");
            }
        }
    }
};

} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Bench b;
        b.check((b.read(cp_caps) & 0xff) == 2, "expected two queue windows");
        b.setup(0, true);
        b.setup(1, false);
        for (unsigned q = 0; q < 2; ++q) {
            b.add(q, 1);
            b.add(q, 2);
            b.stage(q, 128);
        }
        b.ticks(15);
        b.check(b.fetch_addresses[0].empty() && b.fetch_addresses[1].empty(), "LO committed a doorbell");
        b.publish(0);
        b.publish(1);
        b.ticks(12);
        b.check(b.fetch_addresses[0].empty() && b.fetch_addresses[1].empty(), "global gate was bypassed");

        b.hold_event_b = true;
        b.hold_completion_b = true;
        b.write(cp_ctrl, 1, false);
        b.wait_for([&] { return b.event_waits_for_b(); }, "enabled queue failed to post its event");
        b.check(b.fetch_addresses[1].empty(), "queue-local enable was bypassed");
        b.write(q_base(1) + 0x1c, 1, true);
        b.wait_for([&] { return b.fetched[1] > 0; }, "second queue did not fetch during first event");
        b.ticks(24);
        b.check(b.event_order == std::vector<unsigned>{0} && b.completion_acks == 0 &&
                b.read(q_base(0) + 0x28) == 0 && b.read(q_base(1) + 0x28) == 0,
                "second resource issue or premature retirement while first event B held");

        b.hold_event_b = false;
        b.wait_for([&] { return b.event_acks == std::array<unsigned, 2>{2, 2}; },
                   "ordinary events did not both progress behind completion-port backpressure");
        b.check(b.completion_acks == 0, "held completion B was not independently delayed");
        b.hold_completion_b = false;
        b.wait_for([&] { return b.completed == std::array<unsigned, 2>{2, 2}; },
                   "did not observe both real completion writes per event");
        b.check_terminal(2);

        for (unsigned q = 0; q < 2; ++q) {
            b.add(q, 3);
            b.add(q, 4);
            b.stage(q, 256);
        }
        b.ticks(24);
        b.check(b.fetched == std::array<unsigned, 2>{2, 2}, "LO alone fetched on later wrap");
        b.publish(1);  // reverse the MMIO doorbell order on the second ring pass
        b.publish(0);
        b.wait_for([&] { return b.completed == std::array<unsigned, 2>{4, 4}; },
                   "wrapped normal ring work did not retire");
        b.check_terminal(4);
        b.ticks(20);
        for (unsigned q = 0; q < 2; ++q) {
            const auto base = rings[q];
            b.check(b.fetch_addresses[q] == (std::vector<u64>{base, base + 64, base, base + 64}),
                    "did not fetch exactly the legal physical ring wrap");
        }
        b.check(b.event_order.size() == 8 && b.completion_acks == 16 &&
                b.event_b_holds > 0 && b.completion_b_holds > 0, "missing real modeled completion coverage");
        std::cout << "PASS cp_b2_signal_queues checks=" << b.checks
                  << " control_writes=" << b.doorbell_writes << " ring_reads=" << b.fetched[0] + b.fetched[1]
                  << " event_acks=" << b.event_acks[0] + b.event_acks[1]
                  << " completion_acks=" << b.completion_acks
                  << " event_b_holds=" << b.event_b_holds << " completion_b_holds=" << b.completion_b_holds
                  << " retired_q0=" << b.completed[0] << " retired_q1=" << b.completed[1] << '\n';
    } catch (const std::exception& e) {
        std::cerr << "test_cp_b2_signal_queues: " << e.what() << '\n';
        return 1;
    }
}

// SPDX-License-Identifier: Apache-2.0
#include "VVX_hbm3e_controller.h"
#include "verilated.h"

#include <array>
#include <cstdint>
#include <deque>
#include <iostream>
#include <map>
#include <optional>
#include <random>
#include <stdexcept>
#include <utility>
#include <vector>

namespace {
constexpr unsigned channels = 2, banks = 8, cols = 64, lanes = 8;
constexpr unsigned data_words = lanes * 2, code_words = lanes * 72 / 32;
constexpr unsigned slot_mask = 7;
constexpr unsigned all_channels = (1u << channels) - 1;
enum Op { ACT, PRE, RD, WR, REF };
enum class Fault { none, single_on_all_lanes, double_same_lane, mixed, transport };
using Data = std::array<uint32_t, data_words>;
using Code = std::array<uint32_t, code_words>;

struct Address {
    unsigned channel, bank, row, col;
    auto beat() const { return (((row * banks + bank) * cols + col) * channels) + channel; }
};
struct Request {
    Address addr;
    unsigned tag;
    bool write;
    Data data;
    Fault fault = Fault::none;
    unsigned delay = 1;
    bool reject_without_command = false;
};
struct Response {
    unsigned tag;
    bool write;
    Data data;
    bool corrected, error;
    bool operator==(const Response& rhs) const {
        return tag == rhs.tag && write == rhs.write && data == rhs.data
            && corrected == rhs.corrected && error == rhs.error;
    }
};
struct Command {
    unsigned op, bank, row, col, token;
    Code code;
    bool operator==(const Command& rhs) const {
        return op == rhs.op && bank == rhs.bank && row == rhs.row && col == rhs.col
            && token == rhs.token && code == rhs.code;
    }
};
struct Completion {
    unsigned token, tag, at;
    Code code;
    bool transport_error;
    Response expect;
};

template<typename Array> void put(Array& a, unsigned bit) {
    a.at(bit / 32) ^= uint32_t{1} << (bit % 32);
}
template<typename Array> bool bit(const Array& a, unsigned index) {
    return (a.at(index / 32) >> (index % 32)) & 1;
}
Data pattern(unsigned seed) {
    Data d{};
    for (unsigned i = 0; i < d.size(); ++i)
        d[i] = ((seed + 1) * 0xb2169123u) ^ ((i + 5) * 0x12e7bbe7u);
    return d;
}
// Software matrix oracle; neither encoder nor decoder copies RTL state.
Code encode(const Data& data) {
    Code c{};
    for (unsigned lane = 0; lane < lanes; ++lane) {
        unsigned source = lane * 64;
        const unsigned start = lane * 72;
        for (unsigned i = 1; i <= 71; ++i) {
            if ((i & (i - 1)) == 0) continue;
            if (bit(data, source)) put(c, start + i - 1);
            ++source;
        }
        for (unsigned parity = 1; parity < 72; parity <<= 1) {
            bool odd = false;
            for (unsigned i = 1; i <= 71; ++i)
                if (i & parity) odd ^= bit(c, start + i - 1);
            if (odd) put(c, start + parity - 1);
        }
        bool odd = false;
        for (unsigned i = 0; i < 71; ++i)
            odd ^= bit(c, start + i);
        if (odd) put(c, start + 71);
    }
    return c;
}

class Bench {
public:
    Bench() {
        reset();
        cycle = 0;
    }

    void reset() {
        dut.reset = 1;
        step({}, all_channels, false, false);
        dut.reset = 0;
        // The command adapter resets with the controller and flushes all
        // outstanding return tokens; the scoreboard models that contract.
        inflight.clear();
        completed.clear();
        queued = {};
        pending = {};
        rows = {};
        stalled_command = {};
        stalled_response.reset();
    }

    bool step(std::optional<Request> req = {}, unsigned command_ready = all_channels,
              bool response_ready = true, bool deliver = true,
              std::optional<std::pair<unsigned, unsigned>> stale = {}, bool direct = false) {
        dut.clk = 0;
        dut.req_valid = req.has_value();
        dut.rsp_ready = response_ready;
        dut.phy_cmd_ready = command_ready;
        dut.phy_cpl_valid = 0;
        dut.phy_cpl_error = 0;
        if (req) {
            dut.req_addr = req->addr.beat();
            dut.req_tag = req->tag;
            dut.req_write = req->write;
            for (unsigned i = 0; i < data_words; ++i)
                dut.req_wdata[i] = req->data[i];
        }
        std::array<std::optional<unsigned>, channels> selected{};
        dut.eval();
        for (unsigned c = 0; c < channels; ++c) {
            if (!dut.reset && (dut.phy_cmd_valid & (1u << c))) {
                const auto cmd = command(c);
                if (stalled_command[c])
                    check(*stalled_command[c] == cmd, "PHY command changed under backpressure");
                if (command_ready & (1u << c)) {
                    stalled_command[c].reset();
                    accept_command(c, cmd);
                } else {
                    stalled_command[c] = cmd;
                }
            } else if (!dut.reset) {
                check(!stalled_command[c], "PHY command valid dropped while stalled");
            }

            if (stale && stale->first == c) {
                dut.phy_cpl_valid |= 1u << c;
                dut.phy_cpl_token[c] = stale->second;
                for (unsigned w = 0; w < code_words; ++w)
                    dut.phy_cpl_rcode[c][w] = 0;
            } else if (deliver) {
                auto& q = pending[c];
                // Different read/write transfer latencies may reorder returns.
                for (unsigned s = 0; s < q.size(); ++s) {
                    if (q[s].at <= cycle || (direct && q[s].at == cycle + 1))
                        selected[c] = s;
                }
                if (selected[c]) {
                    const auto& x = q[*selected[c]];
                    dut.phy_cpl_valid |= 1u << c;
                    dut.phy_cpl_token[c] = x.token;
                    if (x.transport_error) dut.phy_cpl_error |= 1u << c;
                    for (unsigned w = 0; w < code_words; ++w)
                        dut.phy_cpl_rcode[c][w] = x.code[w];
                }
            }
        }
        dut.eval();

        if (!dut.reset && dut.rsp_valid) {
            Response actual = response();
            if (stalled_response)
                check(*stalled_response == actual, "host response changed while stalled");
            auto it = completed.find(actual.tag);
            check(it != completed.end(), "premature, unsolicited, or duplicated native completion");
            check(actual == it->second, "native response payload/identity/ECC mismatch");
            if (response_ready) {
                stalled_response.reset();
                completed.erase(it);
                check(inflight.erase(actual.tag) == 1, "completed an unaccepted tag");
                retired.push_back(actual);
            } else {
                stalled_response = actual;
            }
        } else if (!dut.reset) {
            check(!stalled_response, "host response valid dropped while stalled");
        }

        for (unsigned c = 0; c < channels; ++c) {
            if (!dut.reset && (dut.phy_cpl_valid & (1u << c))) {
                check(dut.phy_cpl_ready & (1u << c), "PHY completion failed to drain");
                if (selected[c]) {
                    const unsigned index = *selected[c];
                    auto& q = pending[c];
                    auto x = q[index];
                    if (dut.phy_protocol_fault & (1u << c)) {
                        x.expect.error = true;
                        x.expect.corrected = false;
                        x.expect.data = {};
                    }
                    check(completed.emplace(x.tag, x.expect).second, "PHY completion duplicated a tag");
                    q.erase(q.begin() + index);
                }
            }
        }
        const bool accepted = dut.req_valid && dut.req_ready;
        if (accepted) {
            check(inflight.emplace(req->tag, *req).second, "duplicate native tag accepted");
            if (req->reject_without_command) {
                auto expect = Response{req->tag, req->write, {}, false, true};
                completed.emplace(req->tag, expect);
            } else {
                queued[req->addr.channel][req->addr.bank].push_back(*req);
            }
        }
        dut.clk = 1;
        dut.eval();
        ++cycle;
        return accepted;
    }

    void push(const Request& r, unsigned ready = all_channels) {
        for (unsigned i = 0; i < 3000; ++i)
            if (step(r, ready)) return;
        check(false, "native input never admitted");
    }
    void drain() {
        for (unsigned i = 0; i < 10000 && !inflight.empty(); ++i)
            step();
        check(inflight.empty() && completed.empty(), "native operation lost or starved");
        for (unsigned c = 0; c < channels; ++c) {
            check(pending[c].empty(), "PHY completion missing");
            for (const auto& b : queued[c]) check(b.empty(), "bank still had requests");
        }
    }
    void wait_for_command(unsigned channel, unsigned count) {
        for (unsigned i = 0; i < 2000 && cas_count[channel] < count; ++i)
            step({}, all_channels, true, false);
        check(cas_count[channel] == count, "directed data command did not arrive");
    }
    void check(bool value, const char* description) {
        ++checks;
        if (!value)
            throw std::runtime_error("cycle " + std::to_string(cycle) + ": " + description);
    }

    VVX_hbm3e_controller dut;
    unsigned cycle = 0, checks = 0;
    std::array<unsigned, channels> cas_count{}, last_token{}, depth_peak{};
    std::vector<Response> retired;

private:
    std::array<std::array<std::deque<Request>, banks>, channels> queued;
    std::array<std::vector<Completion>, channels> pending;
    std::array<std::array<std::optional<unsigned>, banks>, channels> rows;
    std::array<std::optional<Command>, channels> stalled_command;
    std::optional<Response> stalled_response;
    std::map<unsigned, Request> inflight;
    std::map<unsigned, Response> completed;
    std::map<unsigned, Data> mem;

    Command command(unsigned ch) {
        Command op{dut.phy_cmd_op[ch], dut.phy_cmd_bank[ch], dut.phy_cmd_row[ch],
                   dut.phy_cmd_col[ch], dut.phy_cmd_token[ch], {}};
        for (unsigned i = 0; i < code_words; ++i)
            op.code[i] = dut.phy_cmd_wcode[ch][i];
        return op;
    }
    Response response() {
        Response r{dut.rsp_tag, dut.rsp_write != 0, {}, dut.rsp_corrected != 0, dut.rsp_error != 0};
        for (unsigned i = 0; i < data_words; ++i)
            r.data[i] = dut.rsp_rdata[i];
        return r;
    }

    void accept_command(unsigned c, const Command& cmd) {
        check(cmd.bank < banks && cmd.op <= REF, "invalid PHY command");
        auto& row = rows[c][cmd.bank];
        if (cmd.op == ACT) {
            check(!row, "double activation on a bank");
            row = cmd.row;
        } else if (cmd.op == PRE) {
            check(row.has_value(), "closed bank precharged");
            row.reset();
        } else if (cmd.op == REF) {
            check(!row, "open bank refreshed");
        } else {
            ++cas_count[c];
            last_token[c] = cmd.token;
            auto& q = queued[c][cmd.bank];
            check(row && *row == cmd.row && !q.empty(), "unexpected CAS on bank/row");
            const auto r = q.front();
            q.pop_front();
            check(r.addr.row == cmd.row && r.addr.col == cmd.col && r.write == (cmd.op == WR),
                  "lost address or per-bank CAS order");
            for (const auto& p : pending[c])
                check((p.token & slot_mask) != (cmd.token & slot_mask), "PHY slot reused before completion");
            const bool transport_error = r.fault == Fault::transport;
            Response expect{r.tag, r.write, {}, false, transport_error};
            const unsigned address = r.addr.beat();
            Code code{};
            if (r.write) {
                check(cmd.code == encode(r.data), "write lane codeword or lane position mismatch");
                if (!transport_error) mem[address] = r.data;
            } else {
                check(cmd.code == Code{}, "RD drove write payload");
                auto data = mem.try_emplace(address, pattern(address)).first->second;
                code = encode(data);
                if (r.fault == Fault::single_on_all_lanes) {
                    for (unsigned lane = 0; lane < lanes; ++lane)
                        put(code, lane * 72 + (lane * 13) % 72);
                    expect.corrected = true;
                }
                if (r.fault == Fault::double_same_lane || r.fault == Fault::mixed) {
                    put(code, 6 * 72 + 49);
                    put(code, 6 * 72 + 71);
                    if (r.fault == Fault::mixed) put(code, 2 * 72 + 30);
                    expect.error = true;
                }
                if (!expect.error) expect.data = data;
            }
            pending[c].push_back({cmd.token, r.tag, cycle + r.delay, code, transport_error, expect});
            if (depth_peak[c] < pending[c].size())
                depth_peak[c] = pending[c].size();
        }
        if (cmd.op != WR) check(cmd.code == Code{}, "non-WR leaked write data");
        if (cmd.op != RD && cmd.op != WR) check(cmd.token == 0, "maintenance leaked a transaction token");
    }
};
}

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Bench test;
        const Address a{0, 1, 3, 5}, b{1, 4, 9, 7};
        test.push({a, 5, true, pattern(56), Fault::none, 70}, 1);
        test.push({b, 6, true, pattern(71), Fault::none, 1}, 1);
        for (unsigned i = 0; i < 36; ++i) test.step({}, 1, false, false);
        test.check(test.cas_count[0] == 1 && test.cas_count[1] == 0, "channel stall was not independent");
        for (unsigned i = 0; i < 8; ++i)
            test.check(!test.step(Request{b, 5, false, {}}, all_channels, false, false),
                       "duplicate tag crossed channels");
        test.drain();
        test.check(test.retired.size() == 2 && test.retired[0].tag == 6 && test.retired[1].tag == 5,
                   "longer write completed before returned PHY token");

        test.push({a, 11, false, {}, Fault::single_on_all_lanes, 8});
        test.push({b, 12, false, {}, Fault::double_same_lane, 1});
        test.push({a, 13, false, {}, Fault::mixed, 9});
        test.push({b, 14, false, {}, Fault::transport, 1});
        test.push({b, 15, false, {}, Fault::none, 1});
        test.push({a, 246, true, pattern(777), Fault::transport, 11});
        for (unsigned i = 0; i < 60; ++i) test.step({}, all_channels, false);
        test.check(test.dut.rsp_valid, "no response held during downstream stall");
        test.drain();
        test.check(!test.dut.phy_protocol_fault, "per-request read error incorrectly poisoned the channel");

        // Completion in the same cycle is allowed; there must still be an
        // explicit completion handshake. Delayed completions above check that
        // accepting a PHY transaction is never by itself a native completion.
        const auto immediate = test.retired.size();
        test.push({b, 16, false, {}, Fault::none, 1});
        for (unsigned i = 0; i < 100 && test.retired.size() == immediate; ++i)
            test.step({}, all_channels, true, true, {}, true);
        test.check(test.retired.size() == immediate + 1, "coincident completion was not accepted");

        std::mt19937 rng(0xb21628);
        for (unsigned i = 0; i < 320; ++i) {
            const unsigned tag = 17 + i % 229;
            Request req{{unsigned(rng() % channels), unsigned(rng() % banks),
                         unsigned(rng() % 7), unsigned(rng() % cols)},
                        tag, (rng() & 1) != 0, pattern(709 + i),
                        Fault::none, unsigned(1 + (rng() % 19))};
            for (unsigned attempts = 0; ; ++attempts) {
                if (test.step(req, rng() % 4, rng() % 3 != 0, rng() % 5 != 0)) break;
                test.check(attempts < 3000, "random request blocked");
            }
        }
        test.drain();
        test.check(test.depth_peak[0] >= 2 && test.depth_peak[1] >= 2,
                   "random stream did not exercise multiple in-flight slots");
        test.check(!test.dut.refresh_overdue && !test.dut.phy_protocol_fault,
                   "unexpected timing or transfer fault");

        // Same slot, new generation: a stale duplicate must not retire the
        // current transaction even when its slot ID matches.
        test.push({a, 253, false, {}});
        test.drain();
        const unsigned stale = test.last_token[0];
        const auto count = test.cas_count[0];
        test.push({a, 254, false, {}, Fault::none, 35});
        test.wait_for_command(0, count + 1);
        const unsigned live = test.last_token[0];
        test.check((stale & slot_mask) == (live & slot_mask) && stale != live,
                   "diagnostic did not reuse a slot with another generation");
        test.step({}, all_channels, true, false, std::make_pair(0u, stale));
        test.check(test.dut.phy_protocol_fault == 1, "stale duplicate was not isolated to its channel");
        test.drain();
        test.check(test.retired.back().tag == 254 && test.retired.back().error,
                   "faulted channel did not fail the still-matching read");

        const auto faulted_count = test.cas_count[0];
        test.push({a, 255, true, pattern(333), Fault::none, 1, true});
        test.push({b, 1, false, {}});
        test.drain();
        test.check(test.cas_count[0] == faulted_count, "faulted request produced a new PHY access");
        test.check(test.retired.back().tag == 1 && !test.retired.back().error,
                   "healthy channel failed with a fault on the other channel");

        Bench refresh_fault;
        for (unsigned i = 0; i < 850; ++i) refresh_fault.step({}, 2);
        refresh_fault.check(refresh_fault.dut.refresh_overdue == 1,
                            "missed refresh did not identify the affected channel");
        refresh_fault.push({a, 99, false, {}, Fault::none, 1, true}, 2);
        refresh_fault.push({b, 100, false, {}}, 2);
        refresh_fault.drain();
        refresh_fault.check(refresh_fault.cas_count[0] == 0,
                            "refresh-faulted request was sent to memory");

        // Reset while one return is visibly stalled and another transaction
        // is still in flight. Both old host tags must be reusable afterward.
        Bench interrupted;
        interrupted.push({a, 100, false, {}, Fault::none, 1000});
        interrupted.push({b, 101, false, {}});
        for (unsigned i = 0; i < 50; ++i)
            interrupted.step({}, all_channels, false);
        interrupted.check(interrupted.cas_count[0] == 1 && interrupted.cas_count[1] == 1
                          && interrupted.dut.rsp_valid && interrupted.dut.rsp_tag == 101,
                          "reset setup lacks both outstanding and stalled response");
        interrupted.reset();
        interrupted.check(!interrupted.dut.rsp_valid && !interrupted.dut.phy_protocol_fault
                          && !interrupted.dut.refresh_overdue,
                          "reset left live response or fault state");
        interrupted.push({a, 100, false, {}});
        interrupted.push({b, 101, false, {}});
        interrupted.drain();
        interrupted.check(interrupted.retired.size() == 2, "old response leaked after coordinated reset");

        std::cout << "PASS hbm3e_controller checks=" << test.checks + refresh_fault.checks + interrupted.checks
                  << " native_completions=" << test.retired.size() + refresh_fault.retired.size() + interrupted.retired.size()
                  << " cas_ch0=" << test.cas_count[0] + refresh_fault.cas_count[0] + interrupted.cas_count[0]
                  << " cas_ch1=" << test.cas_count[1] + refresh_fault.cas_count[1] + interrupted.cas_count[1]
                  << " reset_cancellations=2\n";
        test.dut.final();
        refresh_fault.dut.final();
        interrupted.dut.final();
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}

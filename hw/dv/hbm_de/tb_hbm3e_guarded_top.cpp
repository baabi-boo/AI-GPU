// SPDX-License-Identifier: Apache-2.0
#include "VVX_hbm3e_guarded_top.h"
#include "verilated.h"

#include <algorithm>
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
constexpr unsigned clients = 3, channels = 2, banks = 8, columns = 64;
constexpr unsigned every_client = (1u << clients) - 1;
constexpr unsigned every_channel = (1u << channels) - 1;
constexpr uint64_t full_strobe = ~uint64_t{0};
using Beat = std::array<uint32_t, 16>;
using Code = std::array<uint32_t, 18>;
enum Op { Read, Write, Scrub };
enum Command { ACT, PRE, RD, WR, REF };

Beat pattern(unsigned seed) {
    Beat b{};
    for (unsigned i = 0; i < b.size(); ++i)
        b[i] = ((seed + 2) * 0x74b2e1a9u) ^ ((i + 3) * 0x5198347bu);
    return b;
}
Beat merge(Beat b, const Beat& replacement, uint64_t mask) {
    for (unsigned i = 0; i < b.size(); ++i) {
        uint32_t select = 0;
        for (unsigned byte = 0; byte < 4; ++byte)
            if ((mask >> (i * 4 + byte)) & 1) select |= 0xffu << (byte * 8);
        b[i] = (b[i] & ~select) | (replacement[i] & select);
    }
    return b;
}
void flip(Code& c, unsigned bit) {
    c.at(bit / 32) ^= uint32_t{1} << (bit % 32);
}

struct Request {
    unsigned client, tag, addr;
    Op op;
    Beat data = {};
    uint64_t strobe = 0;
    unsigned key() const { return client * 256 + tag; }
};
struct Response {
    unsigned client, tag;
    Op op;
    Beat data = {};
    bool corrected = false, error = false;
    unsigned key() const { return client * 256 + tag; }
    bool operator==(const Response& r) const {
        return client == r.client && tag == r.tag && op == r.op
            && data == r.data && corrected == r.corrected && error == r.error;
    }
};
struct WireCommand {
    unsigned op, bank, row, col, token;
    Code data;
    bool operator==(const WireCommand& c) const {
        return op == c.op && bank == c.bank && row == c.row && col == c.col
            && token == c.token && data == c.data;
    }
};
struct Pending {
    unsigned token, addr, due;
    bool write, error;
    Code code;
};

class Bench {
public:
    Bench() {
        dut.reset = 1;
        step();
        dut.reset = 0;
        cycles = 0;
    }

    unsigned step(const std::vector<Request>& offered = {}, unsigned command_ready = every_channel,
                  unsigned response_ready = every_client,
                  std::optional<std::pair<unsigned, unsigned>> stale = {}) {
        dut.clk = 0;
        dut.req_valid = 0;
        dut.rsp_ready = response_ready;
        dut.phy_cmd_ready = command_ready;
        dut.phy_cpl_valid = 0;
        dut.phy_cpl_error = 0;
        for (const auto& req : offered) {
            check(!(dut.req_valid & (1u << req.client)), "duplicate offered input port");
            dut.req_valid |= 1u << req.client;
            dut.req_op[req.client] = req.op;
            dut.req_tag[req.client] = req.tag;
            dut.req_beat[req.client] = req.addr;
            dut.req_strobe[req.client] = req.strobe;
            for (unsigned i = 0; i < req.data.size(); ++i) dut.req_data[req.client][i] = req.data[i];
        }

        std::array<std::optional<unsigned>, channels> selected{};
        for (unsigned ch = 0; ch < channels; ++ch) {
            if (stale && stale->first == ch) {
                dut.phy_cpl_valid |= 1u << ch;
                dut.phy_cpl_token[ch] = stale->second;
                for (unsigned i = 0; i < Code{}.size(); ++i) dut.phy_cpl_rcode[ch][i] = 0;
                continue;
            }
            for (unsigned i = 0; i < pending[ch].size(); ++i) {
                const auto& p = pending[ch][i];
                if (p.due <= cycles && !(p.write && held_write_ack.count(p.addr))) selected[ch] = i;
            }
            if (selected[ch]) {
                const auto& p = pending[ch][*selected[ch]];
                dut.phy_cpl_valid |= 1u << ch;
                if (p.error) dut.phy_cpl_error |= 1u << ch;
                dut.phy_cpl_token[ch] = p.token;
                for (unsigned i = 0; i < p.code.size(); ++i) dut.phy_cpl_rcode[ch][i] = p.code[i];
            }
        }

        dut.eval();
        if (!dut.reset) {
            check(!dut.guard_protocol_fault && dut.phy_protocol_fault == expected_phy_fault && !dut.refresh_overdue,
                  "unexpected fault or error leaked above native controller");
            check_client_results(response_ready);
            for (unsigned ch = 0; ch < channels; ++ch) {
                if (dut.phy_cpl_valid & (1u << ch))
                    check(dut.phy_cpl_ready & (1u << ch), "PHY model completion did not handshake");
                if (selected[ch]) {
                    const auto x = pending[ch][*selected[ch]];
                    pending[ch].erase(pending[ch].begin() + *selected[ch]);
                    if (x.write && !x.error) memory[x.addr] = x.code;
                    last_token[ch] = x.token;
                    ++returns[ch];
                }
                check_phy_command(ch, command_ready);
            }
        }

        const unsigned received = dut.req_ready & dut.req_valid;
        check((received & (received - 1)) == 0, "multiple ingress requests accepted together");
        for (const auto& r : offered) {
            if (received & (1u << r.client))
                check(accepted.insert(r.key()).second, "client reused an outstanding tag");
        }
        dut.clk = 1;
        dut.eval();
        ++cycles;
        return received;
    }

    void push(const Request& r, const Response& result, unsigned response_ready = every_client) {
        check(result.key() == r.key() && result.op == r.op, "request/result fixture mismatch");
        check(expected.emplace(r.key(), result).second, "test reuses live tag");
        for (unsigned i = 0; i < 4000; ++i) {
            if (step({r}, i % 3 == 1 ? 2 : every_channel, response_ready)) return;
        }
        check(false, "client request did not progress");
    }
    bool completed(unsigned client, unsigned tag) const {
        return done.count(client * 256 + tag) != 0;
    }
    bool pending_write(unsigned addr) const {
        const auto& q = pending[addr % channels];
        return std::any_of(q.begin(), q.end(), [&](const Pending& x) { return x.addr == addr && x.write; });
    }
    void wait_write(unsigned addr, unsigned rsp_ready = every_client) {
        for (unsigned i = 0; i < 5000 && !pending_write(addr); ++i)
            step({}, i % 4 == 1 ? 2 : every_channel, rsp_ready);
        check(pending_write(addr), "scope witness has no outstanding PHY write");
    }
    void drain() {
        for (unsigned i = 0; i < 16000 && (!expected.empty() || !pending[0].empty() || !pending[1].empty()); ++i)
            step({}, i % 5 == 1 ? 2 : every_channel, i % 4 == 1 ? 3 : every_client);
        check(expected.empty() && pending[0].empty() && pending[1].empty() && accepted.empty(), "did not drain");
        for (unsigned i = 0; i < 4; ++i) step();
    }
    void check(bool value, const char* message) {
        ++checks;
        if (!value)
            throw std::runtime_error("cycle " + std::to_string(cycles) + ": " + message);
    }

    VVX_hbm3e_guarded_top dut;
    unsigned cycles = 0, checks = 0;
    unsigned expected_phy_fault = 0;
    std::array<unsigned, channels> returns{}, last_token{};
    std::map<unsigned, unsigned> read_cas, write_cas;
    std::map<unsigned, Code> memory;
    std::set<unsigned> held_write_ack, read_error, write_error;
    std::map<unsigned, Response> done;

private:
    std::set<unsigned> accepted;
    std::map<unsigned, Response> expected;
    std::array<std::array<std::optional<unsigned>, banks>, channels> row;
    std::array<std::vector<Pending>, channels> pending;
    std::array<std::optional<WireCommand>, channels> held_cmd;
    std::array<std::optional<Response>, clients> held_response;

    void check_client_results(unsigned response_ready) {
        for (unsigned c = 0; c < clients; ++c) {
            if (dut.rsp_valid & (1u << c)) {
                Response r{c, dut.rsp_tag[c], Op(dut.rsp_op[c]), {},
                           bool(dut.rsp_corrected & (1u << c)), bool(dut.rsp_error & (1u << c))};
                for (unsigned i = 0; i < r.data.size(); ++i) r.data[i] = dut.rsp_data[c][i];
                check(accepted.count(r.key()) && expected.count(r.key()) && r == expected.at(r.key()),
                      "response tag, beat data, operation, corrected flag or error mismatch");
                if (held_response[c]) check(*held_response[c] == r, "stalled client response changed");
                if (response_ready & (1u << c)) {
                    held_response[c].reset();
                    done[r.key()] = r;
                    accepted.erase(r.key());
                    expected.erase(r.key());
                } else held_response[c] = r;
            } else check(!held_response[c], "client valid dropped during response stall");
        }
    }
    void check_phy_command(unsigned ch, unsigned ready) {
        if (!(dut.phy_cmd_valid & (1u << ch))) {
            check(!held_cmd[ch], "PHY command disappeared while stalled");
            return;
        }
        WireCommand c{dut.phy_cmd_op[ch], dut.phy_cmd_bank[ch], dut.phy_cmd_row[ch],
                      dut.phy_cmd_col[ch], dut.phy_cmd_token[ch], {}};
        for (unsigned i = 0; i < c.data.size(); ++i) c.data[i] = dut.phy_cmd_wcode[ch][i];
        if (held_cmd[ch]) check(*held_cmd[ch] == c, "PHY command changed during stall");
        if (!(ready & (1u << ch))) {
            held_cmd[ch] = c;
            return;
        }
        held_cmd[ch].reset();
        check(c.bank < banks && c.op <= REF, "invalid PHY command");
        auto& opened = row[ch][c.bank];
        if (c.op == ACT) {
            check(!opened, "double ACT");
            opened = c.row;
        } else if (c.op == PRE) {
            check(opened.has_value(), "PRE without open row");
            opened.reset();
        } else if (c.op == REF) {
            check(!opened, "refresh on open bank");
        } else {
            check(opened && *opened == c.row, "CAS row mismatch");
            const unsigned addr = ((c.row * banks + c.bank) * columns + c.col) * channels + ch;
            const bool wr = c.op == WR;
            if (wr) {
                ++write_cas[addr];
            } else {
                ++read_cas[addr];
                check(memory.count(addr) == 1, "guard/PHY read of uninitialized beat");
            }
            check(std::none_of(pending[ch].begin(), pending[ch].end(), [&](const Pending& p) {
                return p.token == c.token;
            }), "PHY token aliased a pending transfer");
            const bool error = wr ? write_error.count(addr) != 0 : read_error.count(addr) != 0;
            pending[ch].push_back({c.token, addr, cycles + (ch == 0 ? 7u : 3u),
                                   wr, error, wr ? c.data : memory.at(addr)});
        }
    }
};
}

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Bench t;
        const unsigned a = 26, b = 31;
        const auto a_data = pattern(211), b_data = pattern(212);
        t.push({0, 1, a, Write, a_data, full_strobe}, {0, 1, Write});
        t.push({1, 1, b, Write, b_data, full_strobe}, {1, 1, Write});
        t.drain();

        // The independent channel read should complete while the writeback
        // for A is outstanding, but the foreground read of A cannot issue.
        const auto patch = pattern(222);
        const uint64_t mask = 0x85160022f0310029ull;
        const auto expected_a = merge(a_data, patch, mask);
        t.held_write_ack.insert(a);
        t.push({0, 11, a, Write, patch, mask}, {0, 11, Write});
        t.push({1, 11, a, Read}, {1, 11, Read, expected_a});
        t.push({2, 11, b, Read}, {2, 11, Read, b_data}, 3);
        t.wait_write(a, 3);
        for (unsigned i = 0; i < 22; ++i) t.step({}, i % 2 ? 2 : 3, 3);
        t.check(t.read_cas[a] == 1 && !t.completed(0,11) && !t.completed(1,11),
                "same-beat read overtook the physical RMW commit");
        t.check((t.dut.rsp_valid & 4) && t.dut.rsp_tag[2] == 11,
                "unrelated channel did not return under the reservation");
        t.held_write_ack.erase(a);
        t.drain();

        // Physically corrupt one bit of the stored codeword at A. Internal ECC
        // must repair it, and scrub completion waits for the actual rewrite.
        const auto correct_code = t.memory.at(a);
        flip(t.memory[a], 4 * 72 + 23);
        t.held_write_ack.insert(a);
        t.push({2, 30, a, Scrub}, {2, 30, Scrub, {}, true, false});
        t.wait_write(a);
        t.push({1, 30, a, Read}, {1, 30, Read, expected_a});
        auto before = t.read_cas[a];
        for (unsigned i = 0; i < 25; ++i) t.step({}, i % 3 ? 3 : 2);
        t.check(!t.completed(2,30) && t.memory.at(a) != correct_code && t.read_cas[a] == before,
                "scrub reported before rewrite or released the shared beat early");
        t.held_write_ack.erase(a);
        t.drain();
        t.check(t.memory.at(a) == correct_code, "successful scrub did not reconstruct full corrected codeword");

        const auto original_b = t.memory.at(b);
        flip(t.memory[b], 6 * 72 + 14);
        flip(t.memory[b], 6 * 72 + 31);
        const auto double_corruption = t.memory.at(b);
        const unsigned b_writes = t.write_cas[b];
        t.push({2, 31, b, Scrub}, {2, 31, Scrub, {}, false, true});
        t.push({0, 31, b, Write, patch, mask}, {0, 31, Write, {}, false, true});
        t.drain();
        t.check(t.write_cas[b] == b_writes && t.memory.at(b) == double_corruption,
                "uncorrectable scrub or RMW read resulted in a memory write");
        t.memory[b] = original_b;
        t.read_error.insert(b);
        t.push({2, 32, b, Scrub}, {2, 32, Scrub, {}, false, true});
        t.push({0, 32, b, Write, patch, mask}, {0, 32, Write, {}, false, true});
        t.drain();
        t.check(t.write_cas[b] == b_writes && t.memory.at(b) == original_b,
                "transport read fault resulted in a guarded writeback");
        t.read_error.erase(b);

        // Even a successfully read/merged beat cannot claim success if its
        // explicit physical write completion carries an error.
        t.write_error.insert(a);
        t.push({0, 43, a, Write, patch, mask}, {0, 43, Write, {}, false, true});
        t.drain();
        t.write_error.erase(a);
        t.check(t.memory.at(a) == correct_code, "test fault unexpectedly changed modeled memory");

        // Bad late PHY token is drained/faulted inside channel 1; requests
        // to that channel error without physical accesses, while A still works.
        t.step({}, every_channel, every_client, std::make_pair(1u, t.last_token[1]));
        t.expected_phy_fault = 2;
        const auto b_reads = t.read_cas[b];
        t.push({1, 44, b, Read}, {1, 44, Read, {}, false, true});
        t.push({0, 44, a, Read}, {0, 44, Read, expected_a});
        t.drain();
        t.check(t.read_cas[b] == b_reads && !t.dut.guard_protocol_fault,
                "bad PHY token leaked upward or faulted channel reissued a read");
        t.check(t.returns[0] > 0 && t.returns[1] > 0, "both PHY domains were not exercised");
        const auto repaired = std::count_if(t.done.begin(), t.done.end(), [](const auto& x) {
            return x.second.op == Scrub && x.second.corrected && !x.second.error;
        });
        t.check(repaired == 1, "more than one scrub reported a successful physical repair");

        std::cout << "PASS hbm3e_guarded_top checks=" << t.checks << " terminal_responses=" << t.done.size()
                  << " phy_returns_ch0=" << t.returns[0] << " phy_returns_ch1=" << t.returns[1]
                  << " corrected_scrubs=" << repaired << '\n';
        t.dut.final();
    } catch (const std::exception& e) {
        std::cerr << e.what() << '\n';
        return 1;
    }
}

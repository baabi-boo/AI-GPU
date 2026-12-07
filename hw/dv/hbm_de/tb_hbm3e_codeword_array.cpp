// SPDX-License-Identifier: Apache-2.0
#include "VVX_hbm3e_codeword_array.h"

#include <array>
#include <cstdint>
#include <iostream>
#include <map>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>

#ifndef CODEWORD_ARRAY_FORMAT
#define CODEWORD_ARRAY_FORMAT 0
#endif

namespace {
constexpr unsigned Format = CODEWORD_ARRAY_FORMAT;
constexpr uint8_t Act = 0, Pre = 1, Rd = 2, Wr = 3, Ref = 4;
using Data = std::array<uint8_t, 64>;
using Code = std::array<uint8_t, 72>;

// The leaf tests' independently solved extended Hamming and RS syndrome
// fixtures, kept literal here so the model never asks the RTL for expected code.
struct Fixture { std::string_view data, hamming, symbol_parity; };
constexpr std::array<Fixture, 2> Fixtures{{
    {"000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f"
     "202122232425262728292a2b2c2d2e2f303132333435363738393a3b3c3d3e3f",
     "019040600041814103c9904161024383c38708914262044585c58bc091436306478"
     "7470f0a924464084989c913c29245650a4b8b4b97039346660c4d8d4d9bcb9347670e4f8fcf1f",
     "a9dc83c220875d8b"},
    {"cf9c693682513c8b5526f35c28fb4611fb481de2b605e8bf01d2a708dcaf72c5"
     "a774c19e6a3994633d8e5b3480532ef95320f54a1eed4017e9ba0fe0b407daad",
     "f5cc33cd8d6014cf45a5e5649e17cabed108df8fa9c3b86d017adf8420fa9402f"
     "7abdce2b64a2e58a75a0ee5b164e3718b0de094cbfc9f85a45e92473bd08bcd2ef70138ed8176d6",
     "ee5ee1b12bcab171"},
}};

unsigned nibble(char c) {
    if (c >= '0' && c <= '9') return unsigned(c - '0');
    if (c >= 'a' && c <= 'f') return unsigned(c - 'a' + 10);
    throw std::runtime_error("bad literal fixture");
}

template <size_t N>
std::array<uint8_t, N> literal(std::string_view hex) {
    if (hex.size() != N * 2) throw std::runtime_error("wrong fixture length");
    std::array<uint8_t, N> v{};
    for (size_t i = 0; i < N; ++i) v[i] = uint8_t(16 * nibble(hex[2 * i]) + nibble(hex[2 * i + 1]));
    return v;
}

Data data(unsigned i) { return literal<64>(Fixtures.at(i).data); }
Code code(unsigned i) {
    const Fixture& f = Fixtures.at(i);
    return Format == 0 ? literal<72>(f.hamming)
                       : literal<72>(std::string(f.data) + std::string(f.symbol_parity));
}

template <typename Port, size_t N>
void store(Port& port, const std::array<uint8_t, N>& bytes) {
    static_assert(N % 4 == 0);
    for (size_t i = 0; i < N / 4; ++i) {
        uint32_t v = 0;
        for (unsigned b = 0; b < 4; ++b) v |= uint32_t(bytes[i * 4 + b]) << (8 * b);
        port[i] = v;
    }
}

template <size_t N, typename Port>
std::array<uint8_t, N> load(const Port& port) {
    std::array<uint8_t, N> bytes{};
    for (size_t i = 0; i < N; ++i) bytes[i] = uint8_t(port[i / 4] >> (8 * (i % 4)));
    return bytes;
}

constexpr unsigned local_beat(unsigned row, unsigned bank, unsigned col) {
    return (row << 9) | (bank << 6) | col;
}

bool bit(uint8_t value, unsigned lane) { return ((value >> lane) & 1u) != 0; }

struct Request {
    unsigned addr;
    uint8_t tag;
    bool write = false;
    unsigned fixture = 0;
    unsigned lane() const { return addr & 1; }
    unsigned local() const { return addr >> 1; }
};

struct Command {
    uint8_t op, bank, col, token;
    uint16_t row;
    Code payload;
    bool operator==(const Command&) const = default;
    bool cas() const { return op == Rd || op == Wr; }
    unsigned local() const { return local_beat(row, bank, col); }
};

struct Result {
    uint8_t tag;
    bool write, corrected, error;
    Data payload;
    bool operator==(const Result&) const = default;
};

class Bench {
    struct Lane {
        std::array<std::optional<uint16_t>, 8> open{};
        std::optional<Command> pending, held;
        std::optional<Request> live;
        std::map<unsigned, Code> bytes;
    };

public:
    VVX_hbm3e_codeword_array dut;
    uint64_t checks = 0, cycles = 0, held_results = 0, dual_replies = 0;
    unsigned requests = 0, responses = 0, cancelled = 0, corrected = 0, failed = 0;
    unsigned tag_blocked = 0, bypassed_lane = 0, priority0 = 0, priority1 = 0, equal_tokens = 0;
    std::array<unsigned, 2> writes{}, reads{}, read_acks{}, write_acks{}, stored{}, refresh{}, held_cmds{};

    Bench() {
        dut.clk = 0;
        dut.reset = 0;
        dut.req_valid = 0;
        dut.req_addr = 0;
        dut.req_tag = 0;
        dut.req_write = 0;
        store(dut.req_wdata, Data{});
        dut.rsp_ready = 0;
        dut.phy_cmd_ready = 3;
        dut.phy_cpl_valid = 0;
        dut.phy_cpl_write = 0;
        dut.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < 2; ++lane) {
            dut.phy_cpl_token[lane] = 0;
            store(dut.phy_cpl_rcode[lane], Code{});
        }
        reset();
    }

    void check(bool condition, const char* message) {
        if (!condition) throw std::runtime_error(std::string(message) + " cycle=" + std::to_string(cycles));
        ++checks;
    }

    Code& media(unsigned lane, unsigned local) { return lanes.at(lane).bytes[local]; }

    void reset() {
        for (auto& lane : lanes) {
            cancelled += lane.live.has_value();
            lane.live.reset();
            lane.pending.reset();
            lane.held.reset();
            lane.open.fill(std::nullopt);
        }
        held_result.reset();
        dut.req_valid = 0;
        dut.rsp_ready = 0;
        dut.phy_cpl_valid = 0;
        dut.phy_cmd_ready = 3;
        dut.reset = 1;
        dut.eval();
        check(!dut.req_ready && !dut.rsp_valid && dut.phy_cmd_valid == 0 && dut.phy_cpl_ready == 0,
              "reset did not fence both lanes and the host");
        tick();
        dut.reset = 0;
        dut.eval();
        check(dut.req_ready && !dut.rsp_valid && dut.phy_cpl_ready == 3 && dut.storage_format == Format
              && (dut.refresh_overdue | dut.phy_protocol_fault) == 0, "did not reset array ownership and chosen format");
    }

    void tick() {
        dut.eval();
        if (!dut.reset) {
            if (held_result)
                check(dut.rsp_valid && result() == *held_result, "held array response changed");
            if (dut.rsp_valid && !dut.rsp_ready) {
                held_result = result();
                ++held_results;
            } else {
                held_result.reset();
            }
            for (unsigned c = 0; c < 2; ++c) {
                Lane& lane = lanes[c];
                if (lane.held)
                    check(bit(dut.phy_cmd_valid, c) && command(c) == *lane.held, "blocked lane command changed");
                if (!bit(dut.phy_cmd_valid, c)) continue;
                if (bit(dut.phy_cmd_ready, c)) {
                    lane.held.reset();
                    accept_command(c, command(c));
                } else {
                    lane.held = command(c);
                    ++held_cmds[c];
                }
            }
            for (unsigned c = 0; c < 2; ++c) {
                if (!bit(dut.phy_cpl_valid, c)) continue;
                Lane& lane = lanes[c];
                check(bit(dut.phy_cpl_ready, c) && lane.pending
                      && dut.phy_cpl_token[c] == lane.pending->token
                      && bit(dut.phy_cpl_write, c) == (lane.pending->op == Wr),
                      "completion did not match the accepted command on its own lane");
                if (lane.pending->op == Wr) {
                    ++write_acks[c];
                    if (!bit(dut.phy_cpl_error, c)) {
                        lane.bytes.at(lane.pending->local()) = lane.pending->payload;
                        ++stored[c];
                    }
                } else {
                    ++read_acks[c];
                }
                lane.pending.reset();
            }
        }
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
        ++cycles;
    }

    void offer(const Request& r) {
        dut.req_valid = 1;
        dut.req_addr = r.addr;
        dut.req_tag = r.tag;
        dut.req_write = r.write;
        store(dut.req_wdata, data(r.fixture));
        dut.eval();
    }

    void launch(const Request& r) {
        offer(r);
        check(!lanes[r.lane()].live && dut.req_valid && dut.req_ready, "empty routed lane could not accept a distinct tag");
        ++requests;
        lanes[r.lane()].live = r;
        tick();
        dut.req_valid = 0;
        dut.req_addr = r.addr ^ 0x3fff;
        dut.req_tag = r.tag ^ 0xff;
        dut.req_write = !r.write;
        store(dut.req_wdata, Data{});
        dut.eval();
    }

    void blocked_tag(unsigned clocks) {
        for (unsigned i = 0; i < clocks; ++i) {
            check(dut.req_valid && !dut.req_ready, "duplicate live host tag accepted on free peer lane");
            ++tag_blocked;
            tick();
        }
    }

    Command stop_cas(unsigned c) {
        for (unsigned j = 0; j < 700 && !(bit(dut.phy_cmd_valid, c) && command(c).cas()); ++j) tick();
        check(bit(dut.phy_cmd_valid, c) && command(c).cas() && !lanes[c].pending, "missing CAS offer to stall");
        const Command recorded = command(c);
        dut.phy_cmd_ready &= uint8_t(~(1u << c));
        dut.eval();
        return recorded;
    }

    void resume(unsigned c, const Command& wanted) {
        check(bit(dut.phy_cmd_valid, c) && command(c) == wanted && !lanes[c].pending,
              "stalled command was lost while its peer made progress");
        dut.phy_cmd_ready |= uint8_t(1u << c);
        dut.eval();
    }

    void await_cas(uint8_t mask) {
        const auto ready = [&] {
            return (!bit(mask, 0) || lanes[0].pending) && (!bit(mask, 1) || lanes[1].pending);
        };
        for (unsigned j = 0; j < 700 && !ready(); ++j) tick();
        check(ready(), "missing accepted data command in requested lane");
    }

    void reply(uint8_t mask, uint8_t errors = 0) {
        dut.phy_cpl_write = 0;
        dut.phy_cpl_error = errors;
        for (unsigned c = 0; c < 2; ++c) {
            if (!bit(mask, c)) continue;
            check(lanes[c].pending.has_value(), "test attempted to acknowledge an unaccepted command");
            const Command& p = *lanes[c].pending;
            dut.phy_cpl_token[c] = p.token;
            if (p.op == Wr) dut.phy_cpl_write |= uint8_t(1u << c);
            store(dut.phy_cpl_rcode[c], p.op == Wr ? Code{} : lanes[c].bytes.at(p.local()));
        }
        if (mask == 3) {
            ++dual_replies;
            equal_tokens += lanes[0].pending->token == lanes[1].pending->token;
        }
        dut.phy_cpl_valid = mask;
        tick();
        dut.phy_cpl_valid = 0;
        dut.eval();
    }

    void await_result() {
        for (unsigned j = 0; j < 900 && !dut.rsp_valid; ++j) tick();
        check(dut.rsp_valid, "timed out waiting for routed host result");
    }

    void verify(unsigned c, const Data& want, bool soft = false, bool error = false,
                const char* identity = "host result lost lane/tag or direction") {
        check(dut.rsp_valid && lanes[c].live && dut.rsp_tag == lanes[c].live->tag
              && bool(dut.rsp_write) == lanes[c].live->write, identity);
        check(load<64>(dut.rsp_rdata) == want, "host received wrong lane's data or leaked rejected data");
        check(bool(dut.rsp_corrected) == soft && bool(dut.rsp_error) == error, "host received wrong lane's ECC/transport status");
    }

    void retire(unsigned c, const Data& want, bool soft = false, bool error = false, unsigned hold = 3) {
        await_result();
        for (unsigned j = 0; j < hold; ++j) {
            verify(c, want, soft, error);
            tick();
        }
        verify(c, want, soft, error);
        bypassed_lane += c == 1 && lanes[0].held && !lanes[0].pending;
        dut.rsp_ready = 1;
        tick();
        dut.rsp_ready = 0;
        dut.eval();
        lanes[c].live.reset();
        ++responses;
        corrected += soft;
        failed += error;
    }

    void paired_reads(unsigned local, uint8_t tag0, uint8_t tag1, unsigned first,
                      unsigned data0, unsigned data1) {
        launch({(local << 1), tag0});
        launch({(local << 1) | 1, tag1});
        await_cas(3);
        check(!dut.rsp_valid, "a read responded before its media was acknowledged");
        reply(3);
        await_result();
        verify(first, data(first == 0 ? data0 : data1), false, false, "round-robin priority did not rotate on tied completions");
        if (first == 0) ++priority0; else ++priority1;
        retire(first, data(first == 0 ? data0 : data1), false, false, 6);
        // Identical clean codec paths reached result together. The loser
        // must be visible immediately after the winning host handshake.
        verify(first ^ 1u, data(first == 0 ? data1 : data0), false, false, "pending peer did not receive next retirement");
        retire(first ^ 1u, data(first == 0 ? data1 : data0));
    }

private:
    std::array<Lane, 2> lanes;
    std::optional<Result> held_result;

    Command command(unsigned c) const {
        return {dut.phy_cmd_op[c], dut.phy_cmd_bank[c], dut.phy_cmd_col[c],
                dut.phy_cmd_token[c], dut.phy_cmd_row[c], load<72>(dut.phy_cmd_wcode[c])};
    }

    Result result() const {
        return {dut.rsp_tag, bool(dut.rsp_write), bool(dut.rsp_corrected), bool(dut.rsp_error), load<64>(dut.rsp_rdata)};
    }

    void accept_command(unsigned c, const Command& cmd) {
        Lane& lane = lanes.at(c);
        auto& row = lane.open.at(cmd.bank);
        check(cmd.op <= Ref, "reserved PHY command");
        if (cmd.op == Act) {
            check(!row, "lane activation without precharge");
            row = cmd.row;
        } else if (cmd.op == Pre) {
            check(row.has_value(), "lane precharged an already closed bank");
            row.reset();
        } else if (cmd.op == Ref) {
            check(!row, "lane refresh targeted an open row");
            ++refresh[c];
        } else {
            check(lane.live && !lane.pending && lane.live->lane() == c && lane.live->local() == cmd.local()
                  && lane.live->write == (cmd.op == Wr), "global native beat did not route to the expected local lane address");
            check(row && *row == cmd.row && lane.bytes.count(cmd.local()) == 1, "CAS to closed or unprovisioned modeled media");
            check(cmd.payload == (cmd.op == Wr ? code(lane.live->fixture) : Code{}),
                  "PHY write code differs from independent expected bytes");
            lane.pending = cmd;
            writes[c] += cmd.op == Wr;
            reads[c] += cmd.op == Rd;
        }
    }
};

void exercise(Bench& t) {
    // Both lanes provision the identical upper 24 address bits with distinct
    // literal encoded data. The low host beat bit is the only selection.
    constexpr auto p = local_beat(0x572b, 6, 0x25), w = local_beat(0x16c, 6, 0x33);
    t.media(0, p) = code(0);
    t.media(1, p) = code(1);
    t.media(0, w) = code(1);
    t.media(1, w) = code(0);
    t.paired_reads(p, 0x10, 0x11, 0, 0, 1); // reset priority zero; media tokens may be equal

    t.launch({w << 1, 0x30, true, 0});
    const Command frozen_write = t.stop_cas(0);
    t.launch({(w << 1) | 1, 0x31, true, 1});
    t.await_cas(2);
    t.check(t.media(0, w) == code(1) && t.media(1, w) == code(0) && !t.dut.rsp_valid,
            "command offer or acceptance modified backing bytes before a real acknowledgment");
    t.reply(2);
    t.retire(1, Data{});
    t.check(t.media(1, w) == code(1) && t.media(0, w) == code(1), "other lane did not independently commit actual bytes");
    t.launch({(w << 1) | 1, 0x41});
    t.await_cas(2);
    t.reply(2);
    t.await_result();
    t.verify(1, data(1));
    t.tick(); // pin lane one while priority still favors lane zero if it becomes valid
    t.resume(0, frozen_write);
    t.await_cas(1);
    t.verify(1, data(1));
    t.reply(1);
    t.retire(1, data(1), false, false, 12);
    t.retire(0, Data{});
    t.check(t.media(0, w) == code(0) && t.media(1, w) == code(1), "interleaved writes aliased their media");
    // Last retirement was lane zero, so a later simultaneous tie must pick one.
    t.paired_reads(w, 0x50, 0x51, 1, 0, 1);

    const Request duplicate{(p << 1) | 1, 0x77};
    t.launch({p << 1, duplicate.tag});
    t.await_cas(1);
    t.offer(duplicate);
    t.blocked_tag(7);
    t.reply(1);
    t.await_result();
    t.blocked_tag(6);
    t.retire(0, data(0), false, false, 0);
    t.launch(duplicate); // no valid gap or payload change before the real acceptance
    t.await_cas(2);
    t.reply(2);
    t.retire(1, data(1));

    // Store one genuine correctable byte/bit error, and return a real
    // transport error on the other lane. Status must follow chosen data/tag.
    t.media(1, w)[7] ^= Format == 0 ? 0x20 : 0x9a;
    const Code corrupt = t.media(1, w);
    t.launch({w << 1, 0x60});
    t.launch({(w << 1) | 1, 0x61});
    t.await_cas(3);
    t.reply(3, 1);
    t.retire(0, Data{}, false, true, 11);
    t.retire(1, data(1), true);
    t.check(t.media(1, w) == corrupt && t.writes[0] == 1 && t.writes[1] == 1,
            "corrected read rewrote modeled storage");
    t.media(1, w) = code(1); // restore test provisioning only

    // One result is held by the arbiter while the peer still owns an
    // accepted CAS. Reset cancels both, preserves already stored media,
    // and allows the same two host tags to be reused.
    t.launch({w << 1, 0x68});
    t.launch({(w << 1) | 1, 0x69});
    t.await_cas(3);
    t.reply(1);
    t.await_result();
    t.verify(0, data(0));
    t.tick();
    t.reset();
    for (unsigned j = 0; j < 6; ++j) {
        t.check(!t.dut.rsp_valid && t.dut.req_ready, "canceled response or live-tag reservation leaked after reset");
        t.tick();
    }
    t.paired_reads(w, 0x68, 0x69, 0, 0, 1);
    for (unsigned j = 0; j < 400; ++j) t.tick();
    t.check((t.dut.refresh_overdue | t.dut.phy_protocol_fault) == 0 && t.refresh[0] > 0 && t.refresh[1] > 0,
            "normal overlapping traffic did not keep independent refresh healthy");
    t.check(t.requests == t.responses + t.cancelled && t.cancelled == 2
            && t.writes == t.write_acks && t.stored == t.writes
            && t.reads[0] == t.read_acks[0] && t.reads[1] == t.read_acks[1] + 1,
            "host acceptance, PHY operations, modeled commit, and retirement counts disagree");
    t.check(t.bypassed_lane > 0 && t.equal_tokens > 0 && t.priority0 > 0 && t.priority1 > 0,
            "directed array arbitration/concurrency coverage was not exercised");
}
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Bench t;
        exercise(t);
        std::cout << "PASS hbm3e_codeword_array format=" << Format << " checks=" << t.checks
                  << " requests=" << t.requests << " responses=" << t.responses << " reset_cancels=" << t.cancelled
                  << " reads_0=" << t.reads[0] << " reads_1=" << t.reads[1]
                  << " commits_0=" << t.stored[0] << " commits_1=" << t.stored[1]
                  << " corrected=" << t.corrected << " failed=" << t.failed << " cmd_holds_0=" << t.held_cmds[0]
                  << " result_holds=" << t.held_results << " duplicate_blocked=" << t.tag_blocked
                  << " peer_progress=" << t.bypassed_lane << " collisions=" << t.equal_tokens
                  << " dual_replies=" << t.dual_replies << " priority_0=" << t.priority0 << " priority_1=" << t.priority1
                  << " refresh_0=" << t.refresh[0] << " refresh_1=" << t.refresh[1] << " cycles=" << t.cycles << '\n';
    } catch (const std::exception& e) {
        std::cerr << "FAIL hbm3e_codeword_array " << e.what() << '\n';
        return 1;
    }
    return 0;
}

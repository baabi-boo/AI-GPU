// SPDX-License-Identifier: Apache-2.0
#include "VVX_hbm3e_codeword_guarded_top.h"

#include <array>
#include <cstdint>
#include <deque>
#include <iostream>
#include <map>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>

#ifndef GUARDED_CODEWORD_FORMAT
#define GUARDED_CODEWORD_FORMAT 0
#endif

namespace {
constexpr unsigned Format = GUARDED_CODEWORD_FORMAT, Clients = 3;
constexpr uint8_t Act = 0, Pre = 1, Rd = 2, Wr = 3, Ref = 4, Read = 0, Write = 1;
constexpr uint64_t Full = ~uint64_t{0}, Partial = UINT64_C(0x8080908988828189);
using Data = std::array<uint8_t, 64>;
using Code = std::array<uint8_t, 72>;

// Independent literal codewords: parity equations for extended Hamming,
// and four zero-syndrome equations per RS interleave. Fixture 2 is the
// independently encoded byte merge of fixture 0 and fixture 1 at Partial.
struct Fixture { std::string_view bytes, secded, symbol_parity; };
constexpr std::array<Fixture, 3> Fixtures{{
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
    {"cf0102360405068b55090a0b0c0d0e1110481213141516bf18191a081c1d1ec5"
     "a721229e2425266328292a2b802d2ef9303132333435361738393a3b3c3d3ead",
     "ff1c40c00d4181c1c5a5954161024383c3888b01496204458545dfc991438302478"
     "7c762361a44c4274989c9b1c99245650a608bcb7c0a9346660c4d8dcd8bc99347670e4f8f4fd6",
     "bcaa9f1139e7a00a"},
}};

unsigned nibble(char c) {
    if (c >= '0' && c <= '9') return unsigned(c - '0');
    if (c >= 'a' && c <= 'f') return unsigned(c - 'a' + 10);
    throw std::runtime_error("bad literal fixture");
}
template <size_t N>
std::array<uint8_t, N> literal(std::string_view hex) {
    if (hex.size() != 2 * N) throw std::runtime_error("wrong literal fixture width");
    std::array<uint8_t, N> bytes{};
    for (size_t i = 0; i < N; ++i) bytes[i] = uint8_t(16 * nibble(hex[2 * i]) + nibble(hex[2 * i + 1]));
    return bytes;
}
Data data(unsigned i) { return literal<64>(Fixtures.at(i).bytes); }
Code code(unsigned i) {
    const Fixture& f = Fixtures.at(i);
    return Format == 0 ? literal<72>(f.secded) : literal<72>(std::string(f.bytes) + std::string(f.symbol_parity));
}
template <typename Port, size_t N>
void store(Port& port, const std::array<uint8_t, N>& bytes) {
    static_assert(N % 4 == 0);
    for (size_t w = 0; w < N / 4; ++w) {
        uint32_t v = 0;
        for (unsigned b = 0; b < 4; ++b) v |= uint32_t(bytes[4 * w + b]) << (8 * b);
        port[w] = v;
    }
}
template <size_t N, typename Port>
std::array<uint8_t, N> load(const Port& port) {
    std::array<uint8_t, N> bytes{};
    for (size_t i = 0; i < N; ++i) bytes[i] = uint8_t(port[i / 4] >> (8 * (i % 4)));
    return bytes;
}
bool bit(uint64_t bits, unsigned i) { return ((bits >> i) & 1u) != 0; }
constexpr unsigned beat(unsigned row, unsigned bank, unsigned col, unsigned channel) {
    return (row << 10) | (bank << 7) | (col << 1) | channel;
}
struct Request {
    unsigned client, address;
    uint8_t tag, op;
    uint64_t mask = 0;
    unsigned fixture = 0;
};
struct Response {
    uint8_t tag, op;
    bool corrected, error;
    Data bytes;
    bool operator==(const Response&) const = default;
};
struct Plan {
    uint8_t op;
    unsigned fixture = 0;
};
struct Command {
    uint8_t op, bank, col, token;
    uint16_t row;
    Code bytes;
    bool operator==(const Command&) const = default;
    unsigned addr(unsigned lane) const { return beat(row, bank, col, lane); }
};

class Bench {
public:
    VVX_hbm3e_codeword_guarded_top dut;
    std::map<unsigned, Code> media;
    std::map<unsigned, std::deque<Plan>> physical;
    uint64_t checks = 0, cycles = 0, stalled_commands = 0, held_results = 0;
    unsigned accepted = 0, retired = 0, corrected = 0, failed = 0, withheld_read = 0, withheld_write = 0;
    unsigned simultaneous_holds = 0, peer_progress = 0, rejected_zero_cas = 0;
    std::array<unsigned, 2> reads{}, writes{}, read_acks{}, write_acks{}, commits{}, refresh{};

    Bench() {
        dut.clk = 0;
        dut.req_valid = 0;
        dut.rsp_ready = 0;
        dut.phy_cmd_ready = 3;
        dut.phy_cpl_valid = 0;
        dut.phy_cpl_write = 0;
        dut.phy_cpl_error = 0;
        for (unsigned c = 0; c < Clients; ++c) {
            dut.req_tag[c] = 0;
            dut.req_op[c] = 0;
            dut.req_beat[c] = 0;
            dut.req_strobe[c] = 0;
            store(dut.req_data[c], Data{});
        }
        for (unsigned c = 0; c < 2; ++c) {
            dut.phy_cpl_token[c] = 0;
            store(dut.phy_cpl_rcode[c], Code{});
        }
        dut.reset = 1;
        tick();
        dut.reset = 0;
        dut.eval();
        check(dut.storage_format == Format && dut.rsp_valid == 0 && dut.phy_cpl_ready == 3,
              "wrong static format or reset leaked responses");
    }

    void check(bool condition, const char* reason) {
        if (!condition) throw std::runtime_error(std::string(reason) + " cycle=" + std::to_string(cycles));
        ++checks;
    }

    void tick() {
        dut.eval();
        if (!dut.reset) {
            check(!dut.guard_protocol_fault && dut.phy_protocol_fault == 0 && dut.refresh_overdue == 0,
                  "unexpected protocol or refresh diagnostics");
            simultaneous_holds += (dut.rsp_valid & ~dut.rsp_ready & 3u) == 3u;
            for (unsigned c = 0; c < Clients; ++c) {
                if (held_rsp[c])
                    check(bit(dut.rsp_valid, c) && result(c) == *held_rsp[c], "stalled client result changed");
                if (!bit(dut.rsp_valid, c)) continue;
                const Response actual = result(c);
                const auto want = live[c].find(actual.tag);
                check(want != live[c].end(), "result appeared without an accepted client-local tag");
                check(actual.op == want->second.op && actual.bytes == want->second.bytes,
                      "wrong returned operation or bytes");
                check(actual.corrected == want->second.corrected && actual.error == want->second.error,
                      "wrong selected correction or error status");
                if (bit(dut.rsp_ready, c)) {
                    held_rsp[c].reset();
                    live[c].erase(want);
                    ++retired;
                    corrected += actual.corrected;
                    failed += actual.error;
                } else {
                    held_rsp[c] = actual;
                    ++held_results;
                }
            }
            for (unsigned lane = 0; lane < 2; ++lane) {
                if (held_cmd[lane])
                    check(bit(dut.phy_cmd_valid, lane) && wire_command(lane) == *held_cmd[lane],
                          "held command address, token, direction or code changed");
                if (bit(dut.phy_cmd_valid, lane)) {
                    const Command command = wire_command(lane);
                    if (bit(dut.phy_cmd_ready, lane)) {
                        held_cmd[lane].reset();
                        accept_command(lane, command);
                    } else {
                        held_cmd[lane] = command;
                        ++stalled_commands;
                    }
                }
                if (!bit(dut.phy_cpl_valid, lane)) continue;
                check(bit(dut.phy_cpl_ready, lane) && pending[lane] && pending[lane]->token == dut.phy_cpl_token[lane]
                      && (pending[lane]->op == Wr) == bit(dut.phy_cpl_write, lane), "return was not an accepted media transaction");
                const Command& command = *pending[lane];
                if (command.op == Rd) {
                    ++read_acks[lane];
                    check(load<72>(dut.phy_cpl_rcode[lane]) == media.at(command.addr(lane)), "read did not return modeled media");
                } else {
                    ++write_acks[lane];
                    if (!bit(dut.phy_cpl_error, lane)) {
                        media.at(command.addr(lane)) = command.bytes;
                        ++commits[lane];
                    }
                }
                pending[lane].reset();
            }
        }
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
        ++cycles;
    }

    void submit(const Request& r, const Data& bytes = {}, bool soft = false, bool error = false) {
        const unsigned c = r.client;
        dut.req_valid = uint8_t(1u << c);
        dut.req_tag[c] = r.tag;
        dut.req_op[c] = r.op;
        dut.req_beat[c] = r.address;
        dut.req_strobe[c] = r.mask;
        store(dut.req_data[c], data(r.fixture));
        dut.eval();
        for (unsigned j = 0; j < 800 && !bit(dut.req_ready, c); ++j) tick();
        check(bit(dut.req_ready, c) && live[c].count(r.tag) == 0, "ordinary request did not receive distinct client admission");
        tick();
        live[c].emplace(r.tag, Response{r.tag, r.op, soft, error, bytes});
        ++accepted;
        dut.req_valid = 0;
        dut.req_tag[c] ^= 0xff;
        dut.req_beat[c] ^= 0x9fff;
        dut.req_strobe[c] = 0;
        store(dut.req_data[c], Data{});
        dut.eval();
    }

    void await_cas(unsigned lane, unsigned address, uint8_t op) {
        for (unsigned j = 0; j < 1000 && !pending[lane]; ++j) tick();
        check(pending[lane] && pending[lane]->addr(lane) == address && pending[lane]->op == op,
              "missing lane-local physical CAS of expected direction and beat");
    }

    void hold_command(unsigned lane, unsigned address, uint8_t op, unsigned duration) {
        const auto offered = [&] { return bit(dut.phy_cmd_valid, lane) && wire_command(lane).op == op; };
        for (unsigned j = 0; j < 1000 && !offered(); ++j) tick();
        check(offered() && wire_command(lane).addr(lane) == address && !pending[lane], "CAS offer not present for backpressure test");
        dut.phy_cmd_ready &= uint8_t(~(1u << lane));
        for (unsigned j = 0; j < duration; ++j) {
            check(!pending[lane] && (dut.rsp_valid & 3u) == 0, "stalled physical offer exposed a client completion");
            tick();
        }
        dut.phy_cmd_ready |= uint8_t(1u << lane);
        dut.eval();
    }

    void withhold(unsigned lane, unsigned address, bool write, unsigned duration) {
        for (unsigned j = 0; j < duration; ++j) {
            check(pending[lane] && pending[lane]->addr(lane) == address && (pending[lane]->op == Wr) == write
                  && (dut.rsp_valid & 3u) == 0, "same-beat operation completed before its real acknowledgment");
            if (write) ++withheld_write; else ++withheld_read;
            tick();
        }
    }

    void prove_peer(unsigned address, bool wait_write, const Code& old_code) {
        check(pending[0] && pending[0]->addr(0) == address && (pending[0]->op == Wr) == wait_write
              && (dut.rsp_valid & 3u) == 0 && media.at(address) == old_code,
              "peer progress did not overlap an unacknowledged reserved beat");
        ++peer_progress;
    }

    void reply(unsigned lane, bool error = false) {
        check(pending[lane].has_value(), "model tried to acknowledge an unissued CAS");
        const Command& c = *pending[lane];
        dut.phy_cpl_token[lane] = c.token;
        dut.phy_cpl_write = c.op == Wr ? uint8_t(1u << lane) : 0;
        dut.phy_cpl_error = error ? uint8_t(1u << lane) : 0;
        store(dut.phy_cpl_rcode[lane], c.op == Rd ? media.at(c.addr(lane)) : Code{});
        dut.phy_cpl_valid = uint8_t(1u << lane);
        tick();
        dut.phy_cpl_valid = 0;
        dut.eval();
    }

    void await_result(unsigned c, uint8_t tag) {
        for (unsigned j = 0; j < 1000 && !bit(dut.rsp_valid, c); ++j) tick();
        check(bit(dut.rsp_valid, c) && dut.rsp_tag[c] == tag && live[c].count(tag) == 1,
              "expected client-local held result did not arrive");
    }

    void take(unsigned c, uint8_t tag, unsigned hold) {
        await_result(c, tag);
        for (unsigned j = 0; j < hold; ++j) tick();
        dut.rsp_ready = uint8_t(1u << c);
        tick();
        dut.rsp_ready = 0;
        dut.eval();
        check(live[c].count(tag) == 0, "client result did not retire on the chosen handshake");
    }

    void finish() {
        for (unsigned j = 0; j < 160; ++j) tick();
        for (const auto& [addr, plan] : physical) {
            (void)addr;
            check(plan.empty(), "a planned modeled physical operation was lost");
        }
        for (const auto& c : live) check(c.empty(), "an accepted client tag did not retire");
        check(writes == write_acks && writes == commits && reads == read_acks && accepted == retired
              && !pending[0] && !pending[1] && refresh[0] > 0 && refresh[1] > 0,
              "admission, physical completion or maintenance counts disagree");
    }

private:
    std::array<std::map<uint8_t, Response>, Clients> live;
    std::array<std::optional<Response>, Clients> held_rsp;
    std::array<std::optional<Command>, 2> held_cmd, pending;
    std::array<std::array<std::optional<uint16_t>, 8>, 2> open{};

    Response result(unsigned c) const {
        return {dut.rsp_tag[c], dut.rsp_op[c], bit(dut.rsp_corrected, c), bit(dut.rsp_error, c), load<64>(dut.rsp_data[c])};
    }
    Command wire_command(unsigned lane) const {
        return {dut.phy_cmd_op[lane], dut.phy_cmd_bank[lane], dut.phy_cmd_col[lane],
                dut.phy_cmd_token[lane], dut.phy_cmd_row[lane], load<72>(dut.phy_cmd_wcode[lane])};
    }
    void accept_command(unsigned lane, const Command& c) {
        auto& row = open[lane].at(c.bank);
        check(c.op <= Ref, "reserved physical command");
        if (c.op == Act) {
            check(!row, "opened without precharge");
            row = c.row;
        } else if (c.op == Pre) {
            check(row.has_value(), "closed an already closed bank");
            row.reset();
        } else if (c.op == Ref) {
            check(!row, "refresh sent to open row");
            ++refresh[lane];
        } else {
            const auto it = physical.find(c.addr(lane));
            check(it != physical.end() && !it->second.empty() && it->second.front().op == c.op,
                  "unexpected physical CAS order, lane or address");
            const Plan next = it->second.front();
            it->second.pop_front();
            check(!pending[lane] && row && *row == c.row && media.count(c.addr(lane)) == 1,
                  "CAS lacked lane capacity, an open row or provisioned storage");
            check(c.bytes == (c.op == Wr ? code(next.fixture) : Code{}), "physical write did not carry independent expected bytes");
            pending[lane] = c;
            if (c.op == Wr) ++writes[lane]; else ++reads[lane];
        }
    }
};

void exercise(Bench& t) {
    constexpr unsigned a = beat(0x641e, 6, 0x1b, 0), b = a | 1u;
    constexpr unsigned c = beat(0x6542, 4, 0x33, 1), d = beat(0x7aa2, 1, 0x25, 0);
    constexpr uint8_t SharedTag = 0x81;
    const auto old = data(0), patch = data(1), merged = data(2);
    unsigned changed = 0;
    for (unsigned i = 0; i < merged.size(); ++i) {
        t.check(merged[i] == (bit(Partial, i) ? patch[i] : old[i]), "wrong independent merge fixture");
        changed += merged[i] != old[i];
    }
    t.check(changed == 16, "partial case does not exercise both preserved and overwritten bytes");
    t.media = {{a, code(0)}, {b, code(0)}, {c, code(0)}, {d, code(0)}};
    t.physical = {{a, {{Rd}, {Wr, 2}, {Rd}}}, {b, {{Wr, 1}, {Rd}}},
                  {c, {{Rd}, {Wr, 2}, {Rd}}}, {d, {{Rd}}}};

    t.submit({0, a, SharedTag, Write, Partial, 1});
    t.await_cas(0, a, Rd);
    t.submit({1, a, SharedTag, Read}, merged); // identical tags on distinct clients
    t.submit({2, b, 0x82, Write, Full, 1});
    t.await_cas(1, b, Wr);
    t.check(t.media.at(b) == code(0) && t.dut.rsp_valid == 0, "full write completed before its PHY return");
    t.reply(1);
    t.take(2, 0x82, 5);
    t.check(t.media.at(b) == code(1), "full write stored wrong raw bytes");
    t.prove_peer(a, false, code(0));
    t.withhold(0, a, false, 12);
    t.reply(0);

    t.hold_command(0, a, Wr, 17);
    t.await_cas(0, a, Wr);
    t.submit({2, b, 0x83, Read}, patch);
    t.await_cas(1, b, Rd);
    t.reply(1);
    t.take(2, 0x83, 5);
    t.prove_peer(a, true, code(0));
    t.withhold(0, a, true, 31);
    t.reply(0);
    t.check(t.media.at(a) == code(2) && t.media.at(b) == code(1), "actual partial write did not store merged bytes on its own lane");

    t.await_result(0, SharedTag); // hold the older writer's client completion
    t.await_cas(0, a, Rd);
    t.reply(0);                   // younger read sees actual newly committed media
    t.await_result(1, SharedTag);
    t.take(1, SharedTag, 11);      // independent client response can retire first
    t.take(0, SharedTag, 8);

    t.media.at(c)[7] ^= Format == 0 ? 0x20 : 0x9a;
    t.submit({0, c, 0x94, Write, Partial, 1}, {}, true);
    t.await_cas(1, c, Rd);
    t.reply(1);
    t.await_cas(1, c, Wr);
    t.check(!bit(t.dut.rsp_valid, 0), "corrected merge completed before its actual store");
    t.reply(1);
    t.take(0, 0x94, 6);
    t.check(t.media.at(c) == code(2), "correcting read/merge did not store independent merged bytes");
    t.submit({1, c, 0x95, Read}, merged);
    t.await_cas(1, c, Rd);
    t.reply(1);
    t.take(1, 0x95, 6);

    t.submit({2, d, 0xa1, Write, Partial, 1}, {}, false, true);
    t.await_cas(0, d, Rd);
    t.reply(0, true);
    t.take(2, 0xa1, 5);
    t.check(t.media.at(d) == code(0), "failed partial read changed backing media");
    const unsigned ops = t.reads[0] + t.reads[1] + t.writes[0] + t.writes[1];
    t.submit({2, d, 0xa2, Write, 0, 1});
    t.take(2, 0xa2, 4);
    t.finish();
    t.check(t.reads[0] + t.reads[1] + t.writes[0] + t.writes[1] == ops && t.media.at(d) == code(0),
            "all-zero byte mask did not remain a media no-op");
    ++t.rejected_zero_cas;
}
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Bench t;
        exercise(t);
        std::cout << "PASS hbm3e_codeword_guarded_top format=" << Format << " checks=" << t.checks
                  << " accepted=" << t.accepted << " retired=" << t.retired
                  << " reads_0=" << t.reads[0] << " reads_1=" << t.reads[1]
                  << " commits_0=" << t.commits[0] << " commits_1=" << t.commits[1]
                  << " corrected=" << t.corrected << " failed=" << t.failed << " zero_noops=" << t.rejected_zero_cas
                  << " stalled_commands=" << t.stalled_commands << " held_client_cycles=" << t.held_results
                  << " simultaneous_holds=" << t.simultaneous_holds << " withheld_reads=" << t.withheld_read
                  << " withheld_writes=" << t.withheld_write << " peer_progress=" << t.peer_progress
                  << " refresh_0=" << t.refresh[0] << " refresh_1=" << t.refresh[1] << " cycles=" << t.cycles << '\n';
    } catch (const std::exception& e) {
        std::cerr << "FAIL hbm3e_codeword_guarded_top " << e.what() << '\n';
        return 1;
    }
    return 0;
}

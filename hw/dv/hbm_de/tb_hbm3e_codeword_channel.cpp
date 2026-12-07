// SPDX-License-Identifier: Apache-2.0
#include "VVX_hbm3e_codeword_channel.h"

#include <array>
#include <cstdint>
#include <iostream>
#include <map>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>

#ifndef CODEWORD_CHANNEL_FORMAT
#define CODEWORD_CHANNEL_FORMAT 0
#endif

namespace {
constexpr unsigned Format = CODEWORD_CHANNEL_FORMAT;
constexpr uint8_t Act = 0, Pre = 1, Rd = 2, Wr = 3, Ref = 4;
using Data = std::array<uint8_t, 64>;
using Code = std::array<uint8_t, 72>;

// The same two independently solved *literal* fixture pairs used in the
// standalone port test: extended Hamming parity equations and four RS
// zero-syndrome equations per interleave. Not calculated by the DUT under test.
struct Fixture {
    std::string_view data, secded_code, rs_parity;
};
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

uint8_t nibble(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    throw std::runtime_error("invalid fixture hex");
}

template <size_t N>
std::array<uint8_t, N> literal(std::string_view hex) {
    if (hex.size() != 2 * N) throw std::runtime_error("fixture length mismatch");
    std::array<uint8_t, N> result{};
    for (size_t i = 0; i < N; ++i)
        result[i] = uint8_t(16 * nibble(hex[i * 2]) + nibble(hex[i * 2 + 1]));
    return result;
}

Data data(unsigned i) { return literal<64>(Fixtures.at(i).data); }
Code encoded(unsigned i) {
    const auto& f = Fixtures.at(i);
    return Format == 0 ? literal<72>(f.secded_code)
                       : literal<72>(std::string(f.data) + std::string(f.rs_parity));
}

template <typename Port, size_t N>
void store(Port& port, const std::array<uint8_t, N>& bytes) {
    static_assert(N % 4 == 0);
    for (size_t w = 0; w < N / 4; ++w) {
        port[w] = 0;
        for (unsigned b = 0; b < 4; ++b)
            port[w] |= uint32_t(bytes[w * 4 + b]) << (b * 8);
    }
}

template <size_t N, typename Port>
std::array<uint8_t, N> load(const Port& port) {
    std::array<uint8_t, N> bytes{};
    for (size_t i = 0; i < N; ++i)
        bytes[i] = uint8_t(port[i / 4] >> (8 * (i % 4)));
    return bytes;
}

constexpr uint32_t beat(unsigned row, unsigned bank, unsigned col) {
    return (row << 9) | (bank << 6) | col;
}

struct Request {
    uint32_t addr;
    uint8_t tag;
    bool write;
    unsigned fixture = 0;
};

struct Command {
    uint8_t op, bank, col, token;
    uint16_t row;
    Code bytes;
    bool operator==(const Command&) const = default;
    uint32_t addr() const { return beat(row, bank, col); }
    bool data() const { return op == Rd || op == Wr; }
};

class Test {
public:
    VVX_hbm3e_codeword_channel dut;
    std::map<uint32_t, Code> media;
    uint64_t checks = 0, cycles = 0, command_holds = 0, result_holds = 0, blocked = 0;
    unsigned accepted = 0, retired = 0, cas_reads = 0, cas_writes = 0, read_acks = 0, write_acks = 0;
    unsigned stored_beats = 0, corrected = 0, failed = 0, pre = 0, refresh = 0;
    unsigned same_cycle = 0, withheld = 0, bad_echoes = 0, reset_cancels = 0;
    uint8_t ref_banks = 0;

    Test() {
        dut.clk = 0;
        dut.reset = 0;
        dut.req_valid = 0;
        dut.req_tag = 0;
        dut.req_beat = 0;
        dut.req_write = 0;
        store(dut.req_wdata, Data{});
        dut.rsp_ready = 0;
        dut.phy_cmd_ready = 1;
        dut.phy_cpl_valid = 0;
        dut.phy_cpl_token = 0;
        dut.phy_cpl_write = 0;
        dut.phy_cpl_error = 0;
        store(dut.phy_cpl_rcode, Code{});
        reset();
    }

    void check(bool condition, const char* detail) {
        if (!condition)
            throw std::runtime_error(std::string(detail) + " cycle=" + std::to_string(cycles));
        ++checks;
    }

    Command command() const {
        return {dut.phy_cmd_op, dut.phy_cmd_bank, dut.phy_cmd_col, dut.phy_cmd_token,
                dut.phy_cmd_row, load<72>(dut.phy_cmd_wcode)};
    }

    bool cas_offered() const { return dut.phy_cmd_valid && command().data(); }

    void tick(bool model_cpl = false) {
        dut.eval();
        if (!dut.reset) {
            if (hold_cmd)
                check(dut.phy_cmd_valid && command() == *hold_cmd, "stalled PHY tuple changed");
            if (dut.phy_cmd_valid) {
                const Command c = command();
                if (dut.phy_cmd_ready) {
                    hold_cmd.reset();
                    command_accepted(c);
                } else {
                    hold_cmd = c;
                    ++command_holds;
                }
            }
            if (dut.phy_cpl_valid) {
                check(dut.phy_cpl_ready, "one return buffer did not accept a PHY completion");
                if (model_cpl) {
                    check(cas && cas->token == dut.phy_cpl_token && (cas->op == Wr) == bool(dut.phy_cpl_write),
                          "model attempted an unmatched completion");
                    if (cas->op == Wr) {
                        ++write_acks;
                        if (!dut.phy_cpl_error) {
                            media.at(cas->addr()) = cas->bytes; // commit actual offered bytes, not the oracle
                            ++stored_beats;
                        }
                    } else {
                        ++read_acks;
                        check(load<72>(dut.phy_cpl_rcode) == media.at(cas->addr()), "read return did not come from media");
                    }
                    cas.reset();
                } else {
                    ++bad_echoes;
                }
            }
        }
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
        ++cycles;
    }

    void reset() {
        if (live) ++reset_cancels;
        live.reset();
        cas.reset();
        hold_cmd.reset();
        open_row.fill(std::nullopt);
        dut.req_valid = 0;
        dut.rsp_ready = 0;
        dut.phy_cpl_valid = 0;
        dut.phy_cmd_ready = 1;
        dut.reset = 1;
        dut.eval();
        check(!dut.req_ready && !dut.rsp_valid && !dut.phy_cmd_valid && !dut.phy_cpl_ready,
              "reset did not fence external handshakes");
        tick();
        dut.reset = 0;
        dut.eval();
        check(dut.storage_format == Format && dut.req_ready && !dut.rsp_valid
              && !dut.refresh_overdue && !dut.phy_protocol_fault, "bad state after coordinated reset");
    }

    void offer(const Request& request) {
        dut.req_valid = 1;
        dut.req_beat = request.addr;
        dut.req_tag = request.tag;
        dut.req_write = request.write;
        store(dut.req_wdata, data(request.fixture));
        dut.eval();
    }

    void launch(const Request& request) {
        check(!live, "test tried to replace the active request");
        offer(request);
        check(dut.req_valid && dut.req_ready && !dut.rsp_valid, "host request was not accepted exclusively");
        live = request;
        ++accepted;
        tick();
        dut.req_valid = 0;
        dut.req_tag = request.tag ^ 0xff;
        dut.req_write = !request.write;
        dut.req_beat ^= 0x4fffff;
        store(dut.req_wdata, Data{});
        dut.eval();
    }

    Command await_cas(unsigned hold = 0) {
        for (unsigned wait = 0; wait < 1500 && !cas_offered(); ++wait) {
            check(!dut.rsp_valid && !dut.req_ready, "host retired before media command");
            tick();
        }
        check(cas_offered() && !cas, "missing unique CAS offer");
        const Command result = command();
        if (hold) {
            dut.phy_cmd_ready = 0;
            for (unsigned i = 0; i < hold; ++i) {
                check(!dut.rsp_valid && !cas && !dut.req_ready, "stalled CAS treated as a transfer");
                tick();
            }
            dut.phy_cmd_ready = 1;
            dut.eval();
        }
        return result;
    }

    void issue(const Command& c) {
        check(dut.phy_cmd_valid && dut.phy_cmd_ready && command() == c, "CAS offer not transferred intact");
        tick();
        check(cas && *cas == c && !dut.rsp_valid, "command handshake was not separated from acknowledgment");
    }

    void hold_ack(unsigned cycles_to_hold) {
        for (unsigned i = 0; i < cycles_to_hold; ++i) {
            check(cas && !dut.rsp_valid && !dut.req_ready, "host responded without matching media acknowledgment");
            ++withheld;
            tick();
        }
    }

    void respond(const Command& c, bool error = false, bool on_cas = false) {
        check(on_cas ? (!cas && dut.phy_cmd_valid && dut.phy_cmd_ready && command() == c)
                     : (cas && *cas == c), "test completion did not follow the requested handshake timing");
        if (on_cas) ++same_cycle;
        drive_cpl(c.token, c.op == Wr, error, c.op == Wr ? Code{} : media.at(c.addr()));
        check(!dut.rsp_valid, "host response was visible before the acknowledgment edge");
        tick(true);
        dut.phy_cpl_valid = 0;
        dut.eval();
    }

    void malformed(uint8_t token, bool is_write) {
        drive_cpl(token, is_write, false, Code{});
        tick(false);
        dut.phy_cpl_valid = 0;
        dut.eval();
        check(dut.phy_protocol_fault, "unexpected media completion did not set sticky diagnostics");
    }

    void await_result() {
        for (unsigned wait = 0; wait < 1500 && !dut.rsp_valid; ++wait) {
            check(!dut.req_ready, "host ownership recycled before terminal response");
            tick();
        }
        check(dut.rsp_valid && !dut.req_ready, "missing exclusive host response");
    }

    void verify(const Data& wanted, bool soft = false, bool error = false) {
        check(live && dut.rsp_valid && dut.rsp_tag == live->tag && bool(dut.rsp_write) == live->write,
              "response identity did not match accepted request");
        check(bool(dut.rsp_corrected) == soft && bool(dut.rsp_error) == error, "bad corrected/error classification");
        check(load<64>(dut.rsp_rdata) == wanted, "incorrect host data bytes or failure leaked data");
    }

    void finish(const Data& wanted, bool soft = false, bool error = false, unsigned hold = 4) {
        await_result();
        for (unsigned i = 0; i < hold; ++i) {
            verify(wanted, soft, error);
            check(!dut.rsp_ready && !dut.req_ready, "held host result did not own the channel");
            ++result_holds;
            if (dut.req_valid) ++blocked;
            tick();
        }
        verify(wanted, soft, error);
        dut.rsp_ready = 1;
        tick();
        dut.rsp_ready = 0;
        dut.eval();
        check(!dut.rsp_valid && dut.req_ready, "response handshake did not release exactly one request");
        live.reset();
        ++retired;
        corrected += soft;
        failed += error;
    }

private:
    std::optional<Request> live;
    std::optional<Command> cas, hold_cmd;
    std::array<std::optional<uint16_t>, 8> open_row{};

    void drive_cpl(uint8_t token, bool is_write, bool error, const Code& code) {
        dut.phy_cpl_valid = 1;
        dut.phy_cpl_token = token;
        dut.phy_cpl_write = is_write;
        dut.phy_cpl_error = error;
        store(dut.phy_cpl_rcode, code);
        dut.eval();
    }

    void command_accepted(const Command& c) {
        auto& bank = open_row.at(c.bank);
        check(c.op <= Ref, "reserved media command emitted");
        if (c.op == Act) {
            check(!bank, "activation without precharge");
            bank = c.row;
        } else if (c.op == Pre) {
            check(bank.has_value(), "precharge targeted an already closed bank");
            bank.reset();
            ++pre;
        } else if (c.op == Ref) {
            check(!bank, "refresh targeted an open bank");
            ++refresh;
            ref_banks |= uint8_t(1u << c.bank);
        } else {
            check(live && !cas && c.addr() == live->addr && (c.op == Wr) == live->write,
                  "data CAS did not own the accepted operation/address");
            check(bank && *bank == c.row, "data CAS did not target the open row");
            check(c.bytes == (c.op == Wr ? encoded(live->fixture) : Code{}),
                  "physical write codeword differs from independent literal");
            check(media.count(c.addr()) == 1, "test used an unprovisioned beat");
            cas = c;
            cas_reads += c.op == Rd;
            cas_writes += c.op == Wr;
        }
        if (!c.data())
            check(c.token == 0 && c.bytes == Code{}, "maintenance exposed a data token or write bytes");
    }
};

void verify_channel(Test& t) {
    constexpr auto a = beat(0x42, 6, 0x33), b = beat(0x713a, 6, 0x3f), c = beat(0x102, 1, 0x2a);
    t.media = {{a, encoded(0)}, {b, encoded(0)}, {c, encoded(1)}};
    const Request waiting_write{b, 0xa7, true, 1};
    t.launch({a, 0x1a, false});
    auto cmd = t.await_cas(9);
    t.issue(cmd);
    t.hold_ack(7);
    t.respond(cmd);
    t.await_result();
    t.offer(waiting_write);
    t.finish(data(0), false, false, 11);
    t.launch(waiting_write); // continuous valid with the same payload through the blocked offer
    cmd = t.await_cas(13);
    t.issue(cmd);
    t.hold_ack(17);
    t.check(t.media.at(b) == encoded(0), "model wrote the beat before delayed write acknowledgment");
    t.respond(cmd);
    t.check(t.media.at(b) == encoded(1), "did not commit actual validated write bytes");
    t.finish(Data{});
    t.launch({b, 0xa7, false}); // same host tag but another media token
    auto next = t.await_cas();
    t.check(next.token != cmd.token, "active media token directly reused the repeated host tag");
    t.respond(next, false, true);
    t.finish(data(1), false, false, 8);
    t.launch({c, 0xc3, true, 0});
    cmd = t.await_cas();
    t.respond(cmd, false, true);
    t.finish(Data{});
    t.check(t.media.at(c) == encoded(0), "same-edge acknowledged write did not store actual bytes");

    // Independent modeled corruption occurs *after* committed storage.
    Code damaged = t.media.at(c);
    if (Format == 0) {
        for (unsigned lane = 0; lane < 8; ++lane)
            damaged[lane * 9 + (lane % 9)] ^= uint8_t(1u << lane);
    } else {
        damaged[4] ^= 0x8d;  // even data symbol
        damaged[71] ^= 0x63; // odd parity symbol
    }
    t.media.at(c) = damaged;
    t.launch({c, 0xce, false});
    cmd = t.await_cas();
    t.issue(cmd);
    t.respond(cmd);
    t.finish(data(0), true);
    t.check(t.media.at(c) == damaged && t.cas_writes == 2, "corrected read implicitly rewrote storage");

    damaged = encoded(0);
    damaged[0] ^= Format == 0 ? 0x03 : 0x11;
    if (Format != 0) damaged[2] ^= 0x57; // second symbol in the same interleave
    t.media.at(c) = damaged;
    t.launch({c, 0xdd, false});
    cmd = t.await_cas();
    t.issue(cmd);
    t.respond(cmd);
    t.finish(Data{}, false, true);
    t.check(t.media.at(c) == damaged && !t.dut.phy_protocol_fault, "UE changed storage or transport diagnostics");

    t.launch({b, 0x18, false});
    cmd = t.await_cas();
    t.issue(cmd);
    t.respond(cmd, true);
    t.check(t.dut.rsp_valid, "transport-failed read should not wait for or accept a decoded payload");
    t.finish(Data{}, false, true);
    t.launch({b, 0x19, true, 0});
    cmd = t.await_cas();
    t.issue(cmd);
    t.respond(cmd, true);
    t.finish(Data{}, false, true);
    t.check(t.media.at(b) == encoded(1) && !t.dut.phy_protocol_fault, "transport error altered model or set protocol fault");

    // A coordinated cancellation clears transport ownership, not media.
    t.launch({b, 0xa7, false});
    cmd = t.await_cas();
    t.issue(cmd);
    t.hold_ack(5);
    t.reset();
    for (unsigned j = 0; j < 4; ++j) {
        t.check(!t.dut.rsp_valid && t.dut.req_ready, "reset leaked an abandoned host response");
        t.tick();
    }
    t.launch({b, 0xa7, false});
    cmd = t.await_cas();
    t.respond(cmd, false, true);
    t.finish(data(1));

    // An echo on a merely offered (stalled) CAS is too early, even if
    // it has the exact live token/direction. Trusted ACK still drains.
    t.launch({b, 0x51, true, 0});
    cmd = t.await_cas();
    t.dut.phy_cmd_ready = 0;
    t.malformed(cmd.token, true);
    t.check(!t.dut.rsp_valid && t.media.at(b) == encoded(1), "pre-CAS echo committed or retired the write");
    t.dut.phy_cmd_ready = 1;
    t.dut.eval();
    t.issue(cmd);
    t.hold_ack(6);
    t.respond(cmd);
    t.finish(Data{}, false, true);
    t.check(t.media.at(b) == encoded(0), "genuine modeled ACK did not drain its accepted write");
    t.reset();

    t.launch({a, 0x52, true, 1});
    cmd = t.await_cas();
    t.issue(cmd);
    t.malformed(cmd.token, false);
    t.hold_ack(6);
    t.malformed(cmd.token ^ 0x80, true);
    t.hold_ack(5);
    t.respond(cmd);
    t.finish(Data{}, false, true);
    t.check(t.media.at(a) == encoded(1), "conservatively failed operation did not drain trusted ACK");
    const unsigned cas_before_fault = t.cas_reads + t.cas_writes;
    t.launch({a, 0x53, false});
    t.finish(Data{}, false, true);
    t.check(t.cas_reads + t.cas_writes == cas_before_fault, "new work reached faulted media");
    t.reset();

    // Same-beat replay of the completed return may flag the interface
    // while the good response is held, but cannot rewrite that result.
    t.launch({a, 0x54, false});
    cmd = t.await_cas();
    t.issue(cmd);
    t.respond(cmd);
    t.await_result();
    t.malformed(cmd.token, false);
    t.finish(data(1));
    t.reset();

    for (unsigned j = 0; j < 450; ++j) t.tick();
    t.check(t.ref_banks == 0xff && !t.dut.refresh_overdue, "normal maintenance missed a bank or violated service");
    t.launch({a, 0x55, false});
    cmd = t.await_cas();
    t.issue(cmd);
    t.respond(cmd);
    t.await_result();
    t.dut.phy_cmd_ready = 0;
    for (unsigned j = 0; j < 970 && !t.dut.refresh_overdue; ++j) {
        t.verify(data(1));
        t.tick();
    }
    t.check(t.dut.refresh_overdue && !t.dut.phy_protocol_fault, "real stalled maintenance did not flag overdue refresh");
    t.dut.phy_cmd_ready = 1;
    t.finish(data(1)); // held result predates the channel fault
    t.launch({a, 0x56, false});
    t.finish(Data{}, false, true);
    t.check(t.accepted == t.retired + t.reset_cancels && t.cas_reads == t.read_acks + t.reset_cancels
            && t.cas_writes == t.write_acks && t.pre > 0, "operations or modeled acknowledgments were silently lost");
}
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Test t;
        verify_channel(t);
        std::cout << "PASS hbm3e_codeword_channel format=" << Format << " checks=" << t.checks
                  << " requests=" << t.accepted << " responses=" << t.retired
                  << " reads=" << t.cas_reads << " writes=" << t.cas_writes
                  << " read_acks=" << t.read_acks << " write_acks=" << t.write_acks
                  << " stored_beats=" << t.stored_beats << " corrected=" << t.corrected
                  << " failed=" << t.failed << " command_holds=" << t.command_holds
                  << " response_holds=" << t.result_holds << " blocked_offers=" << t.blocked
                  << " withheld_acks=" << t.withheld << " same_cycle=" << t.same_cycle
                  << " bad_echoes=" << t.bad_echoes << " refreshes=" << t.refresh
                  << " reset_cancels=" << t.reset_cancels << " cycles=" << t.cycles << '\n';
    } catch (const std::exception& error) {
        std::cerr << "FAIL hbm3e_codeword_channel " << error.what() << '\n';
        return 1;
    }
    return 0;
}

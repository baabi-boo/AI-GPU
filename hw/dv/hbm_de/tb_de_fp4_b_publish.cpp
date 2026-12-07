// SPDX-License-Identifier: Apache-2.0
#include "VVX_de_fp4_b_publish.h"
#include "af4s.hpp"
#include "tcu_layout/mxfp4_b_layout.hpp"

#include <algorithm>
#include <array>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using namespace aigpu::quant::af4s;
constexpr unsigned Ports = 5, RawPort = 3, MetaPort = 4;
constexpr uint8_t Read = 0, Write = 1, Ok = 0, BadProfile = 9, BadSpans = 10, RawError = 12, MetaError = 13;
constexpr unsigned Blocks = 32, BBytes = 512, RawBytes = 32, MXBytes = 128;
using Beat = std::array<uint8_t, 64>;

bool bit(uint64_t value, unsigned index) { return (value >> index) & 1u; }

template <typename Port>
void drive(Port& dest, const Beat& bytes) {
    for (unsigned w = 0; w < 16; ++w) {
        uint32_t value = 0;
        for (unsigned i = 0; i < 4; ++i)
            value |= uint32_t(bytes[w * 4 + i]) << (8 * i);
        dest[w] = value;
    }
}
template <typename Port>
Beat capture(const Port& source) {
    Beat bytes{};
    for (unsigned i = 0; i < bytes.size(); ++i)
        bytes[i] = uint8_t(source[i / 4] >> (8 * (i % 4)));
    return bytes;
}

struct Fixture {
    Planes planes;
    Bytes frame, metadata;
};

Fixture fixture(unsigned seed) {
    Fixture f;
    f.planes.weights.resize(BBytes);
    f.planes.scales.resize(RawBytes);
    for (unsigned block = 0; block < Blocks; ++block) {
        f.planes.scales[block] = uint8_t(11 + 29 * (block / 2) + 103 * (block % 2) + seed);
        for (unsigned j = 0; j < 16; ++j) {
            if (block % 4 == 1)
                f.planes.weights[block * 16 + j] = j == 2 || j == 11 ? uint8_t(0x83 + (block & 3)) : 0;
            else if (block % 4 != 0)
                f.planes.weights[block * 16 + j] = uint8_t((block * 17 + j * 37 + seed) ^ (j >> 1));
        }
    }
    f.planes.scales[11] = 0xff;
    f.planes.weights[127] = 0x80;
    f.frame = encode(f.planes).bytes; // Exact existing C++ producer, not a made-up wire stream.
    f.metadata = tcu_layout::metadata_to_le_bytes(tcu_layout::pack_mxfp4_b_metadata(f.planes, {16, 64}));
    Bytes independent(128, 0);
    for (unsigned col = 0; col < 16; ++col) {
        independent[(col / 8) * 64 + (col % 8)] = f.planes.scales[col * 2];
        independent[(col / 8) * 64 + 32 + (col % 8)] = f.planes.scales[col * 2 + 1];
    }
    const Planes round_trip = decode(f.frame);
    if (f.metadata != independent || f.frame.size() >= 584
        || round_trip.weights != f.planes.weights || round_trip.scales != f.planes.scales)
        throw std::runtime_error("inconsistent stock metadata or frame fixture");
    return f;
}

struct Job {
    unsigned source = 0x107d, b = 0x2010, raw = 0x283f, mx = 0x3020;
    unsigned b_capacity = BBytes, raw_capacity = RawBytes, mx_capacity = MXBytes;
    unsigned columns = 16, k = 64;
    uint8_t tag = 0x31, expected = Ok;
    bool expected_correction = false;
};

struct Request {
    unsigned addr, index;
    uint8_t tag, op;
    uint64_t mask;
    Beat bytes;
    bool operator==(const Request&) const = default;
};

struct Done {
    uint8_t tag, error, version;
    bool publish, corrected;
    unsigned b, b_bytes, mx, mx_bytes;
    bool operator==(const Done&) const = default;
};

struct Metrics {
    uint64_t checks = 0, cycles = 0, held_offer = 0, held_result = 0, blocked_commands = 0;
    unsigned published = 0, rejected = 0, accepted = 0, wrong_echoes = 0, masked_puts = 0;
    unsigned plane_fences = 0, terminal_meta_fences = 0, exact_bytes = 0;
};

class Model {
public:
    VVX_de_fp4_b_publish dut;
    std::array<unsigned, Ports> offers{}, terminals{}, commits{};
    std::array<unsigned, Ports> hold_index{}, fail_index{}, correct_index{};
    Metrics& m;
    Bytes memory;

    explicit Model(Metrics& metrics) : m(metrics), memory(0xd000) {
        for (unsigned i = 0; i < memory.size(); ++i) memory[i] = uint8_t((i * 17 + 0xbb) ^ (i >> 5));
        dut.clk = 0;
        dut.cmd_valid = 0;
        dut.rsp_ready = 0;
        dut.guard_req_ready = 0;
        dut.guard_rsp_valid = 0;
        dut.guard_rsp_error = 0;
        dut.guard_rsp_corrected = 0;
        for (unsigned p = 0; p < Ports; ++p) {
            dut.guard_rsp_op[p] = 0;
            dut.guard_rsp_tag[p] = 0;
            drive(dut.guard_rsp_data[p], Beat{});
        }
        dut.reset = 1;
        clock();
        dut.reset = 0;
        dut.eval();
    }

    void check(bool ok, const char* detail) {
        if (!ok) throw std::runtime_error(std::string(detail) + " cycle=" + std::to_string(m.cycles));
        ++m.checks;
    }

    void select_job(const Job& j, const Fixture& f) {
        check(!active, "model cannot replace live job");
        active = j;
        source = &f;
        offers.fill(0);
        terminals.fill(0);
        commits.fill(0);
        hold_index.fill(0);
        fail_index.fill(0);
        correct_index.fill(0);
        if (j.source < memory.size() && f.frame.size() < memory.size() - j.source)
            std::copy(f.frame.begin(), f.frame.end(), memory.begin() + j.source);
        snapshot = memory;
    }

    void offer_command(const Job& j, const Fixture& f) {
        dut.cmd_valid = 1;
        dut.cmd_tag = j.tag;
        dut.cmd_n_columns = j.columns;
        dut.cmd_logical_k = j.k;
        dut.cmd_source_base = j.source;
        dut.cmd_input_bytes = f.frame.size();
        dut.cmd_b_base = j.b;
        dut.cmd_b_capacity = j.b_capacity;
        dut.cmd_raw_scale_base = j.raw;
        dut.cmd_raw_scale_capacity = j.raw_capacity;
        dut.cmd_mx_b_base = j.mx;
        dut.cmd_mx_b_capacity = j.mx_capacity;
        dut.eval();
    }

    void launch() {
        check(active && source && dut.cmd_ready, "wrapper did not accept a single isolated publication job");
        offer_command(*active, *source);
        check(dut.cmd_valid && dut.cmd_ready && !dut.rsp_valid, "command ownership not available");
        tick();
        ++m.accepted;
        dut.cmd_valid = 0;
        dut.cmd_tag ^= 0xff;
        dut.cmd_mx_b_base ^= 0x780;
        dut.cmd_b_base ^= 0x380;
        dut.cmd_raw_scale_base ^= 0x180;
        dut.eval();
    }

    void tick(std::optional<unsigned> send_wrong = {}) {
        dut.guard_req_ready = 0;
        dut.guard_rsp_valid = 0;
        dut.guard_rsp_error = 0;
        dut.guard_rsp_corrected = 0;
        for (unsigned p = 0; p < Ports; ++p) {
            // Separate independent request/ACK stalls; no artificial early completion on ingress.
            if (!pending[p] && ((m.cycles + p * 2) % 7 != 3))
                dut.guard_req_ready |= uint8_t(1u << p);
            if (!pending[p]) continue;
            const Request& q = pending[p]->request;
            const bool forged = send_wrong && *send_wrong == p;
            if (!forged && (hold_index[p] == q.index || m.cycles < pending[p]->due)) continue;
            dut.guard_rsp_valid |= uint8_t(1u << p);
            dut.guard_rsp_op[p] = forged ? uint8_t(q.op ^ 1) : q.op;
            dut.guard_rsp_tag[p] = forged && p == RawPort ? uint8_t(q.tag ^ 0x40) : q.tag;
            if (!forged && fail_index[p] == q.index) dut.guard_rsp_error |= uint8_t(1u << p);
            if (!forged && correct_index[p] == q.index) dut.guard_rsp_corrected |= uint8_t(1u << p);
            Beat bytes{};
            if (q.op == Read) std::copy_n(memory.begin() + q.addr, 64, bytes.begin());
            drive(dut.guard_rsp_data[p], bytes);
        }
        dut.eval();
        check_descriptor();
        for (unsigned p = 0; p < Ports; ++p) {
            if (held_req[p])
                check(bit(dut.guard_req_valid, p) && request(p) == *held_req[p],
                      "held plane request changed fields");
            if (bit(dut.guard_req_valid, p)) {
                const Request q = request(p);
                if (bit(dut.guard_req_ready, p)) {
                    held_req[p].reset();
                    accept(p, q);
                } else {
                    held_req[p] = q;
                    ++m.held_offer;
                }
            }
            if (bit(dut.guard_rsp_valid, p) && bit(dut.guard_rsp_ready, p)) {
                check(pending[p].has_value(), "completion was not tied to an accepted request");
                if (send_wrong && *send_wrong == p) {
                    ++m.wrong_echoes;
                    continue;
                }
                const Request q = pending[p]->request;
                if (q.op == Write && !bit(dut.guard_rsp_error, p)) {
                    for (unsigned i = 0; i < 64; ++i)
                        if (bit(q.mask, i)) memory.at(q.addr + i) = q.bytes[i];
                    ++commits[p];
                }
                pending[p].reset();
                ++terminals[p];
            }
        }
        clock();
    }

    void wait_request(unsigned p, unsigned index) {
        for (unsigned j = 0; j < 15000 && offers[p] < index && !dut.rsp_valid; ++j) tick();
        check(offers[p] == index && pending[p] && pending[p]->request.index == index,
              "expected blocked plane transaction did not appear");
    }

    void wait_terminal(unsigned p, unsigned index) {
        for (unsigned j = 0; j < 15000 && terminals[p] < index && !dut.rsp_valid; ++j) tick();
        check(terminals[p] == index, "expected modeled terminal ACK did not occur");
    }

    void fence(unsigned count, bool check_before_pack) {
        for (unsigned j = 0; j < count; ++j) {
            check(!dut.rsp_valid && !dut.rsp_publish && !dut.cmd_ready,
                  "published before all terminal guarded plane acknowledgments");
            if (check_before_pack)
                check(offers[RawPort] == 0 && offers[MetaPort] == 0, "packed metadata before both staged planes settled");
            tick();
        }
    }

    void await_result() {
        for (unsigned j = 0; j < 20000 && !dut.rsp_valid; ++j) tick();
        check(dut.rsp_valid, "owned job did not produce a terminal result");
    }

    void finish(unsigned hold = 6) {
        await_result();
        for (unsigned j = 0; j < hold; ++j) {
            check(dut.rsp_valid && !dut.rsp_ready && !dut.cmd_ready, "held result lost exclusive job ownership");
            if (dut.cmd_valid) ++m.blocked_commands;
            tick();
        }
        if (active->expected == Ok) {
            Bytes expected = snapshot;
            std::copy(source->planes.weights.begin(), source->planes.weights.end(), expected.begin() + active->b);
            std::copy(source->planes.scales.begin(), source->planes.scales.end(), expected.begin() + active->raw);
            std::copy(source->metadata.begin(), source->metadata.end(), expected.begin() + active->mx);
            check(memory == expected, "exact published planes or adjacent sentinels differ");
            m.exact_bytes += BBytes + RawBytes + MXBytes;
            ++m.published;
        } else {
            ++m.rejected;
        }
        dut.rsp_ready = 1;
        tick();
        dut.rsp_ready = 0;
        dut.eval();
        for (auto& p : pending)
            check(!p, "result observed before a trusted ACK drained an accepted put/read");
        check(!dut.rsp_valid && dut.cmd_ready, "result handshake did not release only this job");
        active.reset();
    }

private:
    struct Pending { Request request; uint64_t due; };

    std::optional<Job> active;
    const Fixture* source = nullptr;
    Bytes snapshot;
    std::array<std::optional<Pending>, Ports> pending;
    std::array<std::optional<Request>, Ports> held_req;
    std::optional<Done> held_rsp;

    Request request(unsigned p) const {
        return {unsigned(dut.guard_req_beat[p]) * 64, offers[p] + 1, dut.guard_req_tag[p],
                dut.guard_req_op[p], dut.guard_req_strobe[p], capture(dut.guard_req_data[p])};
    }

    void accept(unsigned p, const Request& q) {
        check(active && source && !pending[p] && q.addr + 64 <= memory.size(), "spurious or unaddressable guard request");
        if (p == 0 || p == RawPort) {
            const unsigned base = p == 0 ? active->source : active->raw;
            const unsigned bytes = p == 0 ? source->frame.size() : RawBytes;
            check(q.op == Read && q.mask == 0 && q.bytes == Beat{} && q.addr <= base + bytes - 1
                  && q.addr + 64 > base, "compressed or raw scale read touched an unrelated beat");
            if (p == RawPort)
                check(commits[1] == Blocks && commits[2] == Blocks, "raw read before both stage planes committed");
        } else {
            const unsigned base = p == 1 ? active->b : p == 2 ? active->raw : active->mx;
            const unsigned span = p == 1 ? 16 : p == 2 ? 1 : 32;
            const auto& bytes = p == 1 ? source->planes.weights : p == 2 ? source->planes.scales : source->metadata;
            const unsigned offset = (q.index - 1) * span;
            const unsigned addr = base + offset;
            check(q.op == Write && offset + span <= bytes.size() && (addr & ~63u) == q.addr,
                  "wrong guarded destination byte address or op");
            const unsigned bit_offset = addr & 63u;
            const uint64_t mask = ((uint64_t{1} << span) - 1) << bit_offset;
            Beat expected{};
            std::copy_n(bytes.begin() + offset, span, expected.begin() + bit_offset);
            check(q.mask == mask && q.bytes == expected, "exact committed weights/scales or packed metadata bytes differ");
            if (p == MetaPort) {
                check(commits[1] == Blocks && commits[2] == Blocks && terminals[RawPort] > 0,
                      "metadata write before ordinary protected staging completed");
                if (q.index > 1)
                    check(q.tag != previous_meta_tag, "metadata writes reused the adjacent echo tag");
                previous_meta_tag = q.tag;
            }
            ++m.masked_puts;
        }
        pending[p] = Pending{q, m.cycles + 2 + (p % 3)};
        ++offers[p];
    }

    uint8_t previous_meta_tag = 0;

    void check_descriptor() {
        const Done out{dut.rsp_tag, dut.rsp_error, dut.rsp_layout_version, bool(dut.rsp_publish),
                       bool(dut.rsp_read_corrected), dut.rsp_b_base, dut.rsp_b_bytes, dut.rsp_mx_b_base, dut.rsp_mx_b_bytes};
        if (!out.publish)
            check(out.version == 0 && out.b == 0 && out.b_bytes == 0 && out.mx == 0 && out.mx_bytes == 0 && !out.corrected,
                  "a nonpublishing result leaked a protected descriptor");
        if (held_rsp)
            check(dut.rsp_valid && out == *held_rsp, "held publication descriptor changed fields");
        if (!dut.rsp_valid) return;
        check(active && out.tag == active->tag && out.error == active->expected
              && out.publish == (out.error == Ok), "wrong job tag or terminal status");
        if (out.publish)
            check(commits[1] == Blocks && commits[2] == Blocks && commits[MetaPort] == 4
                  && out.b == active->b && out.b_bytes == BBytes && out.mx == active->mx && out.mx_bytes == MXBytes
                  && out.version == 1 && out.corrected == active->expected_correction,
                  "published before all terminal guarded plane acknowledgments");
        if (dut.rsp_ready) {
            held_rsp.reset();
        } else {
            held_rsp = out;
            ++m.held_result;
        }
    }

    void clock() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
        ++m.cycles;
    }
};

void success(Metrics& m, const Fixture& f0, const Fixture& f1) {
    Model t(m);
    const Job first;
    Job next{0x507d, 0x6020, 0x6220, 0x6240}; // B, raw scales and MX_B exactly touch, not overlap.
    next.tag = 0x92;
    next.expected_correction = true;
    t.select_job(first, f0);
    t.hold_index[1] = Blocks;
    t.hold_index[2] = Blocks;
    t.hold_index[MetaPort] = 4;
    t.launch();
    t.wait_request(1, Blocks);
    t.wait_request(2, Blocks);
    t.fence(8, true);
    t.hold_index[1] = 0;
    t.wait_terminal(1, Blocks);
    t.fence(9, true);
    ++m.plane_fences;
    t.hold_index[2] = 0;
    t.wait_request(MetaPort, 4);
    t.fence(19, false);
    ++m.terminal_meta_fences;
    t.hold_index[MetaPort] = 0;
    t.await_result();
    t.offer_command(next, f1);
    t.finish(13);
    t.select_job(next, f1);
    t.hold_index[1] = Blocks;
    t.hold_index[2] = Blocks;
    t.correct_index[RawPort] = 1;
    t.launch(); // the offered tuple was held unchanged through the previous result
    t.wait_request(1, Blocks);
    t.wait_request(2, Blocks);
    t.hold_index[2] = 0;
    t.wait_terminal(2, Blocks);
    t.fence(11, true);
    ++m.plane_fences;
    t.hold_index[1] = 0;
    t.finish();
}

void preflight(Metrics& m, const Fixture& f) {
    for (unsigned i = 0; i < 8; ++i) {
        Model t(m);
        Job j;
        j.tag = uint8_t(0xa0 + i);
        j.expected = BadSpans;
        switch (i) {
            case 0: j.k = 32; j.expected = BadProfile; break;
            case 1: j.b_capacity = BBytes - 1; break;
            case 2: j.raw_capacity = RawBytes - 1; break;
            case 3: j.mx_capacity = MXBytes - 1; break;
            case 4: j.mx = j.raw & ~31u; break;
            case 5: j.mx += 1; break;
            case 6: j.source = 0x7ffffff0; break;
            case 7: j.mx = 0x7fffffc0; break;
        }
        t.select_job(j, f);
        t.launch();
        t.finish();
        t.check(t.offers == std::array<unsigned, Ports>{}, "invalid protected spans emitted a guard request");
    }
}

void failures(Metrics& m, const Fixture& f) {
    for (unsigned i = 0; i < 6; ++i) {
        Model t(m);
        Fixture input = f;
        Job j;
        j.tag = uint8_t(0xc0 + i);
        if (i == 0) {
            input.frame.push_back(0x29); // Late AF4S size refusal after ordinary blocks.
            j.expected = 2;
        } else if (i == 1) {
            j.expected = 5;
        } else if (i == 2 || i == 3) {
            j.expected = RawError;
        } else {
            j.expected = MetaError;
        }
        t.select_job(j, input);
        if (i == 1) t.fail_index[1] = Blocks;
        if (i == 2) t.fail_index[RawPort] = 1;
        if (i == 3) t.hold_index[RawPort] = 1;
        if (i == 4) t.fail_index[MetaPort] = 2;
        if (i == 5) t.hold_index[MetaPort] = 4;
        t.launch();
        if (i == 3 || i == 5) {
            const unsigned p = i == 3 ? RawPort : MetaPort;
            t.wait_request(p, t.hold_index[p]);
            t.tick(p); // Contradictory echo before the honest response which still owns the operation.
            t.fence(12, false);
            t.hold_index[p] = 0;
        }
        t.finish();
        const unsigned expected_meta_puts = i == 4 ? 2 : i == 5 ? 4 : 0;
        t.check(t.offers[MetaPort] == expected_meta_puts, "failed job issued unexpected metadata writes");
        if (i < 2) t.check(t.offers[RawPort] == 0, "failed stage attempted a raw metadata read");
        if (i == 5) t.check(t.commits[MetaPort] == 4, "poisoned result improperly assumed physical rollback");
    }
}
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Metrics m;
        const auto a = fixture(23), b = fixture(71);
        success(m, a, b);
        preflight(m, a);
        failures(m, a);
        std::cout << "PASS de_fp4_b_publish checks=" << m.checks << " commands=" << m.accepted
                  << " published=" << m.published << " rejected=" << m.rejected
                  << " exact_bytes=" << m.exact_bytes << " masked_puts=" << m.masked_puts
                  << " plane_fences=" << m.plane_fences << " terminal_meta_fences=" << m.terminal_meta_fences
                  << " wrong_echoes=" << m.wrong_echoes << " blocked_commands=" << m.blocked_commands
                  << " held_offer=" << m.held_offer << " held_result=" << m.held_result << " cycles=" << m.cycles << '\n';
    } catch (const std::exception& e) {
        std::cerr << "FAIL de_fp4_b_publish " << e.what() << '\n';
        return 1;
    }
    return 0;
}

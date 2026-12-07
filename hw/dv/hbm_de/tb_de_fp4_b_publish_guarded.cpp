// SPDX-License-Identifier: Apache-2.0
#include "Vtb_de_fp4_b_publish_guarded_top.h"
#include "af4s.hpp"
#include "tcu_layout/mxfp4_b_layout.hpp"

#include <algorithm>
#include <array>
#include <bit>
#include <cstdint>
#include <iostream>
#include <numeric>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using namespace aigpu::quant::af4s;
constexpr unsigned Channels = 2, Ports = 5, BeatBytes = 64, Beats = 64;
constexpr unsigned Blocks = 32, BBytes = 512, RawBytes = 32, MXBytes = 128, TileBytes = 32;
constexpr unsigned Source = 0x003e, B = 0x0310, Raw = 0x05a1, MX = 0x0620;
constexpr unsigned WeightPort = 1, ScalePort = 2, RawReadPort = 3, MetaPort = 4;
constexpr uint8_t Read = 0, Write = 1, MetaError = 13;
enum PhyOpcode : uint8_t { Act, Pre, Rd, Wr, Ref };
using Beat = std::array<uint8_t, BeatBytes>;
using Code = std::array<uint32_t, 18>;
using Space = std::array<Beat, Beats>;

bool bit(uint64_t bits, unsigned i) { return ((bits >> i) & 1u) != 0; }

struct Fixture {
    Planes planes;
    Bytes frame, metadata;
};

Fixture produce(unsigned seed) {
    Fixture f;
    f.planes.weights.resize(BBytes);
    f.planes.scales.resize(RawBytes);
    for (unsigned i = 0; i < Blocks; ++i) {
        f.planes.scales[i] = uint8_t(seed + 29u * (i / 2) + 103u * (i % 2));
        for (unsigned j = 0; j < 16; ++j) {
            if (i % 4 == 1)
                f.planes.weights[16 * i + j] = j == 2 || j == 11 ? uint8_t(0x81u + (i & 3u)) : 0;
            else if (i % 4 != 0)
                f.planes.weights[16 * i + j] = uint8_t((i * 17u + j * 37u + seed) ^ (j >> 1));
        }
    }
    f.planes.weights[127] = 0x80;
    f.planes.scales[11] = 0xff;
    f.frame = encode(f.planes).bytes;
    const Planes decoded = decode(f.frame);
    f.metadata = tcu_layout::metadata_to_le_bytes(tcu_layout::pack_mxfp4_b_metadata(f.planes, {16, 64}));
    Bytes expected(MXBytes, 0);
    for (unsigned n = 0; n < 16; ++n)
        for (unsigned k = 0; k < 2; ++k)
            expected[(n / 8) * 64 + 32 * k + n % 8] = f.planes.scales[2 * n + k];
    if (decoded.weights != f.planes.weights || decoded.scales != f.planes.scales || f.metadata != expected
        || f.frame.size() < 72 || f.frame.size() > 584)
        throw std::runtime_error("inconsistent exact AF4S producer or B scale layout fixture");
    return f;
}

void overlay(Space& target, unsigned address, const Bytes& bytes, unsigned length) {
    if (length > bytes.size()) throw std::runtime_error("modeled byte extent exceeds source");
    for (unsigned i = 0; i < length; ++i) target.at((address + i) / BeatBytes).at((address + i) % BeatBytes) = bytes[i];
}

void flip(Code& word, unsigned position) { word.at(position / 32) ^= uint32_t{1} << (position % 32); }

Code encoded(const Beat& data) {
    // Independent Hamming syndrome/parity oracle from the native-stage PHY
    // test, kept here because that bench is coupled to a different RTL top.
    Code word{};
    for (unsigned lane = 0; lane < 8; ++lane) {
        unsigned idx = 0, syndrome = 0, parity = 0;
        for (unsigned pos = 1; pos < 72; ++pos) {
            if ((pos & (pos - 1)) == 0) continue;
            if (bit(data[lane * 8 + idx / 8], idx % 8)) {
                syndrome ^= pos;
                parity ^= 1;
                flip(word, lane * 72 + pos - 1);
            }
            ++idx;
        }
        for (unsigned pos = 1; pos < 72; pos <<= 1) {
            if (syndrome & pos) {
                parity ^= 1;
                flip(word, lane * 72 + pos - 1);
            }
        }
        if (parity) flip(word, lane * 72 + 71);
    }
    return word;
}

struct Job {
    const Fixture& fixture;
    unsigned offset;
    uint8_t tag;
    bool fail_last_metadata;
    unsigned source() const { return offset + Source; }
    unsigned b() const { return offset + B; }
    unsigned raw() const { return offset + Raw; }
    unsigned mx() const { return offset + MX; }
    unsigned last_b() const { return (b() + BBytes - 1) / BeatBytes; }
    unsigned last_raw() const { return (raw() + RawBytes - 1) / BeatBytes; }
    unsigned last_meta() const { return (mx() + MXBytes - 1) / BeatBytes; }
};

struct Command {
    uint8_t op, bank, col, token;
    uint16_t row;
    Code payload;
    bool operator==(const Command&) const = default;
    unsigned beat(unsigned lane) const { return (((row * 8 + bank) * 64 + col) * Channels) + lane; }
};
struct Pending {
    unsigned address;
    uint8_t token;
    bool write, error;
    Code code;
    uint64_t due;
};
struct GuardOffer {
    uint8_t op, tag;
    unsigned nth;
};
struct Result {
    uint8_t tag, error, version;
    bool publish, correction;
    unsigned b, b_bytes, mx, mx_bytes;
    bool operator==(const Result&) const = default;
};

class Bench {
public:
    Vtb_de_fp4_b_publish_guarded_top dut;
    uint64_t cycles = 0, checks = 0, held_commands = 0, held_host = 0, blocked_next = 0;
    unsigned successes = 0, rejections = 0, accepted = 0, exact_bytes = 0;
    unsigned stage_fences = 0, meta_fences = 0, matched_native_errors = 0, matched_guard_errors = 0;
    std::array<unsigned, Channels> returns{};

    Bench(const Job& first, const Job& next) {
        for (unsigned b = 0; b < Beats; ++b)
            for (unsigned i = 0; i < BeatBytes; ++i)
                golden[b][i] = uint8_t((113u * (b + i) + 89u) ^ (17u * b));
        overlay(golden, first.source(), first.fixture.frame, first.fixture.frame.size());
        overlay(golden, next.source(), next.fixture.frame, next.fixture.frame.size());
        for (unsigned b = 0; b < Beats; ++b) storage[b] = encoded(golden[b]);
        dut.clk = 0;
        dut.cmd_valid = 0;
        dut.rsp_ready = 0;
        dut.phy_cmd_ready = 0;
        dut.phy_cpl_valid = 0;
        dut.phy_cpl_error = 0;
        for (unsigned ch = 0; ch < Channels; ++ch) {
            dut.phy_cpl_token[ch] = 0;
            for (unsigned i = 0; i < Code{}.size(); ++i) dut.phy_cpl_rcode[ch][i] = 0;
        }
        dut.reset = 1;
        dut.eval();
        edge();
        dut.reset = 0;
        dut.eval();
    }

    void require(bool condition, const char* message) {
        if (!condition)
            throw std::runtime_error(std::string(message) + " cycle=" + std::to_string(cycles));
        ++checks;
    }

    void offer(const Job& next) {
        dut.cmd_valid = 1;
        dut.cmd_tag = next.tag;
        dut.cmd_n_columns = 16;
        dut.cmd_logical_k = 64;
        dut.cmd_source_base = next.source();
        dut.cmd_input_bytes = next.fixture.frame.size();
        dut.cmd_b_base = next.b();
        dut.cmd_b_capacity = BBytes;
        dut.cmd_raw_scale_base = next.raw();
        dut.cmd_raw_scale_capacity = RawBytes;
        dut.cmd_mx_b_base = next.mx();
        dut.cmd_mx_b_capacity = MXBytes;
        dut.eval();
    }

    void begin(const Job& next, bool preoffered = false) {
        require(!job && dut.cmd_ready && !dut.rsp_valid, "new job before preceding terminal transfer");
        job = &next;
        if (preoffered) {
            require(dut.cmd_valid && dut.cmd_tag == next.tag && dut.cmd_n_columns == 16 && dut.cmd_logical_k == 64
                    && dut.cmd_source_base == next.source() && dut.cmd_input_bytes == next.fixture.frame.size()
                    && dut.cmd_b_base == next.b() && dut.cmd_b_capacity == BBytes
                    && dut.cmd_raw_scale_base == next.raw() && dut.cmd_raw_scale_capacity == RawBytes
                    && dut.cmd_mx_b_base == next.mx() && dut.cmd_mx_b_capacity == MXBytes,
                    "waiting command pins did not survive response backpressure");
        } else {
            offer(next);
        }
        admits.fill(0);
        retires.fill(0);
        errors.fill(0);
        physical_reads.fill(0);
        physical_writes.fill(0);
        src_lane_bits = 0;
        saw_last_phy_ack = false;
        hold_b = hold_raw = hold_meta = true;
        allow_command = true;
        step();
        allow_command = false;
        dut.cmd_valid = 0;
        dut.cmd_tag ^= 0xff;
        dut.cmd_b_base = 0;
        dut.cmd_raw_scale_base = 0;
        dut.cmd_mx_b_base = 0;
        dut.eval();
    }

    void through_staged_planes(bool scale_first) {
        for (unsigned i = 0; i < 30000 && !(waiting(job->last_b()) && waiting(job->last_raw())); ++i) step();
        require(waiting(job->last_b()) && waiting(job->last_raw()), "both final physical plane writes were not accepted");
        require(admits[WeightPort] == Blocks && admits[ScalePort] == Blocks
                && retires[WeightPort] == Blocks - 1 && retires[ScalePort] == Blocks - 1,
                "last physical writes were not backed by both live plane puts");
        stage_fence(8);
        const unsigned p = scale_first ? ScalePort : WeightPort;
        if (scale_first) hold_raw = false; else hold_b = false;
        for (unsigned i = 0; i < 1000 && retires[p] != Blocks; ++i) step();
        require(retires[p] == Blocks && retires[scale_first ? WeightPort : ScalePort] == Blocks - 1,
                "separate matching guard terminal acknowledgments were not observed");
        stage_fence(13);
        ++stage_fences;
        hold_raw = hold_b = false;
    }

    void through_metadata() {
        for (unsigned i = 0; i < 15000 && !waiting(job->last_meta()); ++i) step();
        require(waiting(job->last_meta()) && admits[MetaPort] == 4 && retires[MetaPort] == 3
                && admits[RawReadPort] == 7 && retires[RawReadPort] == 7,
                "last metadata put did not follow all seven raw reads and three ordered commits");
        for (unsigned i = 0; i < 25; ++i) {
            require(waiting(job->last_meta()) && retires[MetaPort] == 3 && !saw_last_phy_ack
                    && !dut.rsp_valid && !dut.rsp_publish && !dut.cmd_ready,
                    "publication before final matching modeled PHY acknowledgment");
            step();
        }
        ++meta_fences;
        hold_meta = false;
        for (unsigned i = 0; i < 1500 && !dut.rsp_valid; ++i) step();
        require(dut.rsp_valid && saw_last_phy_ack && retires[MetaPort] == 4,
                "job result did not follow final matched PHY and guard ACK");
    }

    void finish() {
        require(job && dut.rsp_valid && !dut.rsp_ready, "job result not available to hold");
        for (unsigned i = 0; i < 10; ++i) {
            require(dut.rsp_valid && !dut.cmd_ready, "held descriptor let another command enter");
            blocked_next += dut.cmd_valid;
            step();
        }
        require(admits == retires && admits[0] > 1 && src_lane_bits == 3
                && admits[WeightPort] == Blocks && admits[ScalePort] == Blocks
                && admits[RawReadPort] == 7 && admits[MetaPort] == 4
                && errors[MetaPort] == unsigned(job->fail_last_metadata), "five-port terminal ownership mismatch");
        require(physical_writes[job->last_b()] == 1 && physical_writes[job->last_raw()] == 1
                && physical_writes[(job->mx() + TileBytes) / BeatBytes] == 2
                && physical_writes[job->last_meta()] == 1
                && std::accumulate(physical_writes.begin(), physical_writes.end(), 0u) == 2 * Blocks + 4
                && physical_reads[job->source() / BeatBytes] > 0 && physical_reads[job->source() / BeatBytes + 1] > 0,
                "missed one of the actual encoded storage operations");
        require(!pending[0] && !pending[1] && !guard_owned[0] && !guard_owned[1] && !guard_owned[2]
                && !guard_owned[3] && !guard_owned[4], "result retained live downstream ownership");
        // Only the model's successful ACK writes its stored image. On the
        // matched-error case B/raw and already written tiles remain private;
        // nothing in RTL is assumed to erase or roll them back.
        overlay(golden, job->b(), job->fixture.planes.weights, BBytes);
        overlay(golden, job->raw(), job->fixture.planes.scales, RawBytes);
        overlay(golden, job->mx(), job->fixture.metadata, job->fail_last_metadata ? 3 * TileBytes : MXBytes);
        for (unsigned i = 0; i < Beats; ++i)
            require(storage[i] == encoded(golden[i]), "exact staged/metadata bytes or adjacent encoded sentinel differ");
        if (job->fail_last_metadata) ++rejections;
        else {
            ++successes;
            exact_bytes += BBytes + RawBytes + MXBytes;
        }
        dut.rsp_ready = 1;
        step();
        dut.rsp_ready = 0;
        dut.eval();
        require(!dut.rsp_valid && dut.cmd_ready, "descriptor handshake did not release single-job ownership");
        job = nullptr;
    }

private:
    const Job* job = nullptr;
    bool allow_command = false, hold_b = false, hold_raw = false, hold_meta = false, saw_last_phy_ack = false;
    uint8_t src_lane_bits = 0;
    Space golden{};
    std::array<Code, Beats> storage{};
    std::array<std::optional<Pending>, Channels> pending{};
    std::array<std::optional<Command>, Channels> stalled{};
    std::array<std::array<std::optional<unsigned>, 8>, Channels> rows{};
    std::array<unsigned, Ports> admits{}, retires{}, errors{};
    std::array<std::optional<GuardOffer>, Ports> guard_owned{};
    std::array<unsigned, Beats> physical_reads{}, physical_writes{};
    std::optional<Result> saved_result;

    bool waiting(unsigned address) const {
        const auto& q = pending[address % Channels];
        return q && q->write && q->address == address;
    }

    void stage_fence(unsigned ticks) {
        for (unsigned i = 0; i < ticks; ++i) {
            require(!dut.rsp_valid && !dut.rsp_publish && !dut.cmd_ready && admits[RawReadPort] == 0
                    && admits[MetaPort] == 0 && (waiting(job->last_b()) || waiting(job->last_raw())),
                    "packing started before both stage planes' real ACKs");
            step();
        }
    }

    Result host_result() const {
        return {dut.rsp_tag, dut.rsp_error, dut.rsp_layout_version, bool(dut.rsp_publish), bool(dut.rsp_read_corrected),
                dut.rsp_b_base, dut.rsp_b_bytes, dut.rsp_mx_b_base, dut.rsp_mx_b_bytes};
    }

    void check_host() {
        const Result out = host_result();
        if (!out.publish)
            require(out.version == 0 && out.b == 0 && out.b_bytes == 0 && out.mx == 0 && out.mx_bytes == 0
                    && !out.correction, "nonpublishing response exposed private buffers");
        if (saved_result) require(dut.rsp_valid && out == *saved_result, "held result changed before acceptance");
        if (dut.rsp_valid) {
            require(job && saw_last_phy_ack && retires[MetaPort] == 4 && out.tag == job->tag
                    && out.error == (job->fail_last_metadata ? MetaError : 0)
                    && out.publish == !job->fail_last_metadata && !out.correction && !dut.cmd_ready,
                    "wrong guarded job tag, error, publish decision or terminal timing");
            if (out.publish)
                require(out.version == 1 && out.b == job->b() && out.b_bytes == BBytes
                        && out.mx == job->mx() && out.mx_bytes == MXBytes, "wrong protected descriptor");
            if (dut.rsp_ready) saved_result.reset();
            else {
                saved_result = out;
                ++held_host;
            }
        }
        if (dut.cmd_valid && dut.cmd_ready) {
            require(allow_command, "new command handshook while the preceding descriptor was live");
            ++accepted;
        }
    }

    void observe_guard() {
        require(std::popcount(unsigned(dut.mon_guard_accept)) <= 1, "guard accepted multiple ingresses");
        for (unsigned p = 0; p < Ports; ++p) {
            if (bit(dut.mon_guard_retire, p)) {
                require(job && guard_owned[p] && dut.mon_rsp_op[p] == guard_owned[p]->op
                        && dut.mon_rsp_tag[p] == guard_owned[p]->tag, "unmatched real guard terminal response");
                const bool error = bit(dut.mon_guard_error, p);
                require(error == (job->fail_last_metadata && p == MetaPort && guard_owned[p]->nth == 4),
                        "unexpected guard terminal status");
                ++retires[p];
                errors[p] += error;
                matched_guard_errors += error;
                guard_owned[p].reset();
            }
            if (!bit(dut.mon_guard_accept, p)) continue;
            require(job && !guard_owned[p], "guard admitted an unowned or duplicate request");
            const unsigned index = admits[p]++;
            const unsigned at = dut.mon_req_beat[p];
            const unsigned op = dut.mon_req_op[p];
            if (p == 0 || p == RawReadPort) {
                require(op == Read && dut.mon_req_strobe[p] == 0, "guarded source read had a write mask/op");
                if (p == 0) {
                    const unsigned first = job->source() / BeatBytes;
                    const unsigned last = (job->source() + job->fixture.frame.size() - 1) / BeatBytes;
                    require(at >= first && at <= last, "source guard read outside compressed span");
                    src_lane_bits |= uint8_t(1u << (at % Channels));
                } else {
                    constexpr std::array<unsigned, 7> raw_chunks{0, 1, 3, 7, 15, 23, 31};
                    require(index < raw_chunks.size()
                            && at == (job->raw() + raw_chunks[index]) / BeatBytes
                            && retires[WeightPort] == Blocks && retires[ScalePort] == Blocks,
                            "unexpected real raw read order or early packing");
                }
            } else {
                const unsigned span = p == WeightPort ? 16 : p == ScalePort ? 1 : TileBytes;
                const unsigned base = p == WeightPort ? job->b() : p == ScalePort ? job->raw() : job->mx();
                const unsigned address = base + index * span;
                const auto mask = ((uint64_t{1} << span) - 1) << (address % BeatBytes);
                require(op == Write && at == address / BeatBytes && dut.mon_req_strobe[p] == mask
                        && index < (p == MetaPort ? 4 : Blocks), "wrong real guard destination order, byte mask or op");
                if (p == MetaPort) require(retires[RawReadPort] == 7, "MX_B write before committed scale readback");
            }
            guard_owned[p] = GuardOffer{uint8_t(op), dut.mon_req_tag[p], index + 1};
        }
    }

    Command command(unsigned lane) const {
        Command out{dut.phy_cmd_op[lane], dut.phy_cmd_bank[lane], dut.phy_cmd_col[lane], dut.phy_cmd_token[lane],
                    dut.phy_cmd_row[lane], {}};
        for (unsigned w = 0; w < out.payload.size(); ++w) out.payload[w] = dut.phy_cmd_wcode[lane][w];
        return out;
    }

    void accept_phy(unsigned lane, const Command& c) {
        auto& row = rows[lane].at(c.bank);
        if (c.op == Act) {
            require(!row, "ACT to an open model bank");
            row = c.row;
        } else if (c.op == Pre) {
            require(row.has_value(), "PRE to a closed model bank");
            row.reset();
        } else if (c.op == Ref) {
            require(!row, "REF to an open model bank");
        } else {
            require(job && (c.op == Rd || c.op == Wr) && row && *row == c.row && !pending[lane],
                    "CAS was not an accepted open-bank model operation");
            const unsigned address = c.beat(lane);
            const auto contains = [&](unsigned base, unsigned length) {
                return address >= base / BeatBytes && address <= (base + length - 1) / BeatBytes;
            };
            const bool destination = contains(job->b(), BBytes) || contains(job->raw(), RawBytes) || contains(job->mx(), MXBytes);
            const bool write = c.op == Wr;
            require(address < Beats && (destination || (!write && contains(job->source(), job->fixture.frame.size()))),
                    "unexpected PHY access outside modeled allowed spans");
            if (write) ++physical_writes[address]; else ++physical_reads[address];
            pending[lane] = Pending{address, c.token, write, write && job->fail_last_metadata && address == job->last_meta(),
                                    write ? c.payload : storage[address], cycles + 3 + lane};
        }
    }

    void step() {
        dut.phy_cmd_ready = 0;
        dut.phy_cpl_valid = 0;
        dut.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < Channels; ++lane) {
            if (!pending[lane] && (cycles + lane) % 7 != 3) dut.phy_cmd_ready |= uint8_t(1u << lane);
            if (!pending[lane]) continue;
            const Pending& q = *pending[lane];
            if (q.due > cycles || (q.write && ((hold_b && q.address == job->last_b())
                    || (hold_raw && q.address == job->last_raw()) || (hold_meta && q.address == job->last_meta())))) continue;
            dut.phy_cpl_valid |= uint8_t(1u << lane);
            if (q.error) dut.phy_cpl_error |= uint8_t(1u << lane);
            dut.phy_cpl_token[lane] = q.token;
            for (unsigned i = 0; i < q.code.size(); ++i) dut.phy_cpl_rcode[lane][i] = q.code[i];
        }
        dut.eval();
        require(!dut.refresh_overdue && !dut.phy_protocol_fault && !dut.guard_protocol_fault,
                "normal modeled traffic caused refresh or protocol diagnostic");
        check_host();
        observe_guard();
        for (unsigned lane = 0; lane < Channels; ++lane) {
            if (bit(dut.phy_cpl_valid, lane)) {
                require(bit(dut.phy_cpl_ready, lane) && pending[lane]
                        && dut.phy_cpl_token[lane] == pending[lane]->token, "outstanding PHY response did not transfer");
                const Pending q = *pending[lane];
                if (q.write && !q.error) storage[q.address] = q.code;
                if (q.write && q.address == job->last_meta()) saw_last_phy_ack = true;
                matched_native_errors += q.error;
                ++returns[lane];
                pending[lane].reset();
            }
            if (stalled[lane]) require(bit(dut.phy_cmd_valid, lane) && command(lane) == *stalled[lane],
                                       "held PHY command payload changed");
            if (!bit(dut.phy_cmd_valid, lane)) continue;
            const Command c = command(lane);
            if (bit(dut.phy_cmd_ready, lane)) {
                stalled[lane].reset();
                accept_phy(lane, c);
            } else {
                stalled[lane] = c;
                ++held_commands;
            }
        }
        edge();
    }

    void edge() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
        ++cycles;
    }
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        const Fixture f = produce(23), g = produce(71);
        const Job first{f, 0, 0x39, false}, next{g, 0x800, 0xa2, true};
        Bench t(first, next);
        t.begin(first);
        t.through_staged_planes(false);
        t.through_metadata();
        t.offer(next);
        t.finish();
        t.begin(next, true);
        t.through_staged_planes(true);
        t.through_metadata();
        t.finish();
        t.require(t.accepted == 2 && t.successes == 1 && t.rejections == 1 && t.stage_fences == 2
                  && t.meta_fences == 2 && t.blocked_next == 10 && t.matched_native_errors == 1
                  && t.matched_guard_errors == 1 && t.returns[0] && t.returns[1],
                  "required modeled guard/PHY witnesses were not exercised");
        t.dut.final();
        std::cout << "PASS de_fp4_b_publish_guarded checks=" << t.checks << " jobs=" << t.accepted
                  << " published=" << t.successes << " rejected=" << t.rejections << " exact_bytes=" << t.exact_bytes
                  << " stage_fences=" << t.stage_fences << " metadata_fences=" << t.meta_fences
                  << " phy_errors=" << t.matched_native_errors << " guard_errors=" << t.matched_guard_errors
                  << " blocked_next=" << t.blocked_next << " held_commands=" << t.held_commands
                  << " held_host_cycles=" << t.held_host << " responses_0=" << t.returns[0]
                  << " responses_1=" << t.returns[1] << " cycles=" << t.cycles << '\n';
    } catch (const std::exception& e) {
        std::cerr << "FAIL de_fp4_b_publish_guarded " << e.what() << '\n';
        return 1;
    }
    return 0;
}

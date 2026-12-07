// SPDX-License-Identifier: Apache-2.0
#include "Vtb_de_fp4_b_publish_multishape_guarded_top.h"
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
#include <vector>

namespace {
using namespace aigpu::quant::af4s;

constexpr unsigned N = 24, K = 160, KBlocks = K / 32, Blocks = N * KBlocks;
constexpr unsigned BeatBytes = 64, Beats = 96, Lanes = 2, TileBytes = 32, Tiles = Blocks / 8;
constexpr unsigned FrameBytes = 1387, BBytes = 16 * Blocks, RawBytes = Blocks, MXBytes = TileBytes * Tiles;
constexpr unsigned Source = 0x003e, BBase = 0x0810, RawBase = 0x12c9, MXBase = 0x1400;
constexpr unsigned LastB = (BBase + BBytes - 1) / BeatBytes;
constexpr unsigned LastRaw = (RawBase + RawBytes - 1) / BeatBytes;
constexpr unsigned LastMX = (MXBase + MXBytes - 1) / BeatBytes;
constexpr unsigned DualHold = 8, SingleHold = 13, MXHold = 25, HostHold = 10;
constexpr unsigned CycleLimit = 60000;
constexpr unsigned JobTag = 0x92;
enum Client : unsigned { Frame, BPut, RawPut, RawGet, MXPut, Clients };
enum GuardOp : unsigned { Read, Write };
enum PhyOp : unsigned { Act, Pre, Rd, Wr, Ref };
enum class Phase { NeedRead, WaitRead, NeedWrite, WaitWrite, Complete };

constexpr std::array<unsigned, Clients> GuardCounts{175, 120, 120, 18, 15};
constexpr std::array<unsigned, Lanes> PHYReads{227, 221}, PHYWrites{132, 123}, PHYReturns{359, 344};
static_assert(LastB == 62 && LastRaw == 77 && LastMX == 87);
static_assert((BBase + BBytes - 16) % BeatBytes == 0 && (RawBase + RawBytes - 1) % BeatBytes == 0
              && (MXBase + MXBytes - TileBytes) % BeatBytes == 0);
static_assert(Source + FrameBytes <= BBase && BBase + BBytes <= RawBase
              && RawBase + RawBytes <= MXBase && MXBase + MXBytes <= Beats * BeatBytes);

using Beat = std::array<uint8_t, BeatBytes>;
using Code = std::array<uint32_t, 18>;
using Image = std::array<Beat, Beats>;

bool bit(uint64_t word, unsigned index) { return (word >> index) & 1u; }

template <class Packed>
Beat unpack(const Packed& words) {
    Beat data{};
    for (unsigned i = 0; i < data.size(); ++i) data[i] = uint8_t(words[i / 4] >> (8 * (i % 4)));
    return data;
}

void overlay(Image& target, unsigned base, const Bytes& data) {
    for (unsigned i = 0; i < data.size(); ++i)
        target.at((base + i) / BeatBytes).at((base + i) % BeatBytes) = data[i];
}

Code encoded(const Beat& input) {
    // Independent systematic placement of eight extended Hamming(72,64) words.
    Code code{};
    const auto set = [&](unsigned position) { code.at(position / 32) |= uint32_t{1} << (position % 32); };
    for (unsigned lane = 0; lane < 8; ++lane) {
        unsigned index = 0, syndrome = 0, parity = 0;
        for (unsigned pos = 1; pos < 72; ++pos) {
            if (std::has_single_bit(pos)) continue;
            if (bit(input[lane * 8 + index / 8], index % 8)) {
                set(lane * 72 + pos - 1);
                syndrome ^= pos;
                parity ^= 1;
            }
            ++index;
        }
        for (unsigned pos = 1; pos < 72; pos <<= 1) {
            if (syndrome & pos) {
                set(lane * 72 + pos - 1);
                parity ^= 1;
            }
        }
        if (parity) set(lane * 72 + 71);
    }
    return code;
}

struct Fixture {
    Planes planes;
    Bytes frame, mx;
};

Fixture fixture() {
    // Same positive N24/K160 seed71 as the published guard-client regression.
    constexpr unsigned Seed = 71;
    Fixture f;
    f.planes.weights.resize(BBytes);
    f.planes.scales.resize(RawBytes);
    for (unsigned col = 0; col < N; ++col) {
        for (unsigned k = 0; k < KBlocks; ++k) {
            const unsigned block = col * KBlocks + k;
            f.planes.scales[block] = uint8_t((Seed + 29 * col + 113 * k) ^ (k / 2));
            for (unsigned b = 0; b < 16; ++b) {
                if (block % 4 > 1 || (block % 4 == 1 && (b == 1 || b == 12)))
                    f.planes.weights[16 * block + b] = uint8_t(Seed + 17 * block + 57 * b);
            }
        }
    }
    f.planes.scales[1] = 0xff;
    f.planes.scales.back() = uint8_t(Seed ^ 0x8c);
    f.planes.weights[45] = 0x80;
    f.frame = encode(f.planes).bytes;
    if (f.frame.size() != FrameBytes) throw std::runtime_error("AF4S seed frame byte count changed");

    unsigned cursor = 8;
    std::array<unsigned, 3> modes{};
    for (unsigned i = 0; i < Blocks; ++i) {
        unsigned active = 0;
        for (unsigned j = 0; j < 16; ++j) {
            const unsigned b = f.planes.weights[16 * i + j];
            active += unsigned((b & 15u) != 0) + unsigned((b >> 4) != 0);
        }
        const unsigned mode = !active ? 2 : active <= 22 ? 1 : 0;
        if (f.frame.at(cursor) != mode || f.frame.at(cursor + 1) != f.planes.scales[i])
            throw std::runtime_error("AF4S producer record differs from the seed");
        ++modes[mode];
        cursor += 2 + (mode == 0 ? 16 : mode == 1 ? 4 + (active + 1) / 2 : 0);
    }
    if (cursor != FrameBytes || modes != std::array<unsigned, 3>{60, 30, 30})
        throw std::runtime_error("AF4S seed did not cover its expected raw/sparse/zero mixture");

    // Byte oracle: 8 scale bytes and 24 zero pad bytes per N-tile/K-block.
    f.mx = Bytes(MXBytes, 0);
    for (unsigned col = 0; col < N; ++col)
        for (unsigned k = 0; k < KBlocks; ++k)
            f.mx[(col / 8 * KBlocks + k) * TileBytes + col % 8] = f.planes.scales[col * KBlocks + k];
    const auto packed = tcu_layout::metadata_to_le_bytes(
        tcu_layout::pack_mxfp4_b_metadata(f.planes, {N, K}));
    const auto decoded = decode(f.frame);
    if (packed != f.mx || decoded.weights != f.planes.weights || decoded.scales != f.planes.scales)
        throw std::runtime_error("AF4S host producer, metadata helper, and byte oracle disagree");
    return f;
}

std::vector<unsigned> source_beats(unsigned address, unsigned bytes) {
    // Largest aligned chunk, never crossing a physical beat.
    std::vector<unsigned> beats;
    while (bytes) {
        unsigned width = 8;
        while (width > bytes || address % width != 0) width /= 2;
        beats.push_back(address / BeatBytes);
        address += width;
        bytes -= width;
    }
    return beats;
}

struct Outstanding {
    unsigned beat, ordinal, op, tag;
    Phase phase = Phase::NeedRead; // every expected put is masked and starts with an actual read
};

struct PhyCommand {
    unsigned op, bank, row, col, token;
    Code payload;
    bool operator==(const PhyCommand&) const = default;
    unsigned beat(unsigned lane) const { return ((row * 8 + bank) * 64 + col) * Lanes + lane; }
};

struct PhyResult {
    unsigned beat, owner, token;
    bool write;
    uint64_t due;
    Code code;
    bool operator==(const PhyResult&) const = default;
};

struct Descriptor {
    unsigned tag, error, version, b, b_bytes, mx, mx_bytes;
    bool publish, corrected;
    bool operator==(const Descriptor&) const = default;
};

class Bench {
public:
    explicit Bench(const Fixture& fixture) : f(fixture), frame_beats(source_beats(Source, FrameBytes)),
        raw_beats(source_beats(RawBase, RawBytes)) {
        require(frame_beats.size() == GuardCounts[Frame] && raw_beats.size() == GuardCounts[RawGet],
                "independent aligned read schedule changed");
        for (unsigned beat = 0; beat < Beats; ++beat)
            for (unsigned i = 0; i < BeatBytes; ++i)
                initial[beat][i] = uint8_t((113u * (beat + i) + 89u) ^ (17u * beat));
        overlay(initial, Source, f.frame);
        committed = initial;
        for (unsigned beat = 0; beat < Beats; ++beat) storage[beat] = encoded(initial[beat]);

        dut.clk = 0;
        dut.reset = 1;
        dut.cmd_valid = 0;
        dut.rsp_ready = 0;
        dut.phy_cmd_ready = 0;
        dut.phy_cpl_valid = 0;
        dut.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < Lanes; ++lane) {
            dut.phy_cpl_token[lane] = 0;
            for (unsigned i = 0; i < Code{}.size(); ++i) dut.phy_cpl_rcode[lane][i] = 0;
        }
        dut.eval();
        edge();
        dut.reset = 0;
        dut.eval();
    }

    void run() {
        require(dut.cmd_ready && !dut.rsp_valid, "publisher not idle after reset");
        dut.cmd_tag = JobTag;
        dut.cmd_n_columns = N;
        dut.cmd_logical_k = K;
        dut.cmd_source_base = Source;
        dut.cmd_input_bytes = unsigned(f.frame.size());
        dut.cmd_b_base = BBase;
        dut.cmd_b_capacity = BBytes;
        dut.cmd_raw_scale_base = RawBase;
        dut.cmd_raw_scale_capacity = RawBytes;
        dut.cmd_mx_b_base = MXBase;
        dut.cmd_mx_b_capacity = MXBytes;
        dut.cmd_valid = 1;
        step();
        require(accepted == 1, "non-default descriptor did not handshake");
        dut.cmd_valid = 0;
        dut.cmd_tag = 0;
        dut.cmd_n_columns = 0;
        dut.cmd_logical_k = 0;
        dut.cmd_source_base = 0;
        dut.cmd_b_base = 0;
        dut.cmd_raw_scale_base = 0;
        dut.cmd_mx_b_base = 0;
        dut.eval();

        wait([&] { return waiting(LastB) && waiting(LastRaw); },
             "last B and raw writes did not issue independently to both PHYs");
        const PhyResult b = *pending[LastB % Lanes], raw = *pending[LastRaw % Lanes];
        require(b.owner == BPut && raw.owner == RawPut && admits[BPut] == Blocks && admits[RawPut] == Blocks
                && retires[BPut] == Blocks - 1 && retires[RawPut] == Blocks - 1, "wrong terminal plane ownership");
        for (; dual_hold < DualHold; ++dual_hold) {
            require(pending[LastB % Lanes] == b && pending[LastRaw % Lanes] == raw,
                    "previously issued plane token changed or escaped the paired hold");
            step();
        }
        hold_b = false;
        wait([&] { return retires[BPut] == Blocks; }, "released B token did not produce its matching client ACK");
        for (; single_hold < SingleHold; ++single_hold) {
            require(!waiting(LastB) && pending[LastRaw % Lanes] == raw && retires[RawPut] == Blocks - 1,
                    "matched B acknowledgment retired the still-held raw write");
            step();
        }
        hold_raw = false;

        wait([&] { return waiting(LastMX); }, "final phased metadata write never reached actual PHY");
        const PhyResult mx = *pending[LastMX % Lanes];
        require(mx.owner == MXPut && admits == GuardCounts && retires[MXPut] == Tiles - 1
                && retires[RawGet] == GuardCounts[RawGet], "metadata tail did not follow every raw read and earlier tile");
        for (; meta_hold < MXHold; ++meta_hold) {
            require(pending[LastMX % Lanes] == mx && !saw_final_phy_ack && !dut.rsp_valid && !dut.rsp_publish,
                    "descriptor or physical token escaped its terminal metadata fence");
            step();
        }
        hold_mx = false;
        wait([&] { return dut.rsp_valid; }, "missing descriptor after final matched PHY and guard acknowledgments");
        for (unsigned i = 0; i < HostHold; ++i) step();
        require(host_holds == HostHold && !dut.cmd_ready && dut.rsp_valid, "descriptor not held through host backpressure");
        verify_image_and_counts();
        dut.rsp_ready = 1;
        step();
        require(published == 1 && !dut.rsp_valid && dut.cmd_ready, "descriptor transfer did not free the job");
        dut.final();
    }

    void report() const {
        std::cout << "PASS de_fp4_b_publish_multishape_guarded checks=" << checks
                  << " jobs=" << accepted << " published=" << published << " frame_bytes=" << f.frame.size()
                  << " exact_bytes=" << BBytes + RawBytes + MXBytes << " published_bytes=" << BBytes + MXBytes
                  << " image_bytes=" << Beats * BeatBytes;
        for (unsigned p = 0; p < Clients; ++p) std::cout << " admit_" << p << '=' << admits[p];
        for (unsigned p = 0; p < Clients; ++p) std::cout << " retire_" << p << '=' << retires[p];
        for (unsigned l = 0; l < Lanes; ++l) std::cout << " rd_" << l << '=' << reads[l];
        for (unsigned l = 0; l < Lanes; ++l) std::cout << " wr_" << l << '=' << writes[l];
        for (unsigned l = 0; l < Lanes; ++l) std::cout << " returns_" << l << '=' << returns[l];
        std::cout << " pairs=" << same_beat_pairs << " dual_hold=" << dual_hold << " single_hold=" << single_hold
                  << " meta_hold=" << meta_hold << " host_hold=" << host_holds << " held_commands=" << held_commands
                  << " cycles=" << cycles << '\n';
    }

private:
    Vtb_de_fp4_b_publish_multishape_guarded_top dut;
    const Fixture& f;
    const std::vector<unsigned> frame_beats, raw_beats;
    Image initial{}, committed{};
    std::array<Code, Beats> storage{};
    std::array<std::optional<Outstanding>, Clients> live{};
    std::array<std::optional<PhyResult>, Lanes> pending{};
    std::array<std::optional<PhyCommand>, Lanes> stalled{};
    std::array<std::array<std::optional<unsigned>, 8>, Lanes> rows{};
    std::array<unsigned, Clients> admits{}, retires{};
    std::array<unsigned, Lanes> reads{}, writes{}, returns{};
    std::array<unsigned, Beats> write_count{};
    std::array<bool, 128> metadata_tags{};
    std::optional<Descriptor> held;
    uint64_t cycles = 0, checks = 0, held_commands = 0;
    unsigned accepted = 0, published = 0, dual_hold = 0, single_hold = 0, meta_hold = 0, host_holds = 0;
    unsigned same_beat_pairs = 0;
    bool hold_b = true, hold_raw = true, hold_mx = true, saw_final_phy_ack = false;

    void require(bool ok, const char* why) {
        if (!ok) throw std::runtime_error(std::string(why) + " cycle=" + std::to_string(cycles));
        ++checks;
    }

    template <class Predicate>
    void wait(Predicate done, const char* why) {
        while (!done() && cycles < CycleLimit) step();
        require(done(), why);
    }

    bool waiting(unsigned beat) const {
        const auto& q = pending[beat % Lanes];
        return q && q->write && q->beat == beat;
    }

    bool planes_retired() const { return retires[BPut] == Blocks && retires[RawPut] == Blocks; }

    void check_host() {
        if (!planes_retired())
            require((dut.mon_guard_offer & ((1u << RawGet) | (1u << MXPut))) == 0,
                    "metadata path offered traffic before both planes' matched terminal ACKs");
        const Descriptor d{dut.rsp_tag, dut.rsp_error, dut.rsp_layout_version, dut.rsp_b_base, dut.rsp_b_bytes,
                           dut.rsp_mx_b_base, dut.rsp_mx_b_bytes, bool(dut.rsp_publish), bool(dut.rsp_read_corrected)};
        if (held) require(dut.rsp_valid && d == *held, "held descriptor payload changed");
        if (dut.rsp_valid) {
            const Descriptor expected{JobTag, 0, 1, BBase, BBytes, MXBase, MXBytes, true, false};
            require(accepted == 1 && !dut.cmd_ready && saw_final_phy_ack && retires == GuardCounts && d == expected,
                    "early, erroneous or inaccurate descriptor");
            if (dut.rsp_ready) {
                held.reset();
                ++published;
            } else {
                held = d;
                ++host_holds;
            }
        } else {
            require(!d.publish && !d.version && !d.b && !d.b_bytes && !d.mx && !d.mx_bytes && !d.corrected,
                    "nonvalid result exposed the private descriptor");
        }
        if (dut.cmd_valid && dut.cmd_ready) {
            require(!accepted, "unexpected second command acceptance");
            ++accepted;
        }
    }

    unsigned put_width(unsigned port) const {
        return port == BPut ? 16u : port == RawPut ? 1u : TileBytes;
    }

    unsigned put_address(unsigned port, unsigned ordinal) const {
        const unsigned base = port == BPut ? BBase : port == RawPut ? RawBase : MXBase;
        return base + ordinal * put_width(port);
    }

    void put_bytes(Beat& word, unsigned port, unsigned ordinal) const {
        const auto& bytes = port == BPut ? f.planes.weights : port == RawPut ? f.planes.scales : f.mx;
        const unsigned width = put_width(port), offset = put_address(port, ordinal) % BeatBytes;
        std::copy_n(bytes.begin() + ordinal * width, width, word.begin() + offset);
    }

    void guard() {
        require(std::popcount(unsigned(dut.mon_guard_accept)) <= 1 && !dut.mon_guard_error && !dut.mon_guard_corrected,
                "unexpected guard admissions or status");
        for (unsigned p = 0; p < Clients; ++p) {
            if (bit(dut.mon_guard_retire, p)) {
                require(live[p] && live[p]->phase == Phase::Complete
                        && dut.mon_rsp_op[p] == live[p]->op && dut.mon_rsp_tag[p] == live[p]->tag,
                        "client completion did not match a real PHY-acknowledged operation");
                const Beat expected = live[p]->op == Read ? committed[live[p]->beat] : Beat{};
                require(unpack(dut.mon_rsp_data[p]) == expected, "returned client data differs from byte oracle");
                ++retires[p];
                live[p].reset();
            }

            if (!bit(dut.mon_guard_accept, p)) continue;
            require(accepted == 1 && !live[p] && admits[p] < GuardCounts[p], "extra or duplicate client admission");
            const unsigned index = admits[p]++;
            const unsigned op = dut.mon_req_op[p], tag = dut.mon_req_tag[p], beat = dut.mon_req_beat[p];
            const uint64_t strobe = dut.mon_req_strobe[p];
            Beat expected{};
            if (p == Frame || p == RawGet) {
                const auto& plan = p == Frame ? frame_beats : raw_beats;
                require(op == Read && strobe == 0 && beat == plan.at(index), "unaligned-frame or raw read order differs");
                if (p == RawGet) require(planes_retired(), "re-read of uncommitted scales");
            } else {
                const unsigned address = put_address(p, index), width = put_width(p);
                require(op == Write && beat == address / BeatBytes && address % BeatBytes + width <= BeatBytes
                        && strobe == ((uint64_t{1} << width) - 1) << (address % BeatBytes),
                        "wrong guarded destination, order or mask");
                put_bytes(expected, p, index);
                if (p == MXPut) {
                    require(planes_retired() && admits[RawGet] == GuardCounts[RawGet]
                            && retires[RawGet] == GuardCounts[RawGet] && retires[MXPut] == index,
                            "metadata put not fenced by scale reads and previous tile");
                    require(tag < metadata_tags.size() && !metadata_tags[tag], "metadata tag reused within job");
                    metadata_tags[tag] = true;
                }
            }
            require(unpack(dut.mon_req_data[p]) == expected, "guard request changed exact plane bytes or padding");
            live[p] = Outstanding{beat, index, op, tag};
        }
    }

    PhyCommand phy_command(unsigned lane) const {
        PhyCommand c{dut.phy_cmd_op[lane], dut.phy_cmd_bank[lane], dut.phy_cmd_row[lane], dut.phy_cmd_col[lane],
                     dut.phy_cmd_token[lane], {}};
        for (unsigned i = 0; i < c.payload.size(); ++i) c.payload[i] = dut.phy_cmd_wcode[lane][i];
        return c;
    }

    void accept_phy(unsigned lane, const PhyCommand& c) {
        auto& row = rows[lane].at(c.bank);
        if (c.op == Act) {
            require(!row, "ACT to an open bank");
            row = c.row;
            return;
        }
        if (c.op == Pre) {
            require(row.has_value(), "PRE to a closed bank");
            row.reset();
            return;
        }
        if (c.op == Ref) {
            require(!row, "REF to an open bank");
            return;
        }

        require((c.op == Rd || c.op == Wr) && row == c.row && !pending[lane],
                "CAS issued without an open modeled row or a free PHY lane");
        const unsigned beat = c.beat(lane);
        require(beat < Beats, "physical channel/bank/row/column outside modeled space");
        unsigned owner = Clients;
        for (unsigned p = 0; p < Clients; ++p) {
            if (!live[p] || live[p]->beat != beat) continue;
            require(owner == Clients, "more than one live client claims the physical beat");
            owner = p;
        }
        require(owner != Clients, "actual PHY command has no accepted guard owner");
        auto& job = *live[owner];
        const bool write = c.op == Wr;
        if (write) {
            require(job.op == Write && job.phase == Phase::NeedWrite, "WR without its acknowledged masked RMW read");
            Beat merged = committed[beat];
            put_bytes(merged, owner, job.ordinal);
            require(c.payload == encoded(merged), "native codeword differs from acknowledged data merged with exact mask");
            job.phase = Phase::WaitWrite;
            ++writes[lane];
            ++write_count[beat];
        } else {
            require(job.phase == Phase::NeedRead && c.payload == Code{}, "unrelated or duplicate PHY read");
            job.phase = Phase::WaitRead;
            ++reads[lane];
        }
        pending[lane] = PhyResult{beat, owner, c.token, write, cycles + 3 + lane,
                                  write ? c.payload : storage[beat]};
    }

    void ack_phy(unsigned lane) {
        require(bit(dut.phy_cpl_ready, lane) && pending[lane] && dut.phy_cpl_token[lane] == pending[lane]->token,
                "physical completion did not handshake its original lane and token");
        const PhyResult q = *pending[lane];
        auto& owner = live[q.owner];
        require(owner && owner->beat == q.beat
                && owner->phase == (q.write ? Phase::WaitWrite : Phase::WaitRead), "PHY ACK lost live guard ownership");
        if (q.write) {
            storage[q.beat] = q.code;
            put_bytes(committed[q.beat], q.owner, owner->ordinal);
            if (q.beat == LastMX) {
                require(!saw_final_phy_ack && owner->ordinal == Tiles - 1, "terminal MX beat was not the final tile");
                saw_final_phy_ack = true;
            }
        }
        owner->phase = !q.write && owner->op == Write ? Phase::NeedWrite : Phase::Complete;
        ++returns[lane];
        pending[lane].reset();
    }

    void step() {
        require(cycles < CycleLimit, "modeled cycle budget exceeded");
        dut.phy_cmd_ready = 0;
        dut.phy_cpl_valid = 0;
        for (unsigned lane = 0; lane < Lanes; ++lane) {
            if (!pending[lane] && (cycles + lane) % 7 != 3) dut.phy_cmd_ready |= uint8_t(1u << lane);
            if (!pending[lane]) continue;
            const PhyResult& q = *pending[lane];
            if (q.due > cycles || (q.write && ((hold_b && q.beat == LastB) || (hold_raw && q.beat == LastRaw)
                                               || (hold_mx && q.beat == LastMX)))) continue;
            dut.phy_cpl_valid |= uint8_t(1u << lane);
            dut.phy_cpl_token[lane] = q.token;
            for (unsigned i = 0; i < q.code.size(); ++i) dut.phy_cpl_rcode[lane][i] = q.code[i];
        }
        dut.eval();
        require(!dut.refresh_overdue && !dut.phy_protocol_fault && !dut.guard_protocol_fault,
                "ordinary traffic triggered refresh or protocol diagnostic");
        check_host();
        guard();
        for (unsigned lane = 0; lane < Lanes; ++lane) {
            if (bit(dut.phy_cpl_valid, lane)) ack_phy(lane);
            if (stalled[lane])
                require(bit(dut.phy_cmd_valid, lane) && phy_command(lane) == *stalled[lane],
                        "PHY command changed under independent backpressure");
            if (!bit(dut.phy_cmd_valid, lane)) continue;
            const PhyCommand c = phy_command(lane);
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

    void verify_image_and_counts() {
        require(admits == GuardCounts && retires == GuardCounts
                && std::accumulate(admits.begin(), admits.end(), 0u) == 448
                && reads == PHYReads && writes == PHYWrites && returns == PHYReturns
                && std::accumulate(returns.begin(), returns.end(), 0u) == 703 && held_commands > 0,
                "exact client or PHY accounting/backpressure witness changed");
        require(std::none_of(live.begin(), live.end(), [](const auto& value) { return value.has_value(); })
                && !pending[0] && !pending[1] && saw_final_phy_ack, "descriptor retained live downstream ownership");
        require(write_count[LastB] == 1 && write_count[LastRaw] == 1 && write_count[LastMX] == 1,
                "one of the tail holds did not identify a unique physical write");
        for (unsigned beat = MXBase / BeatBytes; beat < LastMX; ++beat) {
            require(write_count[beat] == 2, "missing ordered low/high half writes to one physical metadata beat");
            ++same_beat_pairs;
        }
        Image expected = initial;
        overlay(expected, BBase, f.planes.weights);
        overlay(expected, RawBase, f.planes.scales);
        overlay(expected, MXBase, f.mx);
        for (unsigned beat = 0; beat < Beats; ++beat) {
            require(committed[beat] == expected[beat] && storage[beat] == encoded(expected[beat]),
                    "wrong final plane bytes or modified source/adjacent sentinel codeword");
        }
    }
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        const auto f = fixture();
        Bench model(f);
        model.run();
        model.report();
    } catch (const std::exception& error) {
        std::cerr << "FAIL de_fp4_b_publish_multishape_guarded " << error.what() << '\n';
        return 1;
    }
    return 0;
}

// SPDX-License-Identifier: Apache-2.0
#include "Vtb_mxfp4_operand_groups.h"

#include <array>
#include <bit>
#include <cstddef>
#include <cstdint>
#include <deque>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
constexpr unsigned Columns = 8, Groups = 4, Lanes = 8, BlockBytes = 16, Hold = 8;
constexpr uint64_t CycleLimit = 512;
using Block = std::array<uint8_t, BlockBytes>;

struct Id {
    unsigned job, tile, n, k, col;
    bool operator==(const Id&) const = default;
};

struct Tile {
    Id id;
    Block a{};
    std::array<Block, Columns> b{};
    unsigned scale_a = 0;
    std::array<uint8_t, Columns> scale_b{};
};

struct RawGroup {
    Id id;
    unsigned index;
    bool last;
    uint64_t a, b;
    unsigned scale_a, scale_b;
    bool operator==(const RawGroup&) const = default;
};

struct Fp32 {
    uint32_t bits;
    unsigned flags;
    bool operator==(const Fp32&) const = default;
};

struct ExpectedReturn {
    Fp32 fp;
    Id id;
    unsigned group;
    bool special;
};

enum : unsigned { First = 0, Seeded = 1, ScaleNan = 2 };

Block seed_weights(unsigned column, unsigned k) {
    constexpr unsigned Seed = 71;
    const unsigned block = column * 5 + k;
    Block bytes{};
    for (unsigned i = 0; i < bytes.size(); ++i)
        if (block % 4 > 1 || (block % 4 == 1 && (i == 1 || i == 12)))
            bytes[i] = uint8_t(Seed + 17 * block + 57 * i);
    if (block == 2) bytes[13] = 0x80; // same signed code as the published seed fixture
    return bytes;
}

uint8_t seed_scale(unsigned column, unsigned k) {
    if (column == 0 && k == 1) return 0xff;
    if (column == 23 && k == 4) return 0xcb;
    return uint8_t((71 + 29 * column + 113 * k) ^ (k / 2));
}

std::array<Tile, 3> make_tiles() {
    std::array<Tile, 3> entries{
        Tile{{0x27, 0x74, 1, 3, 3}},
        Tile{{0x27, 0xc6, 2, 4, 7}},
        Tile{{0xb1, 0x74, 0, 1, 0}},
    };
    for (auto& tile : entries) {
        const std::array<uint8_t, 4> row{0x42, 0x1a, 0x95, 0xe7};
        for (unsigned i = 0; i < tile.a.size(); ++i) tile.a[i] = row[i % row.size()];
        for (unsigned local = 0; local < Columns; ++local) {
            const unsigned column = Columns * tile.id.n + local;
            tile.b[local] = seed_weights(column, tile.id.k);
            tile.scale_b[local] = seed_scale(column, tile.id.k);
        }
        tile.scale_a = 0x7f;
    }
    entries[First].b[entries[First].id.col] = {
        0x22, 0x22, 0x22, 0x22, 0xaa, 0xaa, 0xaa, 0xaa,
        0x31, 0x02, 0x54, 0x56, 0x97, 0xa2, 0xc4, 0xe6,
    };
    entries[First].scale_b[entries[First].id.col] = 0x80;
    entries[Seeded].scale_a = 0x33;
    return entries;
}

unsigned nibble(const Block& block, unsigned index) {
    // Host fixture addressing in logical K elements, independent of RTL shifting.
    return (block.at(index / 2) >> ((index % 2) ? 4 : 0)) & 15;
}

RawGroup expected_group(const Tile& tile, unsigned group) {
    uint64_t a = 0, b = 0;
    for (unsigned lane = 0; lane < Lanes; ++lane) {
        const unsigned k = group * Lanes + lane;
        a |= uint64_t(nibble(tile.a, k)) << (8 * lane);
        b |= uint64_t(nibble(tile.b[tile.id.col], k)) << (8 * lane);
    }
    return {tile.id, group, group + 1 == Groups, a, b, tile.scale_a, tile.scale_b[tile.id.col]};
}

int half_units(unsigned raw) {
    constexpr std::array<int, 8> Magnitude{0, 1, 2, 3, 4, 6, 8, 12};
    const int units = Magnitude[raw & 7];
    return (raw & 8) ? -units : units;
}

Fp32 integer_oracle(const RawGroup& group) {
    // UE8M0=ff is a quiet scale NaN for this FEDP, not an illegal format or
    // a signaling NaN. All ordinary chosen groups have exact normal results.
    if (group.scale_a == 0xff || group.scale_b == 0xff) return {0x7fc00000, 0};
    int sum = 0;
    for (unsigned lane = 0; lane < Lanes; ++lane)
        sum += half_units(unsigned(group.a >> (8 * lane))) * half_units(unsigned(group.b >> (8 * lane)));
    if (!sum) throw std::runtime_error("finite directed group no longer has a nonzero exact result");
    const unsigned mag = unsigned(sum < 0 ? -sum : sum);
    const unsigned leading = std::bit_width(mag) - 1;
    const int exponent = int(leading) + int(group.scale_a) + int(group.scale_b) - 256 + 127;
    if (leading > 23 || exponent <= 0 || exponent >= 255) throw std::runtime_error("oracle outside exact normal bounds");
    const uint32_t fraction = (uint32_t(mag) << (23 - leading)) & 0x007fffffu;
    return {(sum < 0 ? 0x80000000u : 0u) | (uint32_t(exponent) << 23) | fraction, 0};
}

void check_literals(const std::array<Tile, 3>& tiles) {
    constexpr uint64_t RawA = 0x0e070905010a0402;
    constexpr std::array<std::array<uint64_t, Groups>, 3> RawB{{
        {0x0202020202020202, 0x0a0a0a0a0a0a0a0a, 0x0506050400020301, 0x0e060c040a020907},
        {0x0d090a000607020e, 0x0b0d0804040b0102, 0x0a010608020f0f06, 0x0805040c01030d0a},
        {0x0000000009010000, 0x0000000000000000, 0x0000000000000000, 0x0000000000000004},
    }};
    constexpr std::array<std::array<uint32_t, Groups>, 3> Words{{
        {0x41600000, 0xc1600000, 0x42180000, 0x42ca0000},
        {0x40600000, 0xbfc00000, 0x40600000, 0x40300000},
        {0x7fc00000, 0x7fc00000, 0x7fc00000, 0x7fc00000},
    }};
    for (unsigned t = 0; t < tiles.size(); ++t) {
        for (unsigned g = 0; g < Groups; ++g) {
            const auto raw = expected_group(tiles[t], g);
            const auto ref = integer_oracle(raw);
            if (raw.a != RawA || raw.b != RawB[t][g] || ref != Fp32{Words[t][g], 0})
                throw std::runtime_error("directed raw/FP32 literal and independent integer oracle diverged");
        }
    }
}

uint32_t packed_word(const Block& bytes, unsigned offset) {
    uint32_t word = 0;
    for (unsigned i = 0; i < 4; ++i) word |= uint32_t(bytes.at(offset + i)) << (8 * i);
    return word;
}

class Proof {
public:
    explicit Proof(const std::array<Tile, 3>& fixtures) : tiles(fixtures) {
        dut.clk = 0;
        dut.reset = 1;
        dut.fp_ready = 0;
        dut.input_valid = 0;
        drive(tiles.front());
        dut.eval();
        edge();
        edge();
        dut.reset = 0;
        dut.eval();
        require(!dut.group_valid && !dut.prefetch_valid && !dut.fp_valid && dut.input_ready,
                "reset left a prefetch, group, or arithmetic result pending");
    }

    void run() {
        for (unsigned i = 0; i < tiles.size(); ++i) {
            drive(tiles[i]);
            dut.input_valid = 1;
            dut.eval();
            wait([&] { return dut.input_ready; }, "input blocked before acquiring all three test tiles");
            step();
            require(prefetch_pushes == i + 1, "test offer did not handshake into the real prefetch");
        }
        // Once accepted, changing the live but invalid input pins cannot
        // replace the original metadata buffered alongside a payload.
        dut.input_valid = 0;
        Tile inactive{{0x00, 0xff, 0x321, 0x654, 6}};
        inactive.a.fill(0xff);
        inactive.b[6].fill(0xff);
        inactive.scale_a = 0xff;
        inactive.scale_b[6] = 0x35;
        drive(inactive);
        dut.eval();

        wait([&] { return dut.group_valid && !dut.group_ready && dut.fp_valid; },
             "backpressure did not fill actual FEDP and stall the raw packet");
        require(dut.group_last && dut.group_index == 3 && dut.prefetch_valid && !dut.prefetch_ready
                && dut.prefetch_occupancy == 2 && returns.size() == 3 && fp32_outputs == 0,
                "directed saturation did not hold first tile g3 behind three accepted FEDP inputs");
        for (unsigned i = 0; i < Hold; ++i) {
            require(dut.group_valid && !dut.group_ready && dut.fp_valid && !dut.fp_ready && !dut.prefetch_pop,
                    "directed raw/FP32 stall or no-refill witness missing");
            step();
            ++raw_hold;
            ++fp_hold;
        }
        dut.fp_ready = 1;
        dut.eval();
        require(dut.group_valid && dut.group_ready && dut.group_last && !dut.prefetch_ready,
                "g3 cannot retire before FEDP or refill from prefetch on the same edge");
        wait([&] { return fp32_outputs == 12; }, "arithmetic output stream did not drain");
        for (unsigned extra = 0; extra < 5; ++extra) step();
        require(prefetch_pushes == 3 && prefetch_pops == 3 && groups == 12 && fp32_outputs == 12
                && finite_outputs == 8 && special_outputs == 4 && raw_lanes == 192 && scale_pairs == 12
                && identity_pairs == 12 && raw_hold == 8 && fp_hold == 8 && g3_blocks == 2 && prefetch_highwater == 2
                && prefetch.empty() && !moving && returns.empty() && !dut.group_valid && !dut.fp_valid && !dut.prefetch_valid,
                "loss, duplication or missing directed witness");
        dut.final();
    }

    void report() const {
        std::cout << "PASS mxfp4_operand_groups checks=" << checks << " cycles=" << cycles
                  << " prefetch_pushes=" << prefetch_pushes << " prefetch_pops=" << prefetch_pops
                  << " groups=" << groups << " fp32_outputs=" << fp32_outputs
                  << " finite_outputs=" << finite_outputs << " special_outputs=" << special_outputs
                  << " raw_lanes=" << raw_lanes << " scale_pairs=" << scale_pairs << " identity_pairs=" << identity_pairs
                  << " raw_hold=" << raw_hold << " fp_hold=" << fp_hold << " g3_blocks=" << g3_blocks
                  << " prefetch_highwater=" << prefetch_highwater << '\n';
    }

private:
    struct Current {
        unsigned tile, group;
    };
    Vtb_mxfp4_operand_groups dut;
    const std::array<Tile, 3>& tiles;
    std::deque<unsigned> prefetch;
    std::deque<ExpectedReturn> returns;
    std::optional<Current> moving;
    std::optional<RawGroup> held_raw;
    std::optional<Fp32> held_fp;
    uint64_t cycles = 0, checks = 0;
    unsigned prefetch_pushes = 0, prefetch_pops = 0, prefetch_highwater = 0, prefetch_stalls = 0;
    unsigned groups = 0, fp32_outputs = 0, finite_outputs = 0, special_outputs = 0;
    unsigned raw_lanes = 0, scale_pairs = 0, identity_pairs = 0, raw_hold = 0, fp_hold = 0, g3_blocks = 0;

    void require(bool yes, const char* why) {
        if (!yes) throw std::runtime_error(std::string(why) + " cycle=" + std::to_string(cycles));
        ++checks;
    }

    template <class Predicate>
    void wait(Predicate ready, const char* why) {
        while (!ready() && cycles < CycleLimit) step();
        require(ready(), why);
    }

    void drive(const Tile& tile) {
        dut.input_job_tag = tile.id.job;
        dut.input_tile_tag = tile.id.tile;
        dut.input_tile_n = tile.id.n;
        dut.input_k_block = tile.id.k;
        dut.input_col = tile.id.col;
        dut.input_scale_a = tile.scale_a;
        uint64_t scales = 0;
        for (unsigned word = 0; word < 4; ++word) dut.input_a[word] = packed_word(tile.a, 4 * word);
        for (unsigned col = 0; col < Columns; ++col) {
            scales |= uint64_t(tile.scale_b[col]) << (8 * col);
            for (unsigned word = 0; word < 4; ++word)
                dut.input_b[4 * col + word] = packed_word(tile.b[col], 4 * word);
        }
        dut.input_scale_b = scales;
    }

    void observe_fp() {
        const Fp32 result{dut.fp_data, dut.fp_flags};
        if (held_fp)
            require(dut.fp_valid && result == *held_fp, "held FEDP FP32/flags changed");
        if (!dut.fp_valid) return;
        require(!returns.empty(), "FEDP output has no accepted operand group");
        const auto& reference = returns.front();
        if (result != reference.fp)
            throw std::runtime_error("FEDP bits or flags differ job=" + std::to_string(reference.id.job)
                                     + " tile=" + std::to_string(reference.id.tile)
                                     + " group=" + std::to_string(reference.group)
                                     + " cycle=" + std::to_string(cycles));
        ++checks;
        if (dut.fp_ready) {
            if (reference.special) ++special_outputs;
            else ++finite_outputs;
            ++fp32_outputs;
            returns.pop_front();
            held_fp.reset();
        } else {
            held_fp = result;
        }
    }

    void observe_group() {
        require(bool(dut.group_valid) == moving.has_value(), "group ownership gap or unsolicited/repeated raw packet");
        const RawGroup raw{{dut.group_job_tag, dut.group_tile_tag, dut.group_tile_n, dut.group_k_block, dut.group_col},
                           dut.group_index, bool(dut.group_last), dut.group_a_raw, dut.group_b_raw,
                           dut.group_scale_a, dut.group_scale_b};
        if (held_raw) require(dut.group_valid && raw == *held_raw, "held raw payload, scale or identity changed");
        if (!moving) {
            require(!raw.last && raw.a == 0 && raw.b == 0, "invalid group exposed raw lanes or last");
            return;
        }
        const auto expected = expected_group(tiles.at(moving->tile), moving->group);
        require(raw.id == expected.id && raw.index == expected.index && raw.last == expected.last,
                "wrong original metadata or group order/last");
        require(raw.a == expected.a && raw.b == expected.b
                && ((raw.a | raw.b) & 0xf0f0f0f0f0f0f0f0uLL) == 0,
                "wrong nibble order or nonzero high lane bits");
        require(raw.scale_a == expected.scale_a && raw.scale_b == expected.scale_b, "wrong raw scale or B column");
        if (!dut.group_ready) {
            held_raw = raw;
            return;
        }
        const bool special = expected.scale_a == 0xff || expected.scale_b == 0xff;
        returns.push_back({integer_oracle(expected), expected.id, expected.index, special});
        ++groups;
        raw_lanes += 2 * Lanes;
        ++scale_pairs;
        ++identity_pairs;
        held_raw.reset();
        if (raw.last) {
            require(!dut.prefetch_ready && !dut.prefetch_pop, "g3 acceptance refilled in the same edge");
            g3_blocks += dut.prefetch_valid;
            moving.reset();
        } else {
            ++moving->group;
        }
    }

    void observe_prefetch(bool already_moving) {
        require(dut.prefetch_occupancy == prefetch.size() && bool(dut.prefetch_valid) == !prefetch.empty()
                && dut.prefetch_swaps == prefetch_pops && dut.prefetch_stalls == prefetch_stalls,
                "stock prefetch accounting disagrees with accepted transfers");
        require(bool(dut.prefetch_ready) == !already_moving
                && bool(dut.prefetch_pop) == (dut.prefetch_valid && dut.prefetch_ready)
                && bool(dut.prefetch_push) == (dut.input_valid && dut.input_ready),
                "group/prefetch boundary handshake not shared");
        require(prefetch.size() <= 2 && bool(dut.input_ready) == (prefetch.size() < 2), "unexpected prefetched FIFO depth");
        if (prefetch.size() > prefetch_highwater) prefetch_highwater = unsigned(prefetch.size());
        if (dut.prefetch_valid) {
            const auto index = prefetch.front();
            const Id id{dut.prefetch_job_tag, dut.prefetch_tile_tag, dut.prefetch_n, dut.prefetch_k_block, dut.prefetch_col};
            require(id == tiles.at(index).id && dut.prefetch_slot == prefetch_pops % 2,
                    "test sidecar lost original identity or stock slot order");
            if (dut.prefetch_pop) {
                require(!already_moving && !moving, "new tile overlapped the previous group transport");
                moving = Current{index, 0};
                prefetch.pop_front();
                ++prefetch_pops;
            } else {
                ++prefetch_stalls;
            }
        }
        if (dut.prefetch_push) {
            require(prefetch_pushes < tiles.size(), "unsolicited test-prefetch input");
            prefetch.push_back(prefetch_pushes++);
        }
    }

    void step() {
        require(cycles < CycleLimit, "group proof exceeded cycle budget");
        dut.eval();
        const bool already_moving = moving.has_value();
        observe_fp(); // Existing arithmetic result precedes any current operand ingress.
        observe_group();
        observe_prefetch(already_moving);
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
        const auto cases = make_tiles();
        check_literals(cases);
        Proof proof(cases);
        proof.run();
        proof.report();
    } catch (const std::exception& error) {
        std::cerr << "FAIL mxfp4_operand_groups " << error.what() << '\n';
        return 1;
    }
    return 0;
}

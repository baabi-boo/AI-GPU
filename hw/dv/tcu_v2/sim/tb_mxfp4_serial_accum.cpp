// SPDX-License-Identifier: Apache-2.0
#include "Vtb_mxfp4_serial_accum.h"
#include "tcu_v2_golden_ref.h"

#include <array>
#include <cstdint>
#include <deque>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>
#include <vector>

namespace {
constexpr unsigned Columns = 8, Groups = 4, Lanes = 8, BlockBytes = 16, Hold = 8;
constexpr uint64_t CycleLimit = 512;
using Block = std::array<uint8_t, BlockBytes>;

enum Kind : unsigned { Finite, Tie, SeedSnan, ScaleFf, Cases };
struct Id {
    unsigned job, tile, n, k, col;
    bool operator==(const Id&) const = default;
};

struct FpResult {
    uint32_t bits;
    unsigned flags;
    bool operator==(const FpResult&) const = default;
};

struct Tile {
    Id id;
    Block a{};
    std::array<Block, Columns> b{};
    unsigned scale_a = 0;
    std::array<uint8_t, Columns> scale_b{};
    std::array<uint32_t, Columns> c{};
};

struct Raw {
    uint64_t a, b;
    unsigned scale_a, scale_b;
};

struct Response {
    Id id;
    FpResult fp;
    bool operator==(const Response&) const = default;
};

// Independent directed FP32 literals. These are not computed from DUT data
// and are not defined in terms of the reference library.
constexpr std::array<std::array<FpResult, Groups>, Cases> Literals{{
    {{{0x41800000, 0}, {0x40000000, 0}, {0x42200000, 0}, {0x430d0000, 0}}},
    {{{0x4b800000, 1}, {0x4b800000, 1}, {0x4b800000, 1}, {0x4b800000, 1}}},
    {{{0x7fc00000, 16}, {0x7fc00000, 0}, {0x7fc00000, 0}, {0x7fc00000, 0}}},
    {{{0x7fc00000, 0}, {0x7fc00000, 0}, {0x7fc00000, 0}, {0x7fc00000, 0}}},
}};
constexpr std::array<unsigned, Cases> Sticky{0, 1, 16, 0};

// One +1 product per tie group. K32 +4 would be exactly representable, but
// each +1 is rounded to even before the next group uses C.
constexpr uint32_t HypotheticalFusedTie = 0x4b800002;

std::array<Tile, Cases> fixtures() {
    std::array<Tile, Cases> t{{
        Tile{{0x27, 0x74, 1, 3, 3}}, Tile{{0x27, 0xc6, 2, 4, 7}},
        Tile{{0xb1, 0x74, 0, 2, 4}}, Tile{{0xb1, 0xe9, 0, 1, 0}},
    }};
    constexpr std::array<uint8_t, 4> APattern{0x42, 0x1a, 0x95, 0xe7};
    constexpr std::array<uint32_t, Cases> Seeds{0x40000000, 0x4b800000, 0x7f800001, 0x40400000};
    for (unsigned i = 0; i < t.size(); ++i) {
        auto& tile = t[i];
        tile.scale_a = 0x7f;
        for (unsigned b = 0; b < tile.a.size(); ++b) tile.a[b] = APattern[b % APattern.size()];
        for (unsigned col = 0; col < Columns; ++col) {
            // All unselected columns differ. None of their C canaries equals
            // the selected seed or is a NaN.
            tile.scale_b[col] = uint8_t(0x76 + col);
            tile.c[col] = 0x3f000000u + i * 0x00010000u + col * 0x00001000u;
            for (unsigned b = 0; b < BlockBytes; ++b)
                tile.b[col][b] = uint8_t(41 * (col + 1) + 17 * b + 9 * i);
        }
        tile.c[tile.id.col] = Seeds[i];
    }
    t[Finite].b[t[Finite].id.col] = {
        0x22, 0x22, 0x22, 0x22, 0xaa, 0xaa, 0xaa, 0xaa,
        0x31, 0x02, 0x54, 0x56, 0x97, 0xa2, 0xc4, 0xe6,
    };
    t[Finite].scale_b[t[Finite].id.col] = 0x80;
    t[Tie].a = {0x02, 0, 0, 0, 0x02, 0, 0, 0, 0x02, 0, 0, 0, 0x02, 0, 0, 0};
    t[Tie].b[t[Tie].id.col] = t[Tie].a;
    t[Tie].scale_b[t[Tie].id.col] = 0x7f;
    t[SeedSnan].b[t[SeedSnan].id.col] = {
        0x2e, 0x67, 0xa0, 0xd9, 0x12, 0x4b, 0x84, 0xbd,
        0xf6, 0x2f, 0x68, 0xa1, 0xda, 0x13, 0x4c, 0x85,
    };
    t[SeedSnan].scale_a = 0x33;
    t[SeedSnan].scale_b[t[SeedSnan].id.col] = 0xcb;
    t[ScaleFf].b[t[ScaleFf].id.col] = {0, 0x91, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0x04, 0, 0, 0};
    t[ScaleFf].scale_b[t[ScaleFf].id.col] = 0xff;
    return t;
}

uint32_t little_word(const Block& b, unsigned index) {
    uint32_t result = 0;
    for (unsigned i = 0; i < 4; ++i) result |= uint32_t(b.at(index + i)) << (8 * i);
    return result;
}

Raw unpack_group(const Tile& t, unsigned group) {
    const auto byte_lanes = [group](const Block& b) {
        uint64_t result = 0;
        for (unsigned i = 0; i < Lanes; ++i) {
            const unsigned index = group * Lanes + i;
            const uint8_t byte = b.at(index / 2);
            result |= uint64_t((index % 2 ? byte >> 4 : byte) & 15u) << (8 * i);
        }
        return result;
    };
    return {byte_lanes(t.a), byte_lanes(t.b[t.id.col]), t.scale_a, t.scale_b[t.id.col]};
}

std::vector<uint8_t> lanes(uint64_t data) {
    std::vector<uint8_t> bytes(Lanes);
    for (unsigned i = 0; i < Lanes; ++i) bytes[i] = uint8_t(data >> (8 * i));
    return bytes;
}

using Oracles = std::array<std::array<FpResult, Groups>, Cases>;
Oracles golden(const std::array<Tile, Cases>& tiles) {
    using namespace tcu_v2_ref;
    Oracles expected{};
    for (unsigned i = 0; i < Cases; ++i) {
        const auto& tile = tiles[i];
        uint32_t c = tile.c[tile.id.col];
        unsigned sticky = 0;
        for (unsigned group = 0; group < Groups; ++group) {
            const auto raw = unpack_group(tile, group);
            const auto result = ref_fp4_fp6_fedp(
                FMT_MXFP4_E2M1, FMT_MXFP4_E2M1, SCALE_UE8M0, RM_RNE,
                lanes(raw.a), lanes(raw.b), uint8_t(raw.scale_a), uint8_t(raw.scale_b), c, true);
            expected[i][group] = {result.d_bits, result.flags.pack()};
            if (expected[i][group] != Literals[i][group])
                throw std::runtime_error("literal and ExactWideAcc model differ tile=" + std::to_string(i)
                                         + " group=" + std::to_string(group));
            // The next oracle invocation uses the independently fixed C
            // trajectory, never a word observed from RTL.
            c = Literals[i][group].bits;
            sticky |= Literals[i][group].flags;
        }
        if (sticky != Sticky[i]) throw std::runtime_error("literal sticky flag trajectory differs");
    }
    if (expected[Tie].back().bits == HypotheticalFusedTie)
        throw std::runtime_error("tie fixture did not distinguish serial and hypothetical fused arithmetic");
    return expected;
}

class Bench {
public:
    Bench(const std::array<Tile, Cases>& fixtures, const Oracles& references)
        : tiles(fixtures), golden_vectors_ref(references) {
        dut.clk = 0;
        dut.reset = 1;
        dut.input_valid = 0;
        dut.rsp_ready = 0;
        drive(tiles.front());
        dut.eval();
        edge();
        edge();
        dut.reset = 0;
        dut.eval();
        require(dut.input_ready && !dut.prefetch_valid && !dut.rsp_valid && !dut.fedp_issue && !dut.fedp_return,
                "reset left active serial work");
    }

    void run() {
        for (unsigned i = 0; i < Cases - 1; ++i) {
            offer(tiles[i]);
            wait([&] { return dut.input_ready; }, "prefetch could not take initial inputs");
            step();
            require(prefetch_pushes == i + 1, "initial prefetch send did not handshake");
        }
        // The fourth request is already offered, but the first tile holds
        // the serial leaf and the next two occupy the true prefetch slots.
        offer(tiles.back());

        for (unsigned i = 0; i < Cases; ++i) {
            wait([&] { return dut.rsp_valid; }, "serial leaf did not produce a fourth-return result");
            require(active && active->tile == i && active->completed == Groups && !active->owed,
                    "response without the fourth matching physical FEDP return");
            for (unsigned tick = 0; tick < Hold; ++tick) {
                require(dut.rsp_valid && !dut.rsp_ready && !dut.prefetch_pop && !dut.prefetch_ready,
                        "held result released the tile early");
                if (i + 1 < Cases) {
                    require(dut.prefetch_valid, "test did not queue the following tile under result backpressure");
                    ++queued_holds;
                }
                if (i == Finite) {
                    require(dut.input_valid && !dut.input_ready && dut.prefetch_occupancy == 2,
                            "fourth input was not blocked behind the real full prefetch");
                    ++input_holds;
                }
                step();
                ++result_holds;
            }
            dut.rsp_ready = 1;
            dut.eval();
            require(dut.rsp_valid && !dut.prefetch_ready, "response transfer allowed same-edge next tile refill");
            step();
            dut.rsp_ready = 0;
            dut.eval();
            require(!dut.rsp_valid && !active, "result repeated or retained a retired owner");
            if (i == Finite) {
                wait([&] { return dut.input_ready; }, "queued fourth input never got the released prefetch slot");
                step();
                require(prefetch_pushes == Cases, "queued fourth input did not transfer exactly once");
                dut.input_valid = 0;
                Tile inactive{{0, 0xff, 0x321, 0x654, 6}};
                inactive.a.fill(0xff);
                inactive.b[6].fill(0xff);
                inactive.c[6] = 0x80000000;
                drive(inactive);
                dut.eval();
            }
        }
        for (unsigned extra = 0; extra < 5; ++extra) step();
        require(prefetch_pushes == 4 && prefetch_pops == 4 && tiles_done == 4 && group_issues == 16
                && group_results == 16 && raw_lanes == 256 && c_dependencies == 16 && literal_vectors == 16
                && golden_vectors == 16 && outcomes == std::array<unsigned, Cases>{1, 1, 1, 1}
                && result_holds == 32 && queued_holds == 24 && input_holds == 8 && g3_no_refill == 3
                && retire_no_refill == 3 && prefetch_highwater == 2 && queue.empty() && !active
                && !dut.fedp_issue && !dut.fedp_return && !dut.prefetch_valid && !dut.rsp_valid,
                "incomplete serial/C-feedback/hold witnesses");
        dut.final();
    }

    void report() const {
        std::cout << "PASS mxfp4_serial_accum checks=" << checks << " cycles=" << cycles
                  << " prefetch_pushes=" << prefetch_pushes << " prefetch_pops=" << prefetch_pops << " tiles=" << tiles_done
                  << " group_issues=" << group_issues << " group_results=" << group_results
                  << " raw_lanes=" << raw_lanes << " c_dependencies=" << c_dependencies
                  << " literal_vectors=" << literal_vectors << " golden_vectors=" << golden_vectors
                  << " finite_tiles=" << outcomes[Finite] << " tie_tiles=" << outcomes[Tie]
                  << " snan_tiles=" << outcomes[SeedSnan] << " ff_tiles=" << outcomes[ScaleFf]
                  << " result_holds=" << result_holds << " queued_holds=" << queued_holds << " input_holds=" << input_holds
                  << " g3_no_refill=" << g3_no_refill << " retire_no_refill=" << retire_no_refill
                  << " prefetch_highwater=" << prefetch_highwater << '\n';
    }

private:
    struct Active {
        unsigned tile, issued = 0, completed = 0;
        uint32_t previous_c;
        unsigned sticky = 0;
        std::optional<unsigned> owed;
    };
    Vtb_mxfp4_serial_accum dut;
    const std::array<Tile, Cases>& tiles;
    const Oracles& golden_vectors_ref;
    std::deque<unsigned> queue;
    std::optional<Active> active;
    std::optional<Response> held;
    std::array<unsigned, Cases> outcomes{};
    uint64_t cycles = 0, checks = 0;
    unsigned prefetch_pushes = 0, prefetch_pops = 0, prefetch_highwater = 0, prefetch_stalls = 0, tiles_done = 0;
    unsigned group_issues = 0, group_results = 0, raw_lanes = 0, c_dependencies = 0, literal_vectors = 0, golden_vectors = 0;
    unsigned result_holds = 0, queued_holds = 0, input_holds = 0, g3_no_refill = 0, retire_no_refill = 0;

    void require(bool truth, const char* why) {
        if (!truth) throw std::runtime_error(std::string(why) + " cycle=" + std::to_string(cycles));
        ++checks;
    }

    template <class Predicate>
    void wait(Predicate until, const char* why) {
        while (!until() && cycles < CycleLimit) step();
        require(until(), why);
    }

    void drive(const Tile& t) {
        dut.input_job_tag = t.id.job;
        dut.input_tile_tag = t.id.tile;
        dut.input_tile_n = t.id.n;
        dut.input_k_block = t.id.k;
        dut.input_col = t.id.col;
        dut.input_scale_a = t.scale_a;
        uint64_t scale_b = 0;
        for (unsigned word = 0; word < 4; ++word) dut.input_a[word] = little_word(t.a, word * 4);
        for (unsigned col = 0; col < Columns; ++col) {
            scale_b |= uint64_t(t.scale_b[col]) << (8 * col);
            dut.input_c[col] = t.c[col];
            for (unsigned word = 0; word < 4; ++word)
                dut.input_b[4 * col + word] = little_word(t.b[col], word * 4);
        }
        dut.input_scale_b = scale_b;
    }

    void offer(const Tile& t) {
        drive(t);
        dut.input_valid = 1;
        dut.eval();
    }

    void observe_public() {
        const Response response{{dut.rsp_job_tag, dut.rsp_tile_tag, dut.rsp_tile_n, dut.rsp_k_block, dut.rsp_col},
                                {dut.rsp_d_fp32, dut.rsp_flags}};
        if (held) require(dut.rsp_valid && response == *held, "held public tagged result changed");
        if (!dut.rsp_valid) {
            require(response.fp == FpResult{0, 0}, "result leaked outside public valid");
            return;
        }
        require(active && active->issued == Groups && active->completed == Groups && !active->owed
                && !dut.prefetch_ready && !dut.prefetch_pop && !dut.fedp_issue && !dut.fedp_return,
                "early public result or overlapped retirement, issue, or refill");
        const auto index = active->tile;
        const auto& t = tiles[index];
        require(response.id == t.id && response.fp == FpResult{Literals[index].back().bits, Sticky[index]}
                && response.fp.flags == active->sticky && response.fp.bits == active->previous_c,
                "wrong tagged result, accumulation or sticky flags");
        if (dut.rsp_ready) {
            if (index == Tie) require(response.fp.bits != HypotheticalFusedTie, "serial tie output matches hypothetical fused K32");
            if (dut.prefetch_valid) ++retire_no_refill;
            ++tiles_done;
            ++outcomes[index];
            held.reset();
            active.reset();
        } else {
            held = response;
        }
    }

    void observe_arithmetic() {
        require(dut.group_issue == dut.fedp_issue, "group advanced without actual FEDP input handshake");
        require(!(dut.fedp_issue && dut.fedp_return), "next group issued on prior-result edge");
        if (dut.fedp_issue) {
            require(active && !active->owed && active->issued == active->completed && active->issued < Groups
                    && dut.fedp_controls_ok && !dut.rsp_valid, "early or extra FEDP issue, or wrong arithmetic controls");
            const auto ordinal = active->issued;
            const auto index = active->tile;
            const auto& t = tiles[index];
            const auto raw = unpack_group(t, ordinal);
            const uint32_t expected_c = ordinal ? Literals[index][ordinal - 1].bits : t.c[t.id.col];
            require(dut.issue_group == ordinal && dut.issue_last == (ordinal + 1 == Groups)
                    && dut.issue_a == raw.a && dut.issue_b == raw.b && dut.issue_scale_a == raw.scale_a
                    && dut.issue_scale_b == raw.scale_b, "wrong true FEDP raw lanes, scales or group ordinal");
            require(dut.issue_c == expected_c && dut.issue_c == active->previous_c,
                    "FEDP did not consume selected C or immediately previous accepted FP32 result");
            if (dut.issue_last) {
                require(!dut.prefetch_pop && !dut.prefetch_ready, "last group refilled same-edge");
                if (dut.prefetch_valid) ++g3_no_refill;
            }
            raw_lanes += 2 * Lanes;
            ++c_dependencies;
            active->owed = ordinal;
            ++active->issued;
            ++group_issues;
        }
        if (dut.fedp_return) {
            require(active && active->owed && *active->owed == active->completed && !dut.rsp_valid,
                    "unearned or duplicate accepted FEDP result");
            const auto index = active->tile;
            const auto ordinal = *active->owed;
            const FpResult result{dut.returned_d, dut.returned_flags};
            require(result == Literals[index][ordinal], "actual serial group disagrees with independent FP32/flags literal");
            ++literal_vectors;
            require(result == golden_vectors_ref[index][ordinal], "actual serial group disagrees with ExactWideAcc");
            ++golden_vectors;
            active->previous_c = result.bits;
            active->sticky |= result.flags;
            active->owed.reset();
            ++active->completed;
            ++group_results;
        }
    }

    void observe_prefetch(bool occupied) {
        require(dut.prefetch_occupancy == queue.size() && bool(dut.prefetch_valid) == !queue.empty()
                && dut.prefetch_swaps == prefetch_pops && dut.prefetch_stalls == prefetch_stalls,
                "stock prefetch transfer accounting differs");
        require(bool(dut.prefetch_ready) == !occupied
                && bool(dut.prefetch_pop) == (dut.prefetch_valid && dut.prefetch_ready)
                && bool(dut.prefetch_push) == (dut.input_valid && dut.input_ready)
                && bool(dut.input_ready) == (queue.size() < 2), "prefetch and serial ownership handshake split");
        if (queue.size() > prefetch_highwater) prefetch_highwater = unsigned(queue.size());
        if (dut.prefetch_valid) {
            const unsigned i = queue.front();
            const auto& tile = tiles[i];
            const Id id{dut.prefetch_job_tag, dut.prefetch_tile_tag, dut.prefetch_n, dut.prefetch_k_block, dut.prefetch_col};
            require(id == tile.id && dut.prefetch_c_selected == tile.c[tile.id.col]
                    && dut.prefetch_slot == prefetch_pops % 2, "original prefetched identity or selected C was lost");
            if (dut.prefetch_pop) {
                require(!occupied && !active, "queued tile overlapped prior result ownership");
                active = Active{i, 0, 0, tile.c[tile.id.col], 0, std::nullopt};
                queue.pop_front();
                ++prefetch_pops;
            } else {
                ++prefetch_stalls;
            }
        }
        if (dut.prefetch_push) {
            require(prefetch_pushes < Cases, "extra prefetch ingress");
            queue.push_back(prefetch_pushes++);
        }
    }

    void step() {
        require(cycles < CycleLimit, "serial accumulator exceeded cycle budget");
        dut.eval();
        const bool occupied = active.has_value();
        observe_public();
        observe_arithmetic();
        observe_prefetch(occupied);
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
        const auto t = fixtures();
        const auto refs = golden(t);
        Bench proof(t, refs);
        proof.run();
        proof.report();
    } catch (const std::exception& error) {
        std::cerr << "FAIL mxfp4_serial_accum " << error.what() << '\n';
        return 1;
    }
    return 0;
}

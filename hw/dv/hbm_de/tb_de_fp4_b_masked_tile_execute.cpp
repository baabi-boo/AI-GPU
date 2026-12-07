// SPDX-License-Identifier: Apache-2.0
#include "Vtb_de_fp4_b_masked_tile_execute_top.h"
#include "af4s.hpp"
#include "tcu_layout/mxfp4_b_layout.hpp"
#include "tcu_v2_golden_ref.h"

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
constexpr unsigned N = 24, K = 160, KB = K / 32, Blocks = N * KB;
constexpr unsigned Columns = 8, Groups = 4, Lanes = 2, BeatBytes = 64, Beats = 96, Chunk = 16, Meta = 32;
constexpr unsigned Source = 0x003e, BBase = 0x0810, RawBase = 0x12c9, MXBase = 0x1400;
constexpr unsigned FrameBytes = 1359, BBytes = 16 * Blocks, RawBytes = Blocks, MXBytes = 4 * Blocks;
constexpr unsigned JobTag = 0x62, ReadPort = 5, Hold = 8;
constexpr uint64_t CycleLimit = 60000;
constexpr unsigned NT = 1, KBlock = 3, CorrectedCol = 7;
enum Status : unsigned { Ok = 0, ReadError = 4, BadMask = 8 };
enum PhyOp : unsigned { Act, Pre, Rd, Wr, Ref };
enum Phase : unsigned { Full, OneHot, Sparse, Media, Empty, Phases };
using Beat = std::array<uint8_t, BeatBytes>;
using Code = std::array<uint32_t, 18>;
using Image = std::array<Beat, Beats>;
using Block = std::array<uint8_t, Chunk>;
using TileB = std::array<uint8_t, Columns * Chunk>;

bool bit(uint64_t mask, unsigned i) { return (mask >> i) & 1u; }

template <unsigned Bytes, class Words>
std::array<uint8_t, Bytes> unpack(const Words& words) {
    std::array<uint8_t, Bytes> data{};
    for (unsigned i = 0; i < data.size(); ++i) data[i] = uint8_t(words[i / 4] >> (8 * (i % 4)));
    return data;
}

void overlay(Image& dest, unsigned address, const Bytes& src) {
    for (unsigned i = 0; i < src.size(); ++i)
        dest.at((address + i) / BeatBytes).at((address + i) % BeatBytes) = src[i];
}

Code encoded(const Beat& bytes) {
    // Independent systematic placement of eight extended Hamming(72,64) codewords.
    Code code{};
    const auto set = [&](unsigned pos) { code.at(pos / 32) |= uint32_t{1} << (pos % 32); };
    for (unsigned word = 0; word < 8; ++word) {
        unsigned data_bit = 0, syndrome = 0, parity = 0;
        for (unsigned pos = 1; pos < 72; ++pos) {
            if (std::has_single_bit(pos)) continue;
            if (bit(bytes[word * 8 + data_bit / 8], data_bit % 8)) {
                set(word * 72 + pos - 1);
                syndrome ^= pos;
                parity ^= 1;
            }
            ++data_bit;
        }
        for (unsigned pos = 1; pos < 72; pos <<= 1) {
            if (syndrome & pos) {
                set(word * 72 + pos - 1);
                parity ^= 1;
            }
        }
        if (parity) set(word * 72 + 71);
    }
    return code;
}

bool spans(unsigned beat, unsigned base, unsigned bytes) {
    return beat >= base / BeatBytes && beat <= (base + bytes - 1) / BeatBytes;
}


struct Fp {
    uint32_t d;
    unsigned flags;
    bool operator==(const Fp&) const = default;
};

constexpr std::array<uint32_t, Columns> Seeds{
    0x3f000000, 0xc0a00000, 0x4b800002, 0xc0000000, 0x40a00000, 0xc0000000, 0x7f800001, 0x40400000,
};
constexpr std::array<uint8_t, Columns> BScales{0x7f, 0x81, 0x7f, 0x80, 0xff, 0x7e, 0x7f, 0x81};
constexpr uint8_t AScale = 0x7f;
constexpr std::array<unsigned, Groups> Position{0, 9, 18, 27};
constexpr std::array<std::array<uint8_t, Groups>, Columns> BCodes{{
    {{2,4,10,1}}, {{6,9,11,3}}, {{2,2,2,2}}, {{5,5,12,12}},
    {{1,2,3,4}}, {{9,3,10,7}}, {{4,2,5,7}}, {{14,2,5,11}},
}};

// One RNE recurrence per column. NaN/inexact diagnostics never become a
// transport error or propagate to any other column.
constexpr std::array<std::array<Fp, Groups>, Columns> Literal{{
    {{{0x3fc00000,0}, {0x40600000,0}, {0x40200000,0}, {0x40400000,0}}},
    {{{0x41300000,0}, {0x41100000,0}, {0x40400000,0}, {0x41100000,0}}},
    {{{0x4b800002,1}, {0x4b800002,1}, {0x4b800002,1}, {0x4b800002,1}}},
    {{{0x40800000,0}, {0x41200000,0}, {0x40c00000,0}, {0x40000000,0}}},
    {{{0x7fc00000,0}, {0x7fc00000,0}, {0x7fc00000,0}, {0x7fc00000,0}}},
    {{{0xc0100000,0}, {0xbfc00000,0}, {0xc0000000,0}, {0x3f800000,0}}},
    {{{0x7fc00000,16},{0x7fc00000,0}, {0x7fc00000,0}, {0x7fc00000,0}}},
    {{{0xc1500000,0}, {0xc1100000,0}, {0x40400000,0}, {0xc0400000,0}}},
}};

constexpr unsigned block(unsigned col) { return (NT * Columns + col) * KB + KBlock; }
constexpr unsigned addr(unsigned ordinal) {
    return ordinal == Columns ? MXBase + (NT * KB + KBlock) * Meta : BBase + block(ordinal) * Chunk;
}
constexpr std::array<unsigned, Columns + 1> ExpectedBeats{43, 44, 45, 46, 48, 49, 50, 51, 84};

constexpr Block a_fixture() {
    Block a{};
    for (auto j : Position) a[j / 2] |= uint8_t(2u << (4 * (j % 2)));
    return a;
}

struct Fixture {
    Planes planes;
    Bytes frame, metadata;
    TileB b{};
    uint64_t scales = 0;
};

Fixture make_fixture() {
    constexpr unsigned Seed = 71;
    Fixture f;
    f.planes.weights.resize(BBytes);
    f.planes.scales.resize(RawBytes);
    for (unsigned column = 0; column < N; ++column)
        for (unsigned k = 0; k < KB; ++k) {
            const unsigned i = column * KB + k;
            f.planes.scales[i] = uint8_t((Seed + 29 * column + 113u * k) ^ (k / 2));
            for (unsigned b = 0; b < Chunk; ++b)
                if (i % 4 > 1 || (i % 4 == 1 && (b == 1 || b == 12)))
                    f.planes.weights[Chunk * i + b] = uint8_t(Seed + 17 * i + 57 * b);
        }
    f.planes.scales[1] = 0xff;
    f.planes.scales.back() = uint8_t(Seed ^ 0x8c);
    f.planes.weights[45] = 0x80;

    // Replace eight full B blocks before actual host encoding. Deliberate
    // zeros in every other nibble leave the rest of seed71 unchanged.
    for (unsigned j = 0; j < Columns; ++j) {
        const unsigned i = block(j);
        for (unsigned g = 0; g < Groups; ++g) {
            const unsigned p = Position[g];
            f.b[Chunk * j + p / 2] |= uint8_t(BCodes[j][g] << (4 * (p % 2)));
        }
        std::copy_n(f.b.begin() + Chunk * j, Chunk, f.planes.weights.begin() + Chunk * i);
        f.planes.scales[i] = BScales[j];
        f.scales |= uint64_t(BScales[j]) << (8 * j);
    }
    f.frame = encode(f.planes).bytes;
    f.metadata = Bytes(MXBytes, 0);
    for (unsigned column = 0; column < N; ++column)
        for (unsigned k = 0; k < KB; ++k)
            f.metadata[(column / Columns * KB + k) * Meta + column % Columns] = f.planes.scales[column * KB + k];
    const auto host = tcu_layout::metadata_to_le_bytes(tcu_layout::pack_mxfp4_b_metadata(f.planes, {N, K}));
    if (f.frame.size() != FrameBytes || host != f.metadata
            || !std::equal(BScales.begin(), BScales.end(), f.metadata.begin() + (NT * KB + KBlock) * Meta))
        throw std::runtime_error("actual AF4S producer or independent B metadata fixture changed");
    return f;
}

struct Operand {
    std::vector<uint8_t> a, b;
    uint64_t wide_a = 0, wide_b = 0;
    uint8_t sa, sb;
};

Operand operand(const Fixture& f, unsigned col, unsigned group) {
    constexpr auto a = a_fixture();
    const unsigned bi = block(col);
    Operand out{{}, {}, 0, 0, AScale, f.planes.scales.at(bi)};
    for (unsigned lane = 0; lane < 8; ++lane) {
        const unsigned j = group * 8 + lane;
        const unsigned shift = (j & 1u) * 4;
        const uint8_t av = uint8_t(a.at(j / 2) >> shift) & 15u;
        const uint8_t bv = uint8_t(f.planes.weights.at(Chunk * bi + j / 2) >> shift) & 15u;
        out.a.push_back(av);
        out.b.push_back(bv);
        out.wide_a |= uint64_t(av) << (8 * lane);
        out.wide_b |= uint64_t(bv) << (8 * lane);
    }
    return out;
}

using Oracle = std::array<std::array<Fp, Groups>, Columns>;
Oracle exact_golden(const Fixture& fixture) {
    using namespace tcu_v2_ref;
    Oracle ref{};
    for (unsigned col = 0; col < Columns; ++col) {
        uint32_t c = Seeds[col];
        for (unsigned group = 0; group < Groups; ++group) {
            const auto op = operand(fixture, col, group);
            const auto r = ref_fp4_fp6_fedp(FMT_MXFP4_E2M1, FMT_MXFP4_E2M1, SCALE_UE8M0, RM_RNE,
                                          op.a, op.b, op.sa, op.sb, c, true);
            ref[col][group] = {r.d_bits, r.flags.pack()};
            if (ref[col][group] != Literal[col][group])
                throw std::runtime_error("literal FP32 trajectory disagreed with ExactWideAcc");
            c = Literal[col][group].d; // never derive the oracle from actual D
        }
    }
    return ref;
}

Fp expected_final(unsigned col) {
    Fp f = Literal.at(col).back();
    for (const auto r : Literal.at(col)) f.flags |= r.flags;
    return f;
}

struct Case {
    unsigned tag, mask, status;
    Phase phase;
    bool success() const { return status == Ok; }
    bool corrected() const { return phase == Sparse; }
    unsigned reads() const { return phase == Empty ? 0 : Columns + 1; }
    unsigned serial_count() const { return success() ? std::popcount(mask) : 0u; }
};

constexpr std::array<Case, 12> Cases{{
    {0x14, 0x00, BadMask,   Empty},
    {0x22, 0xff, Ok,       Full},
    {0x30, 0x01, Ok,       OneHot},
    {0x31, 0x02, Ok,       OneHot},
    {0x32, 0x04, Ok,       OneHot},
    {0x33, 0x08, Ok,       OneHot},
    {0x34, 0x10, Ok,       OneHot},
    {0x35, 0x20, Ok,       OneHot},
    {0x36, 0x40, Ok,       OneHot},
    {0x37, 0x80, Ok,       OneHot},
    {0x58, 0xff, ReadError, Media},
    {0x70, 0xa5, Ok,       Sparse},
}};
constexpr Case QueuedAfterRelease{0xd8, 0x00, BadMask, Empty};

struct Publication {
    unsigned tag, error, version, b, b_bytes, mx, mx_bytes;
    bool publish, corrected;
    bool operator==(const Publication&) const = default;
};

struct Response {
    unsigned job, tag, n, k, mask, status;
    bool corrected;
    std::array<Fp, Columns> fp;
    bool operator==(const Response&) const = default;
};

struct Read {
    unsigned index, beat;
    bool error, corrected, issued = false, acknowledged = false;
};
struct Physical {
    unsigned op, bank, row, col, token;
    Code data;
    bool operator==(const Physical&) const = default;
    unsigned beat(unsigned channel) const { return ((row * 8 + bank) * 64 + col) * Lanes + channel; }
};
struct Pending {
    unsigned beat, token;
    uint64_t due;
    bool read_client, write, error;
    Code data;
    bool operator==(const Pending&) const = default;
};

struct Active {
    const Case* spec = nullptr;
    unsigned requested = 0, retired = 0, remaining = 0, selected = 0;
    bool reader_taken = false, pushed = false, popped = false;
    std::optional<bool> slot;
    std::array<Fp, Columns> results{};
};

struct Serial {
    unsigned column = 0, issued = 0, returned = 0;
    Fp running{};
    bool owing = false;
};

constexpr std::array ResultNames{
    "frame_bytes",
    "publications",
    "publication_holds",
    "publisher_guard",
    "publisher_phy_returns",
    "publisher_phy0",
    "publisher_phy1",
    "outer_jobs",
    "full_jobs",
    "onehot_jobs",
    "sparse_jobs",
    "phy_error_jobs",
    "bad_mask_jobs",
    "full_reader_reads",
    "onehot_reader_reads",
    "sparse_reader_reads",
    "error_reader_reads",
    "bad_mask_reads",
    "p5_reader_reads",
    "p5_reader_returns",
    "p5_phy0",
    "p5_phy1",
    "p5_writes",
    "corrected_vectors",
    "matched_onehot_results",
    "prefetch_push",
    "prefetch_pop",
    "prefetch_highwater",
    "serial_issues",
    "serial_returns",
    "full_fedp_returns",
    "onehot_fedp_returns",
    "sparse_fedp_returns",
    "error_fedp_returns",
    "fedp_issues",
    "fedp_returns",
    "exact_fp32",
    "raw_lanes",
    "result_holds",
    "queued_holds",
    "release_holds",
    "releases",
};
constexpr std::array<unsigned, ResultNames.size()> Required{
    1359, // frame_bytes
    1, // publications
    8, // publication_holds
    445, // publisher_guard
    700, // publisher_phy_returns
    356, // publisher_phy0
    344, // publisher_phy1
    12, // outer_jobs
    1, // full_jobs
    8, // onehot_jobs
    1, // sparse_jobs
    1, // phy_error_jobs
    1, // bad_mask_jobs
    9, // full_reader_reads
    72, // onehot_reader_reads
    9, // sparse_reader_reads
    9, // error_reader_reads
    0, // bad_mask_reads
    99, // p5_reader_reads
    99, // p5_reader_returns
    55, // p5_phy0
    44, // p5_phy1
    0, // p5_writes
    1, // corrected_vectors
    8, // matched_onehot_results
    10, // prefetch_push
    10, // prefetch_pop
    1, // prefetch_highwater
    20, // serial_issues
    20, // serial_returns
    32, // full_fedp_returns
    32, // onehot_fedp_returns
    16, // sparse_fedp_returns
    0, // error_fedp_returns
    80, // fedp_issues
    80, // fedp_returns
    80, // exact_fp32
    1280, // raw_lanes
    96, // result_holds
    96, // queued_holds
    8, // release_holds
    1, // releases
};

class Bench {
public:
    Bench(const Fixture& fixture, const Oracle& oracle) : f(fixture), golden(oracle) {
        for (unsigned beat = 0; beat < Beats; ++beat)
            for (unsigned b = 0; b < BeatBytes; ++b)
                image[beat][b] = uint8_t((113u * (beat + b) + 89u) ^ (17u * beat));
        overlay(image, Source, f.frame);
        for (unsigned beat = 0; beat < Beats; ++beat) memory[beat] = encoded(image[beat]);

        dut.clk = 0;
        dut.reset = 1;
        dut.pub_cmd_valid = 0;
        dut.pub_forward = 0;
        dut.release_valid = 0;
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
        require(!dut.lease_valid && dut.pub_cmd_ready && !dut.cmd_ready && !dut.rsp_valid,
                "unexpected reader/masked owner after reset");
    }

    void run() {
        offer(Cases.front());
        real_publication();
        for (unsigned i = 0; i < Cases.size(); ++i)
            execute(Cases[i], i + 1 < Cases.size() ? Cases[i + 1] : QueuedAfterRelease);

        require(dut.release_valid && dut.release_ready && dut.release_fire && dut.lease_valid
                && dut.cmd_valid && !dut.cmd_ready && !active && !serial && !read && !dut.rsp_valid,
                "true idle lease release lost priority to queued caller");
        step();
        dut.release_valid = 0;
        dut.eval();
        for (unsigned i = 0; i < Hold; ++i) {
            require(!dut.lease_valid && !dut.cmd_ready && !dut.release_ready && !dut.rsp_valid,
                    "released lease accepted stale work or generated unowned result");
            step();
        }
        verify_memory();
        require(!active && !serial && !read && !pending[0] && !pending[1] && !held
                && have_full && compared_mask == 0xff, "comparison was incomplete or live child debt survived");
        const auto counts = results();
        for (unsigned i = 0; i < counts.size(); ++i)
            require(counts[i] == Required[i], ResultNames[i]);
        dut.final();
    }

    void report() const {
        std::cout << "PASS de_fp4_b_masked_tile_execute checks=" << checks << " cycles=" << cycles;
        const auto counts = results();
        for (unsigned i = 0; i < counts.size(); ++i) std::cout << ' ' << ResultNames[i] << '=' << counts[i];
        std::cout << '\n';
    }

private:
    Vtb_de_fp4_b_masked_tile_execute_top dut;
    const Fixture& f;
    const Oracle& golden;
    Image image{};
    std::array<Code, Beats> memory{};
    std::array<std::array<std::optional<unsigned>, 8>, Lanes> rows{};
    std::array<std::optional<Pending>, Lanes> pending{};
    std::array<std::optional<Physical>, Lanes> stalled_phy{};
    std::array<unsigned, ReadPort> pub_accepts{}, pub_retires{};
    std::array<unsigned, Lanes> pub_reads{}, pub_writes{}, p5_phy{};
    std::array<unsigned, Phases> jobs_by_phase{}, reads_by_phase{}, fedp_by_phase{};

    const Case* offered = nullptr;
    std::optional<Active> active;
    std::optional<Serial> serial;
    std::optional<Read> read;
    std::optional<Response> held;
    std::array<Fp, Columns> full_vector{};
    Oracle full_groups{};
    unsigned compared_mask = 0;
    bool have_full = false, publisher_running = false, release_allowed = false;

    uint64_t checks = 0, cycles = 0;
    unsigned publications = 0, publication_holds = 0, publisher_phy_returns = 0, outer_jobs = 0;
    unsigned p5_reader_reads = 0, p5_reader_returns = 0, p5_writes = 0, corrected_vectors = 0, matched_onehot_results = 0;
    unsigned prefetch_push = 0, prefetch_pop = 0, prefetch_highwater = 0;
    unsigned serial_issues = 0, serial_returns = 0, fedp_issues = 0, fedp_returns = 0, exact_fp32 = 0, raw_lanes = 0;
    unsigned result_holds = 0, queued_holds = 0, release_holds = 0, releases = 0;

    std::array<unsigned, ResultNames.size()> results() const {
        return {{
            unsigned(f.frame.size()),
            publications,
            publication_holds,
            std::accumulate(pub_retires.begin(), pub_retires.end(), 0u),
            publisher_phy_returns,
            pub_reads[0] + pub_writes[0],
            pub_reads[1] + pub_writes[1],
            outer_jobs,
            jobs_by_phase[Full],
            jobs_by_phase[OneHot],
            jobs_by_phase[Sparse],
            jobs_by_phase[Media],
            jobs_by_phase[Empty],
            reads_by_phase[Full],
            reads_by_phase[OneHot],
            reads_by_phase[Sparse],
            reads_by_phase[Media],
            reads_by_phase[Empty],
            p5_reader_reads,
            p5_reader_returns,
            p5_phy[0],
            p5_phy[1],
            p5_writes,
            corrected_vectors,
            matched_onehot_results,
            prefetch_push,
            prefetch_pop,
            prefetch_highwater,
            serial_issues,
            serial_returns,
            fedp_by_phase[Full],
            fedp_by_phase[OneHot],
            fedp_by_phase[Sparse],
            fedp_by_phase[Media],
            fedp_issues,
            fedp_returns,
            exact_fp32,
            raw_lanes,
            result_holds,
            queued_holds,
            release_holds,
            releases,
        }};
    }

    void require(bool ok, const char* why) {
        if (!ok) throw std::runtime_error(std::string(why) + " cycle=" + std::to_string(cycles));
        ++checks;
    }

    template <class Predicate>
    void wait(Predicate ready, const char* why) {
        while (!ready() && cycles < CycleLimit) step();
        require(ready(), why);
    }

    void edge() {
        dut.clk = 1;
        dut.eval();
        dut.clk = 0;
        dut.eval();
        ++cycles;
    }

    void verify_memory() {
        for (unsigned beat = 0; beat < Beats; ++beat)
            require(memory[beat] == encoded(image[beat]), "source, published planes, or neighboring bytes changed");
    }

    static Block input_a(const Case& c) {
        if (c.success()) return a_fixture();
        Block b{};
        b.fill(uint8_t(c.tag ^ 0xf0u));
        return b;
    }

    static uint8_t input_scale(const Case& c) { return c.success() ? AScale : 0x23u; }
    static uint32_t input_c(const Case& c, unsigned col) {
        return c.success() ? Seeds.at(col) : (0x7fc01000u + c.tag + col);
    }

    void observe_command() {
        const bool command = dut.cmd_valid && dut.cmd_ready;
        const bool reader_cmd = dut.rd_tile_valid && dut.rd_tile_ready;
        require(reader_cmd == (command && dut.cmd_col_mask != 0),
                "real reader must accept the nonzero masked command atomically, and skip zero masks");
        if (active)
            require(dut.lease_valid && !dut.cmd_ready && !dut.release_ready && !dut.release_fire && !dut.rd_tile_valid,
                    "command or release escaped while masked execution still owned the lease");
        if (publisher_running)
            require(!dut.lease_valid && !dut.cmd_ready && !dut.rd_tile_valid,
                    "real reader could be asked before matched publisher descriptor capture");
        if (!command) return;
        require(!active && !read && !serial && !held && !release_allowed && offered
                && dut.lease_valid && dut.lease_status == 0 && !dut.rsp_valid,
                "unowned masked command");
        require(dut.cmd_tile_tag == offered->tag && dut.cmd_col_mask == offered->mask
                && dut.cmd_tile_n == NT && dut.cmd_k_block == KBlock
                && unpack<Chunk>(dut.cmd_a_packed) == input_a(*offered) && dut.cmd_scale_a == input_scale(*offered),
                "bench command did not use the tagged AF4S fixture");
        for (unsigned col = 0; col < Columns; ++col)
            require(dut.cmd_c_fp32[col] == input_c(*offered, col), "bench seeded the wrong C column");
        if (reader_cmd)
            require(dut.rd_tile_tag == offered->tag && dut.rd_tile_n == NT && dut.rd_tile_k_block == KBlock,
                    "mask changed real reader coordinates");
        active.emplace();
        active->spec = offered;
        active->remaining = offered->success() ? offered->mask : 0;
        ++outer_jobs;
    }

    void observe_reader() {
        const bool reader_rsp = dut.rd_rsp_valid && dut.rd_rsp_ready;
        require(bool(dut.pf_push) == (reader_rsp && active && active->spec->success()),
                "prefetch push did not exactly equal a clean matching B tile handshake");
        if (!reader_rsp) return;
        require(active && active->spec->reads() && !active->reader_taken && !read
                && active->requested == Columns + 1 && active->retired == Columns + 1,
                "B reader retired before the true full tile read set");
        const auto& c = *active->spec;
        require(dut.rd_rsp_job_tag == JobTag && dut.rd_rsp_tile_tag == c.tag && dut.rd_rsp_tile_n == NT
                && dut.rd_rsp_k_block == KBlock && dut.rd_rsp_status == c.status
                && bool(dut.rd_rsp_corrected) == c.corrected(),
                "real reader tag, coordinates, status or correction incorrect");
        const TileB want_b = c.success() ? f.b : TileB{};
        const uint64_t want_scales = c.success() ? f.scales : 0;
        require(unpack<Columns * Chunk>(dut.rd_rsp_b_tile) == want_b && dut.rd_rsp_scale_b == want_scales,
                "actual reader returned altered B codes/scales or data on error");
        active->pushed = dut.pf_push;
        active->reader_taken = true;
        prefetch_push += dut.pf_push;
    }

    void observe_prefetch() {
        const bool head = active && active->pushed && !active->popped && !dut.pf_push;
        require(bool(dut.pf_head_valid) == head && dut.pf_occupancy == unsigned(head),
                "sole prefetch head appeared early or vanished before the final selected issue");
        prefetch_highwater = std::max(prefetch_highwater, unsigned(dut.pf_occupancy));
        if (!head) return;
        if (active->slot)
            require(bool(dut.pf_head_slot) == *active->slot, "prefetch changed slots under the current column walk");
        else
            active->slot = bool(dut.pf_head_slot);
        require(unpack<Chunk>(dut.pf_head_a) == a_fixture() && dut.pf_head_scale_a == AScale
                && unpack<Columns * Chunk>(dut.pf_head_b) == f.b && dut.pf_head_scale_b == f.scales,
                "borrowed prefetch head codes/scales changed before its last consumer");
    }

    void observe_serial_issue() {
        if (!dut.serial_issue) {
            require(!dut.pf_pop, "prefetch popped with no actual serial input acceptance");
            return;
        }
        require(active && active->spec->success() && active->reader_taken && active->remaining && active->pushed
                && !active->popped && !serial && dut.pf_head_valid && !dut.serial_result && !dut.rsp_valid,
                "serial issue borrowed unowned data, a completed K, or the previous child return");
        const auto col = unsigned(std::countr_zero(active->remaining));
        const bool last = (active->remaining & (active->remaining - 1u)) == 0;
        require(dut.serial_in_job == JobTag && dut.serial_in_tile == active->spec->tag && dut.serial_in_n == NT
                && dut.serial_in_k == KBlock && dut.serial_in_col == col
                && dut.serial_in_c == Seeds.at(col) && bool(dut.pf_pop) == last,
                "wrong walk order, C/identity, or prefetch pop not paired with the last selected input");
        serial.emplace();
        serial->column = col;
        serial->running.d = dut.serial_in_c;
        active->popped = last;
        ++serial_issues;
        prefetch_pop += dut.pf_pop;
    }

    void observe_fedp() {
        require(dut.group_issue == dut.fedp_issue && !(dut.fedp_issue && dut.fedp_return),
                "non-atomic group issue or same-edge borrowed FEDP result");
        if (dut.fedp_issue) {
            require(active && serial && active->spec->success() && !dut.serial_issue && !serial->owing
                    && serial->issued == serial->returned && serial->issued < Groups && dut.fedp_controls_ok,
                    "FEDP issued without its own serial column or preceding real return");
            const unsigned col = serial->column, g = serial->issued;
            const auto a = operand(f, col, g);
            const uint32_t expected_c = g ? Literal[col][g - 1].d : Seeds[col];
            require(dut.issue_group == g && dut.issue_last == (g + 1 == Groups) && dut.issue_c == expected_c
                    && dut.issue_c == serial->running.d && dut.issue_a == a.wide_a && dut.issue_b == a.wide_b
                    && dut.issue_scale_a == a.sa && dut.issue_scale_b == a.sb,
                    "wrong actual A/B raw nibbles, raw scales, group or accepted C feedback");
            serial->owing = true;
            ++serial->issued;
            ++fedp_issues;
            raw_lanes += 16;
        }
        if (!dut.fedp_return) return;
        require(active && serial && serial->owing && serial->returned < Groups
                && !dut.serial_out_valid && !dut.rsp_valid, "duplicate/unowned or prematurely published FEDP result");
        const Fp got{dut.returned_d, dut.returned_flags};
        const unsigned col = serial->column, group = serial->returned;
        require(got == Literal[col][group] && got == golden[col][group],
                "actual FEDP did not match literal and ExactWideAcc for the same column");
        if (active->spec->phase == Full) {
            full_groups[col][group] = got;
        } else if (active->spec->phase == OneHot) {
            require(have_full && got == full_groups[col][group],
                    "actual one-hot FEDP group data/flags differ from corresponding full-mask result");
        }
        serial->running.d = got.d;
        serial->running.flags |= got.flags;
        serial->owing = false;
        ++serial->returned;
        ++fedp_returns;
        ++exact_fp32;
        ++fedp_by_phase[active->spec->phase];
    }

    void observe_serial_return() {
        if (!dut.serial_out_valid) return;
        require(active && serial && !serial->owing && serial->issued == Groups && serial->returned == Groups
                && !dut.serial_issue && !dut.rsp_valid,
                "serial result borrowed a new issue, lacked four true FEDP returns or appeared with outer result");
        const unsigned col = serial->column;
        const Fp got{dut.serial_d, dut.serial_flags};
        require(dut.serial_out_job == JobTag && dut.serial_out_tile == active->spec->tag && dut.serial_out_n == NT
                && dut.serial_out_k == KBlock && dut.serial_out_col == col
                && got == serial->running && got == expected_final(col),
                "real serial terminal lost selected owner/column, exact D, or its independent sticky flags");
        if (!dut.serial_result) return;
        require(bit(active->remaining, col), "duplicate selected serial terminal");
        active->remaining &= ~(1u << col);
        active->results[col] = got;
        ++active->selected;
        ++serial_returns;
        serial.reset();
    }

    Response response() const {
        Response out{dut.rsp_job_tag, dut.rsp_tile_tag, dut.rsp_tile_n, dut.rsp_k_block, dut.rsp_col_mask,
                     dut.rsp_status, bool(dut.rsp_reader_corrected), {}};
        for (unsigned i = 0; i < Columns; ++i)
            out.fp[i] = {dut.rsp_d_fp32[i], unsigned((dut.rsp_flags >> (5u * i)) & 31u)};
        return out;
    }

    void observe_result() {
        const auto got = response();
        if (held) require(dut.rsp_valid && got == *held, "outer vector changed while held");
        if (!dut.rsp_valid) {
            require(got == Response{}, "outer port leaked partial data or flags when invalid");
            return;
        }
        require(active && !read && !serial && !dut.serial_out_valid && !dut.serial_issue && !dut.fedp_return
                && !dut.pf_head_valid && !dut.cmd_ready && !dut.release_fire && !dut.release_ready,
                "vector published with genuine B/prefetch/FEDP debt, or same-edge ownership refill");
        const auto& c = *active->spec;
        require(active->requested == c.reads() && active->retired == c.reads()
                && active->reader_taken == (c.reads() != 0)
                && active->pushed == c.success() && active->popped == c.success()
                && !active->remaining && active->selected == c.serial_count(),
                "whole-vector result was early, or represented incorrect masked work");
        require(got.job == JobTag && got.tag == c.tag && got.n == NT && got.k == KBlock && got.mask == c.mask
                && got.status == c.status && got.corrected == c.corrected(),
                "wrong vector lease/tag, requested mask, raw transport status or correction flag");
        for (unsigned col = 0; col < Columns; ++col) {
            const bool selected = c.success() && bit(c.mask, col);
            require(got.fp[col] == active->results[col] && got.fp[col] == (selected ? expected_final(col) : Fp{}),
                    "not exact independent selected vector, or failure/unselected lane not zero");
        }

        if (!dut.rsp_ready) {
            held = got;
            return;
        }
        if (c.phase == Full) {
            require(!have_full, "repeated full-mask reference");
            full_vector = got.fp;
            have_full = true;
        } else if (c.phase == OneHot) {
            const unsigned col = std::countr_zero(c.mask);
            require(have_full && !bit(compared_mask, col) && got.fp[col] == full_vector[col],
                    "one-hot did not produce the same actual D/flags as the full-mask column");
            compared_mask |= 1u << col;
            ++matched_onehot_results;
        } else if (c.phase == Sparse) {
            require(have_full && compared_mask == 0xff, "sparse recovery before full exact one-hot comparison");
        }
        ++jobs_by_phase[c.phase];
        corrected_vectors += got.corrected;
        held.reset();
        active.reset();
    }

    void observe_guard() {
        for (unsigned i = 0; i < ReadPort; ++i) {
            if (bit(dut.guard_accept | dut.guard_retire, i)) require(publisher_running, "late publisher traffic");
            pub_accepts[i] += bit(dut.guard_accept, i);
            pub_retires[i] += bit(dut.guard_retire, i);
        }
        require(!(dut.guard_errors & 31u), "publisher received unexpected guard fault");
        if (bit(dut.guard_retire, ReadPort)) {
            require(active && read && read->acknowledged && dut.read_rsp_op == 0 && dut.read_rsp_tag == read->index
                    && bit(dut.guard_errors, ReadPort) == read->error && dut.read_rsp_corrected == read->corrected,
                    "p5 retirement not tied to matching acknowledged physical command");
            const Beat expect = read->error ? Beat{} : image.at(read->beat);
            require(unpack<BeatBytes>(dut.read_rsp_data) == expect, "actual guard error/corrected data mismatch");
            ++p5_reader_returns;
            ++active->retired;
            read.reset();
        }
        if (!bit(dut.guard_accept, ReadPort)) return;
        require(active && active->spec->reads() && !read && active->requested < ExpectedBeats.size()
                && active->requested == active->retired && dut.read_req_op == 0
                && dut.read_req_tag == active->requested && dut.read_req_strobe == 0
                && unpack<BeatBytes>(dut.read_req_data) == Beat{}, "bad or duplicate p5 tile operation");
        const unsigned index = active->requested;
        const unsigned beat = addr(index) / BeatBytes;
        require(dut.read_req_beat == beat && beat == ExpectedBeats.at(index),
                "masked column count changed B/MX beat addresses");
        read = Read{index, beat, active->spec->phase == Media && index == Columns,
                    active->spec->corrected() && index == CorrectedCol};
        ++active->requested;
        ++p5_reader_reads;
        ++reads_by_phase[active->spec->phase];
    }
    Physical physical(unsigned lane) const {
        Physical c{dut.phy_cmd_op[lane], dut.phy_cmd_bank[lane], dut.phy_cmd_row[lane],
                   dut.phy_cmd_col[lane], dut.phy_cmd_token[lane], {}};
        for (unsigned word = 0; word < c.data.size(); ++word) c.data[word] = dut.phy_cmd_wcode[lane][word];
        return c;
    }

    void phy_accept(unsigned lane, const Physical& c) {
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
        require((c.op == Rd || c.op == Wr) && row == c.row && !pending[lane], "CAS missing open PHY row or idle lane");
        const unsigned beat = c.beat(lane);
        require(beat < Beats, "native physical address out of modeled space");
        const bool write = c.op == Wr;
        const bool reader_client = !publisher_running;
        Code data = write ? c.data : memory[beat];
        bool error = false;
        if (reader_client) {
            p5_writes += write;
            require(!write && active && read && !read->issued && read->beat == beat,
                    "true PHY command has no matching p5 tile request");
            read->issued = true;
            error = read->error;
            if (read->corrected) {
                require(active->spec->phase == Sparse && read->index == CorrectedCol && beat == 51
                        && addr(read->index) % BeatBytes == 48,
                        "sparse witness did not correct the selected column7 low nibble");
                data[13] ^= uint32_t{1} << 18; // SECDED word6 pos3, changes selected raw e to f
            }
        } else {
            const bool destination = spans(beat, BBase, BBytes) || spans(beat, RawBase, RawBytes)
                                  || spans(beat, MXBase, MXBytes);
            require(destination || (!write && spans(beat, Source, FrameBytes)), "publisher physical span changed");
            if (write) ++pub_writes[lane];
            else ++pub_reads[lane];
        }
        pending[lane] = Pending{beat, c.token, cycles + 3 + lane, reader_client, write, error, data};
    }

    void acknowledge(unsigned lane) {
        require(bit(dut.phy_cpl_ready, lane) && pending[lane]
                && dut.phy_cpl_token[lane] == pending[lane]->token, "native completion did not match offered PHY lane/token");
        const auto q = *pending[lane];
        if (q.read_client) {
            require(active && read && read->issued && !read->acknowledged && read->beat == q.beat
                    && !q.write && q.error == read->error,
                    "true PHY reply does not match the current p5 read");
            read->acknowledged = true;
            ++p5_phy[lane];
        } else {
            if (q.write) memory[q.beat] = q.data;
            ++publisher_phy_returns;
        }
        pending[lane].reset();
    }

    Publication publication() const {
        return {dut.pub_tag, dut.pub_error, dut.pub_version, dut.pub_b_base, dut.pub_b_bytes,
                dut.pub_mx_base, dut.pub_mx_bytes, bool(dut.pub_publish), bool(dut.pub_corrected)};
    }

    void real_publication() {
        require(dut.pub_cmd_ready && !dut.cmd_ready && !dut.lease_valid, "publisher or reader gate not initially idle");
        dut.pub_cmd_tag = JobTag;
        dut.pub_cmd_n = N;
        dut.pub_cmd_k = K;
        dut.pub_cmd_source = Source;
        dut.pub_cmd_input_bytes = FrameBytes;
        dut.pub_cmd_b_base = BBase;
        dut.pub_cmd_b_capacity = BBytes;
        dut.pub_cmd_raw_base = RawBase;
        dut.pub_cmd_raw_capacity = RawBytes;
        dut.pub_cmd_mx_base = MXBase;
        dut.pub_cmd_mx_capacity = MXBytes;
        dut.pub_cmd_valid = 1;
        dut.eval();
        require(dut.pub_cmd_ready, "joint genuine launch did not accept");
        publisher_running = true;
        step();
        dut.pub_cmd_valid = 0;
        dut.pub_cmd_tag = 0xfd;
        dut.pub_cmd_n = 40; // equal L, different from the actual authoritative launch
        dut.pub_cmd_k = 96;
        dut.eval();
        wait([&] { return dut.pub_valid; }, "genuine publisher did not produce its descriptor");
        const Publication expected{JobTag, 0, 1, BBase, BBytes, MXBase, MXBytes, true, false};
        for (unsigned i = 0; i < Hold; ++i) {
            require(dut.pub_valid && !dut.pub_ready && !dut.lease_valid && !dut.cmd_ready
                    && publication() == expected, "reader or execution ready before real captured publication");
            step();
            ++publication_holds;
        }
        const std::array<unsigned, ReadPort> pub_total{172, 120, 120, 18, 15};
        require(!pending[0] && !pending[1] && publication() == expected && pub_accepts == pub_total && pub_retires == pub_total
                && pub_reads == std::array<unsigned, Lanes>{224, 221} && pub_writes == std::array<unsigned, Lanes>{132, 123},
                "actual publisher result not accounted for by the exact guard/PHY traffic");
        overlay(image, BBase, f.planes.weights);
        overlay(image, RawBase, f.planes.scales);
        overlay(image, MXBase, f.metadata);
        verify_memory();
        dut.pub_forward = 1;
        dut.eval();
        require(dut.pub_valid && dut.pub_ready && !dut.cmd_ready, "published descriptor did not jointly transfer");
        step();
        publisher_running = false;
        ++publications;
        dut.pub_forward = 0;
        dut.eval();
        require(dut.lease_valid && dut.lease_status == 0 && dut.cmd_ready && !dut.pub_valid,
                "real accepted published descriptor did not release the usable reader lease");
    }


    void step() {
        require(cycles < CycleLimit, "integration cycle budget exhausted");
        dut.phy_cmd_ready = 0;
        dut.phy_cpl_valid = 0;
        dut.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < Lanes; ++lane) {
            if (!pending[lane] && (cycles + lane) % 7 != 3) dut.phy_cmd_ready |= uint8_t(1u << lane);
            if (!pending[lane] || pending[lane]->due > cycles) continue;
            const auto& q = *pending[lane];
            dut.phy_cpl_valid |= uint8_t(1u << lane);
            if (q.error) dut.phy_cpl_error |= uint8_t(1u << lane);
            dut.phy_cpl_token[lane] = q.token;
            for (unsigned i = 0; i < q.data.size(); ++i) dut.phy_cpl_rcode[lane][i] = q.data[i];
        }
        dut.eval();
        require(!dut.refresh_overdue && !dut.phy_protocol_fault && !dut.guard_protocol_fault
                && !dut.reader_fault && !dut.bridge_fault, "unexpected real modeled-path protocol fault");
        observe_command();
        observe_reader();
        observe_prefetch();
        observe_serial_issue();
        observe_fedp();
        observe_serial_return();
        observe_result();
        observe_guard();
        if (dut.release_fire) {
            require(release_allowed && !active && !serial && !read && !dut.rsp_valid && !dut.cmd_ready
                    && dut.release_valid && dut.release_ready && dut.cmd_valid && offered == &QueuedAfterRelease,
                    "lease released while a request/result remained owned");
            ++releases;
        }
        for (unsigned lane = 0; lane < Lanes; ++lane) {
            if (bit(dut.phy_cpl_valid & dut.phy_cpl_ready, lane)) acknowledge(lane);
            if (stalled_phy[lane])
                require(bit(dut.phy_cmd_valid, lane) && physical(lane) == *stalled_phy[lane],
                        "native PHY command changed while stalled");
            if (!bit(dut.phy_cmd_valid, lane)) continue;
            const auto p = physical(lane);
            if (bit(dut.phy_cmd_ready, lane)) {
                stalled_phy[lane].reset();
                phy_accept(lane, p);
            } else {
                stalled_phy[lane] = p;
            }
        }
        edge();
    }

    void offer(const Case& c) {
        offered = &c;
        dut.cmd_valid = 1;
        dut.cmd_tile_tag = c.tag;
        dut.cmd_tile_n = NT;
        dut.cmd_k_block = KBlock;
        dut.cmd_col_mask = c.mask;
        dut.cmd_scale_a = input_scale(c);
        const auto a = input_a(c);
        for (unsigned w = 0; w < a.size() / 4; ++w) {
            uint32_t word = 0;
            for (unsigned i = 0; i < 4; ++i) word |= uint32_t(a[w * 4 + i]) << (8 * i);
            dut.cmd_a_packed[w] = word;
        }
        for (unsigned col = 0; col < Columns; ++col) dut.cmd_c_fp32[col] = input_c(c, col);
        dut.eval();
    }

    void execute(const Case& c, const Case& next) {
        require(dut.lease_valid && dut.lease_status == 0 && dut.cmd_valid && dut.cmd_ready
                && offered == &c && !active && !serial && !read && !dut.rsp_valid,
                "accepted caller did not arise from the intended real acquired lease");
        step();

        // A distinct legal offer remains stable while the earlier owner
        // walks columns and throughout every held whole-vector response.
        if (c.phase == Sparse) dut.release_valid = 1;
        offer(next);
        wait([&] { return dut.rsp_valid; }, "no terminal after genuine selected child work");
        const auto r = response();
        for (unsigned i = 0; i < Hold; ++i) {
            require(dut.rsp_valid && !dut.rsp_ready && response() == r
                    && !dut.cmd_ready && !dut.rd_tile_valid && !dut.release_ready && !dut.release_fire,
                    "blocked vector admitted a new command or reader release");
            require(dut.cmd_valid && dut.cmd_tile_tag == next.tag && dut.cmd_col_mask == next.mask
                    && dut.cmd_scale_a == input_scale(next) && unpack<Chunk>(dut.cmd_a_packed) == input_a(next),
                    "the pending next command was lost while terminal vector held");
            for (unsigned col = 0; col < Columns; ++col)
                require(dut.cmd_c_fp32[col] == input_c(next, col), "held next C seed changed");
            if (c.phase == Sparse) {
                require(dut.release_valid, "test dropped its real lease release offer");
                ++release_holds;
            }
            step();
            ++result_holds;
            ++queued_holds;
        }

        dut.rsp_ready = 1;
        dut.eval();
        require(dut.rsp_valid && response() == r && !dut.cmd_ready && !dut.rd_tile_valid && !dut.release_fire,
                "taking current vector accepted next owner or release on the same edge");
        step();
        dut.rsp_ready = 0;
        release_allowed = c.phase == Sparse;
        dut.eval();
        require(!active && !serial && !read && !held && !dut.rsp_valid && bool(dut.cmd_ready) == !release_allowed,
                "vector did not retire once or idle release failed to win");
    }
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        const auto f = make_fixture();
        const auto ref = exact_golden(f);
        Bench test(f, ref);
        test.run();
        test.report();
    } catch (const std::exception& error) {
        std::cerr << "FAIL de_fp4_b_masked_tile_execute " << error.what() << '\n';
        return 1;
    }
    return 0;
}

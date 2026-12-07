// SPDX-License-Identifier: Apache-2.0
#include "Vtb_de_fp4_b_guarded_result_store_top.h"
#include "af4s.hpp"
#include "tcu_layout/mxfp4_b_layout.hpp"
#include "tcu_v2_golden_ref.h"

#include <algorithm>
#include <array>
#include <bit>
#include <cmath>
#include <cstdint>
#include <iostream>
#include <numeric>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace {
using namespace aigpu::quant::af4s;
constexpr unsigned N = 24, K = 160, KB = K / 32, Blocks = N * KB;
constexpr unsigned Columns = 8, Groups = 4, Lanes = 2, BeatBytes = 64, Beats = 96, Chunk = 16, Meta = 32;
constexpr unsigned Source = 0x003e, BBase = 0x0810, RawBase = 0x12c9, MXBase = 0x1400, ABase = 0x1600;
constexpr unsigned ARecord = 32, ABytes = KB * ARecord;
constexpr unsigned FrameBytes = 1356, BBytes = 16 * Blocks, RawBytes = Blocks, MXBytes = 4 * Blocks;
constexpr unsigned JobTag = 0x62, ReadPort = 5, APort = 6, StorePort = 7, Hold = 8, AckHold = 4;
constexpr unsigned DstWindow = 0x1700, DstBytes = 0xc0, DstEnd = DstWindow + DstBytes;
constexpr uint64_t WriteMask = 0x000000000f00f00fULL;
constexpr uint64_t CycleLimit = 60000;
constexpr unsigned NT = 1, First = 1, Count = 3, VecMask = 0x49;
constexpr std::array<unsigned, 3> Chosen{0,3,6};
enum Status : unsigned { Ok = 0, ASourceError = 9 };
enum StoreStatus : unsigned { Stored = 0, UpstreamError = 1, BadDest = 2, MediaError = 3 };
enum AStatus : unsigned { AOk = 0, AReadError = 4 };
enum Scenario : unsigned { VectorFail, Outside, OldReadFail, WriteAckFail, Success, Scenarios };
enum PhyOp : unsigned { Act, Pre, Rd, Wr, Ref };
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

using DVector = std::array<Fp, Columns>;
constexpr std::array<uint32_t, Columns> Seeds{
    0x3f000000, 0x42000000, 0xc2800000, 0x4b800002, 0x7f800001, 0x7fc00001, 0x7f800001, 0x3e800000,
};

constexpr unsigned hex_digit(char x) {
    return x <= '9' ? unsigned(x - '0') : unsigned(x - 'a' + 10);
}

constexpr Block from_hex(std::string_view s) {
    Block b{};
    for (unsigned i = 0; i < b.size(); ++i)
        b[i] = uint8_t(16 * hex_digit(s[2 * i]) + hex_digit(s[2 * i + 1]));
    return b;
}

struct AVector {
    Block bytes;
    uint8_t scale;
};

struct BVector {
    Block bytes;
    uint8_t scale;
    std::array<Fp, Groups> fp;
};

constexpr std::array<AVector, Count> AVectors{{
    {from_hex("02000000200000000002000002000000"), 0x7e},
    {from_hex("00a00000000000000000000000000000"), 0x81},
    {from_hex("02000000400000000005000000c00000"), 0x7f},
}};

// Indexed by local columns 0/3/6, then consecutive K=1/2/3.
// Raw NV occurs only at the first column6 group. Across K the held vector
// preserves NV for column6 and NX for column3, without mixing columns.
constexpr std::array<std::array<BVector, Count>, Chosen.size()> BVectors{{
    {{
        {from_hex("0200000040000000000a000001000000"), 0x80,
         {{{0x3fc00000,0}, {0x40600000,0}, {0x40200000,0}, {0x40400000,0}}}},
        {from_hex("00200000000000000000000000000000"), 0x7e,
         {{{0x3f800000,0}, {0x3f800000,0}, {0x3f800000,0}, {0x3f800000,0}}}},
        {from_hex("0200000040000000000a000000100000"), 0x7f,
         {{{0x40000000,0}, {0x40c00000,0}, {0x40400000,0}, {0x40000000,0}}}},
    }},
    {{
        {from_hex("02000000200000000002000002000000"), 0x80,
         {{{0x4b800002,1}, {0x4b800002,1}, {0x4b800002,1}, {0x4b800002,1}}}},
        {from_hex("00200000000000000000000000000000"), 0x95,
         {{{0x40800000,0}, {0x40800000,0}, {0x40800000,0}, {0x40800000,0}}}},
        {from_hex("04000000b00000000002000000600000"), 0x80,
         {{{0x41000000,0}, {0x40000000,0}, {0x41000000,0}, {0xc1000000,0}}}},
    }},
    {{
        {from_hex("04000000200000000005000007000000"), 0x7f,
         {{{0x7fc00000,16}, {0x7fc00000,0}, {0x7fc00000,0}, {0x7fc00000,0}}}},
        {from_hex("00200000000000000000000000000000"), 0x7f,
         {{{0x7fc00000,0}, {0x7fc00000,0}, {0x7fc00000,0}, {0x7fc00000,0}}}},
        {from_hex("04000000200000000005000007000000"), 0x7f,
         {{{0x7fc00000,0}, {0x7fc00000,0}, {0x7fc00000,0}, {0x7fc00000,0}}}},
    }},
}};

constexpr unsigned block(unsigned k, unsigned col) { return (NT * Columns + col) * KB + k; }
constexpr unsigned byte_address(unsigned k, unsigned ordinal) {
    return ordinal == Columns ? MXBase + (NT * KB + k) * Meta : BBase + block(k, ordinal) * Chunk;
}
constexpr unsigned a_addr(unsigned k) { return ABase + k * ARecord; }
constexpr std::array<unsigned, Count> AAddresses{0x1620, 0x1640, 0x1660};
static_assert(ABase >= MXBase + MXBytes && ABase + ABytes <= Beats * BeatBytes);
static_assert(a_addr(1) == AAddresses[0] && a_addr(2) == AAddresses[1] && a_addr(3) == AAddresses[2]);

constexpr std::array<std::array<unsigned, Columns + 1>, Count> LiteralBeats{{
    {{42, 43, 45, 46, 47, 48, 50, 51, 83}},
    {{42, 44, 45, 46, 47, 49, 50, 51, 83}},
    {{43, 44, 45, 46, 48, 49, 50, 51, 84}},
}};

const BVector& bytes_known(unsigned col, unsigned k) {
    const auto at = std::find(Chosen.begin(), Chosen.end(), col);
    if (at == Chosen.end()) throw std::runtime_error("unselected column does not have an arithmetic witness");
    return BVectors.at(at - Chosen.begin()).at(k - First);
}

uint32_t k_seed(unsigned col, unsigned k) {
    return k == First ? Seeds.at(col) : bytes_known(col, k - 1).fp.back().d;
}

Fp k_reply(unsigned col, unsigned k) {
    const auto& lit = bytes_known(col, k).fp;
    Fp out = lit.back();
    for (auto group : lit) out.flags |= group.flags;
    return out;
}

Fp sequence_reply(unsigned col) {
    Fp out = k_reply(col, First + Count - 1);
    for (unsigned k = First; k < First + Count; ++k) out.flags |= k_reply(col, k).flags;
    return out;
}

struct Fixture {
    Planes planes;
    Bytes frame, metadata, a_records;

    TileB tile(unsigned k) const {
        TileB out{};
        for (unsigned i = 0; i < Columns; ++i)
            std::copy_n(planes.weights.begin() + Chunk * block(k, i), Chunk, out.begin() + Chunk * i);
        return out;
    }
    uint64_t scales(unsigned k) const {
        uint64_t value = 0;
        for (unsigned i = 0; i < Columns; ++i) value |= uint64_t(planes.scales.at(block(k, i))) << (8 * i);
        return value;
    }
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
    for (unsigned col : Chosen)
        for (unsigned k = First; k < First + Count; ++k) {
            const auto& b = bytes_known(col, k);
            std::copy(b.bytes.begin(), b.bytes.end(), f.planes.weights.begin() + Chunk * block(k, col));
            f.planes.scales[block(k, col)] = b.scale;
        }
    f.frame = encode(f.planes).bytes;
    f.metadata = Bytes(MXBytes, 0);
    for (unsigned column = 0; column < N; ++column)
        for (unsigned k = 0; k < KB; ++k)
            f.metadata[(column / Columns * KB + k) * Meta + column % Columns] = f.planes.scales[column * KB + k];
    const auto host = tcu_layout::metadata_to_le_bytes(tcu_layout::pack_mxfp4_b_metadata(f.planes, {N, K}));
    if (f.frame.size() != FrameBytes || host != f.metadata)
        throw std::runtime_error("actual AF4S producer frame or independent MX layout changed");

    f.a_records.resize(ABytes, 0);
    for (unsigned k = 0; k < KB; ++k) {
        for (unsigned j = 0; j < Chunk; ++j)
            f.a_records[k * ARecord + j] = uint8_t(0xd3u ^ (11u * k + j));
        f.a_records[k * ARecord + Chunk] = uint8_t(0x71u + k);
    }
    for (unsigned k = First; k < First + Count; ++k) {
        const auto& a = AVectors.at(k - First);
        auto start = f.a_records.begin() + k * ARecord;
        std::copy(a.bytes.begin(), a.bytes.end(), start);
        start[Chunk] = a.scale;
    }
    return f;
}

struct Operand {
    std::vector<uint8_t> a, b;
    uint64_t wide_a = 0, wide_b = 0;
    uint8_t sa, sb;
};

Operand operand(const Fixture& f, unsigned col, unsigned k, unsigned group) {
    const auto& a = AVectors.at(k - First);
    const unsigned i = block(k, col);
    Operand out{{}, {}, 0, 0, a.scale, f.planes.scales.at(i)};
    for (unsigned lane = 0; lane < 8; ++lane) {
        const unsigned j = group * 8 + lane;
        const unsigned shift = (j & 1) * 4;
        const uint8_t av = uint8_t(a.bytes.at(j / 2) >> shift) & 15u;
        const uint8_t bv = uint8_t(f.planes.weights.at(Chunk * i + j / 2) >> shift) & 15u;
        out.a.push_back(av);
        out.b.push_back(bv);
        out.wide_a |= uint64_t(av) << (lane * 8);
        out.wide_b |= uint64_t(bv) << (lane * 8);
    }
    return out;
}

using Oracle = std::array<std::array<std::array<Fp, Groups>, Count>, Columns>;
Oracle exact_golden(const Fixture& f) {
    using namespace tcu_v2_ref;
    Oracle ref{};
    for (unsigned col : Chosen) {
        uint32_t c = Seeds[col];
        for (unsigned k = First; k < First + Count; ++k)
            for (unsigned g = 0; g < Groups; ++g) {
                const auto op = operand(f, col, k, g);
                const auto result = ref_fp4_fp6_fedp(FMT_MXFP4_E2M1, FMT_MXFP4_E2M1, SCALE_UE8M0, RM_RNE,
                                                     op.a, op.b, op.sa, op.sb, c, true);
                ref[col][k - First][g] = {result.d_bits, result.flags.pack()};
                const auto want = bytes_known(col, k).fp[g];
                if (ref[col][k - First][g] != want)
                    throw std::runtime_error("literal sequence disagrees with independent ExactWideAcc");
                c = want.d;
            }
    }
    if (sequence_reply(0) != Fp{0x40000000,0} || sequence_reply(3) != Fp{0xc1000000,1}
            || sequence_reply(6) != Fp{0x7fc00000,16})
        throw std::runtime_error("selected vector final literal changed");
    return ref;
}


struct Case {
    unsigned tag, dst, vector_status, failed, completed, a_requests, children;
    StoreStatus receipt;
    Scenario which;
    bool store_access() const { return receipt == Stored || receipt == MediaError; }
};

constexpr std::array<Case, 5> Cases{{
    {0x21, 0x1700, ASourceError, First + 1, 1, 2, 1, UpstreamError, VectorFail},
    {0x38, 0x17c0, Ok,           0,         3, 3, 3, BadDest, Outside},
    {0x4b, 0x1780, Ok,           0,         3, 3, 3, MediaError, OldReadFail},
    {0x58, 0x1740, Ok,           0,         3, 3, 3, MediaError, WriteAckFail},
    {0x67, 0x1700, Ok,           0,         3, 3, 3, Stored, Success},
}};
constexpr Case QueuedAfterRelease{0xd1, DstWindow, Ok, 0, 3, 3, 3, Stored, Success};
static_assert(DstEnd == 0x17c0 && DstEnd / BeatBytes < Beats && DstWindow >= ABase + ABytes);

struct Publication {
    unsigned tag, error, version, b, b_bytes, mx, mx_bytes;
    bool publish, corrected;
    bool operator==(const Publication&) const = default;
};

struct VectorResponse {
    unsigned job, tag, n, mask, first, count, failed, done, status, a_status;
    bool a_corrected, b_corrected;
    DVector fp;
    bool operator==(const VectorResponse&) const = default;
};

struct Receipt {
    unsigned job, tag, n, mask, first, count, dst, status, vector_status, a_status, failed, done;
    bool a_corrected, b_corrected;
    bool operator==(const Receipt&) const = default;
};

struct AKey {
    unsigned job, tag, k;
    bool operator==(const AKey&) const = default;
};
struct ADebt {
    AKey id;
    bool guard_completed = false;
};

struct Read {
    unsigned client, ordinal, k, beat, tag;
    bool error, issued = false, acknowledged = false;
};

// Logical p7 WRITE ownership survives both the physical RMW phases and
// their modeled ACKs. No physical READ is issued as a separate p7 request.
struct StoreDebt {
    unsigned beat, tag;
    bool read_issued = false, read_acked = false, write_issued = false, write_acked = false;
    bool returned = false;
};

struct Job {
    const Case* spec = nullptr;
    unsigned demands = 0, echoes = 0, dispatched = 0, completed_children = 0, good = 0;
    bool vector_taken = false;
    DVector running{};
};

struct Subtile {
    unsigned k = 0, remaining = 0, selected = 0, requested = 0, retired = 0;
    bool reader_taken = false, pushed = false, popped = false;
    std::optional<bool> slot;
    DVector outputs{};
};

struct Serial {
    unsigned col, issued = 0, returned = 0;
    Fp running{};
    bool owing = false;
};

Beat result_overlay(Beat out = {}) {
    // Construct native little-endian bytes only from independent literals,
    // never from the vector DUT output; preserve the untouched old beat.
    constexpr std::array<uint32_t, 3> D{0x40000000, 0xc1000000, 0x7fc00000};
    for (unsigned i = 0; i < Chosen.size(); ++i)
        for (unsigned b = 0; b < 4; ++b)
            out[4 * Chosen[i] + b] = uint8_t(D[i] >> (8 * b));
    return out;
}

struct Physical {
    unsigned op, bank, row, col, token;
    Code data;
    bool operator==(const Physical&) const = default;
    unsigned beat(unsigned channel) const { return ((row * 8 + bank) * 64 + col) * Lanes + channel; }
};

struct Pending {
    unsigned beat, token, client;
    uint64_t due;
    bool write, error;
    Code data;
};




constexpr std::array Fields{
    "frame_bytes",
    "publications",
    "publication_holds",
    "publisher_guard",
    "publisher_phy_returns",
    "publisher_phy0",
    "publisher_phy1",
    "outer_runs",
    "store_ok",
    "vector_failed",
    "bad_destination",
    "old_read_failed",
    "write_ack_failed",
    "vector_results",
    "vector_holds",
    "a_requests",
    "a_results",
    "p6_reads",
    "p6_returns",
    "p6_phy0",
    "p6_phy1",
    "p6_writes",
    "p5_reads",
    "p5_returns",
    "p5_phy0",
    "p5_phy1",
    "p5_writes",
    "p7_writes",
    "p7_returns",
    "p7_errors",
    "p7_phys_reads",
    "p7_phys_writes",
    "p7_phy0",
    "p7_phy1",
    "p7_read_ack_errors",
    "p7_write_ack_errors",
    "write_ack_holds",
    "merged_attempts",
    "selected_write_bytes",
    "preserved_write_bytes",
    "masked_commands",
    "masked_results",
    "prefetch_push",
    "prefetch_pop",
    "prefetch_highwater",
    "serial_issues",
    "serial_results",
    "fedp_issues",
    "fedp_returns",
    "exact_fp32",
    "raw_lanes",
    "result_holds",
    "queued_holds",
    "release_holds",
    "releases",
};
constexpr std::array<unsigned, Fields.size()> Required{
    1356, // frame_bytes
    1, // publications
    8, // publication_holds
    444, // publisher_guard
    699, // publisher_phy_returns
    355, // publisher_phy0
    344, // publisher_phy1
    5, // outer_runs
    1, // store_ok
    1, // vector_failed
    1, // bad_destination
    1, // old_read_failed
    1, // write_ack_failed
    5, // vector_results
    8, // vector_holds
    14, // a_requests
    14, // a_results
    14, // p6_reads
    14, // p6_returns
    5, // p6_phy0
    9, // p6_phy1
    0, // p6_writes
    117, // p5_reads
    117, // p5_returns
    56, // p5_phy0
    61, // p5_phy1
    0, // p5_writes
    3, // p7_writes
    3, // p7_returns
    2, // p7_errors
    3, // p7_phys_reads
    2, // p7_phys_writes
    3, // p7_phy0
    2, // p7_phy1
    1, // p7_read_ack_errors
    1, // p7_write_ack_errors
    4, // write_ack_holds
    2, // merged_attempts
    24, // selected_write_bytes
    104, // preserved_write_bytes
    13, // masked_commands
    13, // masked_results
    13, // prefetch_push
    13, // prefetch_pop
    1, // prefetch_highwater
    39, // serial_issues
    39, // serial_results
    156, // fedp_issues
    156, // fedp_returns
    156, // exact_fp32
    2496, // raw_lanes
    40, // result_holds
    40, // queued_holds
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
        overlay(image, ABase, f.a_records);
        for (unsigned beat = 0; beat < Beats; ++beat) memory[beat] = encoded(image[beat]);

        dut.clk = 0;
        dut.reset = 1;
        dut.pub_cmd_valid = 0;
        dut.pub_forward = 0;
        dut.release_valid = 0;
        dut.reduce_valid = 0;
        dut.vec_rsp_forward = 1;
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
        require(dut.pub_cmd_ready && !dut.lease_valid && !dut.reduce_ready && !dut.rsp_valid
                && !dut.vec_rsp_valid && !dut.p7_req_valid, "unexpected result/store ownership after reset");
    }

    void run() {
        offer(Cases.front());
        real_publication();
        for (unsigned i = 0; i < Cases.size(); ++i)
            execute(Cases[i], i + 1 < Cases.size() ? Cases[i + 1] : QueuedAfterRelease);

        require(dut.release_valid && dut.release_ready && dut.release_fire && dut.lease_valid
                && dut.reduce_valid && !dut.reduce_ready && !job && !a_debt && !sub && !serial && !read && !p7,
                "true release lost idle priority to queued store");
        step();
        dut.release_valid = 0;
        dut.eval();
        for (unsigned i = 0; i < Hold; ++i) {
            require(!dut.lease_valid && !dut.reduce_ready && !dut.release_ready && !dut.rsp_valid
                    && !dut.vec_rsp_valid && !dut.p7_req_valid, "released lease reopened stale work");
            step();
        }
        verify_memory();
        require(memory.at(DstWindow / BeatBytes) == encoded(image.at(DstWindow / BeatBytes))
                && !job && !a_debt && !sub && !serial && !read && !p7 && !held && !held_vector
                && !pending[0] && !pending[1] && uncertain_write_beat == ((DstWindow + BeatBytes) / BeatBytes),
                "missing accepted store or unfinished modeled lease/guard transactions");
        // Only the ACKed-success beat is a positive persistence witness. The
        // WRITE-ACK-error beat remains explicitly outside the memory check.
        const auto c = results();
        for (unsigned i = 0; i < c.size(); ++i) require(c[i] == Required[i], Fields[i]);
        dut.final();
    }

    void report() const {
        std::cout << "PASS de_fp4_b_guarded_result_store checks=" << checks << " cycles=" << cycles;
        const auto c = results();
        for (unsigned i = 0; i < c.size(); ++i) std::cout << ' ' << Fields[i] << '=' << c[i];
        std::cout << '\n';
    }

private:
    Vtb_de_fp4_b_guarded_result_store_top dut;
    const Fixture& f;
    const Oracle& golden;
    Image image{};
    std::array<Code, Beats> memory{};
    std::array<std::array<std::optional<unsigned>, 8>, Lanes> rows{};
    std::array<std::optional<Pending>, Lanes> pending{};
    std::array<std::optional<Physical>, Lanes> stalled_phy{};
    std::array<unsigned, ReadPort> pub_accepts{}, pub_retires{};
    std::array<unsigned, Lanes> pub_reads{}, pub_writes{}, p5_phy{}, p6_phy{}, p7_phy{};
    std::array<unsigned, Scenarios> runs{};

    const Case* offered = nullptr;
    std::optional<Job> job;
    std::optional<ADebt> a_debt;
    std::optional<Subtile> sub;
    std::optional<Serial> serial;
    std::optional<Read> read;
    std::optional<StoreDebt> p7;
    std::optional<Receipt> held;
    std::optional<VectorResponse> held_vector;
    std::optional<unsigned> uncertain_write_beat;
    bool publisher_running = false, release_allowed = false;

    uint64_t cycles = 0, checks = 0;
    unsigned publications = 0, publication_holds = 0, publisher_phy_returns = 0, outer_runs = 0;
    unsigned vector_results = 0, vector_holds = 0, a_requests = 0, a_results = 0;
    unsigned p6_reads = 0, p6_returns = 0, p6_writes = 0, p5_reads = 0, p5_returns = 0, p5_writes = 0;
    unsigned p7_writes = 0, p7_returns = 0, p7_errors = 0, p7_phys_reads = 0, p7_phys_writes = 0;
    unsigned p7_read_ack_errors = 0, p7_write_ack_errors = 0, write_ack_holds = 0;
    unsigned merged_attempts = 0, selected_write_bytes = 0, preserved_write_bytes = 0;
    unsigned masked_commands = 0, masked_results = 0, prefetch_push = 0, prefetch_pop = 0, prefetch_highwater = 0;
    unsigned serial_issues = 0, serial_results = 0, fedp_issues = 0, fedp_returns = 0, exact_fp32 = 0, raw_lanes = 0;
    unsigned result_holds = 0, queued_holds = 0, release_holds = 0, releases = 0;

    std::array<unsigned, Fields.size()> results() const {
        return {{
            unsigned(f.frame.size()),
            publications,
            publication_holds,
            std::accumulate(pub_retires.begin(), pub_retires.end(), 0u),
            publisher_phy_returns,
            pub_reads[0] + pub_writes[0],
            pub_reads[1] + pub_writes[1],
            outer_runs,
            runs[Success],
            runs[VectorFail],
            runs[Outside],
            runs[OldReadFail],
            runs[WriteAckFail],
            vector_results,
            vector_holds,
            a_requests,
            a_results,
            p6_reads,
            p6_returns,
            p6_phy[0],
            p6_phy[1],
            p6_writes,
            p5_reads,
            p5_returns,
            p5_phy[0],
            p5_phy[1],
            p5_writes,
            p7_writes,
            p7_returns,
            p7_errors,
            p7_phys_reads,
            p7_phys_writes,
            p7_phy[0],
            p7_phy[1],
            p7_read_ack_errors,
            p7_write_ack_errors,
            write_ack_holds,
            merged_attempts,
            selected_write_bytes,
            preserved_write_bytes,
            masked_commands,
            masked_results,
            prefetch_push,
            prefetch_pop,
            prefetch_highwater,
            serial_issues,
            serial_results,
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
        for (unsigned beat = 0; beat < Beats; ++beat) {
            if (uncertain_write_beat && *uncertain_write_beat == beat) continue;
            require(memory[beat] == encoded(image[beat]), "published A/B, ACKed store, or canary memory changed");
        }
    }

    bool is_a_error() const {
        return job->spec->which == VectorFail && a_debt->id.k == job->spec->failed;
    }

    void observe_admission() {
        if (job) require(dut.lease_valid && !dut.reduce_ready && !dut.release_ready && !dut.release_fire,
                         "lease or new work advanced before this vector retired");
        if (publisher_running)
            require(!dut.lease_valid && !dut.reduce_ready && !dut.a_req_valid && !dut.rd_tile_valid
                    && !bit(dut.guard_accept, APort), "vector work escaped the real B lease before authentic publication");
        if (!(dut.reduce_valid && dut.reduce_ready)) return;
        require(!job && !a_debt && !sub && !serial && !read && !p7 && !held && !held_vector && offered && !release_allowed
                && dut.lease_valid && dut.lease_status == 0 && !dut.rsp_valid
                && !dut.a_req_valid && !dut.rd_tile_valid, "sequence used a stale, occupied or unqualified lease");
        require(dut.reduce_tag == offered->tag && dut.reduce_tile_n == NT && dut.reduce_col_mask == VecMask
                && dut.reduce_first_k_block == First && dut.reduce_k_block_count == Count && dut.reduce_dst_base == offered->dst,
                "bench accepted another vector fixture");
        job.emplace();
        job->spec = offered;
        for (unsigned col = 0; col < Columns; ++col) {
            require(dut.reduce_c_fp32[col] == Seeds[col], "bench changed immutable per-column seed");
            job->running[col].d = Seeds[col];
        }
        ++outer_runs;
    }

    void observe_source() {
        if (dut.a_req_valid) {
            require(job && !a_debt && !sub && !serial && !read && !dut.vec_rsp_valid && !dut.rsp_valid
                    && !dut.exec_rsp_fire && job->demands == job->completed_children
                    && job->demands < job->spec->a_requests,
                    "early/repeated A or a new demand after the failing K");
            const AKey got{dut.a_req_job_tag, dut.a_req_reduce_tag, dut.a_req_k_block};
            require(got == AKey{JobTag, job->spec->tag, First + job->demands},
                    "actual A admission skipped K or changed owner");
            if (dut.a_req_ready) {
                a_debt = ADebt{got};
                ++a_requests;
                ++job->demands;
            }
        }
        const bool a_fire = dut.a_rsp_valid && dut.a_rsp_ready;
        const bool clean = a_fire && !dut.a_rsp_error;
        require(bool(dut.exec_cmd_fire) == clean && (dut.rd_tile_valid && dut.rd_tile_ready) == clean,
                "real clean A, masked child command and B reader did not accept on the same edge");
        if (!dut.a_rsp_valid) {
            require(!dut.exec_cmd_valid && !dut.rd_tile_valid, "masked command leaked before an actual A result");
            return;
        }
        require(job && a_debt && a_debt->guard_completed && !sub && !serial && !read && !dut.vec_rsp_valid && !dut.rsp_valid
                && !dut.a_req_valid && job->echoes + 1 == job->demands,
                "A source responded without true requested native guard ACK");
        const unsigned k = a_debt->id.k;
        const auto& a = AVectors.at(k - First);
        const bool error = is_a_error();
        require(AKey{dut.a_rsp_job_tag, dut.a_rsp_reduce_tag, dut.a_rsp_k_block} == a_debt->id
                && dut.a_rsp_status == (error ? AReadError : AOk) && bool(dut.a_rsp_error) == error
                && !dut.a_rsp_corrected && dut.a_rsp_scale == (error ? 0u : a.scale)
                && unpack<Chunk>(dut.a_rsp_packed) == (error ? Block{} : a.bytes),
                "real p6 source identity, packed record, scale or error mismatch");
        if (!a_fire) return;
        ++a_results;
        ++job->echoes;
        if (clean) {
            require(job->dispatched == job->completed_children && job->dispatched < job->spec->children
                    && dut.rd_tile_tag == job->spec->tag && dut.rd_tile_n == NT && dut.rd_tile_k_block == k
                    && dut.exec_cmd_mask == VecMask && unpack<Chunk>(dut.exec_cmd_a) == a.bytes
                    && dut.exec_cmd_scale == a.scale, "actual masked child got another owner/mask/K or A record");
            for (unsigned col : Chosen)
                require(dut.exec_cmd_c[col] == job->running[col].d && dut.exec_cmd_c[col] == k_seed(col, k),
                        "selected masked C must be the previous rounded selected-column D");
            sub.emplace();
            sub->k = k;
            sub->remaining = VecMask;
            ++job->dispatched;
            ++masked_commands;
        } else {
            require(!dut.exec_cmd_valid && !dut.rd_tile_valid && !dut.pf_push && !dut.fedp_issue && !dut.serial_issue,
                    "true A media error dispatched B or arithmetic");
        }
        a_debt.reset();
    }

    void observe_reader() {
        const bool taken = dut.rd_rsp_valid && dut.rd_rsp_ready;
        require(bool(dut.pf_push) == taken, "only a clean actual B response may push prefetch");
        if (!taken) return;
        require(job && sub && !read && !serial && sub->requested == Columns + 1
                && sub->retired == Columns + 1 && !sub->reader_taken,
                "actual B terminal lacked its nine full accepted READs");
        require(dut.rd_rsp_job_tag == JobTag && dut.rd_rsp_tile_tag == job->spec->tag
                && dut.rd_rsp_tile_n == NT && dut.rd_rsp_k_block == sub->k && !dut.rd_rsp_corrected
                && dut.rd_rsp_status == Ok,
                "actual B reader identity, raw media status or corrected flag incorrect");
        require(unpack<Columns * Chunk>(dut.rd_rsp_b_tile) == f.tile(sub->k)
                && dut.rd_rsp_scale_b == f.scales(sub->k),
                "B reader tile codes/scales incorrect or nonzero media-error payload");
        sub->reader_taken = true;
        sub->pushed = dut.pf_push;
        prefetch_push += dut.pf_push;
    }

    void observe_prefetch() {
        const bool head = sub && sub->pushed && !sub->popped && !dut.pf_push;
        require(bool(dut.pf_head_valid) == head && dut.pf_occupancy == unsigned(head),
                "compact prefetch dropped the held tile before last actual selected serial issue");
        prefetch_highwater = std::max(prefetch_highwater, unsigned(dut.pf_occupancy));
        if (!head) return;
        if (sub->slot) require(bool(dut.pf_head_slot) == *sub->slot, "shared same-K PF head slot changed");
        else sub->slot = bool(dut.pf_head_slot);
        const auto& a = AVectors.at(sub->k - First);
        require(unpack<Chunk>(dut.pf_head_a) == a.bytes && dut.pf_head_scale_a == a.scale
                && unpack<Columns * Chunk>(dut.pf_head_b) == f.tile(sub->k) && dut.pf_head_scale_b == f.scales(sub->k),
                "all real staged A/B bytes and scales did not remain stable during column walk");
    }

    void observe_serial_issue() {
        if (!dut.serial_issue) {
            require(!dut.pf_pop, "prefetch popped without last selected actual serial input");
            return;
        }
        require(job && sub && sub->reader_taken && sub->pushed && !sub->popped
                && sub->remaining && !serial && dut.pf_head_valid && !dut.serial_result && !dut.vec_rsp_valid && !dut.rsp_valid,
                "masked child launched serial without its same-K guarded tile or previous real serial result");
        const unsigned col = std::countr_zero(sub->remaining);
        const bool last = (sub->remaining & (sub->remaining - 1u)) == 0u;
        require(dut.serial_in_job == JobTag && dut.serial_in_tile == job->spec->tag && dut.serial_in_n == NT
                && dut.serial_in_k == sub->k && dut.serial_in_col == col && dut.serial_in_c == k_seed(col, sub->k)
                && dut.serial_in_c == job->running[col].d && bool(dut.pf_pop) == last,
                "actual serial wrong mask/owner/column or C, or PF pop not paired with final actual issue");
        serial = Serial{col, 0, 0, {dut.serial_in_c, 0}, false};
        sub->popped = last;
        prefetch_pop += dut.pf_pop;
        ++serial_issues;
    }

    void observe_fedp() {
        require(dut.group_issue == dut.fedp_issue && !(dut.fedp_issue && dut.fedp_return),
                "non-atomic FEDP group admission or same-clock borrowed result");
        if (dut.fedp_issue) {
            require(job && sub && serial && !serial->owing && !dut.serial_issue
                    && serial->issued == serial->returned && serial->issued < Groups && dut.fedp_controls_ok,
                    "FEDP issue lacked its actual selected serial column or preceding echo");
            const unsigned k = sub->k, col = serial->col, g = serial->issued;
            const auto op = operand(f, col, k, g);
            const auto want_c = g ? bytes_known(col, k).fp[g - 1].d : k_seed(col, k);
            require(dut.issue_group == g && dut.issue_last == (g + 1 == Groups)
                    && dut.issue_c == want_c && dut.issue_c == serial->running.d
                    && dut.issue_a == op.wide_a && dut.issue_b == op.wide_b
                    && dut.issue_scale_a == op.sa && dut.issue_scale_b == op.sb,
                    "actual raw A/B lanes, scale, group or true rounded C feedback changed");
            serial->owing = true;
            ++serial->issued;
            ++fedp_issues;
            raw_lanes += 16;
        }
        if (!dut.fedp_return) return;
        require(job && sub && serial && serial->owing && serial->returned < Groups
                && !dut.serial_out_valid && !dut.exec_rsp_valid && !dut.vec_rsp_valid && !dut.rsp_valid,
                "unowned arithmetic result or publication before real final arithmetic acceptance");
        const Fp got{dut.returned_d, dut.returned_flags};
        const unsigned k = sub->k, col = serial->col, g = serial->returned;
        require(got == bytes_known(col, k).fp[g] && got == golden[col][k - First][g],
                "actual group result and flags disagree with independent literal and ExactWideAcc");
        serial->running.d = got.d;
        serial->running.flags |= got.flags;
        serial->owing = false;
        ++serial->returned;
        ++fedp_returns;
        ++exact_fp32;
    }

    void observe_serial_return() {
        if (!dut.serial_out_valid) return;
        require(job && sub && serial && !serial->owing && !dut.serial_issue && !dut.exec_rsp_valid
                && !dut.vec_rsp_valid && !dut.rsp_valid && serial->issued == Groups && serial->returned == Groups,
                "actual serial terminal escaped its four physical-group result edges");
        const unsigned col = serial->col;
        const Fp got{dut.serial_d, dut.serial_flags};
        require(dut.serial_out_job == JobTag && dut.serial_out_tile == job->spec->tag && dut.serial_out_n == NT
                && dut.serial_out_k == sub->k && dut.serial_out_col == col
                && got == serial->running && got == k_reply(col, sub->k),
                "wrong serial owner or per-K D/flags (the per-K flags must reset)");
        if (!dut.serial_result) return;
        require(bit(sub->remaining, col), "duplicate actual serial return");
        sub->remaining &= ~(1u << col);
        sub->outputs[col] = got;
        ++sub->selected;
        ++serial_results;
        serial.reset();
    }

    template <class Wide>
    static DVector vector_payload(const Wide& data, uint64_t flags) {
        DVector out{};
        for (unsigned col = 0; col < Columns; ++col)
            out[col] = {data[col], unsigned((flags >> (5u * col)) & 31u)};
        return out;
    }

    void observe_masked_result() {
        if (!dut.exec_rsp_valid) return;
        require(job && sub && sub->reader_taken && !read && !a_debt && !serial && !dut.a_req_valid
                && !dut.pf_head_valid && !dut.serial_out_valid && !dut.vec_rsp_valid && !dut.rsp_valid,
                "outer result or later A demand advanced before actual last selected masked child acceptance");
        require(dut.exec_rsp_job == JobTag && dut.exec_rsp_tile == job->spec->tag && dut.exec_rsp_n == NT
                && dut.exec_rsp_k == sub->k && dut.exec_rsp_mask == VecMask && !dut.exec_rsp_corrected
                && dut.exec_rsp_status == Ok,
                "masked terminal owner, mask, raw media or B health changed");
        const auto got = vector_payload(dut.exec_rsp_d, dut.exec_rsp_flags);
        require(!sub->remaining && sub->pushed && sub->popped && sub->selected == Chosen.size(),
                "masked result contained missing or extra selected child transactions");
        for (unsigned col = 0; col < Columns; ++col) {
            const bool active = bit(VecMask, col);
            require(got[col] == sub->outputs[col] && got[col] == (active ? k_reply(col, sub->k) : Fp{}),
                    "masked per-K completion changed flags/D or failed/unselected nonzero");
        }

        if (!dut.exec_rsp_fire) return;
        ++job->completed_children;
        ++masked_results;
        for (unsigned col : Chosen) {
            job->running[col].d = got[col].d;
            job->running[col].flags |= got[col].flags;
        }
        ++job->good;
        sub.reset();
    }


    VectorResponse vector_response() const {
        return {dut.vec_rsp_job_tag, dut.vec_rsp_reduce_tag, dut.vec_rsp_tile_n, dut.vec_rsp_col_mask,
                dut.vec_rsp_first_k_block, dut.vec_rsp_k_block_count, dut.vec_rsp_failed_k_block,
                dut.vec_rsp_completed_count, dut.vec_rsp_status, dut.vec_rsp_a_status,
                bool(dut.vec_rsp_a_corrected), bool(dut.vec_rsp_b_corrected),
                vector_payload(dut.vec_rsp_d_fp32, dut.vec_rsp_flags)};
    }

    void observe_vector() {
        const bool logical_write = bit(dut.guard_accept, StorePort);
        const bool actual_vector = dut.vec_rsp_valid && dut.vec_rsp_ready;
        require(logical_write == (actual_vector && job && job->spec->store_access()),
                "p7 logical WRITE and genuine completed vector did not accept atomically");
        require(bool(dut.p7_req_valid) == (dut.vec_rsp_valid && dut.vec_rsp_forward && job && job->spec->store_access()),
                "p7 offered before true vector, outside captured allocation, or for upstream A failure");
        if (!dut.vec_rsp_valid) {
            require(!held_vector, "held actual vector valid dropped without transfer");
            return;
        }
        require(job && !job->vector_taken && !p7 && !a_debt && !sub && !serial && !read
                && !dut.a_req_valid && !dut.a_rsp_valid && !dut.rd_tile_valid && !dut.exec_rsp_valid && !dut.rsp_valid,
                "true vector did not follow all A/B debts or was duplicated");
        const auto got = vector_response();
        if (held_vector) require(got == *held_vector, "held real vector identity/data/flags changed");
        const auto& c = *job->spec;
        require(job->demands == c.a_requests && job->echoes == c.a_requests
                && job->dispatched == c.children && job->completed_children == c.children && job->good == c.completed,
                "wrong true vector prefix or leaked A/B work");
        VectorResponse expected{JobTag, c.tag, NT, VecMask, First, Count, c.failed, c.completed,
                                c.vector_status, c.which == VectorFail ? unsigned(AReadError) : 0u,
                                false, false, {}};
        if (c.vector_status == Ok) {
            for (unsigned col : Chosen) {
                expected.fp[col] = sequence_reply(col);
                require(job->running[col] == expected.fp[col], "real vector widened C/sticky flags changed");
            }
        } else {
            for (unsigned col : Chosen)
                require(job->running[col] == k_reply(col, First), "A K2 failure did not exercise a completed real K1");
        }
        require(got == expected, "actual full vector D/flags, raw A failure, or zero credit changed");
        if (dut.p7_req_valid) {
            require(dut.p7_req_op == 1 && dut.p7_req_beat == c.dst / BeatBytes && dut.p7_req_tag == p7_writes
                    && dut.p7_req_strobe == WriteMask && unpack<BeatBytes>(dut.p7_req_data) == result_overlay(),
                    "logical store address, token, exact sparse data or strobe leaked unselected bytes");
        }
        if (!actual_vector) {
            held_vector = got;
            return;
        }
        held_vector.reset();
        job->vector_taken = true;
        ++vector_results;
        if (logical_write) {
            p7 = StoreDebt{c.dst / BeatBytes, p7_writes};
            ++p7_writes;
        }
    }

    Receipt receipt() const {
        return {dut.rsp_job_tag, dut.rsp_reduce_tag, dut.rsp_tile_n, dut.rsp_col_mask,
                dut.rsp_first_k_block, dut.rsp_k_block_count, dut.rsp_dst_base, dut.rsp_status,
                dut.rsp_vec_status, dut.rsp_vec_a_status, dut.rsp_vec_failed_k_block,
                dut.rsp_vec_completed_count, bool(dut.rsp_vec_a_corrected), bool(dut.rsp_vec_b_corrected)};
    }

    void observe_receipt() {
        const auto got = receipt();
        if (held) require(dut.rsp_valid && got == *held, "held final store receipt changed");
        if (!dut.rsp_valid) {
            require(got == Receipt{}, "unpublished status/identity exposed an early receipt");
            return;
        }
        require(job && job->vector_taken && !a_debt && !sub && !serial && !read && !held_vector
                && !dut.vec_rsp_valid && !dut.reduce_ready && !dut.release_ready && !dut.release_fire,
                "store published before consuming actual vector or admitted refill/release");
        const auto& c = *job->spec;
        require(c.store_access() ? bool(p7 && p7->returned) : !p7,
                "store result escaped the real logical write ACK");
        if (p7)
            require(p7->read_acked && (c.which == OldReadFail ? !p7->write_issued && !p7->write_acked
                                                            : p7->write_issued && p7->write_acked),
                    "store receipt escaped required actual RMW read/write ACK sequence");
        const Receipt expected{JobTag, c.tag, NT, VecMask, First, Count, c.dst, c.receipt, c.vector_status,
                               c.which == VectorFail ? unsigned(AReadError) : 0u, c.failed, c.completed, false, false};
        require(got == expected, "receipt lost vector/owner or misclassified range, vector, RMW or final-write failure");
        if (!dut.rsp_ready) {
            held = got;
            return;
        }
        ++runs[c.which];
        held.reset();
        p7.reset();
        job.reset();
    }

    void observe_p7_return() {
        if (!bit(dut.guard_retire, StorePort)) return;
        require(job && job->vector_taken && p7 && !p7->returned && p7->read_issued && p7->read_acked,
                "logical p7 terminal arrived without true coherent vector and accepted RMW old-read ACK");
        const auto& c = *job->spec;
        require(dut.p7_rsp_op == 1 && dut.p7_rsp_tag == p7->tag && !dut.p7_rsp_corrected
                && bit(dut.guard_errors, StorePort) == (c.receipt == MediaError),
                "p7 returned wrong logical tag/direction or media status");
        if (c.which == OldReadFail) {
            require(!p7->write_issued && !p7->write_acked, "failed true old read allowed a native WRITE");
        } else {
            require(p7->write_issued && p7->write_acked, "logical p7 success/error before actual matched native WRITE ACK");
        }
        p7->returned = true;
        ++p7_returns;
        p7_errors += bit(dut.guard_errors, StorePort);
    }

    void observe_guard() {
        for (unsigned i = 0; i < ReadPort; ++i) {
            if (bit(dut.guard_accept | dut.guard_retire, i)) require(publisher_running, "late publisher traffic");
            pub_accepts[i] += bit(dut.guard_accept, i);
            pub_retires[i] += bit(dut.guard_retire, i);
        }
        require(!(dut.guard_errors & 31u), "publisher unexpected media/protocol fault");
        const bool a_return = bit(dut.guard_retire, APort), b_return = bit(dut.guard_retire, ReadPort);
        require(!(a_return && b_return), "two guarded returns overlapped despite one active K path");
        if (a_return || b_return) {
            const unsigned client = a_return ? APort : ReadPort;
            require(read && read->client == client && read->acknowledged && bit(dut.guard_errors, client) == read->error,
                    "actual guard return lacked right client, accepted physical token or actual media error");
            const Beat expect = read->error ? Beat{} : image.at(read->beat);
            if (a_return) {
                require(a_debt && a_debt->id.k == read->k && !a_debt->guard_completed && dut.a_read_rsp_op == 0
                        && dut.a_read_rsp_tag == read->tag && !dut.a_read_rsp_corrected
                        && unpack<BeatBytes>(dut.a_read_rsp_data) == expect, "p6 exact returned bytes/media error mismatch");
                a_debt->guard_completed = true;
                ++p6_returns;
            } else {
                require(sub && sub->k == read->k && dut.read_rsp_op == 0 && dut.read_rsp_tag == read->tag
                        && !dut.read_rsp_corrected && unpack<BeatBytes>(dut.read_rsp_data) == expect,
                        "p5 exact B bytes/final media error mismatch");
                ++sub->retired;
                ++p5_returns;
            }
            read.reset();
        }

        const bool a_request = bit(dut.guard_accept, APort), b_request = bit(dut.guard_accept, ReadPort);
        require(!(a_request && b_request), "test expects no overlapping guarded A/B admission across K debts");
        if (a_request) {
            require(job && a_debt && !sub && !serial && !read && !a_debt->guard_completed && dut.a_read_req_op == 0
                    && dut.a_read_req_tag == p6_reads && !dut.a_read_req_strobe
                    && unpack<BeatBytes>(dut.a_read_req_data) == Beat{}, "p6 read, token or actual request ownership mismatch");
            const unsigned k = a_debt->id.k;
            require(k >= First && k < First + Count && dut.a_read_req_beat == a_addr(k) / BeatBytes
                    && a_addr(k) == AAddresses.at(k - First), "real p6 address changed from launch-captured record range");
            read = Read{APort, 0, k, dut.a_read_req_beat, p6_reads, is_a_error()};
            ++p6_reads;
        }
        if (b_request) {
            require(job && sub && !a_debt && !serial && !read && sub->requested <= Columns
                    && sub->requested == sub->retired && dut.read_req_op == 0 && !dut.read_req_strobe
                    && dut.read_req_tag == sub->requested && unpack<BeatBytes>(dut.read_req_data) == Beat{},
                    "p5 read occurred without genuine A or requested wrong/duplicate slice");
            const unsigned part = sub->requested;
            const unsigned beat = byte_address(sub->k, part) / BeatBytes;
            require(dut.read_req_beat == beat && beat == LiteralBeats.at(sub->k - First).at(part),
                    "real B stripe or MX beat changed with mask/K");
            read = Read{ReadPort, part, sub->k, beat, part, false};
            ++sub->requested;
            ++p5_reads;
        }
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
        const Code data = write ? c.data : memory[beat];
        bool error = false;
        unsigned client = 0;
        if (!publisher_running) {
            require(bool(job), "native operation after publication lacked an owner");
            if (p7 && beat == p7->beat) {
                client = StorePort;
                require(job->vector_taken && !read && !a_debt && !sub && !serial && !p7->returned,
                        "native p7 progressed before genuine vector or after own logical retirement");
                if (!write) {
                    require(!p7->read_issued && !p7->write_issued && !p7->read_acked,
                            "logical p7 masked request did not begin with exactly one RMW old read");
                    p7->read_issued = true;
                    ++p7_phys_reads;
                    error = job->spec->which == OldReadFail;
                } else {
                    require(p7->read_issued && p7->read_acked && !p7->write_issued && job->spec->which != OldReadFail,
                            "native p7 WRITE bypassed matched successful prior-read debt");
                    require(c.data == encoded(result_overlay(image.at(beat))),
                            "p7 sparse merge changed selected little-endian D, unselected bytes, or ECC");
                    p7->write_issued = true;
                    ++p7_phys_writes;
                    ++merged_attempts;
                    selected_write_bytes += std::popcount(WriteMask);
                    preserved_write_bytes += BeatBytes - std::popcount(WriteMask);
                    error = job->spec->which == WriteAckFail;
                }
            } else {
                require(read && !p7 && !read->issued && read->beat == beat,
                        "physical command had no exact accepted A/B guard address");
                client = read->client;
                if (client == APort) p6_writes += write;
                else p5_writes += write;
                require(!write && (client == APort || client == ReadPort),
                        "actual guarded A or B attempted a write");
                read->issued = true;
                error = read->error;
                if (error)
                    require(job->spec->which == VectorFail && client == APort && read->k == First + 1 && beat == 89,
                            "upstream failure did not use the actual p6 K2 transaction");
            }
        } else {
            const bool destination = spans(beat, BBase, BBytes) || spans(beat, RawBase, RawBytes)
                                  || spans(beat, MXBase, MXBytes);
            require(destination || (!write && spans(beat, Source, FrameBytes)), "publisher physical span changed");
            if (write) ++pub_writes[lane];
            else ++pub_reads[lane];
        }
        pending[lane] = Pending{beat, c.token, client, cycles + 3 + lane, write, error, data};
    }

    void acknowledge(unsigned lane) {
        require(bit(dut.phy_cpl_ready, lane) && pending[lane]
                && dut.phy_cpl_token[lane] == pending[lane]->token, "actual pending PHY lane/token mismatch");
        const auto q = *pending[lane];
        if (q.client == StorePort) {
            require(job && p7 && p7->beat == q.beat && job->vector_taken && !p7->returned,
                    "p7 PHY ACK was not from the own accepted native CAS");
            ++p7_phy[lane];
            if (q.write) {
                require(p7->write_issued && !p7->write_acked
                        && q.error == (job->spec->which == WriteAckFail), "early, repeated or wrong p7 WRITE ACK");
                p7->write_acked = true;
                // The model records the attempted write. On ack error we
                // deliberately do not interpret it as rollback or persistence.
                memory[q.beat] = q.data;
                if (q.error) {
                    ++p7_write_ack_errors;
                    uncertain_write_beat = q.beat;
                } else {
                    require(job->spec->which == Success, "wrong successful p7 WRITE context");
                    image[q.beat] = result_overlay(image[q.beat]);
                }
            } else {
                require(p7->read_issued && !p7->read_acked && !p7->write_issued
                        && q.error == (job->spec->which == OldReadFail), "wrong p7 old read ACK context");
                p7->read_acked = true;
                p7_read_ack_errors += q.error;
            }
        } else if (q.client == APort || q.client == ReadPort) {
            require(job && read && read->client == q.client && read->issued && !read->acknowledged
                    && read->beat == q.beat && !q.write && q.error == read->error,
                    "native PHY ACK had no exact pending upstream A/B owner");
            read->acknowledged = true;
            if (q.client == APort) ++p6_phy[lane];
            else ++p5_phy[lane];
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
        require(dut.pub_cmd_ready && !dut.reduce_ready && !dut.lease_valid, "publisher or reader gate not initially idle");
        dut.pub_cmd_tag = JobTag;
        dut.pub_cmd_n = N;
        dut.pub_cmd_k = K;
        dut.pub_cmd_a_base = ABase;
        dut.pub_cmd_dst_window_base = DstWindow;
        dut.pub_cmd_dst_window_bytes = DstBytes;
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
        dut.pub_cmd_a_base = 0x1a00;
        dut.pub_cmd_dst_window_base = 0x1780;
        dut.pub_cmd_dst_window_bytes = 64; // deliberately wrong live pins; the accepted lease owns the window
        dut.eval();
        wait([&] { return dut.pub_valid; }, "genuine publisher did not produce its descriptor");
        const Publication expected{JobTag, 0, 1, BBase, BBytes, MXBase, MXBytes, true, false};
        for (unsigned i = 0; i < Hold; ++i) {
            require(dut.pub_valid && !dut.pub_ready && !dut.lease_valid && !dut.reduce_ready
                    && publication() == expected, "reader or execution ready before real captured publication");
            step();
            ++publication_holds;
        }
        const std::array<unsigned, ReadPort> pub_total{171, 120, 120, 18, 15};
        require(!pending[0] && !pending[1] && publication() == expected && pub_accepts == pub_total && pub_retires == pub_total
                && pub_reads == std::array<unsigned, Lanes>{223, 221} && pub_writes == std::array<unsigned, Lanes>{132, 123},
                "actual publisher result not accounted for by the exact guard/PHY traffic");
        overlay(image, BBase, f.planes.weights);
        overlay(image, RawBase, f.planes.scales);
        overlay(image, MXBase, f.metadata);
        verify_memory();
        dut.pub_forward = 1;
        dut.eval();
        require(dut.pub_valid && dut.pub_ready && !dut.reduce_ready, "published descriptor did not jointly transfer");
        step();
        publisher_running = false;
        ++publications;
        dut.pub_forward = 0;
        dut.eval();
        require(dut.lease_valid && dut.lease_status == 0 && dut.reduce_ready && !dut.pub_valid,
                "real accepted published descriptor did not release the usable reader lease");
    }





    void step() {
        require(cycles < CycleLimit, "integration cycle budget exhausted");
        dut.phy_cmd_ready = 0;
        dut.phy_cpl_valid = 0;
        dut.phy_cpl_error = 0;
        bool delayed_write_ack = false;
        for (unsigned lane = 0; lane < Lanes; ++lane) {
            if (!pending[lane] && (cycles + lane) % 7 != 3) dut.phy_cmd_ready |= uint8_t(1u << lane);
            if (!pending[lane] || pending[lane]->due > cycles) continue;
            const auto& q = *pending[lane];
            if (q.client == StorePort && q.write && !q.error && write_ack_holds < AckHold) {
                ++write_ack_holds;
                delayed_write_ack = true;
                continue; // same already accepted real lane/tag remains owed
            }
            dut.phy_cpl_valid |= uint8_t(1u << lane);
            if (q.error) dut.phy_cpl_error |= uint8_t(1u << lane);
            dut.phy_cpl_token[lane] = q.token;
            for (unsigned i = 0; i < q.data.size(); ++i) dut.phy_cpl_rcode[lane][i] = q.data[i];
        }
        dut.eval();
        require(!dut.refresh_overdue && !dut.phy_protocol_fault && !dut.guard_protocol_fault && !dut.reader_fault
                && !dut.a_source_fault && !dut.exec_fault && !dut.reduce_fault && !dut.store_fault,
                "unexpected protocol-path fault in known matched modeled cases");
        if (delayed_write_ack)
            require(job && job->spec->which == Success && job->vector_taken && p7 && p7->write_issued && !p7->write_acked
                    && !p7->returned && !dut.vec_rsp_valid && !dut.rsp_valid && dut.release_valid
                    && !dut.reduce_ready && !dut.release_ready && !dut.release_fire,
                    "real pending WRITE ACK allowed early publication, refill, or lease release");
        observe_admission();
        observe_source();
        observe_reader();
        observe_prefetch();
        observe_serial_issue();
        observe_fedp();
        observe_serial_return();
        observe_masked_result();
        observe_vector();
        observe_receipt();
        observe_guard();
        observe_p7_return();
        if (dut.release_fire) {
            require(release_allowed && !job && !a_debt && !sub && !serial && !read && !p7 && !dut.rsp_valid
                    && dut.release_valid && dut.release_ready && dut.reduce_valid && !dut.reduce_ready
                    && offered == &QueuedAfterRelease, "joint release consumed while actual descriptor/store remained owed");
            ++releases;
        }
        for (unsigned lane = 0; lane < Lanes; ++lane) {
            if (bit(dut.phy_cpl_valid & dut.phy_cpl_ready, lane)) acknowledge(lane);
            if (stalled_phy[lane])
                require(bit(dut.phy_cmd_valid, lane) && physical(lane) == *stalled_phy[lane],
                        "actual staged PHY command altered while stalled");
            if (!bit(dut.phy_cmd_valid, lane)) continue;
            const auto ph = physical(lane);
            if (p7 && ph.op == Wr && ph.beat(lane) == p7->beat)
                require(job && job->spec->which != OldReadFail,
                        "actual failed old-read case reached a native WRITE offer");
            if (bit(dut.phy_cmd_ready, lane)) {
                stalled_phy[lane].reset();
                phy_accept(lane, ph);
            } else {
                stalled_phy[lane] = ph;
            }
        }
        edge();
    }

    void offer(const Case& c) {
        offered = &c;
        dut.reduce_valid = 1;
        dut.reduce_tag = c.tag;
        dut.reduce_tile_n = NT;
        dut.reduce_col_mask = VecMask;
        dut.reduce_first_k_block = First;
        dut.reduce_k_block_count = Count;
        dut.reduce_dst_base = c.dst;
        for (unsigned j = 0; j < Columns; ++j) dut.reduce_c_fp32[j] = Seeds[j];
        dut.eval();
    }

    void execute(const Case& c, const Case& next) {
        require(dut.lease_valid && dut.lease_status == 0 && dut.reduce_valid && dut.reduce_ready
                && offered == &c && !job && !a_debt && !sub && !serial && !read && !p7 && !dut.rsp_valid,
                "store command lacked actual acquired lease or matched vector acceptance");
        step();

        const bool last = &next == &QueuedAfterRelease;
        if (last) {
            dut.release_valid = 1;
            dut.vec_rsp_forward = 0;
        }
        offer(next);
        if (last) {
            wait([&] { return dut.vec_rsp_valid; }, "real vector did not reach the private store response hold");
            const auto v = vector_response();
            for (unsigned i = 0; i < Hold; ++i) {
                require(dut.vec_rsp_valid && !dut.vec_rsp_ready && vector_response() == v
                        && !dut.p7_req_valid && !p7 && !dut.rsp_valid && dut.release_valid && !dut.release_ready,
                        "withheld genuine vector was consumed or advertised a p7 WRITE before admission");
                step();
                ++vector_holds;
            }
            dut.vec_rsp_forward = 1;
            dut.eval();
        }

        wait([&] { return dut.rsp_valid; }, "store result did not follow actual completion");
        const auto r = receipt();
        for (unsigned i = 0; i < Hold; ++i) {
            require(dut.rsp_valid && !dut.rsp_ready && receipt() == r && !dut.release_ready && !dut.release_fire
                    && !dut.reduce_ready && !dut.a_req_valid && !dut.rd_tile_valid && !dut.vec_rsp_valid
                    && !dut.p7_req_valid && dut.reduce_valid && dut.reduce_tag == next.tag
                    && dut.reduce_tile_n == NT && dut.reduce_col_mask == VecMask && dut.reduce_dst_base == next.dst
                    && dut.reduce_first_k_block == First && dut.reduce_k_block_count == Count,
                    "held receipt or queued next real command identity changed");
            for (unsigned col = 0; col < Columns; ++col)
                require(dut.reduce_c_fp32[col] == Seeds[col], "queued next seed changed while store was held");
            if (last) {
                require(dut.release_valid, "test dropped pending actual lease release");
                ++release_holds;
            }
            step();
            ++result_holds;
            ++queued_holds;
        }

        dut.rsp_ready = 1;
        dut.eval();
        require(dut.rsp_valid && receipt() == r && !dut.reduce_ready && !dut.release_fire && !dut.p7_req_valid,
                "accepting receipt allowed same-cycle new vector/store or release");
        step();
        dut.rsp_ready = 0;
        release_allowed = last;
        dut.eval();
        require(!job && !a_debt && !sub && !serial && !read && !p7 && !held && !held_vector && !dut.rsp_valid
                && bool(dut.reduce_ready) == !release_allowed,
                "actual receipt did not retire once, or idle release lost priority");
    }
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        const auto f = make_fixture();
        const auto golden = exact_golden(f);
        Bench test(f, golden);
        test.run();
        test.report();
    } catch (const std::exception& error) {
        std::cerr << "FAIL de_fp4_b_guarded_result_store " << error.what() << '\n';
        return 1;
    }
    return 0;
}

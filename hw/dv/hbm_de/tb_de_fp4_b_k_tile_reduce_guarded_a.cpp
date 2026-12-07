// SPDX-License-Identifier: Apache-2.0
#include "Vtb_de_fp4_b_k_tile_reduce_guarded_a_top.h"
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
constexpr unsigned FrameBytes = 1382, BBytes = 16 * Blocks, RawBytes = Blocks, MXBytes = 4 * Blocks;
constexpr unsigned JobTag = 0x62, ReadPort = 5, APort = 6, Hold = 8;
constexpr uint64_t CycleLimit = 60000;
constexpr unsigned NT = 1, Col = 3, First = 1, Count = 3;
constexpr uint32_t SeedC = 0x4b800002;
enum Status : unsigned { Ok = 0, ASourceError = 9 };
enum AStatus : unsigned { AOk = 0, AReadError = 4, APadError = 5 };
enum Scenario : unsigned { Media, Padding, Good, Scenarios };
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

constexpr unsigned hex_digit(char x) {
    return x <= '9' ? unsigned(x - '0') : unsigned(x - 'a' + 10);
}

constexpr Block from_hex(std::string_view s) {
    Block b{};
    for (unsigned i = 0; i < b.size(); ++i)
        b[i] = uint8_t(16 * hex_digit(s[2 * i]) + hex_digit(s[2 * i + 1]));
    return b;
}

struct Vectors {
    Block a, b;
    unsigned sa, sb;
    std::array<Fp, Groups> fp;
};

// Same exact prior serial recurrence. A records are preloaded into the
// PHY model; there is no independent/proxy A responder in this test.
constexpr std::array<Vectors, Count> Known{{
    {from_hex("02000000200000000002000002000000"), from_hex("02000000200000000002000002000000"),
     0x7e, 0x80, {{{0x4b800002, 1}, {0x4b800002, 1}, {0x4b800002, 1}, {0x4b800002, 1}}}},
    {from_hex("00a00000000000000000000000000000"), from_hex("00200000000000000000000000000000"),
     0x81, 0x95, {{{0x40800000, 0}, {0x40800000, 0}, {0x40800000, 0}, {0x40800000, 0}}}},
    {from_hex("02000000400000000005000000c00000"), from_hex("04000000b00000000002000000600000"),
     0x7f, 0x80, {{{0x41000000, 0}, {0x40000000, 0}, {0x41000000, 0}, {0xc1000000, 0}}}},
}};

constexpr unsigned block(unsigned k, unsigned col) { return (NT * Columns + col) * KB + k; }
constexpr unsigned byte_address(unsigned k, unsigned ordinal) {
    return ordinal == Columns ? MXBase + (NT * KB + k) * Meta : BBase + block(k, ordinal) * Chunk;
}

constexpr std::array<std::array<unsigned, Columns + 1>, Count> LiteralBeats{{
    {{42, 43, 45, 46, 47, 48, 50, 51, 83}},
    {{42, 44, 45, 46, 47, 49, 50, 51, 83}},
    {{43, 44, 45, 46, 48, 49, 50, 51, 84}},
}};

constexpr uint32_t k_seed(unsigned k) {
    return k == First ? SeedC : Known[k - First - 1].fp.back().d;
}

struct Fixture {
    Planes planes;
    Bytes frame, metadata, a_records;
};

Fixture make_fixture() {
    constexpr unsigned Seed = 71;
    Fixture f;
    f.planes.weights.resize(BBytes);
    f.planes.scales.resize(RawBytes);
    for (unsigned column = 0; column < N; ++column) {
        for (unsigned k = 0; k < KB; ++k) {
            const unsigned i = column * KB + k;
            f.planes.scales[i] = uint8_t((Seed + 29 * column + 113 * k) ^ (k / 2));
            for (unsigned b = 0; b < Chunk; ++b)
                if (i % 4 > 1 || (i % 4 == 1 && (b == 1 || b == 12)))
                    f.planes.weights[Chunk * i + b] = uint8_t(Seed + 17 * i + 57 * b);
        }
    }
    f.planes.scales[1] = 0xff;
    f.planes.scales.back() = uint8_t(Seed ^ 0x8c);
    f.planes.weights[45] = 0x80;
    for (unsigned k = First; k < First + Count; ++k) {
        const auto& v = Known.at(k - First);
        const unsigned i = block(k, Col);
        std::copy(v.b.begin(), v.b.end(), f.planes.weights.begin() + Chunk * i);
        f.planes.scales[i] = uint8_t(v.sb);
        const unsigned mx = (NT * KB + k) * Meta + Col;
        if (mx != 195 + (k - First) * Meta || i != 56 + (k - First))
            throw std::runtime_error("selected global B block or MX byte changed");
    }
    f.frame = encode(f.planes).bytes;
    f.metadata = Bytes(MXBytes, 0);
    for (unsigned column = 0; column < N; ++column)
        for (unsigned k = 0; k < KB; ++k)
            f.metadata[(column / Columns * KB + k) * Meta + column % Columns] = f.planes.scales[column * KB + k];
    const auto host = tcu_layout::metadata_to_le_bytes(tcu_layout::pack_mxfp4_b_metadata(f.planes, {N, K}));
    if (f.frame.size() != FrameBytes || host != f.metadata)
        throw std::runtime_error("tailored AF4S frame length or independent metadata fixture changed");

    // Include distinct canonical but unrequested K0/K4 neighbors. This
    // also distinguishes the adjacent halves of 512-bit native beats.
    f.a_records.resize(ABytes, 0);
    for (unsigned k = 0; k < KB; ++k) {
        for (unsigned byte = 0; byte < Chunk; ++byte)
            f.a_records[k * ARecord + byte] = uint8_t(0xd3u ^ (11u * k + byte));
        f.a_records[k * ARecord + Chunk] = uint8_t(0x71u + k);
    }
    for (unsigned k = First; k < First + Count; ++k) {
        const auto& v = Known.at(k - First);
        auto start = f.a_records.begin() + k * ARecord;
        std::copy(v.a.begin(), v.a.end(), start);
        start[Chunk] = uint8_t(v.sa);
    }
    return f;
}

struct Operand {
    std::vector<uint8_t> a, b;
    uint64_t wide_a = 0, wide_b = 0;
    uint8_t sa, sb;
};

Operand operand(const Fixture& f, unsigned k, unsigned group) {
    const auto& v = Known.at(k - First);
    const unsigned i = block(k, Col);
    Operand out{{}, {}, 0, 0, uint8_t(v.sa), f.planes.scales.at(i)};
    for (unsigned lane = 0; lane < 8; ++lane) {
        const unsigned j = group * 8 + lane;
        const unsigned shift = (j & 1) * 4;
        const uint8_t a = uint8_t(v.a.at(j / 2) >> shift) & 15u;
        const uint8_t b = uint8_t(f.planes.weights.at(Chunk * i + j / 2) >> shift) & 15u;
        out.a.push_back(a);
        out.b.push_back(b);
        out.wide_a |= uint64_t(a) << (lane * 8);
        out.wide_b |= uint64_t(b) << (lane * 8);
    }
    return out;
}

int half_units(uint8_t nibble) {
    constexpr std::array<int, 8> magnitude{0, 1, 2, 3, 4, 6, 8, 12};
    return (nibble & 8u ? -1 : 1) * magnitude.at(nibble & 7u);
}

using Oracle = std::array<std::array<Fp, Groups>, Count>;
Oracle exact_golden(const Fixture& f) {
    using namespace tcu_v2_ref;
    Oracle ref{};
    double one_round = std::bit_cast<float>(SeedC);
    uint32_t c = SeedC;
    for (unsigned k = First; k < First + Count; ++k) {
        for (unsigned g = 0; g < Groups; ++g) {
            const auto op = operand(f, k, g);
            int raw_sum = 0;
            for (unsigned lane = 0; lane < 8; ++lane)
                raw_sum += half_units(op.a.at(lane)) * half_units(op.b.at(lane));
            one_round += std::ldexp(double(raw_sum), int(op.sa) + int(op.sb) - 256);
            auto r = ref_fp4_fp6_fedp(FMT_MXFP4_E2M1, FMT_MXFP4_E2M1, SCALE_UE8M0, RM_RNE,
                                     op.a, op.b, op.sa, op.sb, c, true);
            const auto expected = Known.at(k - First).fp.at(g);
            ref.at(k - First).at(g) = {r.d_bits, r.flags.pack()};
            if (ref.at(k - First).at(g) != expected)
                throw std::runtime_error("literal serial FP32 trajectory disagrees with independent ExactWideAcc");
            c = expected.d; // the reference chain is never seeded by RTL
        }
    }
    if (std::bit_cast<uint32_t>(static_cast<float>(one_round)) != 0xc0800000 || c != 0xc1000000)
        throw std::runtime_error("the test no longer distinguishes repeated RNE from one final rounding");
    return ref;
}


constexpr unsigned a_addr(unsigned k) { return ABase + k * ARecord; }
constexpr std::array<unsigned, Count> AAddresses{0x1620, 0x1640, 0x1660};
static_assert(ABase >= MXBase + MXBytes && ABase + ABytes <= Beats * BeatBytes);
static_assert(a_addr(1) == AAddresses[0] && a_addr(2) == AAddresses[1] && a_addr(3) == AAddresses[2]);

struct Case {
    unsigned tag;
    Scenario which;
    unsigned failed, completed, a_requests, children;
    unsigned status() const { return which == Good ? Ok : ASourceError; }
    AStatus a_status(unsigned k) const {
        if (which == Media && k == failed) return AReadError;
        if (which == Padding && k == failed) return APadError;
        return AOk;
    }
    bool a_corrected(unsigned k) const { return which == Good && k == First; }
};

constexpr std::array<Case, 3> Cases{{
    {0x96, Media,   First + 1, 1, 2, 1},
    {0x77, Padding, First,     0, 1, 0},
    {0xd3, Good,    0,         3, 3, 3},
}};
constexpr Case QueuedAfterRelease{0xe5, Good, 0, 3, 3, 3};

struct Publication {
    unsigned tag, error, version, b, b_bytes, mx, mx_bytes;
    bool publish, corrected;
    bool operator==(const Publication&) const = default;
};

struct Response {
    unsigned job, tag, n, col, first, count, failed, done, status;
    bool corrected;
    Fp fp;
    bool operator==(const Response&) const = default;
};

struct AKey {
    unsigned job, tag, k;
    bool operator==(const AKey&) const = default;
};

struct ADebt {
    AKey id;
    bool guard_completed = false;
};

struct AReply {
    AKey id;
    unsigned status, scale;
    bool error, corrected;
    Block packed;
    bool operator==(const AReply&) const = default;
};

struct Read {
    unsigned client, index, beat, tag;
    bool error, corrected, bad_padding, issued = false, acknowledged = false;
};

struct Job {
    const Case* spec = nullptr;
    unsigned demands = 0, echoes = 0, dispatched = 0, completed_children = 0;
    Fp running{SeedC, 0};
};

struct Subtile {
    unsigned k = 0;
    unsigned requested = 0, retired = 0, issues = 0, returns = 0;
    bool reader_taken = false, pf_in = false, pf_out = false;
    Fp running{0, 0};
    std::optional<unsigned> fedp_owed;
};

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
    "good_runs",
    "media_runs",
    "pad_runs",
    "a_requests",
    "a_results",
    "a_error_media",
    "a_error_padding",
    "a_corrected",
    "a_holds",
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
    "media_a_reads",
    "media_b_reads",
    "media_fedp_returns",
    "pad_a_reads",
    "pad_b_reads",
    "pad_fedp_returns",
    "bridge_cmds",
    "bridge_results",
    "prefetch_push",
    "prefetch_pop",
    "prefetch_highwater",
    "fedp_issue",
    "fedp_return",
    "exact_fp32",
    "raw_lanes",
    "b_corrected",
    "result_holds",
    "queued_holds",
    "release_holds",
    "releases",
};
constexpr std::array<unsigned, Fields.size()> Required{
    1382, // frame_bytes
    1, // publications
    8, // publication_holds
    447, // publisher_guard
    702, // publisher_phy_returns
    358, // publisher_phy0
    344, // publisher_phy1
    3, // outer_runs
    1, // good_runs
    1, // media_runs
    1, // pad_runs
    6, // a_requests
    6, // a_results
    1, // a_error_media
    1, // a_error_padding
    1, // a_corrected
    8, // a_holds
    6, // p6_reads
    6, // p6_returns
    3, // p6_phy0
    3, // p6_phy1
    0, // p6_writes
    36, // p5_reads
    36, // p5_returns
    17, // p5_phy0
    19, // p5_phy1
    0, // p5_writes
    2, // media_a_reads
    9, // media_b_reads
    4, // media_fedp_returns
    1, // pad_a_reads
    0, // pad_b_reads
    0, // pad_fedp_returns
    4, // bridge_cmds
    4, // bridge_results
    4, // prefetch_push
    4, // prefetch_pop
    1, // prefetch_highwater
    16, // fedp_issue
    16, // fedp_return
    16, // exact_fp32
    256, // raw_lanes
    0, // b_corrected
    24, // result_holds
    24, // queued_holds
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
        dut.rsp_ready = 0;
        dut.a_rsp_forward = 1;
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
                && !dut.a_req_valid && !dut.a_rsp_valid, "request or real A/B owner present after reset");
    }

    void run() {
        offer(Cases.front());
        real_publication();
        for (unsigned i = 0; i < Cases.size(); ++i)
            execute(Cases[i], i + 1 < Cases.size() ? Cases[i + 1] : QueuedAfterRelease);

        require(dut.release_valid && dut.release_ready && dut.release_fire && dut.lease_valid
                && dut.reduce_valid && !dut.reduce_ready && !job && !sub && !a_debt && !read && !dut.rsp_valid,
                "idle joint reader/source/reducer release lost priority to queued work");
        step();
        dut.release_valid = 0;
        dut.eval();
        for (unsigned i = 0; i < Hold; ++i) {
            require(!dut.lease_valid && !dut.reduce_ready && !dut.release_ready && !dut.rsp_valid && !dut.a_req_valid,
                    "released lease reopened a stale request");
            step();
        }
        verify_memory();
        require(!job && !sub && !read && !a_debt && !pending[0] && !pending[1] && !held && !held_a,
                "actual modeled transaction or receipt remained outstanding");
        const auto counters = results();
        for (unsigned i = 0; i < counters.size(); ++i)
            require(counters[i] == Required[i], Fields[i]);
        dut.final();
    }

    void report() const {
        std::cout << "PASS de_fp4_b_k_tile_reduce_guarded_a checks=" << checks << " cycles=" << cycles;
        const auto counters = results();
        for (unsigned i = 0; i < counters.size(); ++i) std::cout << ' ' << Fields[i] << '=' << counters[i];
        std::cout << '\n';
    }

private:
    Vtb_de_fp4_b_k_tile_reduce_guarded_a_top dut;
    const Fixture& f;
    const Oracle& golden;
    Image image{};
    std::array<Code, Beats> memory{};
    std::array<std::array<std::optional<unsigned>, 8>, Lanes> rows{};
    std::array<std::optional<Pending>, Lanes> pending{};
    std::array<std::optional<Physical>, Lanes> stalled_phy{};
    std::array<unsigned, ReadPort> pub_accepts{}, pub_retires{};
    std::array<unsigned, Lanes> pub_reads{}, pub_writes{}, p5_phy{}, p6_phy{};
    std::array<unsigned, Scenarios> runs{}, a_by_case{}, b_by_case{}, fedp_by_case{};

    const Case* offered = nullptr;
    std::optional<Job> job;
    std::optional<ADebt> a_debt;
    std::optional<Subtile> sub;
    std::optional<Read> read;
    std::optional<Response> held;
    std::optional<AReply> held_a;
    bool publisher_running = false, release_allowed = false;

    uint64_t cycles = 0, checks = 0;
    unsigned publications = 0, publication_holds = 0, publisher_phy_returns = 0, outer_runs = 0;
    unsigned a_requests = 0, a_results = 0, a_error_media = 0, a_error_padding = 0, a_corrected = 0, a_holds = 0;
    unsigned p6_reads = 0, p6_returns = 0, p6_writes = 0, p5_reads = 0, p5_returns = 0, p5_writes = 0;
    unsigned bridge_cmds = 0, bridge_results = 0, prefetch_push = 0, prefetch_pop = 0, prefetch_highwater = 0;
    unsigned fedp_issue = 0, fedp_return = 0, exact_fp32 = 0, raw_lanes = 0, b_corrected = 0;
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
            runs[Good],
            runs[Media],
            runs[Padding],
            a_requests,
            a_results,
            a_error_media,
            a_error_padding,
            a_corrected,
            a_holds,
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
            a_by_case[Media],
            b_by_case[Media],
            fedp_by_case[Media],
            a_by_case[Padding],
            b_by_case[Padding],
            fedp_by_case[Padding],
            bridge_cmds,
            bridge_results,
            prefetch_push,
            prefetch_pop,
            prefetch_highwater,
            fedp_issue,
            fedp_return,
            exact_fp32,
            raw_lanes,
            b_corrected,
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
            require(memory[beat] == encoded(image[beat]), "immutable A, published planes, or surrounding memory changed");
    }

    void observe_admission() {
        if (job) require(dut.lease_valid && !dut.reduce_ready && !dut.release_ready && !dut.release_fire,
                         "authorization released before its actual A/B/result obligations");
        if (publisher_running)
            require(!dut.lease_valid && !dut.reduce_ready && !dut.a_req_valid && !dut.rd_tile_valid
                    && !bit(dut.guard_accept, APort), "A/B traffic before authentic descriptor capture");
        if (!(dut.reduce_valid && dut.reduce_ready)) return;
        require(!job && !sub && !a_debt && !read && !held && !held_a && !release_allowed && offered
                && dut.lease_valid && dut.lease_status == 0 && !dut.rsp_valid
                && !dut.a_req_valid && !dut.rd_tile_valid, "reducer admitted a stale or unowned sequence");
        require(dut.reduce_tag == offered->tag && dut.reduce_tile_n == NT && dut.reduce_col == Col
                && dut.reduce_first_k_block == First && dut.reduce_k_block_count == Count
                && dut.reduce_c_fp32 == SeedC, "bench sent unexpected reducer identity or seed");
        job.emplace();
        job->spec = offered;
        ++outer_runs;
    }

    AReply a_response() const {
        return {{dut.a_rsp_job_tag, dut.a_rsp_reduce_tag, dut.a_rsp_k_block}, dut.a_rsp_status,
                dut.a_rsp_scale, bool(dut.a_rsp_error), bool(dut.a_rsp_corrected), unpack<Chunk>(dut.a_rsp_packed)};
    }

    void observe_source() {
        if (dut.a_req_valid) {
            require(job && !a_debt && !sub && !read && job->demands == job->completed_children
                    && job->demands < job->spec->a_requests && !dut.exec_rsp_fire && !dut.rsp_valid,
                    "skipped/repeated A or next demand borrowed old B/serial result");
            const AKey got{dut.a_req_job_tag, dut.a_req_reduce_tag, dut.a_req_k_block};
            require(got == AKey{JobTag, job->spec->tag, First + job->demands},
                    "guarded A demand identity was not the true reducer job and K");
            if (dut.a_req_ready) {
                a_debt = ADebt{got};
                ++a_requests;
                ++job->demands;
            }
        }

        const bool a_fire = dut.a_rsp_valid && dut.a_rsp_ready;
        const bool b_fire = dut.rd_tile_valid && dut.rd_tile_ready;
        const bool clean = a_fire && !dut.a_rsp_error;
        require(bool(dut.exec_cmd_fire) == clean && b_fire == clean,
                "guarded A, actual reducer bridge and actual reader did not accept one common clean match");
        if (!dut.a_rsp_valid) {
            require(!held_a && !dut.exec_cmd_valid && !dut.rd_tile_valid,
                    "source lost held actual reply or B escaped before its true A");
            return;
        }
        require(job && a_debt && a_debt->guard_completed && !read && !sub && !dut.rsp_valid
                && !dut.a_req_valid && job->echoes + 1 == job->demands,
                "actual A response without matched p6 guard/native return");
        const auto got = a_response();
        if (held_a) require(got == *held_a, "actual source packet changed under gated ready");
        const unsigned k = a_debt->id.k;
        const auto want_status = job->spec->a_status(k);
        const auto& v = Known.at(k - First);
        const bool okay = want_status == AOk;
        const AReply expected{a_debt->id, want_status, okay ? v.sa : 0u, !okay,
                              job->spec->a_corrected(k), okay ? v.a : Block{}};
        require(got == expected, "actual guarded A identity/code/scale/correction or failed zero contract");
        if (!a_fire) {
            require(!dut.exec_cmd_valid && !dut.rd_tile_valid && !dut.pf_push && !dut.fedp_issue
                    && !dut.release_ready && !dut.release_fire, "held guarded A leaked into B/FEDP or allowed early release");
            held_a = got;
            return;
        }

        ++a_results;
        ++job->echoes;
        a_corrected += got.corrected;
        a_error_media += want_status == AReadError;
        a_error_padding += want_status == APadError;
        if (okay) {
            require(job->dispatched == job->completed_children && job->dispatched < job->spec->children
                    && dut.rd_tile_tag == job->spec->tag && dut.rd_tile_n == NT && dut.rd_tile_k_block == k
                    && unpack<Chunk>(dut.exec_cmd_a) == v.a && dut.exec_cmd_scale == v.sa
                    && dut.exec_cmd_c == k_seed(k) && dut.exec_cmd_c == job->running.d,
                    "bridge used stale guarded A or a C not from its previous accepted rounded tile");
            sub.emplace();
            sub->k = k;
            sub->running.d = dut.exec_cmd_c;
            ++job->dispatched;
            ++bridge_cmds;
        } else {
            require(!dut.exec_cmd_valid && !dut.rd_tile_valid && !dut.pf_push && !dut.fedp_issue,
                    "error from real guarded A caused a B command or any arithmetic");
        }
        a_debt.reset();
        held_a.reset();
    }

    void observe_reader() {
        const bool b_rsp = dut.rd_rsp_valid && dut.rd_rsp_ready;
        require(bool(dut.pf_push) == b_rsp, "true clean B response did not exactly pair with real prefetch");
        prefetch_highwater = std::max(prefetch_highwater, unsigned(dut.pf_occupancy));
        require(dut.pf_occupancy <= 1 && !(dut.pf_push && dut.pf_pop), "shared path staged extra B tiles");
        if (dut.pf_pop) {
            require(sub && sub->pf_in && sub->reader_taken && !sub->pf_out,
                    "prefetch popped before actual B receipt or popped twice");
            sub->pf_out = true;
            ++prefetch_pop;
        }
        if (!b_rsp) return;
        require(job && sub && !read && sub->requested == 9u && sub->retired == 9u && !sub->reader_taken,
                "B reader terminal escaped its nine real guarded reads");
        require(dut.rd_rsp_job_tag == JobTag && dut.rd_rsp_tile_tag == job->spec->tag
                && dut.rd_rsp_tile_n == NT && dut.rd_rsp_k_block == sub->k
                && dut.rd_rsp_status == 0 && !dut.rd_rsp_corrected,
                "actual B echo or independent no-B-correction invariant failed");
        TileB b{};
        uint64_t scales = 0;
        for (unsigned col = 0; col < Columns; ++col) {
            const unsigned idx = block(sub->k, col);
            std::copy_n(f.planes.weights.begin() + Chunk * idx, Chunk, b.begin() + Chunk * col);
            scales |= uint64_t(f.planes.scales.at(idx)) << (8 * col);
        }
        require(unpack<Columns * Chunk>(dut.rd_rsp_b_tile) == b && dut.rd_rsp_scale_b == scales,
                "real B byte/scales changed through the shared guard");
        sub->pf_in = dut.pf_push;
        sub->reader_taken = true;
        prefetch_push += dut.pf_push;
    }

    void observe_fedp() {
        require(dut.group_issue == dut.fedp_issue && !(dut.fedp_issue && dut.fedp_return),
                "non-atomic group issue or borrowed same-edge arithmetic result");
        if (dut.fedp_issue) {
            require(sub && sub->pf_out && !sub->fedp_owed && sub->issues == sub->returns
                    && sub->issues < Groups && dut.fedp_controls_ok,
                    "FEDP issued without actual matched A and B or previous accepted result");
            const unsigned g = sub->issues;
            const auto a = operand(f, sub->k, g);
            const auto c_expected = g ? Known.at(sub->k - First).fp.at(g - 1).d : k_seed(sub->k);
            require(dut.issue_group == g && dut.issue_last == (g + 1 == Groups)
                    && dut.issue_a == a.wide_a && dut.issue_b == a.wide_b
                    && dut.issue_scale_a == a.sa && dut.issue_scale_b == a.sb
                    && dut.issue_c == c_expected && dut.issue_c == sub->running.d,
                    "actual raw guarded A/B codes/scales, ordinal or real C feedback mismatch");
            sub->fedp_owed = g;
            ++sub->issues;
            ++fedp_issue;
            raw_lanes += 16;
        }
        if (!dut.fedp_return) return;
        require(job && sub && sub->fedp_owed && *sub->fedp_owed == sub->returns
                && !dut.exec_rsp_valid && !dut.rsp_valid, "arithmetic terminal preceded true FEDP result edge");
        const Fp got{dut.returned_d, dut.returned_flags};
        const unsigned index = sub->k - First;
        require(got == Known.at(index).fp.at(sub->returns) && got == golden.at(index).at(sub->returns),
                "actual FP32/flags differ from literal and ExactWideAcc oracle");
        sub->running.d = got.d;
        sub->running.flags |= got.flags;
        sub->fedp_owed.reset();
        ++sub->returns;
        ++fedp_return;
        ++fedp_by_case[job->spec->which];
        ++exact_fp32;
    }

    void observe_bridge() {
        require(bool(dut.serial_result) == bool(dut.exec_rsp_fire),
                "successful bridge response did not coincide with actual serial transfer");
        if (!dut.exec_rsp_valid) return;
        require(job && sub && sub->reader_taken && !read && !a_debt && !dut.a_req_valid && !dut.rsp_valid,
                "next A or outer terminal advanced ahead of the true bridge result");
        require(dut.exec_rsp_job == JobTag && dut.exec_rsp_tile == job->spec->tag && dut.exec_rsp_n == NT
                && dut.exec_rsp_k == sub->k && dut.exec_rsp_col == Col && dut.exec_rsp_status == 0
                && !dut.exec_rsp_corrected, "bridge status, saved owner, or B-only correction mismatch");
        const Fp got{dut.exec_rsp_d, dut.exec_rsp_flags};
        require(sub->pf_in && sub->pf_out && !sub->fedp_owed && sub->issues == Groups && sub->returns == Groups
                && got == sub->running && got.d == Known.at(sub->k - First).fp.back().d
                && dut.serial_d == got.d && dut.serial_flags == got.flags,
                "bridge result did not originate in four exact, already-rounded FEDP transfers");
        if (!dut.exec_rsp_fire) return;
        job->running.d = got.d;
        job->running.flags |= got.flags;
        ++job->completed_children;
        ++bridge_results;
        sub.reset();
    }

    Response response() const {
        return {dut.rsp_job_tag, dut.rsp_reduce_tag, dut.rsp_tile_n, dut.rsp_col, dut.rsp_first_k_block,
                dut.rsp_k_block_count, dut.rsp_failed_k_block, dut.rsp_completed_count, dut.rsp_status,
                bool(dut.rsp_reader_corrected), {dut.rsp_d_fp32, dut.rsp_flags}};
    }

    void observe_result() {
        const auto got = response();
        if (held) require(dut.rsp_valid && got == *held, "held real outer result changed");
        if (!dut.rsp_valid) {
            require(got == Response{}, "invalid terminal leaked partial or stale data");
            return;
        }
        require(job && !a_debt && !sub && !read && !dut.a_rsp_valid && !dut.exec_rsp_valid
                && !dut.a_req_valid && !dut.rd_tile_valid && !dut.fedp_return
                && !dut.release_fire && !dut.reduce_ready && !dut.release_ready,
                "whole result bypassed true native A/B or arithmetic debt");
        const auto& c = *job->spec;
        require(job->demands == c.a_requests && job->echoes == c.a_requests
                && job->dispatched == c.children && job->completed_children == c.children,
                "source failure allowed a B or a later demand or misreported actual prefix");
        const bool okay = c.which == Good;
        const Response expected{JobTag, c.tag, NT, Col, First, Count, c.failed, c.completed, c.status(),
                                false, okay ? Fp{0xc1000000, 1} : Fp{0, 0}};
        require(got == expected, "wrong retained ownership, source failure/prefix, or successful D/flags");
        if (okay)
            require(got.fp == job->running && !got.corrected, "A correction leaked into B correction or wrong accumulated D");
        else if (c.which == Media)
            require(job->running == Fp{0x4b800002, 1}, "media failure did not have actual first-K arithmetic prefix");
        else
            require(job->running == Fp{SeedC, 0}, "selected padding failure performed unexpected arithmetic");

        if (!dut.rsp_ready) {
            held = got;
            return;
        }
        ++runs[c.which];
        b_corrected += got.corrected;
        held.reset();
        job.reset();
    }

    void observe_guard() {
        for (unsigned i = 0; i < ReadPort; ++i) {
            if (bit(dut.guard_accept | dut.guard_retire, i)) require(publisher_running, "publisher activity escaped acquisition");
            pub_accepts[i] += bit(dut.guard_accept, i);
            pub_retires[i] += bit(dut.guard_retire, i);
        }
        require(!(dut.guard_errors & 31u), "publisher had unexpected modeled guard fault");
        const bool b_rsp = bit(dut.guard_retire, ReadPort), a_rsp = bit(dut.guard_retire, APort);
        require(!(a_rsp && b_rsp), "scalar model unexpectedly observed simultaneous A and B retirements");
        if (a_rsp || b_rsp) {
            const unsigned client = a_rsp ? APort : ReadPort;
            require(read && read->client == client && read->acknowledged,
                    "client retire lacks its exact accepted guard/native token");
            require(bit(dut.guard_errors, client) == read->error, "actual guard media error disagrees with injected ACK");
            Beat expected = read->error ? Beat{} : image.at(read->beat);
            if (read->bad_padding) expected.at((a_addr(read->index) % BeatBytes) + 17) = 0xa5;
            if (a_rsp) {
                require(a_debt && a_debt->id.k == read->index && !a_debt->guard_completed
                        && dut.a_read_rsp_op == 0 && dut.a_read_rsp_tag == read->tag
                        && dut.a_read_rsp_corrected == read->corrected
                        && unpack<BeatBytes>(dut.a_read_rsp_data) == expected,
                        "p6 return did not carry exact guarded real encoded A or zero read failure");
                a_debt->guard_completed = true;
                ++p6_returns;
            } else {
                require(sub && dut.read_rsp_op == 0 && dut.read_rsp_tag == read->tag && !dut.read_rsp_corrected
                        && unpack<BeatBytes>(dut.read_rsp_data) == expected,
                        "p5 B returned wrong corrected/ordinary peer data");
                ++sub->retired;
                ++p5_returns;
            }
            read.reset();
        }

        const bool b_req = bit(dut.guard_accept, ReadPort), a_req = bit(dut.guard_accept, APort);
        require(!(a_req && b_req), "scalar reducer produced simultaneous A and B client admissions");
        if (a_req) {
            require(job && a_debt && !sub && !read && !a_debt->guard_completed
                    && dut.a_read_req_op == 0 && dut.a_read_req_tag == p6_reads && !dut.a_read_req_strobe
                    && unpack<BeatBytes>(dut.a_read_req_data) == Beat{},
                    "p6 did not issue a real single read per actual A request with its local token");
            const unsigned k = a_debt->id.k;
            require(k >= First && k < First + Count && a_addr(k) == AAddresses.at(k - First)
                    && dut.a_read_req_beat == a_addr(k) / BeatBytes,
                    "p6 acquired narrowed/wrong address or did not preserve accepted A lease base");
            const auto status = job->spec->a_status(k);
            read = Read{APort, k, dut.a_read_req_beat, p6_reads, status == AReadError,
                        job->spec->a_corrected(k), status == APadError};
            ++p6_reads;
            ++a_by_case[job->spec->which];
        }
        if (b_req) {
            require(job && sub && !a_debt && !read && sub->requested <= Columns && sub->requested == sub->retired
                    && dut.read_req_op == 0 && dut.read_req_tag == sub->requested
                    && !dut.read_req_strobe && unpack<BeatBytes>(dut.read_req_data) == Beat{},
                    "p5 B started without true A, or duplicate/incorrect guard transaction");
            const unsigned part = sub->requested;
            const unsigned beat = byte_address(sub->k, part) / BeatBytes;
            require(dut.read_req_beat == beat && beat == LiteralBeats.at(sub->k - First).at(part),
                    "B reader stripe/address order differed from published fixture");
            read = Read{ReadPort, part, beat, part, false, false, false};
            ++sub->requested;
            ++p5_reads;
            ++b_by_case[job->spec->which];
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
        Code data = write ? c.data : memory[beat];
        bool error = false;
        unsigned client = 0;
        if (!publisher_running) {
            require(job && read && !read->issued && read->beat == beat,
                    "physical operation had no actual A/B guard operation at this beat and lane");
            client = read->client;
            if (client == APort) p6_writes += write;
            else p5_writes += write;
            require(!write && (client == APort || client == ReadPort),
                    "guarded A or B attempted a modeled memory write");
            read->issued = true;
            error = read->error;
            if (read->bad_padding) {
                require(client == APort && read->index == First && beat == 88 && !error,
                        "wrong selected padding witness address");
                auto valid = image.at(beat);
                valid.at(49) = 0xa5; // selected upper half +17, not its neighbor or scale
                data = encoded(valid);
            } else if (read->corrected) {
                require(client == APort && read->index == First && beat == 88 && !error,
                        "correction did not hit the first raw A byte of selected K1");
                data[9] ^= uint32_t{1} << 2; // SECDED word4 pos3, A low nibble 02 -> 03 if unrepaired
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
                && dut.phy_cpl_token[lane] == pending[lane]->token,
                "modeled PHY completion lane/token differs from the actual accepted CAS");
        const auto q = *pending[lane];
        if (q.client == APort || q.client == ReadPort) {
            require(job && read && read->client == q.client && read->issued && !read->acknowledged
                    && read->beat == q.beat && !q.write && q.error == read->error,
                    "native PHY ACK had no exact pending A/B owner");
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
        dut.pub_cmd_a_base = 0x1a00; // only the A base from joint launch may drive later p6
        dut.eval();
        wait([&] { return dut.pub_valid; }, "genuine publisher did not produce its descriptor");
        const Publication expected{JobTag, 0, 1, BBase, BBytes, MXBase, MXBytes, true, false};
        for (unsigned i = 0; i < Hold; ++i) {
            require(dut.pub_valid && !dut.pub_ready && !dut.lease_valid && !dut.reduce_ready
                    && publication() == expected, "reader or execution ready before real captured publication");
            step();
            ++publication_holds;
        }
        const std::array<unsigned, ReadPort> pub_total{174, 120, 120, 18, 15};
        require(!pending[0] && !pending[1] && publication() == expected && pub_accepts == pub_total && pub_retires == pub_total
                && pub_reads == std::array<unsigned, Lanes>{226, 221} && pub_writes == std::array<unsigned, Lanes>{132, 123},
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
                && !dut.reader_fault && !dut.a_source_fault && !dut.exec_fault && !dut.reduce_fault,
                "unexpected protocol diagnostic in matched A/B media and padding cases");
        observe_admission();
        observe_source();
        observe_reader();
        observe_fedp();
        observe_bridge();
        observe_result();
        observe_guard();
        if (dut.release_fire) {
            require(release_allowed && !job && !a_debt && !sub && !read && !held_a && !dut.rsp_valid
                    && dut.release_valid && dut.release_ready && dut.reduce_valid && !dut.reduce_ready
                    && offered == &QueuedAfterRelease, "joint lease release consumed while A/B owner or result owed");
            ++releases;
        }
        for (unsigned lane = 0; lane < Lanes; ++lane) {
            if (bit(dut.phy_cpl_valid & dut.phy_cpl_ready, lane)) acknowledge(lane);
            if (stalled_phy[lane])
                require(bit(dut.phy_cmd_valid, lane) && physical(lane) == *stalled_phy[lane],
                        "actual PHY command changed under modeled transport backpressure");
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
        dut.reduce_valid = 1;
        dut.reduce_tag = c.tag;
        dut.reduce_tile_n = NT;
        dut.reduce_col = Col;
        dut.reduce_first_k_block = First;
        dut.reduce_k_block_count = Count;
        dut.reduce_c_fp32 = SeedC;
        dut.eval();
    }

    void execute(const Case& c, const Case& next) {
        require(dut.lease_valid && dut.lease_status == 0 && dut.reduce_ready && dut.reduce_valid && offered == &c
                && !job && !sub && !a_debt && !read && !dut.rsp_valid,
                "did not begin from one actual previously acquired A/B lease");
        step();

        if (c.which == Good) {
            dut.a_rsp_forward = 0;
            dut.release_valid = 1;
        }
        offer(next);
        if (c.which == Good) {
            wait([&] { return dut.a_rsp_valid; }, "genuine corrected A result did not reach hold");
            const auto a = a_response();
            require(a.id == AKey{JobTag, c.tag, First} && a.corrected && !a.error,
                    "the hold was not the real A-only correction on first selected K");
            for (unsigned i = 0; i < Hold; ++i) {
                require(dut.a_rsp_valid && !dut.a_rsp_ready && a_response() == a && dut.release_valid
                        && !dut.release_ready && !dut.rsp_valid && !dut.rd_tile_valid && !dut.exec_cmd_valid
                        && !bit(dut.guard_accept, ReadPort), "withheld real A response caused early B or lease release");
                step();
                ++a_holds;
            }
            dut.a_rsp_forward = 1;
            dut.eval();
        }

        wait([&] { return dut.rsp_valid; }, "real transactions did not produce a terminal");
        const auto r = response();
        for (unsigned i = 0; i < Hold; ++i) {
            require(dut.rsp_valid && !dut.rsp_ready && response() == r && !dut.release_ready
                    && !dut.reduce_ready && !dut.a_req_valid && !dut.rd_tile_valid && !dut.a_rsp_valid
                    && dut.reduce_valid && dut.reduce_tag == next.tag && dut.reduce_tile_n == NT
                    && dut.reduce_col == Col && dut.reduce_first_k_block == First
                    && dut.reduce_k_block_count == Count && dut.reduce_c_fp32 == SeedC,
                    "held result or waiting next tagged sequence changed");
            if (c.which == Good) {
                require(dut.release_valid && !dut.release_fire, "test dropped its actual held release");
                ++release_holds;
            }
            step();
            ++result_holds;
            ++queued_holds;
        }

        dut.rsp_ready = 1;
        dut.eval();
        require(dut.rsp_valid && response() == r && !dut.reduce_ready && !dut.release_fire && !dut.a_req_valid,
                "taking last result refilled or released on the same clock");
        step();
        dut.rsp_ready = 0;
        release_allowed = c.which == Good;
        dut.eval();
        require(!job && !sub && !a_debt && !read && !held && !held_a && !dut.rsp_valid
                && bool(dut.reduce_ready) == !release_allowed,
                "true result did not retire once, or idle release lacked priority");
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
        std::cerr << "FAIL de_fp4_b_k_tile_reduce_guarded_a " << error.what() << '\n';
        return 1;
    }
    return 0;
}

// SPDX-License-Identifier: Apache-2.0
#include "Vtb_de_fp4_b_k_tile_reduce_top.h"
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
constexpr unsigned Source = 0x003e, BBase = 0x0810, RawBase = 0x12c9, MXBase = 0x1400;
constexpr unsigned FrameBytes = 1382, BBytes = 16 * Blocks, RawBytes = Blocks, MXBytes = 4 * Blocks;
constexpr unsigned JobTag = 0x62, ReadPort = 5, Hold = 8;
constexpr uint64_t CycleLimit = 60000;
constexpr unsigned NT = 1, Col = 3, First = 1, Count = 3;
constexpr uint32_t SeedC = 0x4b800002;
enum Status : unsigned { Ok = 0, ReadError = 4, BadRange = 8, ASourceError = 9, AProtocolError = 10 };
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

// Ordered little-endian byte groups. A is served only by the independent
// request/response provider; B and its scale are encoded into actual AF4S.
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
    Bytes frame, metadata;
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

struct Case {
    unsigned tag, count, status, failed, completed, a_requests, children;
    bool early_a = false;
};

constexpr std::array<Case, 6> Cases{{
    {0x31, 0xffff, BadRange,       First,     0, 0, 0}, // widened end: 1 + 65535, not zero
    {0x4d, Count,  ASourceError,   First,     0, 1, 0},
    {0x68, Count,  AProtocolError, First,     0, 1, 0, true},
    {0x77, Count,  AProtocolError, First,     0, 1, 0},
    {0x96, Count,  ReadError,      First + 1, 1, 2, 2},
    {0xd3, Count,  Ok,             0,         3, 3, 3},
}};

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
    uint64_t due;
    bool wrong_sent = false;
};

struct Read {
    unsigned index, beat;
    bool error, corrected, issued = false, acknowledged = false;
};

struct Job {
    const Case* spec;
    unsigned demands = 0, echoes = 0, dispatched = 0, completed_children = 0, good = 0;
    Fp running{SeedC, 0};
    bool corrected = false, early_a_taken = false;
};

struct Subtile {
    unsigned k;
    bool error;
    uint32_t c;
    unsigned requested = 0, retired = 0, issues = 0, returns = 0;
    bool reader_taken = false, pf_in = false, pf_out = false, corrected = false;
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
    unsigned beat, token;
    uint64_t due;
    bool read_client, write, error;
    Code data;
    bool operator==(const Pending&) const = default;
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
        dut.reduce_valid = 0;
        dut.rsp_ready = 0;
        dut.a_req_ready = 0;
        dut.a_rsp_valid = 0;
        dut.a_rsp_error = 0;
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
                && !dut.a_req_valid && !dut.reduce_fault, "lease or request present after reset");
    }

    void run() {
        // Sustained early offer cannot outrun the actual held publication.
        offer(Cases.front());
        real_publication();
        for (const auto& c : Cases) execute(c);

        require(dut.release_valid && dut.reduce_valid && dut.release_ready && !dut.reduce_ready
                && dut.lease_valid && !job && !sub && !a_debt && !read && dut.release_fire,
                "a waiting run stole the idle edge reserved for true lease release");
        step();
        dut.release_valid = 0;
        dut.eval();
        for (unsigned i = 0; i < Hold; ++i) {
            require(!dut.lease_valid && !dut.reduce_ready && !dut.release_ready && !dut.rsp_valid,
                    "closed lease allowed a queued run or fabricated terminal");
            step();
        }
        verify_memory();

        require(publications == 1 && publication_holds == Hold && publisher_phy_returns == 702
                && pub_reads == std::array<unsigned, Lanes>{226, 221}
                && pub_writes == std::array<unsigned, Lanes>{132, 123},
                "incomplete or changed actual publication fixture");
        require(outer_runs == 6 && outcomes == std::array<unsigned, 11>{1,0,0,0,1,0,0,0,1,1,2}
                && a_requests == 8 && a_matches == 8 && a_wrong == 1 && a_early == 1 && a_early_req_holds == 3
                && a_req_holds == Hold && a_debt_holds == Hold,
                "missing unique whole-run outcomes and independent A proof");
        require(bridge_cmds == 5 && bridge_results == 5 && bridge_successes == 4
                && p5_reads == 45 && p5_returns == 45 && p5_phy == std::array<unsigned, Lanes>{21,24}
                && p5_writes == 0 && inner_corrected == 2 && outer_corrected == 1,
                "wrong native reader counts, correction, or failed-prefix termination");
        require(prefetch_push == 4 && prefetch_pop == 4 && prefetch_highwater == 1
                && fedp_issue == 16 && fedp_return == 16 && exact_fp32 == 16 && raw_lanes == 256
                && result_holds == Cases.size() * Hold && outer_release_block == Hold && outer_release_fires == 1
                && !job && !sub && !a_debt && !read && !pending[0] && !pending[1] && dut.reduce_fault,
                "missing exact FEDP result, terminal/lease hold, or outstanding traffic");
        dut.final();
    }

    void report() const {
        std::cout << "PASS de_fp4_b_k_tile_reduce checks=" << checks << " cycles=" << cycles
                  << " frame_bytes=" << f.frame.size() << " publications=" << publications
                  << " publication_holds=" << publication_holds
                  << " publisher_guard=" << std::accumulate(pub_retires.begin(), pub_retires.end(), 0u)
                  << " publisher_phy_returns=" << publisher_phy_returns
                  << " publisher_phy0=" << pub_reads[0] + pub_writes[0]
                  << " publisher_phy1=" << pub_reads[1] + pub_writes[1]
                  << " outer_runs=" << outer_runs
                  << " status_range=" << outcomes[BadRange] << " status_a=" << outcomes[ASourceError]
                  << " status_protocol=" << outcomes[AProtocolError] << " status_real_b=" << outcomes[ReadError]
                  << " status_success=" << outcomes[Ok]
                  << " a_requests=" << a_requests << " a_matches=" << a_matches << " a_wrong=" << a_wrong
                  << " a_early=" << a_early << " a_early_req_holds=" << a_early_req_holds
                  << " a_req_holds=" << a_req_holds << " a_debt_holds=" << a_debt_holds
                  << " bridge_cmds=" << bridge_cmds << " bridge_results=" << bridge_results
                  << " bridge_successes=" << bridge_successes
                  << " p5_reads=" << p5_reads << " p5_returns=" << p5_returns
                  << " p5_phy0=" << p5_phy[0] << " p5_phy1=" << p5_phy[1] << " p5_writes=" << p5_writes
                  << " inner_corrected=" << inner_corrected << " outer_corrected=" << outer_corrected
                  << " prefetch_push=" << prefetch_push << " prefetch_pop=" << prefetch_pop
                  << " prefetch_highwater=" << prefetch_highwater
                  << " fedp_issue=" << fedp_issue << " fedp_return=" << fedp_return
                  << " exact_fp32=" << exact_fp32 << " raw_lanes=" << raw_lanes
                  << " result_holds=" << result_holds << " outer_release_block=" << outer_release_block
                  << " outer_release_fires=" << outer_release_fires << '\n';
    }

private:
    Vtb_de_fp4_b_k_tile_reduce_top dut;
    const Fixture& f;
    const Oracle& golden;
    Image image{};
    std::array<Code, Beats> memory{};
    std::array<std::array<std::optional<unsigned>, 8>, Lanes> rows{};
    std::array<std::optional<Pending>, Lanes> pending{};
    std::array<std::optional<Physical>, Lanes> stalled_phy{};
    std::array<unsigned, ReadPort> pub_accepts{}, pub_retires{};
    std::array<unsigned, Lanes> pub_reads{}, pub_writes{}, p5_phy{};
    std::array<unsigned, 11> outcomes{};

    const Case* offered = nullptr;
    std::optional<Job> job;
    std::optional<ADebt> a_debt;
    std::optional<AKey> stalled_a_req;
    std::optional<Subtile> sub;
    std::optional<Read> read;
    std::optional<Response> held;
    bool publisher_running = false, expected_sticky = false, allow_release = false;

    uint64_t cycles = 0, checks = 0;
    unsigned publications = 0, publication_holds = 0, publisher_phy_returns = 0, outer_runs = 0;
    unsigned a_requests = 0, a_matches = 0, a_wrong = 0, a_early = 0, a_early_req_holds = 0;
    unsigned a_req_holds = 0, a_debt_holds = 0;
    unsigned bridge_cmds = 0, bridge_results = 0, bridge_successes = 0;
    unsigned p5_reads = 0, p5_returns = 0, p5_writes = 0, inner_corrected = 0, outer_corrected = 0;
    unsigned prefetch_push = 0, prefetch_pop = 0, prefetch_highwater = 0;
    unsigned fedp_issue = 0, fedp_return = 0, exact_fp32 = 0, raw_lanes = 0;
    unsigned result_holds = 0, outer_release_block = 0, outer_release_fires = 0;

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
            require(memory[beat] == encoded(image[beat]), "stored source, planes, padding or adjacent bytes differ");
    }

    void drive_a() {
        const bool stall = job && job->spec->status == Ok && job->demands == 0 && a_req_holds < Hold;
        const bool early_stall = job && job->spec->early_a && !job->demands && a_early_req_holds < 3;
        dut.a_req_ready = !a_debt && !stall && !early_stall;
        dut.a_rsp_valid = 0;
        dut.a_rsp_error = 0;
        if (early_stall && !job->early_a_taken) {
            // Same tuple as the future legal return, but offered BEFORE
            // even accepting the demand. It must never pay the true debt.
            dut.a_rsp_valid = 1;
            dut.a_rsp_job_tag = JobTag;
            dut.a_rsp_reduce_tag = job->spec->tag;
            dut.a_rsp_k_block = First;
            dut.a_rsp_scale = 0xff;
            for (unsigned w = 0; w < Chunk / 4; ++w)
                dut.a_rsp_packed[w] = 0xf1a50017u;
            return;
        }
        if (!a_debt || a_debt->due > cycles) return;
        require(job && a_debt->id.k >= First && a_debt->id.k < First + Count,
                "A provider received an unowned or out-of-fixture request");
        const bool wrong = job->spec->status == AProtocolError && !a_debt->wrong_sent;
        const auto& v = Known.at(a_debt->id.k - First);
        dut.a_rsp_valid = 1;
        dut.a_rsp_job_tag = a_debt->id.job;
        dut.a_rsp_reduce_tag = a_debt->id.tag ^ (wrong ? 0x80u : 0u);
        dut.a_rsp_k_block = a_debt->id.k;
        dut.a_rsp_error = wrong || job->spec->status == ASourceError;
        dut.a_rsp_scale = wrong ? 0xffu : v.sa;
        for (unsigned w = 0; w < v.a.size() / 4; ++w) {
            uint32_t word = 0;
            for (unsigned i = 0; i < 4; ++i) word |= uint32_t(v.a[w * 4 + i]) << (8 * i);
            dut.a_rsp_packed[w] = wrong ? 0xdeadbeefu : word;
        }
    }

    void observe_admission() {
        if (job) require(dut.lease_valid && !dut.reduce_ready && !dut.release_ready && !dut.release_fire,
                         "a sequence lost its real reader lease or allowed refill before outer retirement");
        if (publisher_running)
            require(!dut.lease_valid && !dut.reduce_ready && !dut.a_req_valid && !dut.rd_tile_valid,
                    "sequence traffic preceded the accepted real publisher descriptor");

        if (!(dut.reduce_valid && dut.reduce_ready)) return;
        require(!job && !sub && !a_debt && !read && !held && !allow_release && offered
                && dut.lease_valid && dut.lease_status == 0 && !dut.rsp_valid
                && !dut.a_req_valid && !dut.rd_tile_valid,
                "admission used an invalid/freed lease or borrowed an unowned child event");
        require(dut.reduce_tag == offered->tag && dut.reduce_tile_n == NT && dut.reduce_col == Col
                && dut.reduce_first_k_block == First && dut.reduce_k_block_count == offered->count
                && dut.reduce_c_fp32 == SeedC, "bench sent a different run than the one scored");
        job.emplace(Job{offered});
        ++outer_runs;
    }

    AKey req_key() const { return {dut.a_req_job_tag, dut.a_req_reduce_tag, dut.a_req_k_block}; }
    AKey response_key() const { return {dut.a_rsp_job_tag, dut.a_rsp_reduce_tag, dut.a_rsp_k_block}; }

    void observe_a() {
        if (stalled_a_req)
            require(dut.a_req_valid && req_key() == *stalled_a_req, "A demand changed while provider withheld ready");
        if (dut.a_req_valid) {
            require(job && !a_debt && !sub && job->demands == job->completed_children
                    && job->demands < job->spec->a_requests
                    && req_key() == AKey{JobTag, job->spec->tag, First + job->demands}
                    && !dut.exec_rsp_fire && !dut.rsp_valid,
                    "A demand was borrowed early, skipped/repeated K, or survived a terminal prefix");
            if (dut.a_req_ready) {
                stalled_a_req.reset();
                a_debt = ADebt{req_key(), cycles + 3, job->early_a_taken};
                ++job->demands;
                ++a_requests;
            } else {
                stalled_a_req = req_key();
                if (job->spec->early_a) {
                    require(!job->demands && !dut.exec_cmd_valid && !dut.rd_tile_valid && !dut.rsp_valid,
                            "pre-admission A created work or a terminal while the demand was held");
                    ++a_early_req_holds;
                } else {
                    require(job->spec->status == Ok && !job->demands && dut.release_valid
                            && !dut.release_ready && !dut.release_fire, "release escaped independent A-provider backpressure");
                    ++a_req_holds;
                    ++outer_release_block;
                }
            }
        }

        if (a_debt && a_debt->wrong_sent && cycles < a_debt->due) {
            require(!dut.a_rsp_valid && !dut.exec_cmd_valid && !dut.rd_tile_valid && !dut.rsp_valid
                    && !dut.pf_push && !dut.fedp_issue, "foreign A echo paid debt before its genuine match");
            if (!job->spec->early_a) ++a_debt_holds;
        }

        const bool fire = dut.a_rsp_valid && dut.a_rsp_ready;
        const bool matched = fire && a_debt && response_key() == a_debt->id;
        const bool child = matched && !a_debt->wrong_sent && !dut.a_rsp_error;
        require(bool(dut.exec_cmd_fire) == child
                && bool(dut.exec_cmd_fire) == (dut.rd_tile_valid && dut.rd_tile_ready),
                "clean owned A, unchanged bridge, and real reader tile must accept together");

        if (!fire) return;
        if (!a_debt) {
            require(job && job->spec->early_a && !job->early_a_taken && !job->demands
                    && dut.a_req_valid && !dut.a_req_ready && !dut.a_rsp_error
                    && response_key() == AKey{JobTag, job->spec->tag, First}
                    && !dut.exec_cmd_valid && !dut.rd_tile_valid && !dut.rsp_valid,
                    "isolated early echo was not before real A admission");
            job->early_a_taken = true;
            expected_sticky = true;
            ++a_early;
            return;
        }
        require(job && !sub && !dut.rsp_valid
                && !dut.a_req_valid && job->echoes + 1 == job->demands,
                "provider accepted without a single existing A debt");
        if (!matched) {
            require(job->spec->status == AProtocolError && !a_debt->wrong_sent && dut.a_rsp_error
                    && response_key() == AKey{JobTag, job->spec->tag ^ 0x80u, First},
                    "diagnostic used a different echo than the one explicitly injected");
            expected_sticky = true;
            a_debt->wrong_sent = true;
            a_debt->due = cycles + Hold + 1;
            ++a_wrong;
            return;
        }

        ++job->echoes;
        ++a_matches;
        const unsigned k = a_debt->id.k;
        const auto& vec = Known.at(k - First);
        require(unpack<Chunk>(dut.a_rsp_packed) == vec.a && dut.a_rsp_scale == vec.sa
                && bool(dut.a_rsp_error) == (job->spec->status == ASourceError),
                "actual matching A offer did not come from the independent provider fixture");
        if (child) {
            require(job->dispatched == job->completed_children && job->dispatched < job->spec->children
                    && dut.rd_tile_tag == job->spec->tag && dut.rd_tile_n == NT && dut.rd_tile_k_block == k
                    && unpack<Chunk>(dut.exec_cmd_a) == vec.a && dut.exec_cmd_scale == vec.sa
                    && dut.exec_cmd_c == k_seed(k) && dut.exec_cmd_c == job->running.d,
                    "bridge used stale A, wrong K, or not the previously accepted rounded D");
            sub.emplace();
            sub->k = k;
            sub->error = job->spec->status == ReadError && k == job->spec->failed;
            sub->c = dut.exec_cmd_c;
            sub->running.d = sub->c;
            ++job->dispatched;
            ++bridge_cmds;
        } else {
            require((job->spec->status == AProtocolError && a_debt->wrong_sent)
                    || (job->spec->status == ASourceError && dut.a_rsp_error),
                    "clean admitted A did not dispatch the real bridge");
        }
        a_debt.reset();
    }

    void observe_reader() {
        const bool reader_result = dut.rd_rsp_valid && dut.rd_rsp_ready;
        require(bool(dut.pf_push) == (reader_result && sub && !sub->error),
                "reader failure, foreign data, or an unaccepted result entered prefetch");
        prefetch_highwater = std::max(prefetch_highwater, unsigned(dut.pf_occupancy));
        require(dut.pf_occupancy <= 1 && !(dut.pf_push && dut.pf_pop),
                "multiple tiles or an unrecorded push/pop in the sole prefetch");
        if (dut.pf_pop) {
            require(sub && sub->reader_taken && sub->pf_in && !sub->pf_out && !sub->error,
                    "prefetch popped stale, failed or unaccepted data");
            sub->pf_out = true;
            ++prefetch_pop;
        }
        if (!reader_result) return;

        require(job && sub && !read && !sub->reader_taken && sub->requested == 9u && sub->retired == 9u,
                "reader terminal arrived without nine genuine admitted/ACKed reads");
        require(dut.rd_rsp_job_tag == JobTag && dut.rd_rsp_tile_tag == job->spec->tag
                && dut.rd_rsp_tile_n == NT && dut.rd_rsp_k_block == sub->k
                && dut.rd_rsp_status == (sub->error ? ReadError : Ok)
                && bool(dut.rd_rsp_corrected) == (!sub->error && sub->k == First),
                "actual reader descriptor, raw error or selected correction changed");

        TileB b{};
        uint64_t scales = 0;
        if (!sub->error) {
            for (unsigned col = 0; col < Columns; ++col) {
                const unsigned idx = block(sub->k, col);
                std::copy_n(f.planes.weights.begin() + Chunk * idx, Chunk, b.begin() + Chunk * col);
                scales |= uint64_t(f.planes.scales.at(idx)) << (8 * col);
            }
        }
        require(unpack<Columns * Chunk>(dut.rd_rsp_b_tile) == b && dut.rd_rsp_scale_b == scales,
                "real reader B tile/scales differed from host bytes, or failure carried data");
        sub->pf_in = dut.pf_push;
        sub->reader_taken = true;
        sub->corrected = dut.rd_rsp_corrected;
        prefetch_push += dut.pf_push;
    }

    void observe_fedp() {
        require(dut.group_issue == dut.fedp_issue && !(dut.fedp_issue && dut.fedp_return),
                "non-atomic group issue or borrowed same-edge FEDP result");
        if (dut.fedp_issue) {
            require(sub && !sub->error && sub->pf_out && !sub->fedp_owed
                    && sub->issues == sub->returns && sub->issues < Groups && dut.fedp_controls_ok,
                    "FEDP issue was unowned, failed B, unordered, or changed format/accumulation controls");
            const unsigned g = sub->issues;
            const auto a = operand(f, sub->k, g);
            const auto c_expected = g ? Known.at(sub->k - First).fp.at(g - 1).d : k_seed(sub->k);
            require(dut.issue_group == g && dut.issue_last == (g + 1 == Groups)
                    && dut.issue_a == a.wide_a && dut.issue_b == a.wide_b
                    && dut.issue_scale_a == a.sa && dut.issue_scale_b == a.sb
                    && dut.issue_c == c_expected && dut.issue_c == sub->running.d,
                    "actual raw lanes, opaque scales, group identity or accepted C feedback mismatch");
            sub->fedp_owed = g;
            ++sub->issues;
            ++fedp_issue;
            raw_lanes += 16;
        }
        if (!dut.fedp_return) return;

        require(sub && !sub->error && sub->fedp_owed && *sub->fedp_owed == sub->returns
                && !dut.exec_rsp_valid && !dut.rsp_valid,
                "FEDP duplicate/unowned result, or terminal before actual final arithmetic");
        const Fp got{dut.returned_d, dut.returned_flags};
        const unsigned index = sub->k - First;
        require(got == Known.at(index).fp.at(sub->returns) && got == golden.at(index).at(sub->returns),
                "actual per-group FP32/flags disagree with literal and exact reference");
        sub->running.d = got.d;
        sub->running.flags |= got.flags;
        sub->fedp_owed.reset();
        ++sub->returns;
        ++fedp_return;
        ++exact_fp32;
    }

    void observe_bridge() {
        require(bool(dut.serial_result) == (dut.exec_rsp_fire && dut.exec_rsp_status == Ok),
                "successful bridge result did not coincide with the genuine serial leaf transfer");
        if (!dut.exec_rsp_valid) return;
        require(job && sub && sub->reader_taken && !read && !dut.rsp_valid && !dut.a_req_valid,
                "bridge signaled early or next K was requested before its old result accepted");
        require(dut.exec_rsp_job == JobTag && dut.exec_rsp_tile == job->spec->tag
                && dut.exec_rsp_n == NT && dut.exec_rsp_k == sub->k && dut.exec_rsp_col == Col
                && dut.exec_rsp_status == (sub->error ? ReadError : Ok)
                && bool(dut.exec_rsp_corrected) == sub->corrected,
                "actual bridge owner or raw status/correction mismatched reader");
        const Fp got{dut.exec_rsp_d, dut.exec_rsp_flags};
        if (sub->error) {
            require(got == Fp{0, 0} && !sub->pf_in && !sub->pf_out && !sub->issues && !sub->returns,
                    "actual B transport failure leaked into the compact prefetch or FEDP");
        } else {
            require(sub->pf_in && sub->pf_out && !sub->fedp_owed
                    && sub->issues == Groups && sub->returns == Groups && got == sub->running
                    && got.d == Known.at(sub->k - First).fp.back().d && dut.serial_d == got.d
                    && dut.serial_flags == got.flags,
                    "bridge result missed already-rounded serial D, flags or its four real return edges");
        }
        if (!dut.exec_rsp_fire) return;
        ++job->completed_children;
        ++bridge_results;
        if (!sub->error) {
            ++job->good;
            ++bridge_successes;
            job->running.d = got.d;
            job->running.flags |= got.flags;
            job->corrected |= sub->corrected;
            inner_corrected += sub->corrected;
        }
        sub.reset();
    }

    Response response() const {
        return {dut.rsp_job_tag, dut.rsp_reduce_tag, dut.rsp_tile_n, dut.rsp_col, dut.rsp_first_k_block,
                dut.rsp_k_block_count, dut.rsp_failed_k_block, dut.rsp_completed_count, dut.rsp_status,
                bool(dut.rsp_reader_corrected), {dut.rsp_d_fp32, dut.rsp_flags}};
    }

    void observe_result() {
        const auto got = response();
        if (held) require(dut.rsp_valid && got == *held, "backpressured outer result changed");
        if (!dut.rsp_valid) {
            require(got == Response{}, "invalid output exposes a stale terminal payload");
            return;
        }
        require(job && !a_debt && !sub && !read && !dut.exec_rsp_valid && !dut.a_req_valid && !dut.rd_tile_valid
                && !dut.fedp_return && !dut.release_fire && !dut.reduce_ready && !dut.release_ready,
                "outer result borrowed genuine child/A debt or permitted early owner refill/release");
        const auto& spec = *job->spec;
        require(job->demands == spec.a_requests && job->echoes == spec.a_requests
                && job->dispatched == spec.children && job->completed_children == spec.children
                && job->good == spec.completed,
                "outer result miscounted A debt, child ACKs or successful K prefix");
        const bool ok = spec.status == Ok;
        const Response expected{JobTag, spec.tag, NT, Col, First, spec.count, spec.failed, spec.completed,
                                spec.status, ok, ok ? Fp{0xc1000000, 1} : Fp{0, 0}};
        require(got == expected, "wrong held outer identity/status/prefix or late FP32/correction payload");
        if (ok) {
            require(got.fp == job->running && got.corrected == job->corrected,
                    "did not merge sticky lane flags and correction into true final D");
        } else if (spec.status == ReadError) {
            require(job->corrected && job->running == Fp{0x4b800002, 1},
                    "failed run did not exercise a genuine corrected, inexact successful prefix");
        } else {
            require(!job->corrected && job->running == Fp{SeedC, 0},
                    "local A/range errors performed child arithmetic");
        }
        if (!dut.rsp_ready) {
            held = got;
            return;
        }
        ++outcomes.at(got.status);
        outer_corrected += got.corrected;
        held.reset();
        job.reset();
    }

    void observe_guard() {
        for (unsigned port = 0; port < ReadPort; ++port) {
            if (bit(dut.guard_accept | dut.guard_retire, port))
                require(publisher_running, "publisher traffic escaped its publication");
            pub_accepts[port] += bit(dut.guard_accept, port);
            pub_retires[port] += bit(dut.guard_retire, port);
        }
        require(!(dut.guard_errors & 31u), "publisher received unexpected guard error");
        if (bit(dut.guard_retire, ReadPort)) {
            require(sub && read && read->acknowledged && dut.read_rsp_op == 0 && dut.read_rsp_tag == read->index
                    && bit(dut.guard_errors, ReadPort) == read->error && dut.read_rsp_corrected == read->corrected,
                    "reader guard response did not follow its matching native PHY token");
            const Beat expected = read->error ? Beat{} : image.at(read->beat);
            require(unpack<BeatBytes>(dut.read_rsp_data) == expected, "physical read bytes, ECC recovery or zero error mismatch");
            ++sub->retired;
            ++p5_returns;
            read.reset();
        }
        if (!bit(dut.guard_accept, ReadPort)) return;
        require(job && sub && !read && sub->requested <= Columns && sub->requested == sub->retired
                && dut.read_req_op == 0 && dut.read_req_tag == sub->requested
                && dut.read_req_strobe == 0 && unpack<BeatBytes>(dut.read_req_data) == Beat{},
                "unexpected native operation, duplicate ordinal, or read without an admitted tile");
        const unsigned index = sub->requested;
        const unsigned beat = byte_address(sub->k, index) / BeatBytes;
        require(dut.read_req_beat == beat && beat == LiteralBeats.at(sub->k - First).at(index),
                "incorrect tile/column stride or high-half scale address");
        read = Read{index, beat, sub->error && index == Columns, sub->k == First && index == Col};
        ++sub->requested;
        ++p5_reads;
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
            require(!write && sub && read && !read->issued && read->beat == beat,
                    "physical operation has no owned sixth-client request");
            read->issued = true;
            error = read->error;
            if (read->corrected) {
                require(sub->k == First && read->index == Col && beat == 46
                        && byte_address(sub->k, read->index) % BeatBytes == 16,
                        "wanted the selected K1 first nibble, not a reused beat at other K");
                data[4] ^= uint32_t{1} << 18; // SECDED word2 pos3, actual selected 02 -> 03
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
            require(sub && read && read->issued && !read->acknowledged && read->beat == q.beat
                    && !q.write && q.error == read->error, "PHY reply has no matching active native read debt");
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
        require(dut.pub_cmd_ready && !dut.reduce_ready && !dut.lease_valid, "publisher or reader gate not initially idle");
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
        drive_a();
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
                && !dut.reader_fault && !dut.exec_fault && bool(dut.reduce_fault) == expected_sticky,
                "unexpected physical/reader/executor/outer diagnosis");
        observe_admission();
        if (!job || !job->spec->children)
            require(!dut.exec_cmd_valid && !dut.rd_tile_valid && !dut.exec_rsp_valid
                    && !dut.pf_push && !dut.pf_pop && !dut.fedp_issue && !dut.fedp_return,
                    "unowned, range, or A-only case offered a downstream operation");
        observe_a();
        observe_reader();
        observe_fedp();
        observe_bridge();
        observe_result();
        observe_guard();
        if (dut.release_fire) {
            require(allow_release && !job && !a_debt && !sub && !read && !dut.rsp_valid
                    && dut.release_valid && dut.release_ready && dut.reduce_valid && !dut.reduce_ready,
                    "release escaped while a sequence or terminal was still owned");
            ++outer_release_fires;
        }
        for (unsigned lane = 0; lane < Lanes; ++lane) {
            if (bit(dut.phy_cpl_valid & dut.phy_cpl_ready, lane)) acknowledge(lane);
            if (stalled_phy[lane])
                require(bit(dut.phy_cmd_valid, lane) && physical(lane) == *stalled_phy[lane],
                        "native command changed while modeled PHY was stalled");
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
        dut.reduce_k_block_count = c.count;
        dut.reduce_c_fp32 = SeedC;
        dut.eval();
    }

    void execute(const Case& c) {
        require(dut.lease_valid && dut.lease_status == 0 && !job && !sub && !dut.rsp_valid,
                "new test lacked its one accepted publication, or previous work escaped");
        offer(c);
        require(dut.reduce_ready, "idle true lease did not accept a sequence");
        step();
        if (c.status == Ok) {
            // Both remain valid from the first A gap to the last outer
            // completion. Idle release must beat the different queued command.
            dut.release_valid = 1;
            offer(Cases.front());
        } else {
            dut.reduce_valid = 0;
            dut.reduce_tag = 0xee;
            dut.reduce_tile_n = 2;
            dut.reduce_col = 7;
            dut.reduce_first_k_block = 0;
            dut.reduce_k_block_count = 1;
            dut.reduce_c_fp32 = 0x7fc00000;
            dut.eval();
        }

        wait([&] { return dut.rsp_valid; }, "no outer terminal after required true acceptances");
        const auto r = response();
        for (unsigned i = 0; i < Hold; ++i) {
            require(dut.rsp_valid && !dut.rsp_ready && response() == r
                    && !dut.release_ready && !dut.reduce_ready && !dut.a_req_valid
                    && !dut.exec_cmd_valid && !dut.rd_tile_valid
                    && (!dut.reduce_valid || (dut.reduce_tag == Cases.front().tag && dut.reduce_k_block_count == 0xffff)),
                    "held response altered or admitted queued next A/B/reduce/release");
            step();
            ++result_holds;
        }

        dut.rsp_ready = 1;
        dut.eval();
        require(dut.rsp_valid && response() == r && !dut.reduce_ready && !dut.release_fire && !dut.a_req_valid,
                "taking last result refilled or released on the same edge");
        step();
        dut.rsp_ready = 0;
        allow_release = c.status == Ok;
        dut.eval();
        require(!job && !sub && !a_debt && !read && !dut.rsp_valid
                && bool(dut.reduce_ready) == !allow_release,
                "outer result did not retire exactly once or idle release lacked priority");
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
        std::cerr << "FAIL de_fp4_b_k_tile_reduce " << error.what() << '\n';
        return 1;
    }
    return 0;
}

// SPDX-License-Identifier: Apache-2.0
#include "Vtb_de_fp4_b_tile_execute_top.h"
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
constexpr unsigned FrameBytes = 1387, BBytes = 16 * Blocks, RawBytes = Blocks, MXBytes = 4 * Blocks;
constexpr unsigned JobTag = 0x62, ReadPort = 5, Hold = 8;
constexpr uint64_t CycleLimit = 60000;
enum Status : unsigned { Ok = 0, BadGeometry = 2, ReadError = 4, BadPadding = 5, BridgeProtocol = 7 };
enum PhyOp : unsigned { Act, Pre, Rd, Wr, Ref };
enum Index : unsigned { Geometry, Media, Padding, Diagnostic, Finite, ScaleFf, Cases };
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

struct Fixture {
    Planes planes;
    Bytes frame, metadata;
};

Fixture fixture() {
    constexpr unsigned Seed = 71;
    Fixture f;
    f.planes.weights.resize(BBytes);
    f.planes.scales.resize(RawBytes);
    for (unsigned column = 0; column < N; ++column) {
        for (unsigned k = 0; k < KB; ++k) {
            const unsigned block = column * KB + k;
            f.planes.scales[block] = uint8_t((Seed + 29 * column + 113 * k) ^ (k / 2));
            for (unsigned b = 0; b < Chunk; ++b) {
                if (block % 4 > 1 || (block % 4 == 1 && (b == 1 || b == 12)))
                    f.planes.weights[Chunk * block + b] = uint8_t(Seed + 17 * block + 57 * b);
            }
        }
    }
    f.planes.scales[1] = 0xff;
    f.planes.scales.back() = uint8_t(Seed ^ 0x8c);
    f.planes.weights[45] = 0x80;
    f.frame = encode(f.planes).bytes;
    f.metadata = Bytes(MXBytes, 0);
    for (unsigned column = 0; column < N; ++column)
        for (unsigned k = 0; k < KB; ++k)
            f.metadata[(column / Columns * KB + k) * Meta + column % Columns] = f.planes.scales[column * KB + k];
    const auto host = tcu_layout::metadata_to_le_bytes(tcu_layout::pack_mxfp4_b_metadata(f.planes, {N, K}));
    if (f.frame.size() != FrameBytes || host != f.metadata)
        throw std::runtime_error("seed71 AF4S frame or independent metadata fixture changed");
    return f;
}

struct Tile {
    unsigned index, tag, n, k, col, status, scale_a;
    uint32_t c;
    Block a;
    bool diagnostic() const { return index == Diagnostic; }
    bool correctable() const { return index == Finite; }
    bool success() const { return status == Ok; }
    bool reads() const { return status != BadGeometry; }
    unsigned reader_status() const { return diagnostic() ? Ok : status; }
    unsigned block(unsigned local) const { return (n * Columns + local) * KB + k; }
    unsigned address(unsigned ordinal) const {
        return ordinal == Columns ? MXBase + (n * KB + k) * Meta : BBase + block(ordinal) * Chunk;
    }
};

Block repeated(std::array<uint8_t, 4> word) {
    Block b{};
    for (unsigned i = 0; i < b.size(); ++i) b[i] = word[i % word.size()];
    return b;
}

std::array<Tile, Cases> cases() {
    const auto a = repeated({0x42, 0x1a, 0x95, 0xe7});
    const auto b = repeated({0x36, 0x41, 0x82, 0xa5});
    return {{
        {Geometry,   0x31, 3, 1, 1, BadGeometry,    0x7f, 0x3f800000, a},
        {Media,      0x32, 2, 4, 7, ReadError,      0x33, 0x40000000, a},
        {Padding,    0x33, 0, 1, 0, BadPadding,     0x7f, 0x40400000, b},
        {Diagnostic, 0x34, 1, 3, 3, BridgeProtocol, 0x26, 0x3f000000, a},
        {Finite,     0x53, 2, 4, 7, Ok,             0x33, 0x40000000, a},
        {ScaleFf,    0x79, 0, 1, 0, Ok,             0x7f, 0x40400000, b},
    }};
}

struct Operand {
    uint64_t a, b;
    unsigned sa, sb;
};

Operand operand(const Fixture& fixture, const Tile& tile, unsigned group) {
    uint64_t a = 0, b = 0;
    const unsigned block = tile.block(tile.col);
    for (unsigned lane = 0; lane < 8; ++lane) {
        const unsigned k = group * 8 + lane;
        const unsigned shift = (k & 1) * 4;
        a |= uint64_t((tile.a.at(k / 2) >> shift) & 15u) << (lane * 8);
        b |= uint64_t((fixture.planes.weights.at(Chunk * block + k / 2) >> shift) & 15u) << (lane * 8);
    }
    return {a, b, tile.scale_a, fixture.planes.scales.at(block)};
}

struct Fp {
    uint32_t d;
    unsigned flags;
    bool operator==(const Fp&) const = default;
};
constexpr std::array<std::array<Fp, Groups>, 2> Literals{{
    {{{0x40b00000, 0}, {0x40800000, 0}, {0x40f00000, 0}, {0x41240000, 0}}},
    {{{0x7fc00000, 0}, {0x7fc00000, 0}, {0x7fc00000, 0}, {0x7fc00000, 0}}},
}};

std::vector<uint8_t> lanes(uint64_t packed) {
    std::vector<uint8_t> out(8);
    for (unsigned i = 0; i < out.size(); ++i) out[i] = uint8_t(packed >> (i * 8));
    return out;
}

using Oracle = std::array<std::array<Fp, Groups>, 2>;
Oracle exact_golden(const Fixture& f, const std::array<Tile, Cases>& t) {
    using namespace tcu_v2_ref;
    Oracle result{};
    for (unsigned index : {unsigned(Finite), unsigned(ScaleFf)}) {
        const auto& tile = t[index];
        const unsigned row = index - Finite;
        uint32_t c = tile.c;
        for (unsigned g = 0; g < Groups; ++g) {
            const auto raw = operand(f, tile, g);
            const auto ref = ref_fp4_fp6_fedp(FMT_MXFP4_E2M1, FMT_MXFP4_E2M1, SCALE_UE8M0, RM_RNE,
                                              lanes(raw.a), lanes(raw.b), uint8_t(raw.sa), uint8_t(raw.sb), c, true);
            result[row][g] = {ref.d_bits, ref.flags.pack()};
            if (result[row][g] != Literals[row][g])
                throw std::runtime_error("geometry-derived operands, ExactWideAcc, and independent FP32 literals disagree");
            c = Literals[row][g].d; // never use a hardware value to construct the oracle
        }
    }
    return result;
}

struct Publication {
    unsigned tag, error, version, b, b_bytes, mx, mx_bytes;
    bool publish, corrected;
    bool operator==(const Publication&) const = default;
};
struct Response {
    unsigned job, tag, n, k, col, status;
    bool corrected;
    Fp fp;
    bool operator==(const Response&) const = default;
};
struct Read {
    unsigned index, beat;
    bool issued = false, acknowledged = false;
    bool error, corrected;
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
    const Tile* tile;
    unsigned requested = 0, retired = 0, issued = 0, returned = 0;
    bool reader_taken = false, pf_in = false, pf_out = false, serial_taken = false;
    uint32_t last_c;
    unsigned flags = 0;
    std::optional<unsigned> owed;
};

class Bench {
public:
    Bench(const Fixture& fixture, const std::array<Tile, Cases>& tiles, const Oracle& oracle)
        : f(fixture), tests(tiles), golden_fp(oracle) {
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
        dut.inject_wrong_echo = 0;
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
                "unexpected reader/bridge owner after reset");
    }

    void run() {
        real_publication();
        for (unsigned i = 0; i < Cases; ++i) execute(tests[i]);
        wait([&] { return dut.release_ready; }, "reader lease release did not reopen after caller completion");
        require(dut.release_valid && dut.lease_valid && !active, "missing outstanding legal release offer");
        step();
        dut.release_valid = 0;
        dut.eval();
        require(!dut.lease_valid && !dut.cmd_ready && !dut.release_ready && !dut.rsp_valid,
                "lease release retained a stale command path");
        verify_memory();
        require(publications == 1 && publication_hold == 8 && publisher_phy_returns == 703
                && baseline_jobs == 5 && baseline_success == 2 && geometry_fail == 1 && read_fail == 1 && padding_fail == 1
                && baseline_reader_reads == 36 && baseline_reader_returns == 36
                && baseline_phy == std::array<unsigned, Lanes>{18, 18}
                && diagnostic_jobs == 1 && wrong_echoes == 1 && diagnostic_reader_reads == 9 && diagnostic_reader_returns == 9
                && diagnostic_phy == std::array<unsigned, Lanes>{5, 4}
                && diagnostic_errors == 1 && diagnostic_debt_hold == 8 && reader_writes == 0 && corrected_results == 1
                && prefetch_pushes == 2 && prefetch_pops == 2 && prefetch_highwater == 1 && fedp_issues == 8 && fedp_returns == 8
                && exact_fp32 == 8 && raw_lanes == 128 && result_holds == 48 && queued_holds == 8 && release_holds == 8
                && lease_releases == 1 && !read && !pending[0] && !pending[1] && !active
                && dut.bridge_fault, "incomplete real chain or separately injected debt witnesses");
        dut.final();
    }

    void report() const {
        std::cout << "PASS de_fp4_b_tile_execute checks=" << checks << " cycles=" << cycles
                  << " publications=" << publications << " publication_hold=" << publication_hold
                  << " publisher_guard=" << std::accumulate(pub_retires.begin(), pub_retires.end(), 0u)
                  << " publisher_phy_returns=" << publisher_phy_returns << " baseline_jobs=" << baseline_jobs
                  << " baseline_success=" << baseline_success << " geometry_fail=" << geometry_fail
                  << " read_fail=" << read_fail << " padding_fail=" << padding_fail
                  << " baseline_reader_reads=" << baseline_reader_reads << " baseline_reader_returns=" << baseline_reader_returns
                  << " baseline_phy0=" << baseline_phy[0] << " baseline_phy1=" << baseline_phy[1]
                  << " diagnostic_jobs=" << diagnostic_jobs << " wrong_echoes=" << wrong_echoes
                  << " diagnostic_reader_reads=" << diagnostic_reader_reads
                  << " diagnostic_reader_returns=" << diagnostic_reader_returns
                  << " diagnostic_phy0=" << diagnostic_phy[0] << " diagnostic_phy1=" << diagnostic_phy[1]
                  << " diagnostic_errors=" << diagnostic_errors << " diagnostic_debt_hold=" << diagnostic_debt_hold
                  << " reader_writes=" << reader_writes << " corrected_results=" << corrected_results
                  << " prefetch_pushes=" << prefetch_pushes << " prefetch_pops=" << prefetch_pops
                  << " prefetch_highwater=" << prefetch_highwater << " fedp_issues=" << fedp_issues
                  << " fedp_returns=" << fedp_returns << " exact_fp32=" << exact_fp32 << " raw_lanes=" << raw_lanes
                  << " result_holds=" << result_holds << " queued_holds=" << queued_holds
                  << " release_holds=" << release_holds << " lease_releases=" << lease_releases << '\n';
    }

private:
    Vtb_de_fp4_b_tile_execute_top dut;
    const Fixture& f;
    const std::array<Tile, Cases>& tests;
    const Oracle& golden_fp;
    Image image{};
    std::array<Code, Beats> memory{};
    std::array<std::array<std::optional<unsigned>, 8>, Lanes> rows{};
    std::array<std::optional<Pending>, Lanes> pending{};
    std::array<std::optional<Physical>, Lanes> stalled{};
    std::array<unsigned, ReadPort> pub_accepts{}, pub_retires{};
    std::array<unsigned, Lanes> pub_reads{}, pub_writes{}, baseline_phy{}, diagnostic_phy{};
    std::optional<Active> active;
    std::optional<Read> read;
    std::optional<Response> held;
    const Tile* offered = nullptr;
    bool publisher_running = false, command_allowed = false, bridge_diag = false, hold_diagnostic_tail = false;
    uint64_t cycles = 0, checks = 0;

    unsigned publications = 0, publication_hold = 0, publisher_phy_returns = 0, baseline_jobs = 0, baseline_success = 0;
    unsigned geometry_fail = 0, read_fail = 0, padding_fail = 0, baseline_reader_reads = 0, baseline_reader_returns = 0;
    unsigned diagnostic_jobs = 0, wrong_echoes = 0, diagnostic_reader_reads = 0, diagnostic_reader_returns = 0;
    unsigned diagnostic_errors = 0, diagnostic_debt_hold = 0, reader_writes = 0, corrected_results = 0;
    unsigned prefetch_pushes = 0, prefetch_pops = 0, prefetch_highwater = 0, fedp_issues = 0, fedp_returns = 0;
    unsigned exact_fp32 = 0, raw_lanes = 0, result_holds = 0, queued_holds = 0, release_holds = 0, lease_releases = 0;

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

    void step() {
        require(cycles < CycleLimit, "integration cycle budget exhausted");
        dut.phy_cmd_ready = 0;
        dut.phy_cpl_valid = 0;
        dut.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < Lanes; ++lane) {
            if (!pending[lane] && (cycles + lane) % 7 != 3) dut.phy_cmd_ready |= uint8_t(1u << lane);
            if (!pending[lane] || pending[lane]->due > cycles) continue;
            const auto& q = *pending[lane];
            if (hold_diagnostic_tail && q.read_client && active && active->tile->diagnostic()
                && read && read->index == Columns && read->beat == q.beat) continue;
            dut.phy_cpl_valid |= uint8_t(1u << lane);
            if (q.error) dut.phy_cpl_error |= uint8_t(1u << lane);
            dut.phy_cpl_token[lane] = q.token;
            for (unsigned i = 0; i < q.data.size(); ++i) dut.phy_cpl_rcode[lane][i] = q.data[i];
        }
        dut.eval();
        require(!dut.refresh_overdue && !dut.phy_protocol_fault && !dut.guard_protocol_fault && !dut.reader_fault
                && bool(dut.bridge_fault) == bridge_diag, "unexpected controller/reader/bridge diagnosis");
        observe_command();
        observe_arithmetic();
        observe_response();
        observe_reader();
        observe_guard();
        if (dut.release_fire) {
            require(!active && !read && dut.release_valid && dut.release_ready && !dut.rsp_valid && !dut.cmd_valid,
                    "release while an owner or response remains outstanding");
            ++lease_releases;
        }
        for (unsigned lane = 0; lane < Lanes; ++lane) {
            if (bit(dut.phy_cpl_valid, lane)) acknowledge(lane);
            if (stalled[lane])
                require(bit(dut.phy_cmd_valid, lane) && physical(lane) == *stalled[lane], "PHY command changed while stalled");
            if (!bit(dut.phy_cmd_valid, lane)) continue;
            const auto c = physical(lane);
            if (bit(dut.phy_cmd_ready, lane)) {
                stalled[lane].reset();
                phy_accept(lane, c);
            } else {
                stalled[lane] = c;
            }
        }
        edge();
    }

    void observe_command() {
        const bool command = dut.cmd_valid && dut.cmd_ready;
        const bool reader_cmd = dut.rd_tile_valid && dut.rd_tile_ready;
        require(command == reader_cmd, "bridge host command and genuine reader tile did not accept atomically");
        if (active) require(!dut.cmd_ready && !dut.release_fire, "ownership opened before real terminal transfer");
        if (!command) return;
        require(command_allowed && !active && offered && dut.lease_valid && dut.lease_status == 0
                && dut.rd_tile_tag == offered->tag && dut.rd_tile_n == offered->n && dut.rd_tile_k_block == offered->k,
                "unexpected new command or reader used the wrong tile identity");
        active = Active{offered, 0, 0, 0, 0, false, false, false, false, offered->c, 0, std::nullopt};
        if (offered->diagnostic()) ++diagnostic_jobs;
        else ++baseline_jobs;
    }

    void observe_response() {
        const Response got{dut.rsp_job_tag, dut.rsp_tile_tag, dut.rsp_tile_n, dut.rsp_k_block, dut.rsp_col,
                           dut.rsp_status, bool(dut.rsp_reader_corrected), {dut.rsp_d_fp32, dut.rsp_flags}};
        if (held) require(dut.rsp_valid && got == *held, "held bridge response changed");
        if (!dut.rsp_valid) return;
        require(active && active->reader_taken && !read && !dut.cmd_ready && !dut.release_ready
                && !dut.rd_tile_valid && !dut.pf_push && !dut.pf_pop && !dut.fedp_issue && !dut.fedp_return,
                "early publication/owner refill before real B and FEDP debt completed");
        const Tile& t = *active->tile;
        require(got.job == JobTag && got.tag == t.tag && got.n == t.n && got.k == t.k && got.col == t.col
                && got.status == t.status && got.corrected == t.correctable(),
                "wrong authoritative lease tag, saved tile context, status or correction flag");
        if (t.success()) {
            const auto ref = Literals.at(t.index - Finite).back();
            require(active->pf_in && active->pf_out && active->serial_taken == bool(dut.rsp_ready)
                    && active->issued == Groups && active->returned == Groups && !active->owed && got.fp == ref,
                    "bridge did not retire exact final serial arithmetic");
        } else {
            require(!active->pf_in && !active->pf_out && !active->serial_taken && !active->issued && !active->returned
                    && got.fp == Fp{0, 0}, "reader or protocol error leaked into arithmetic");
        }
        if (!dut.rsp_ready) {
            held = got;
            return;
        }
        switch (t.status) {
        case Ok:
            ++baseline_success;
            corrected_results += t.correctable();
            break;
        case BadGeometry: ++geometry_fail; break;
        case ReadError: ++read_fail; break;
        case BadPadding: ++padding_fail; break;
        case BridgeProtocol: ++diagnostic_errors; break;
        default: throw std::runtime_error("unexpected expected-status fixture");
        }
        held.reset();
        active.reset();
    }

    void observe_arithmetic() {
        require(dut.group_issue == dut.fedp_issue && !(dut.fedp_issue && dut.fedp_return),
                "unpaired group issue or same-edge borrowed FEDP return");
        if (dut.fedp_issue) {
            require(active && active->tile->success() && active->pf_out && !active->owed
                    && active->issued == active->returned && active->issued < Groups && dut.fedp_controls_ok,
                    "FEDP issue without a successful owned prefetch and prior accepted return");
            const auto& tile = *active->tile;
            const unsigned ordinal = active->issued;
            const auto a = operand(f, tile, ordinal);
            const auto expect_c = ordinal ? Literals.at(tile.index - Finite).at(ordinal - 1).d : tile.c;
            require(dut.issue_group == ordinal && dut.issue_last == (ordinal + 1 == Groups)
                    && dut.issue_a == a.a && dut.issue_b == a.b && dut.issue_scale_a == a.sa && dut.issue_scale_b == a.sb
                    && dut.issue_c == expect_c && dut.issue_c == active->last_c,
                    "actual operand lanes, scales, captured A/C, ordinal, or serial feedback mismatch");
            active->owed = ordinal;
            ++active->issued;
            ++fedp_issues;
            raw_lanes += 16;
        }
        if (dut.fedp_return) {
            require(active && active->owed && *active->owed == active->returned && active->tile->success()
                    && !dut.serial_result && !dut.rsp_valid, "duplicate, unattributed or premature FEDP return");
            const auto row = active->tile->index - Finite;
            const auto index = active->returned;
            const Fp actual{dut.returned_d, dut.returned_flags};
            require(actual == Literals.at(row).at(index) && actual == golden_fp.at(row).at(index),
                    "actual group FP32/flags differs from independent literal and ExactWideAcc model");
            active->last_c = actual.d;
            active->flags |= actual.flags;
            active->owed.reset();
            ++active->returned;
            ++fedp_returns;
            ++exact_fp32;
        }
        require(bool(dut.serial_result) == (dut.rsp_valid && dut.rsp_ready && dut.rsp_status == Ok),
                "success did not transfer on the same edge as its actual child serial result");
        if (dut.serial_result) {
            require(active && active->tile->success() && active->returned == Groups && !active->owed
                    && !active->serial_taken && dut.serial_d == active->last_c && dut.serial_flags == active->flags,
                    "bridge did not take one real serial result after all four FEDP returns");
            active->serial_taken = true;
        }
    }

    void observe_reader() {
        const bool transferred = dut.rd_rsp_valid && dut.rd_rsp_ready;
        if (dut.wrong_echo_fire) {
            require(active && active->tile->diagnostic() && active->requested && !active->reader_taken
                    && !dut.rd_rsp_ready && !dut.rd_rsp_valid && !dut.pf_push && !dut.rsp_valid && !wrong_echoes,
                    "isolated wrong echo was not offered ahead of a real outstanding debt");
            ++wrong_echoes;
            bridge_diag = true;
        }
        require(bool(dut.pf_push) == (transferred && active && active->tile->success()),
                "only a clean matching reader completion may push the one real prefetch");
        prefetch_highwater = std::max(prefetch_highwater, unsigned(dut.pf_occupancy));
        require(dut.pf_occupancy <= 1 && !(dut.pf_push && dut.pf_pop), "bridge accumulated multiple tiles in prefetch");
        if (dut.pf_pop) {
            require(active && active->reader_taken && active->pf_in && !active->pf_out && active->tile->success(),
                    "prefetch popped pre-admission, stale or failed tile");
            active->pf_out = true;
            ++prefetch_pops;
        }
        if (!transferred) return;
        require(active && !active->reader_taken && !read && active->requested == (active->tile->reads() ? 9u : 0u)
                && active->requested == active->retired, "reader terminal arrived without matching real guard returns");
        const Tile& t = *active->tile;
        require(dut.rd_rsp_job_tag == JobTag && dut.rd_rsp_tile_tag == t.tag && dut.rd_rsp_tile_n == t.n
                && dut.rd_rsp_k_block == t.k && dut.rd_rsp_status == t.reader_status() && dut.rd_rsp_corrected == t.correctable(),
                "actual reader terminal did not match its original lease and tile context");
        TileB b{};
        uint64_t scale = 0;
        if (t.reader_status() == Ok) {
            for (unsigned col = 0; col < Columns; ++col) {
                const unsigned index = t.block(col);
                std::copy_n(f.planes.weights.begin() + Chunk * index, Chunk, b.begin() + Chunk * col);
                scale |= uint64_t(f.planes.scales.at(index)) << (8 * col);
            }
        }
        require(unpack<128>(dut.rd_rsp_b_tile) == b && dut.rd_rsp_scale_b == scale,
                "actual reader B tile/scale bytes wrong or error carried usable data");
        active->reader_taken = true;
        active->pf_in = dut.pf_push;
        prefetch_pushes += dut.pf_push;
    }

    Beat reply_bytes(const Tile& t, const Read& req) const {
        Beat bytes = image[req.beat];
        if (t.index == Padding && req.index == Columns)
            bytes[(t.address(Columns) % BeatBytes) + Columns] = 0x71; // valid SECDED but invalid MX high-half padding
        return bytes;
    }

    void observe_guard() {
        for (unsigned port = 0; port < ReadPort; ++port) {
            if (bit(dut.guard_accept | dut.guard_retire, port)) require(publisher_running, "late publisher traffic");
            pub_accepts[port] += bit(dut.guard_accept, port);
            pub_retires[port] += bit(dut.guard_retire, port);
        }
        require((dut.guard_errors & 31u) == 0, "authentic publisher unexpectedly received a guard error");
        if (bit(dut.guard_retire, ReadPort)) {
            require(active && read && read->acknowledged && dut.read_rsp_op == 0 && dut.read_rsp_tag == read->index
                    && bit(dut.guard_errors, ReadPort) == read->error && dut.read_rsp_corrected == read->corrected,
                    "sixth client retired without its matching acknowledged PHY token");
            const auto expected = read->error ? Beat{} : reply_bytes(*active->tile, *read);
            require(unpack<64>(dut.read_rsp_data) == expected, "sixth-client corrected/read data mismatch");
            ++active->retired;
            if (active->tile->diagnostic()) ++diagnostic_reader_returns;
            else ++baseline_reader_returns;
            read.reset();
        }
        if (bit(dut.guard_accept, ReadPort)) {
            require(active && active->tile->reads() && !read && active->requested < 9
                    && active->requested == active->retired && dut.read_req_op == 0
                    && dut.read_req_tag == active->requested && dut.read_req_strobe == 0
                    && unpack<64>(dut.read_req_data) == Beat{}, "unexpected sixth-client operation or extra read");
            const unsigned index = active->requested;
            const auto& t = *active->tile;
            require(dut.read_req_beat == t.address(index) / BeatBytes, "wrong authentic tile/guard read address");
            read = Read{index, t.address(index) / BeatBytes, false, false,
                        t.index == Media && index == Columns, t.correctable() && index == t.col};
            ++active->requested;
            if (t.diagnostic()) ++diagnostic_reader_reads;
            else ++baseline_reader_reads;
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
        const bool reader_client = !publisher_running;
        Code data = write ? c.data : memory[beat];
        bool error = false;
        if (reader_client) {
            reader_writes += write;
            require(!write && active && read && !read->issued && read->beat == beat, "PHY lacks true sixth-client read owner");
            read->issued = true;
            error = read->error;
            if (active->tile->index == Padding && read->index == Columns)
                data = encoded(reply_bytes(*active->tile, *read));
            if (read->corrected) {
                require(beat == 62 && active->tile->address(read->index) % BeatBytes == 0,
                        "correction not targeting selected B's first data bit");
                data[0] ^= uint32_t{1} << 2; // pos3 in the selected first-byte SECDED word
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
            require(active && read && read->issued && !read->acknowledged && read->beat == q.beat && !q.write,
                    "PHY replied without live native reader debt");
            read->acknowledged = true;
            if (active->tile->diagnostic()) ++diagnostic_phy[lane];
            else ++baseline_phy[lane];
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
            ++publication_hold;
        }
        const std::array<unsigned, ReadPort> pub_total{175, 120, 120, 18, 15};
        require(!pending[0] && !pending[1] && publication() == expected && pub_accepts == pub_total && pub_retires == pub_total
                && pub_reads == std::array<unsigned, Lanes>{227, 221} && pub_writes == std::array<unsigned, Lanes>{132, 123},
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

    void offer(const Tile& tile) {
        offered = &tile;
        dut.cmd_valid = 1;
        dut.cmd_tile_tag = tile.tag;
        dut.cmd_tile_n = tile.n;
        dut.cmd_k_block = tile.k;
        dut.cmd_col = tile.col;
        dut.cmd_scale_a = tile.scale_a;
        dut.cmd_c_fp32 = tile.c;
        for (unsigned word = 0; word < 4; ++word) {
            uint32_t bytes = 0;
            for (unsigned i = 0; i < 4; ++i) bytes |= uint32_t(tile.a[word * 4 + i]) << (i * 8);
            dut.cmd_a_packed[word] = bytes;
        }
        dut.eval();
    }

    void run_diagnostic() {
        hold_diagnostic_tail = true;
        wait([&] { return active->requested > 0; }, "diagnostic tile did not create real native debt");
        require(!dut.rd_rsp_valid && !dut.rsp_valid, "wrong echo must precede genuine reader completion");
        dut.inject_wrong_echo = 1;
        step();
        dut.inject_wrong_echo = 0;
        dut.eval();
        require(wrong_echoes == 1 && dut.bridge_fault && !dut.rsp_valid && !active->reader_taken,
                "wrong echo was not diagnosed without stealing the outstanding reader terminal");
        const auto tail_waiting = [&] {
            return read && read->index == Columns && read->issued && pending[read->beat % Lanes].has_value();
        };
        wait(tail_waiting, "missing actual pending reader tail for debt witness");
        const unsigned lane = read->beat % Lanes;
        const Pending owed = *pending[lane];
        for (unsigned tick = 0; tick < Hold; ++tick) {
            require(pending[lane] == owed && !dut.rd_rsp_valid && !dut.rsp_valid && !dut.cmd_ready
                    && !dut.pf_push && !dut.fedp_issue, "manufactured echo prematurely satisfied genuine read debt");
            step();
            ++diagnostic_debt_hold;
        }
        hold_diagnostic_tail = false;
    }

    void execute(const Tile& tile) {
        if (tile.index != ScaleFf) offer(tile); // second positive already queued during finite ownership
        require(offered == &tile && dut.cmd_valid && dut.cmd_ready && !active && !dut.rsp_valid, "tile cannot enter owned lease");
        command_allowed = true;
        step();
        command_allowed = false;
        require(active && active->tile == &tile, "bridge did not establish tile ownership");
        if (tile.index == Finite) {
            offer(tests[ScaleFf]); // differs in A, C, scale, coordinate and tag while the old B read is owed
        } else {
            dut.cmd_valid = 0;
            offered = nullptr;
            dut.eval();
        }
        if (tile.diagnostic()) run_diagnostic();
        if (tile.index == ScaleFf) {
            dut.release_valid = 1;
            dut.eval();
            require(!dut.release_ready, "idle-only release accepted while FF read is outstanding");
        }
        wait([&] { return dut.rsp_valid; }, "bridge never offered its genuine terminal");
        for (unsigned tick = 0; tick < Hold; ++tick) {
            require(dut.rsp_valid && !dut.rsp_ready && !dut.cmd_ready && !dut.release_ready, "terminal response was not held");
            if (tile.index == Finite) {
                require(dut.cmd_valid && offered == &tests[ScaleFf] && dut.cmd_tile_tag == tests[ScaleFf].tag
                        && dut.cmd_scale_a == tests[ScaleFf].scale_a && dut.cmd_c_fp32 == tests[ScaleFf].c,
                        "next FF offer not held behind finite ownership");
                ++queued_holds;
            }
            if (tile.index == ScaleFf) {
                require(dut.release_valid && !dut.release_fire, "reader released while final tile result was held");
                ++release_holds;
            }
            step();
            ++result_holds;
        }
        dut.rsp_ready = 1;
        dut.eval();
        require(dut.rsp_valid && !dut.cmd_ready && !dut.release_fire,
                "terminal acceptance allowed same-edge refill or reader release");
        step();
        dut.rsp_ready = 0;
        dut.eval();
        require(!active && !dut.rsp_valid && dut.lease_valid, "result lost the existing lease or repeated");
    }
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        const auto f = fixture();
        const auto t = cases();
        const auto ref = exact_golden(f, t);
        Bench test(f, t, ref);
        test.run();
        test.report();
    } catch (const std::exception& error) {
        std::cerr << "FAIL de_fp4_b_tile_execute " << error.what() << '\n';
        return 1;
    }
    return 0;
}

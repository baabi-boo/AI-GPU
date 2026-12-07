// SPDX-License-Identifier: Apache-2.0
#include "Vtb_de_fp4_b_guarded_result_axi_readback_top.h"
#include "af4s.hpp"
#include "tcu_layout/mxfp4_b_layout.hpp"

#include <algorithm>
#include <array>
#include <bit>
#include <cstddef>
#include <cstdint>
#include <iostream>
#include <numeric>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>

namespace {
using aigpu::quant::af4s::Bytes;
using aigpu::quant::af4s::Planes;
using aigpu::quant::af4s::encode;
namespace layout = aigpu::quant::af4s::tcu_layout;

using Top = Vtb_de_fp4_b_guarded_result_axi_readback_top;
constexpr unsigned N = 24, K = 160, KB = K / 32, Columns = 8, BeatBytes = 64, Beats = 96;
constexpr unsigned Source = 0x003e, BBase = 0x0810, RawBase = 0x12c9, MXBase = 0x1400, ABase = 0x1600;
constexpr unsigned Result = 0x1700, WindowBytes = 0xc0, ResultBeat = Result / BeatBytes;
constexpr unsigned BBytes = N * KB * 16, RawBytes = N * KB, MXBytes = N * KB * 4, FrameBytes = 1356;
constexpr unsigned Job = 0x62, Tag = 0x67, Tile = 1, First = 1, Count = 3, Mask = 0x49;
constexpr unsigned BPort = 5, APort = 6, StorePort = 7, AxiPort = 8, Publish = 0;
constexpr unsigned Lanes = 2, Hold = 8, WriteHold = 16;
constexpr uint64_t StoreStrobe = 0x000000000f00f00fULL, CycleLimit = 60000;
constexpr std::array<unsigned, 3> Selected{0, 3, 6};
constexpr std::array<uint32_t, Columns> Seeds{
    0x3f000000, 0x42000000, 0xc2800000, 0x4b800002, 0x7f800001, 0x7fc00001, 0x7f800001, 0x3e800000,
};
constexpr std::array<unsigned, 3> ArIds{0x91, 0xa6, 0xc3};
static_assert(Result >= ABase + 32 * KB && Result + WindowBytes <= Beats * BeatBytes);
enum PhyOp : unsigned { Act, Pre, Rd, Wr, Ref };

using Block = std::array<uint8_t, 16>;
using Beat = std::array<uint8_t, BeatBytes>;
using Code = std::array<uint32_t, 18>;
using Image = std::array<Beat, Beats>;
bool bit(uint64_t mask, unsigned i) { return ((mask >> i) & 1u) != 0; }

template <std::size_t Size, class Words>
std::array<uint8_t, Size> unpack(const Words& words) {
    std::array<uint8_t, Size> out{};
    for (unsigned i = 0; i < Size; ++i) out[i] = uint8_t(words[i / 4] >> (8 * (i % 4)));
    return out;
}

void overlay(Image& image, unsigned address, const Bytes& bytes) {
    for (unsigned i = 0; i < bytes.size(); ++i) image.at((address + i) / BeatBytes).at((address + i) % BeatBytes) = bytes[i];
}

Code encode_beat(const Beat& data) {
    Code result{};
    const auto set = [&](unsigned pos) { result.at(pos / 32) |= uint32_t{1} << (pos % 32); };
    for (unsigned word = 0; word < 8; ++word) {
        unsigned input = 0, syndrome = 0, parity = 0;
        for (unsigned pos = 1; pos < 72; ++pos) {
            if (std::has_single_bit(pos)) continue;
            if (bit(data[word * 8 + input / 8], input % 8)) {
                set(word * 72 + pos - 1);
                syndrome ^= pos;
                parity ^= 1;
            }
            ++input;
        }
        for (unsigned pos = 1; pos < 72; pos <<= 1)
            if (syndrome & pos) { set(word * 72 + pos - 1); parity ^= 1; }
        if (parity) set(word * 72 + 71);
    }
    return result;
}

constexpr Block hex_block(std::string_view text) {
    const auto digit = [](char c) { return unsigned(c <= '9' ? c - '0' : c - 'a' + 10); };
    Block bytes{};
    for (unsigned i = 0; i < bytes.size(); ++i)
        bytes[i] = uint8_t(16u * digit(text[2 * i]) + digit(text[2 * i + 1]));
    return bytes;
}

struct Packed { Block data; uint8_t scale; };
constexpr std::array<Packed, Count> A{{
    {hex_block("02000000200000000002000002000000"), 0x7e},
    {hex_block("00a00000000000000000000000000000"), 0x81},
    {hex_block("02000000400000000005000000c00000"), 0x7f},
}};
// The published sparse49 fixture, indexed by local column 0/3/6, then K.
constexpr std::array<std::array<Packed, Count>, Selected.size()> SelectedB{{
    {{
        {hex_block("0200000040000000000a000001000000"), 0x80},
        {hex_block("00200000000000000000000000000000"), 0x7e},
        {hex_block("0200000040000000000a000000100000"), 0x7f},
    }},
    {{
        {hex_block("02000000200000000002000002000000"), 0x80},
        {hex_block("00200000000000000000000000000000"), 0x95},
        {hex_block("04000000b00000000002000000600000"), 0x80},
    }},
    {{
        {hex_block("04000000200000000005000007000000"), 0x7f},
        {hex_block("00200000000000000000000000000000"), 0x7f},
        {hex_block("04000000200000000005000000700000"), 0x7f},
    }},
}};

using Four = std::array<uint32_t, 4>;
constexpr std::array<std::array<Four, Count>, Selected.size()> GroupD{{
    {{
        {0x3fc00000, 0x40600000, 0x40200000, 0x40400000},
        {0x3f800000, 0x3f800000, 0x3f800000, 0x3f800000},
        {0x40000000, 0x40c00000, 0x40400000, 0x40000000},
    }},
    {{
        {0x4b800002, 0x4b800002, 0x4b800002, 0x4b800002},
        {0x40800000, 0x40800000, 0x40800000, 0x40800000},
        {0x41000000, 0x40000000, 0x41000000, 0xc1000000},
    }},
    {{
        {0x7fc00000, 0x7fc00000, 0x7fc00000, 0x7fc00000},
        {0x7fc00000, 0x7fc00000, 0x7fc00000, 0x7fc00000},
        {0x7fc00000, 0x7fc00000, 0x7fc00000, 0x7fc00000},
    }},
}};
constexpr unsigned group_flags(unsigned i, unsigned ki, unsigned group) {
    return i == 1 && ki == 0 ? 1u : i == 2 && ki == 0 && group == 0 ? 16u : 0u;
}
constexpr unsigned tile_flags(unsigned i, unsigned ki) { return group_flags(i, ki, 0); }
constexpr uint32_t final_d(unsigned i) { return GroupD[i].back().back(); }
constexpr unsigned final_flags(unsigned i) { return tile_flags(i, 0); }
constexpr unsigned block(unsigned col, unsigned k) { return (Tile * Columns + col) * KB + k; }
constexpr unsigned a_address(unsigned k) { return ABase + k * 32; }
constexpr unsigned b_address(unsigned k, unsigned ordinal) {
    return ordinal == Columns ? MXBase + (Tile * KB + k) * 32 : BBase + 16 * block(ordinal, k);
}
constexpr bool spans(unsigned beat, unsigned base, unsigned size) {
    return beat >= base / BeatBytes && beat <= (base + size - 1) / BeatBytes;
}
static_assert(a_address(1) / 64 == 88 && a_address(2) / 64 == 89 && a_address(3) / 64 == 89);

uint64_t raw_octets(const Block& data, unsigned group) {
    uint64_t out = 0;
    for (unsigned i = 0; i < 8; ++i) {
        const unsigned n = 8 * group + i;
        out |= uint64_t((data[n / 2] >> (4 * (n % 2))) & 15u) << (8 * i);
    }
    return out;
}

Beat merge_result(Beat old = {}) {
    // Expected bytes come from the independent published golden words,
    // not from the DUT vector bus, guard payload, or modeled memory after write.
    for (unsigned i = 0; i < Selected.size(); ++i)
        for (unsigned b = 0; b < 4; ++b) old[4 * Selected[i] + b] = uint8_t(final_d(i) >> (8 * b));
    return old;
}

struct Fixture {
    Planes b;
    Bytes frame, mx, a;
};

Fixture fixture() {
    Fixture f;
    f.b.weights.resize(BBytes);
    f.b.scales.resize(RawBytes);
    for (unsigned col = 0; col < N; ++col)
        for (unsigned k = 0; k < KB; ++k) {
            const unsigned rec = col * KB + k;
            f.b.scales[rec] = uint8_t((71 + 29 * col + 113 * k) ^ (k / 2));
            for (unsigned j = 0; j < 16; ++j)
                if (rec % 4 > 1 || (rec % 4 == 1 && (j == 1 || j == 12)))
                    f.b.weights[16 * rec + j] = uint8_t(71 + 17 * rec + 57 * j);
        }
    f.b.scales[1] = 0xff;
    f.b.scales.back() = uint8_t(71 ^ 0x8c);
    f.b.weights[45] = 0x80;
    for (unsigned i = 0; i < Selected.size(); ++i)
        for (unsigned ki = 0; ki < Count; ++ki) {
            const auto& item = SelectedB[i][ki];
            const unsigned rec = block(Selected[i], First + ki);
            std::copy(item.data.begin(), item.data.end(), f.b.weights.begin() + 16 * rec);
            f.b.scales[rec] = item.scale;
        }
    f.frame = encode(f.b).bytes;
    f.mx.assign(MXBytes, 0);
    for (unsigned col = 0; col < N; ++col)
        for (unsigned k = 0; k < KB; ++k)
            f.mx[(col / Columns * KB + k) * 32 + col % Columns] = f.b.scales[col * KB + k];
    if (f.frame.size() != FrameBytes || layout::metadata_to_le_bytes(layout::pack_mxfp4_b_metadata(f.b, {N, K})) != f.mx)
        throw std::runtime_error("canonical host AF4S frame or independent B metadata changed");
    f.a.assign(KB * 32, 0);
    for (unsigned k = 0; k < KB; ++k) {
        for (unsigned j = 0; j < 16; ++j) f.a[k * 32 + j] = uint8_t(0xd3u ^ (11u * k + j));
        f.a[k * 32 + 16] = uint8_t(0x71u + k);
    }
    for (unsigned ki = 0; ki < Count; ++ki) {
        auto begin = f.a.begin() + (First + ki) * 32;
        std::copy(A[ki].data.begin(), A[ki].data.end(), begin);
        begin[16] = A[ki].scale;
    }
    return f;
}

struct PhyCommand {
    unsigned op, bank, row, col, token;
    Code data;
    bool operator==(const PhyCommand&) const = default;
    unsigned beat(unsigned lane) const { return (row * 8 * 64 + bank * 64 + col) * Lanes + lane; }
};
struct Pending {
    unsigned port, beat, token;
    uint64_t due;
    bool write, error;
    Code data;
};
struct OperandRead { unsigned port, beat, tag; bool issued = false, acked = false; };
struct AxiProbe {
    bool ar = false, admitted = false, native_issued = false, issued = false, acked = false, guard_returned = false, returned = false;
};
struct AxiReply {
    unsigned id, resp;
    bool last;
    Beat data;
    bool operator==(const AxiReply&) const = default;
};
struct SerialDebt { unsigned ki, lane, issued = 0, returned = 0; };

constexpr std::array Fields{
    "frame_bytes", "publications", "publisher_guard", "publisher_phy_returns", "publisher_phy0", "publisher_phy1",
    "compute_jobs", "vector_results", "a_requests", "a_results", "p6_reads", "p6_returns", "p6_phy0", "p6_phy1",
    "p5_reads", "p5_returns", "p5_phy0", "p5_phy1", "mask_cmds", "mask_returns", "pf_push", "pf_pop",
    "serial_issues", "serial_results", "fedp_issues", "fedp_returns", "p7_req", "p7_rsp", "p7_phys_rd",
    "p7_phys_wr", "p7_phy0", "p7_phy1", "p7_ack_holds", "store_receipts", "releases", "p8_ars", "p8_req",
    "p8_rsp", "p8_phys_rd", "p8_phys_wr", "p8_phy0", "p8_phy1", "p8_before_p7_ack_admissions",
    "p8_before_p7_ack_phy", "p8_post_release_ars", "p8_r_beats", "p8_okay", "p8_slverr", "p8_r_holds",
    "post_block_cycles", "p8_native_rd", "p8_native_before_write_ack",
};
constexpr std::array<unsigned, Fields.size()> Required{
    1356, 1, 444, 699, 355, 344, 1, 1, 3, 3, 3, 3, 1, 2, 27, 27, 13, 14, 3, 3, 3, 3,
    9, 9, 36, 36, 1, 1, 1, 1, 2, 0, 16, 1, 1, 3, 3, 3, 3, 0, 3, 0, 1, 0, 2, 3, 2, 1, 24, 8, 3, 0,
};


class Bench {
public:
    explicit Bench(const Fixture& fixture) : f(fixture) {
        for (unsigned i = 0; i < Beats; ++i)
            for (unsigned j = 0; j < BeatBytes; ++j)
                image[i][j] = uint8_t((113u * (i + j) + 89u) ^ (17u * i));
        expected_result = merge_result(image[ResultBeat]);
        overlay(image, Source, f.frame);
        overlay(image, ABase, f.a);
        for (unsigned i = 0; i < Beats; ++i) memory[i] = encode_beat(image[i]);

        dut.clk = 0;
        dut.reset = 1;
        dut.pub_cmd_valid = dut.pub_forward = dut.release_valid = dut.reduce_valid = 0;
        dut.vec_rsp_forward = 1;
        dut.rsp_ready = dut.axi_rready = dut.axi_arvalid = 0;
        dut.axi_araddr = Result;
        dut.axi_arid = dut.axi_arlen = dut.axi_arlock = 0;
        dut.axi_arsize = 6;
        dut.axi_arburst = 1;
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < Lanes; ++lane) {
            dut.phy_cpl_token[lane] = 0;
            for (unsigned word = 0; word < Code{}.size(); ++word) dut.phy_cpl_rcode[lane][word] = 0;
        }
        dut.eval();
        edge();
        dut.reset = 0;
        dut.eval();
    }

    void run() {
        publish();
        dut.reduce_valid = 1;
        dut.reduce_tag = Tag;
        dut.reduce_tile_n = Tile;
        dut.reduce_col_mask = Mask;
        dut.reduce_first_k_block = First;
        dut.reduce_k_block_count = Count;
        dut.reduce_dst_base = Result;
        for (unsigned i = 0; i < Columns; ++i) dut.reduce_c_fp32[i] = Seeds[i];
        dut.eval();
        require(dut.reduce_ready && dut.lease_valid && dut.lease_status == 0, "no true acquired reduce lease");
        step();
        dut.reduce_valid = 0;
        dut.reduce_dst_base = Result + 0x40;  // accepted destination, not the live pin, must own p7
        dut.release_valid = 1;

        await([&] { return p7_write_issued; }, "no accepted native p7 WRITE to overlap");
        require(p7_admitted && !p7_write_acked && !p7_retired && !dut.rsp_valid,
                "first AR missed the real pending p7 WRITE");
        ar_offer = 0;
        receive_r(0);

        await([&] { return dut.rsp_valid; }, "no actual acknowledged store receipt");
        ar_offer = 1; // queued while the successful store receipt and release are still blocked
        for (unsigned i = 0; i < Hold; ++i) {
            require(dut.rsp_valid && !dut.rsp_ready && !dut.release_ready && !dut.release_fire,
                    "queued post-receipt AR exercise did not hold the original lease");
            step();
            require(!probes[1].ar, "post-receipt AR accepted while the true receipt was held");
            ++post_block_cycles;
        }
        dut.rsp_ready = 1;
        step();
        dut.rsp_ready = 0;
        await([&] { return release_taken; }, "real common lease did not release after accepted store receipt");
        dut.release_valid = 0;
        receive_r(1);
        ar_offer = 2;
        receive_r(2);

        require(!dut.rsp_valid && !dut.lease_valid && !dut.reduce_ready && !dut.axi_rvalid && !ar_offer &&
                !operand && !serial && !pending[0] && !pending[1], "unfinished data or lease debt");
        require(false == dut.axi_protocol_fault, "unexpected final AXI protocol fault");
        const auto actual = counts();
        for (unsigned i = 0; i < actual.size(); ++i) require(actual[i] == Required[i], Fields[i]);
        dut.final();
    }

    void report() const {
        std::cout << "PASS de_fp4_b_guarded_result_axi_readback checks=" << checks << " cycles=" << cycles;
        const auto measured = counts();
        for (unsigned i = 0; i < measured.size(); ++i) std::cout << ' ' << Fields[i] << '=' << measured[i];
        std::cout << '\n';
    }

private:
    Top dut;
    const Fixture& f;
    Image image{};               // Independent expected pre-publication / operand bytes.
    std::array<Code, Beats> memory{}; // Models only actual PHY storage traffic.
    Beat expected_result{};
    std::array<std::array<std::optional<unsigned>, 8>, Lanes> rows{};
    std::array<std::optional<Pending>, Lanes> pending{};
    std::array<std::optional<PhyCommand>, Lanes> phy_stall{};
    std::optional<OperandRead> operand;
    std::optional<SerialDebt> serial;
    std::optional<unsigned> ar_offer;
    std::optional<AxiReply> held_r;
    std::array<AxiProbe, 3> probes{};
    std::array<unsigned, 5> pub_admits{}, pub_retires{};
    std::array<unsigned, Lanes> pub_phy{}, p6_phy{}, p5_phy{}, p7_phy{}, p8_phy{};

    uint64_t cycles = 0, checks = 0;
    bool publishing = false;
    bool p7_admitted = false, p7_read_issued = false, p7_read_acked = false;
    bool p7_write_issued = false, p7_write_acked = false, p7_retired = false;
    bool receipt_taken = false, release_taken = false;
    unsigned publications = 0, compute_jobs = 0, vector_results = 0;
    unsigned a_requests = 0, a_results = 0, p6_reads = 0, p6_returns = 0, p5_reads = 0, p5_returns = 0;
    unsigned mask_cmds = 0, mask_returns = 0, pf_push = 0, pf_pop = 0;
    unsigned serial_issues = 0, serial_results = 0, fedp_issues = 0, fedp_returns = 0;
    unsigned p7_req = 0, p7_rsp = 0, p7_phys_rd = 0, p7_phys_wr = 0, p7_ack_holds = 0;
    unsigned store_receipts = 0, releases = 0;
    unsigned p8_ars = 0, p8_req = 0, p8_rsp = 0, p8_phys_rd = 0, p8_phys_wr = 0;
    unsigned p8_early_admits = 0, p8_early_phy = 0, p8_post_ars = 0, p8_r_beats = 0;
    unsigned p8_okay = 0, p8_slverr = 0, p8_r_holds = 0, post_block_cycles = 0;
    unsigned p8_native_rd = 0, p8_native_before_write_ack = 0;

    static unsigned sum(auto values) { return std::accumulate(values.begin(), values.end(), 0u); }
    std::array<unsigned, Fields.size()> counts() const {
        return {
            unsigned(f.frame.size()), publications, sum(pub_admits), sum(pub_phy), pub_phy[0], pub_phy[1],
            compute_jobs, vector_results, a_requests, a_results, p6_reads, p6_returns, p6_phy[0], p6_phy[1],
            p5_reads, p5_returns, p5_phy[0], p5_phy[1], mask_cmds, mask_returns, pf_push, pf_pop,
            serial_issues, serial_results, fedp_issues, fedp_returns, p7_req, p7_rsp, p7_phys_rd,
            p7_phys_wr, p7_phy[0], p7_phy[1], p7_ack_holds, store_receipts, releases, p8_ars, p8_req,
            p8_rsp, p8_phys_rd, p8_phys_wr, p8_phy[0], p8_phy[1], p8_early_admits, p8_early_phy,
            p8_post_ars, p8_r_beats, p8_okay, p8_slverr, p8_r_holds, post_block_cycles,
            p8_native_rd, p8_native_before_write_ack,
        };
    }
    void require(bool cond, const char* why) {
        if (!cond) throw std::runtime_error(std::string(why) + " cycle=" + std::to_string(cycles));
        ++checks;
    }

    template <class Condition>
    void await(Condition ready, const char* why) {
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

    void publish() {
        dut.pub_cmd_tag = Job;
        dut.pub_cmd_n = N;
        dut.pub_cmd_k = K;
        dut.pub_cmd_a_base = ABase;
        dut.pub_cmd_dst_window_base = Result;
        dut.pub_cmd_dst_window_bytes = WindowBytes;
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
        require(dut.pub_cmd_ready && !dut.lease_valid, "no true common publication launch");
        publishing = true;
        step();
        dut.pub_cmd_valid = 0;
        await([&] { return dut.pub_valid; }, "no real AF4S publication result");
        require(dut.pub_publish && dut.pub_tag == Job && dut.pub_version == 1 && !dut.pub_error && !dut.pub_corrected &&
                dut.pub_b_base == BBase && dut.pub_b_bytes == BBytes && dut.pub_mx_base == MXBase && dut.pub_mx_bytes == MXBytes,
                "publication is not the expected layout-one lease");
        constexpr std::array<unsigned, 5> exact{171, 120, 120, 18, 15};
        require(pub_admits == exact && pub_retires == exact && !pending[0] && !pending[1],
                "source publication missed actual guard/native terminal work");
        overlay(image, BBase, f.b.weights);
        overlay(image, RawBase, f.b.scales);
        overlay(image, MXBase, f.mx);
        dut.pub_forward = 1;
        dut.eval();
        require(dut.pub_ready && dut.pub_valid, "publication not accepted jointly");
        step();
        dut.pub_forward = 0;
        publishing = false;
        ++publications;
    }

    void drive_ar() {
        const bool post_permit = receipt_taken && release_taken;
        dut.axi_arvalid = ar_offer && !probes[*ar_offer].ar && (*ar_offer == 0 || post_permit);
        if (ar_offer) dut.axi_arid = ArIds[*ar_offer];
    }
    void receive_r(unsigned index) {
        require(ar_offer == index && !dut.axi_rready, "AXI probe queued with occupied consumer");
        await([&] { return dut.axi_rvalid; }, "actual p8 read never returned RVALID");
        for (unsigned i = 0; i < Hold; ++i) {
            require(dut.axi_rvalid && !dut.axi_rready, "directed p8 backpressure failed to hold a real response");
            step();
        }
        dut.axi_rready = 1;
        step();
        dut.axi_rready = 0;
        require(probes[index].returned && !held_r, "held p8 R did not transfer");
        ar_offer.reset();
    }


    void observe_compute() {
        if (dut.reduce_valid && dut.reduce_ready) {
            require(compute_jobs == 0 && !publishing && dut.lease_valid && dut.reduce_tag == Tag,
                    "unexpected duplicate or unleased compute admission");
            ++compute_jobs;
        }
        if (dut.a_req_valid && dut.a_req_ready) {
            require(compute_jobs == 1 && a_requests == mask_returns && a_requests < Count &&
                    dut.a_req_job_tag == Job && dut.a_req_reduce_tag == Tag && dut.a_req_k_block == First + a_requests,
                    "real A demand skipped or borrowed K ownership");
            ++a_requests;
        }
        const bool a_fire = dut.a_rsp_valid && dut.a_rsp_ready;
        const bool b_admit = dut.rd_tile_valid && dut.rd_tile_ready;
        require(bool(dut.exec_cmd_fire) == a_fire && b_admit == a_fire,
                "actual A return, masked child, and real B tile did not transfer together");
        if (a_fire) {
            const unsigned ki = a_results;
            require(ki < Count && a_requests == ki + 1 && p6_returns == ki + 1 && mask_cmds == ki &&
                    dut.a_rsp_job_tag == Job && dut.a_rsp_reduce_tag == Tag && dut.a_rsp_k_block == First + ki &&
                    !dut.a_rsp_error && !dut.a_rsp_status && !dut.a_rsp_corrected &&
                    unpack<16>(dut.a_rsp_packed) == A[ki].data && dut.a_rsp_scale == A[ki].scale &&
                    dut.rd_tile_tag == Tag && dut.rd_tile_n == Tile && dut.rd_tile_k_block == First + ki &&
                    dut.exec_cmd_mask == Mask, "actual accepted A/child/B binding or decoded A bytes changed");
            ++a_results;
            ++mask_cmds;
        }

        const bool b_fire = dut.rd_rsp_valid && dut.rd_rsp_ready;
        require(bool(dut.pf_push) == b_fire && dut.pf_occupancy <= 1, "actual B tile/prefetch ownership changed");
        if (b_fire) {
            const unsigned ki = pf_push;
            require(ki < Count && mask_cmds == ki + 1 && p5_returns == (ki + 1) * 9 &&
                    !dut.rd_rsp_status && !dut.rd_rsp_corrected && dut.rd_rsp_job_tag == Job &&
                    dut.rd_rsp_tile_tag == Tag && dut.rd_rsp_tile_n == Tile && dut.rd_rsp_k_block == First + ki,
                    "prefetch accepted B before the genuine nine guarded reads or with wrong identity");
            const auto bytes = unpack<128>(dut.rd_rsp_b_tile);
            for (unsigned col = 0; col < Columns; ++col) {
                const unsigned id = block(col, First + ki);
                require(std::equal(bytes.begin() + 16 * col, bytes.begin() + 16 * (col + 1),
                                   f.b.weights.begin() + 16 * id) &&
                        uint8_t(dut.rd_rsp_scale_b >> (8 * col)) == f.b.scales[id], "actual published B bytes/scales mismatch");
            }
            ++pf_push;
        }

        const bool final_column = (serial_issues % Selected.size()) == Selected.size() - 1;
        require(bool(dut.pf_pop) == (dut.serial_issue && final_column), "prefetch head released before final selected issue");
        if (dut.pf_pop) ++pf_pop;
        if (dut.serial_issue) {
            const unsigned ki = serial_issues / Selected.size(), i = serial_issues % Selected.size();
            require(ki < Count && !serial && pf_push == ki + 1 && serial_results == serial_issues &&
                    dut.serial_in_job == Job && dut.serial_in_tile == Tag && dut.serial_in_n == Tile &&
                    dut.serial_in_k == First + ki && dut.serial_in_col == Selected[i] &&
                    dut.serial_in_c == (ki ? GroupD[i][ki - 1].back() : Seeds[Selected[i]]),
                    "actual masked serial issue lost its selected column or rounded C seed");
            serial = SerialDebt{ki, i};
            ++serial_issues;
        }
        require(bool(dut.group_issue) == bool(dut.fedp_issue), "group and real FEDP issue diverged");
        if (dut.fedp_issue) {
            require(serial && serial->issued == serial->returned && serial->issued < 4 && dut.fedp_controls_ok,
                    "unexpected real FEDP issue ordering or format");
            const auto& s = *serial;
            const unsigned g = s.issued;
            const auto& a = A[s.ki];
            const auto& b = SelectedB[s.lane][s.ki];
            const uint32_t c = g ? GroupD[s.lane][s.ki][g - 1] :
                               s.ki ? GroupD[s.lane][s.ki - 1].back() : Seeds[Selected[s.lane]];
            require(dut.issue_group == g && bool(dut.issue_last) == (g == 3) &&
                    dut.issue_a == raw_octets(a.data, g) && dut.issue_b == raw_octets(b.data, g) &&
                    dut.issue_scale_a == a.scale && dut.issue_scale_b == b.scale && dut.issue_c == c,
                    "real FEDP nibble lanes, raw scales, or FP32 recurrence changed");
            ++serial->issued;
            ++fedp_issues;
        }
        if (dut.fedp_return) {
            require(serial && serial->returned < serial->issued, "physical-independent FEDP response lacked an issue");
            const auto& s = *serial;
            require(dut.returned_d == GroupD[s.lane][s.ki][s.returned] &&
                    dut.returned_flags == group_flags(s.lane, s.ki, s.returned), "real FEDP return differs from exact sparse49 data");
            ++serial->returned;
            ++fedp_returns;
        }
        if (dut.serial_result) {
            require(serial && serial->issued == 4 && serial->returned == 4 &&
                    dut.serial_out_valid && dut.serial_out_job == Job && dut.serial_out_tile == Tag &&
                    dut.serial_out_n == Tile && dut.serial_out_k == First + serial->ki &&
                    dut.serial_out_col == Selected[serial->lane] &&
                    dut.serial_d == GroupD[serial->lane][serial->ki].back() &&
                    dut.serial_flags == tile_flags(serial->lane, serial->ki), "real serial terminal identity/D/flags changed");
            ++serial_results;
            serial.reset();
        }
        if (dut.exec_rsp_fire) {
            const unsigned ki = mask_returns;
            require(ki < Count && serial_results == (ki + 1) * Selected.size() && !serial &&
                    dut.exec_rsp_job == Job && dut.exec_rsp_tile == Tag && dut.exec_rsp_n == Tile &&
                    dut.exec_rsp_k == First + ki && dut.exec_rsp_mask == Mask &&
                    !dut.exec_rsp_status && !dut.exec_rsp_corrected,
                    "masked K result did not own every selected actual serial completion");
            for (unsigned col = 0; col < Columns; ++col) {
                const auto it = std::find(Selected.begin(), Selected.end(), col);
                const bool picked = it != Selected.end();
                const unsigned i = unsigned(it - Selected.begin());
                require(dut.exec_rsp_d[col] == (picked ? GroupD[i][ki].back() : 0u) &&
                        ((dut.exec_rsp_flags >> (5 * col)) & 31u) == (picked ? tile_flags(i, ki) : 0u),
                        "per-K D/FP flags differ or unselected column exposed data");
            }
            ++mask_returns;
        }
    }

    void observe_vector_and_store() {
        const bool vector_fire = dut.vec_rsp_valid && dut.vec_rsp_ready;
        require(bit(dut.guard_accept, StorePort) == vector_fire, "real completed vector did not join the actual p7 guard admission");
        if (dut.vec_rsp_valid) {
            require(!p7_admitted && mask_returns == Count && fedp_returns == 36 &&
                    dut.vec_rsp_job_tag == Job && dut.vec_rsp_reduce_tag == Tag && dut.vec_rsp_tile_n == Tile &&
                    dut.vec_rsp_col_mask == Mask && dut.vec_rsp_first_k_block == First && dut.vec_rsp_k_block_count == Count &&
                    !dut.vec_rsp_failed_k_block && dut.vec_rsp_completed_count == Count && !dut.vec_rsp_status &&
                    !dut.vec_rsp_a_status && !dut.vec_rsp_a_corrected && !dut.vec_rsp_b_corrected,
                    "p7 did not receive the real complete successful vector");
            for (unsigned col = 0; col < Columns; ++col) {
                const auto it = std::find(Selected.begin(), Selected.end(), col);
                const bool picked = it != Selected.end();
                const unsigned i = unsigned(it - Selected.begin());
                require(dut.vec_rsp_d_fp32[col] == (picked ? final_d(i) : 0u) &&
                        ((dut.vec_rsp_flags >> (5 * col)) & 31u) == (picked ? final_flags(i) : 0u),
                        "whole sparse49 vector differs from independent final words/flags");
            }
        }
        if (dut.p7_req_valid) {
            require(dut.vec_rsp_valid && dut.p7_req_op == 1 && dut.p7_req_beat == ResultBeat &&
                    dut.p7_req_tag == 0 && dut.p7_req_strobe == StoreStrobe &&
                    unpack<BeatBytes>(dut.p7_req_data) == merge_result(),
                    "actual p7 request changed sparse results or could touch a preserved lane");
        }
        if (vector_fire) {
            require(dut.p7_req_valid, "no real guard WRITE on accepted vector");
            ++vector_results;
            ++p7_req;
            p7_admitted = true;
        }
        if (dut.rsp_valid) {
            require(p7_retired && p7_write_acked && !receipt_taken && !dut.release_ready && !dut.release_fire &&
                    dut.rsp_job_tag == Job && dut.rsp_reduce_tag == Tag && dut.rsp_tile_n == Tile && dut.rsp_col_mask == Mask &&
                    dut.rsp_first_k_block == First && dut.rsp_k_block_count == Count && dut.rsp_dst_base == Result &&
                    !dut.rsp_status && !dut.rsp_vec_status && !dut.rsp_vec_a_status && !dut.rsp_vec_failed_k_block &&
                    dut.rsp_vec_completed_count == Count && !dut.rsp_vec_a_corrected && !dut.rsp_vec_b_corrected,
                    "store receipt preceded real ACK/guard terminal or changed held identity/data");
            if (dut.rsp_ready) { receipt_taken = true; ++store_receipts; }
        }
    }

    void observe_guard() {
        for (unsigned c = 0; c < BPort; ++c) {
            const bool accept = bit(dut.guard_accept, c), retire = bit(dut.guard_retire, c);
            require(!(accept || retire) || publishing, "publisher guard traffic appeared outside publication");
            pub_admits[c] += accept;
            pub_retires[c] += retire;
        }
        if (bit(dut.guard_retire, StorePort)) {
            require(p7_admitted && !p7_retired && p7_read_acked && p7_write_issued && p7_write_acked &&
                    dut.p7_rsp_op == 1 && dut.p7_rsp_tag == 0 && !dut.p7_rsp_corrected,
                    "p7 logical retirement lacked its actual matched physical write completion");
            p7_retired = true;
            ++p7_rsp;
        }

        const bool at = bit(dut.guard_retire, APort), bt = bit(dut.guard_retire, BPort);
        require(!(at && bt), "overlapping operand terminals in the one-K path");
        if (at || bt) {
            const unsigned port = at ? APort : BPort;
            require(operand && operand->port == port && operand->issued && operand->acked,
                    "operand guard returned without matched physical read completion");
            const auto& want = image.at(operand->beat);
            if (at) {
                require(dut.a_read_rsp_op == 0 && dut.a_read_rsp_tag == operand->tag &&
                        !dut.a_read_rsp_corrected && unpack<BeatBytes>(dut.a_read_rsp_data) == want,
                        "p6 actual guarded read echo/data mismatch");
                ++p6_returns;
            } else {
                require(dut.read_rsp_op == 0 && dut.read_rsp_tag == operand->tag &&
                        !dut.read_rsp_corrected && unpack<BeatBytes>(dut.read_rsp_data) == want,
                        "p5 actual guarded read echo/data mismatch");
                ++p5_returns;
            }
            operand.reset();
        }
        const bool aa = bit(dut.guard_accept, APort), ba = bit(dut.guard_accept, BPort);
        require(!(aa && ba), "one owned K path admitted overlapping operand reads");
        if (aa) {
            require(!operand && a_requests == p6_reads + 1 && p6_reads < Count &&
                    dut.a_read_req_op == 0 && dut.a_read_req_beat == a_address(First + p6_reads) / BeatBytes &&
                    dut.a_read_req_tag == p6_reads && !dut.a_read_req_strobe &&
                    unpack<BeatBytes>(dut.a_read_req_data) == Beat{}, "wrong actual p6 read operation/beat/tag");
            operand = OperandRead{APort, dut.a_read_req_beat, dut.a_read_req_tag};
            ++p6_reads;
        }
        if (ba) {
            const unsigned ki = p5_reads / 9, ordinal = p5_reads % 9;
            require(!operand && ki < Count && mask_cmds == ki + 1 && dut.read_req_op == 0 &&
                    dut.read_req_beat == b_address(First + ki, ordinal) / BeatBytes && dut.read_req_tag == ordinal &&
                    !dut.read_req_strobe && unpack<BeatBytes>(dut.read_req_data) == Beat{},
                    "wrong actual p5 stripe/MX read operation/beat/tag");
            operand = OperandRead{BPort, dut.read_req_beat, dut.read_req_tag};
            ++p5_reads;
        }
    }

    void observe_axi() {
        const bool afire = dut.axi_arvalid && dut.axi_arready;
        const bool gfire = dut.p8_req_valid && dut.p8_req_ready;
        const bool gretire = dut.p8_rsp_valid && dut.p8_rsp_ready;
        require(gfire == bit(dut.guard_accept, AxiPort) && gretire == bit(dut.guard_retire, AxiPort) &&
                gretire == bool(dut.p8_rsp_retire), "passive p8 guard monitors do not match actual tuple handshakes");
        if (afire || dut.p8_req_valid || gretire || dut.axi_rvalid)
            require(ar_offer.has_value(), "unsolicited p8 guard or AXI traffic");
        if (!ar_offer) return;
        const unsigned index = *ar_offer;
        auto& p = probes.at(index);
        if (afire) {
            require(!p.ar && dut.axi_araddr == Result && dut.axi_arid == ArIds[index] && !dut.axi_arlen &&
                    dut.axi_arsize == 6 && dut.axi_arburst == 1 && !dut.axi_arlock, "unexpected AXI read command");
            if (index == 0)
                require(p7_admitted && p7_write_issued && !p7_write_acked && !receipt_taken && !release_taken,
                        "first AXI request did not overlap actual pending physical WRITE");
            else {
                require(receipt_taken && release_taken, "post-receipt AXI AR accepted before receipt and true lease release");
                ++p8_post_ars;
            }
            p.ar = true;
            ++p8_ars;
        }
        if (dut.p8_req_valid) {
            require(p.ar && !p.admitted && dut.p8_req_op == 0 && dut.p8_req_beat == ResultBeat &&
                    dut.p8_req_tag == 0 && !dut.p8_req_strobe && unpack<BeatBytes>(dut.p8_req_data) == Beat{},
                    "p8 attempted a non-bound, duplicate, or non-read guard operation");
        }
        if (gfire) {
            if (index == 0) {
                require(p7_admitted && p7_read_acked && p7_write_issued && !p7_write_acked,
                        "actual p8 guard admission did not overlap true pending p7 WRITE");
                ++p8_early_admits;
            }
            p.admitted = true;
            ++p8_req;
        }
        if (gretire) {
            const bool error = index == 2;
            require(p.admitted && p.native_issued && p.issued && p.acked && !p.guard_returned &&
                    dut.p8_rsp_op == 0 && dut.p8_rsp_tag == 0 && !dut.p8_rsp_corrected &&
                    bool(dut.p8_rsp_error) == error && bit(dut.guard_errors, AxiPort) == error,
                    "p8 guard response lacked its actual accepted READ token or changed media status");
            require(unpack<BeatBytes>(dut.p8_rsp_data) == (error ? Beat{} : expected_result),
                    "actual p8 guard data differs from independent full-beat oracle");
            p.guard_returned = true;
            ++p8_rsp;
        }
        if (held_r) require(dut.axi_rvalid, "AXI RVALID dropped under backpressure");
        if (!dut.axi_rvalid) return;
        require(p.ar && p.admitted && p.native_issued && p.issued && p.acked && p.guard_returned && !p.returned,
                "p8 AXI RVALID before actual matched physical READ completion");
        const AxiReply got{dut.axi_rid, dut.axi_rresp, bool(dut.axi_rlast), unpack<BeatBytes>(dut.axi_rdata)};
        require(got.id == ArIds[index] && got.last && got.resp == (index == 2 ? 2u : 0u),
                "p8 AXI RID/RLAST/RRESP did not reflect its actual completed read");
        require(got.data == (index == 2 ? Beat{} : expected_result),
                "p8 AXI RDATA differs from independent full-beat oracle");
        if (held_r) require(got == *held_r, "p8 held AXI R tuple changed under backpressure");
        if (dut.axi_rready) {
            p.returned = true;
            ++p8_r_beats;
            if (index == 2) ++p8_slverr; else ++p8_okay;
            held_r.reset();
        } else {
            held_r = got;
            ++p8_r_holds;
        }
    }


    PhyCommand physical(unsigned lane) const {
        PhyCommand c{dut.phy_cmd_op[lane], dut.phy_cmd_bank[lane], dut.phy_cmd_row[lane],
                     dut.phy_cmd_col[lane], dut.phy_cmd_token[lane], {}};
        for (unsigned w = 0; w < c.data.size(); ++w) c.data[w] = dut.phy_cmd_wcode[lane][w];
        return c;
    }

    void observe_native_offer() {
        if (!dut.guard_native_req_valid || dut.guard_native_req_write ||
                dut.guard_native_req_beat != ResultBeat || !p7_write_issued)
            return;
        if (!p7_write_acked) ++p8_native_before_write_ack;
        require(p7_write_acked, "p8 native READ offered before true p7 WRITE ACK");
        require(ar_offer && probes[*ar_offer].admitted && !probes[*ar_offer].native_issued,
                "native beat-92 READ offer lacked a unique admitted p8 debt");
        if (dut.guard_native_req_ready) {
            probes[*ar_offer].native_issued = true;
            ++p8_native_rd;
        }
    }

    void observe_phy_offer(unsigned lane, const PhyCommand& c) {
        if (!publishing && c.op == Rd && c.beat(lane) == ResultBeat && p7_read_issued) {
            // Old p7 RMW read was already issued. Any further physical
            // READ offer is the independent p8 request, even if not ready.
            if (!p7_write_acked) ++p8_early_phy;
            require(p7_retired && p7_write_acked,
                    "p8 physical READ offered before true p7 WRITE/guard retirement");
            require(ar_offer && probes[*ar_offer].admitted && probes[*ar_offer].native_issued &&
                    !probes[*ar_offer].issued, "p8 PHY offer lacked actual accepted guard/native READ debt");
        }
    }

    void accept_phy(unsigned lane, const PhyCommand& c) {
        auto& row = rows[lane].at(c.bank);
        if (c.op == Act) { require(!row, "ACT while row open"); row = c.row; return; }
        if (c.op == Pre) { require(row.has_value(), "PRE while bank closed"); row.reset(); return; }
        if (c.op == Ref) { require(!row, "REF while bank open"); return; }
        require((c.op == Rd || c.op == Wr) && row == c.row && !pending[lane], "CAS lacks open row or idle lane");
        const unsigned beat = c.beat(lane);
        require(beat < Beats, "physical command outside modeled aperture");
        const bool write = c.op == Wr;
        unsigned port = Publish;
        bool error = false;
        if (publishing) {
            const bool dst = spans(beat, BBase, BBytes) || spans(beat, RawBase, RawBytes) || spans(beat, MXBase, MXBytes);
            require(dst || (!write && spans(beat, Source, FrameBytes)), "publisher accessed a non-fixture physical beat");
        } else if (beat == ResultBeat) {
            if (write) {
                if (p7_write_issued) ++p8_phys_wr;
                require(p7_admitted && p7_read_acked && !p7_write_issued && !p7_retired &&
                        c.data == encode_beat(expected_result), "real p7 WRITE missing RMW or changed selected/preserved bytes");
                port = StorePort;
                p7_write_issued = true;
                ++p7_phys_wr;
            } else if (!p7_read_issued) {
                require(p7_admitted && !p7_write_issued, "p7 old read lacked true masked WRITE admission");
                port = StorePort;
                p7_read_issued = true;
                ++p7_phys_rd;
            } else {
                require(p7_write_acked && p7_retired && ar_offer && probes[*ar_offer].admitted &&
                        probes[*ar_offer].native_issued && !probes[*ar_offer].issued,
                        "physical p8 READ not traceable to its actual guard/native debt after p7");
                port = AxiPort;
                auto& p = probes[*ar_offer];
                p.issued = true;
                ++p8_phys_rd;
                error = *ar_offer == 2;
            }
        } else {
            require(operand && !write && !operand->issued && operand->beat == beat,
                    "physical A/B read has no matching accepted operand transaction");
            port = operand->port;
            operand->issued = true;
        }
        pending[lane] = Pending{port, beat, c.token, cycles + 3 + lane, write, error, write ? c.data : memory[beat]};
    }

    void ack_phy(unsigned lane) {
        require(pending[lane] && dut.phy_cpl_token[lane] == pending[lane]->token,
                "PHY completion is not the actual held lane/token");
        const auto p = *pending[lane];
        require(bit(dut.phy_cpl_error, lane) == p.error, "wrong media status on actual PHY completion");
        if (p.port == Publish) {
            ++pub_phy[lane];
            if (p.write) memory[p.beat] = p.data;
        } else if (p.port == StorePort) {
            ++p7_phy[lane];
            if (p.write) {
                require(p7_write_issued && p7_read_acked && !p7_write_acked && !p.error,
                        "true successful p7 WRITE token acknowledged out of order");
                require(probes[0].admitted && p7_ack_holds == WriteHold && !probes[0].native_issued,
                        "p8 did not wait with native READ inhibited across the held true WRITE acknowledgment");
                memory[p.beat] = p.data;
                p7_write_acked = true;
            } else {
                require(p7_read_issued && !p7_read_acked && !p7_write_issued, "wrong p7 old-read completion");
                p7_read_acked = true;
            }
        } else if (p.port == AxiPort) {
            require(ar_offer && !p.write && p.beat == ResultBeat && probes[*ar_offer].issued &&
                    !probes[*ar_offer].acked && p.error == (*ar_offer == 2), "true p8 token returned to wrong probe/leg");
            probes[*ar_offer].acked = true;
            ++p8_phy[lane];
        } else {
            require(operand && operand->port == p.port && operand->issued && !operand->acked &&
                    operand->beat == p.beat && !p.write, "actual operand token returned without its live read");
            operand->acked = true;
            if (p.port == APort) ++p6_phy[lane]; else ++p5_phy[lane];
        }
        pending[lane].reset();
    }

    void step() {
        require(cycles < CycleLimit, "integration cycle budget exhausted");
        drive_ar();
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        bool held_write = false;
        for (unsigned lane = 0; lane < Lanes; ++lane) {
            if (!pending[lane] && (cycles + lane) % 7 != 3) dut.phy_cmd_ready |= uint8_t(1u << lane);
            if (!pending[lane] || pending[lane]->due > cycles) continue;
            const auto& p = *pending[lane];
            if (p.port == StorePort && p.write) {
                if (!probes[0].admitted) continue;
                if (p7_ack_holds < WriteHold) {
                    ++p7_ack_holds;
                    held_write = true;
                    continue;  // do not release this genuine pending PHY token
                }
            }
            dut.phy_cpl_valid |= uint8_t(1u << lane);
            if (p.error) dut.phy_cpl_error |= uint8_t(1u << lane);
            dut.phy_cpl_token[lane] = p.token;
            for (unsigned w = 0; w < p.data.size(); ++w) dut.phy_cpl_rcode[lane][w] = p.data[w];
        }
        dut.eval();
        require(!dut.axi_protocol_fault, "p8 AXI protocol fault before trusted physical reply");
        require(!dut.refresh_overdue && !dut.phy_protocol_fault && !dut.guard_protocol_fault && !dut.reader_fault &&
                !dut.a_source_fault && !dut.exec_fault && !dut.reduce_fault && !dut.store_fault,
                "unexpected fault on the real compute/store/readback chain");
        require((dut.guard_errors & dut.guard_retire & 0xffu) == 0, "unexpected error on original compute/store clients");
        if (held_write)
            require(p7_write_issued && !p7_write_acked && !p7_retired && probes[0].admitted &&
                    !probes[0].native_issued && !probes[0].issued && !dut.axi_rvalid && !dut.rsp_valid &&
                    !dut.release_ready && !dut.release_fire, "held real WRITE token leaked a p8 read, R, store receipt, or release");
        const bool had_receipt = receipt_taken;
        observe_compute();
        observe_vector_and_store();
        observe_guard();
        observe_axi();
        observe_native_offer();
        if (dut.release_fire) {
            require(had_receipt && !release_taken && dut.release_valid && dut.release_ready && dut.lease_valid &&
                    !dut.rsp_valid && !dut.reduce_ready, "common lease released before genuine consumed store receipt");
            release_taken = true;
            ++releases;
        }
        // Observe offers before accepting this cycle's physical ACK, so a
        // premature READ cannot hide behind a simultaneous completion.
        for (unsigned lane = 0; lane < Lanes; ++lane) {
            if (phy_stall[lane])
                require(bit(dut.phy_cmd_valid, lane) && physical(lane) == *phy_stall[lane],
                        "actual modeled PHY command changed while stalled");
            if (bit(dut.phy_cmd_valid, lane)) observe_phy_offer(lane, physical(lane));
        }
        for (unsigned lane = 0; lane < Lanes; ++lane) {
            if (bit(dut.phy_cpl_valid & dut.phy_cpl_ready, lane)) ack_phy(lane);
            if (!bit(dut.phy_cmd_valid, lane)) continue;
            const auto c = physical(lane);
            if (bit(dut.phy_cmd_ready, lane)) {
                phy_stall[lane].reset();
                accept_phy(lane, c);
            } else {
                phy_stall[lane] = c;
            }
        }
        edge();
    }
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        const auto f = fixture();
        Bench bench(f);
        bench.run();
        bench.report();
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "tb_de_fp4_b_guarded_result_axi_readback: " << e.what() << '\n';
        return 1;
    }
}

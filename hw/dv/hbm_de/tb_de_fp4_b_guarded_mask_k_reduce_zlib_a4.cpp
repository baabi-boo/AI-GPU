// SPDX-License-Identifier: Apache-2.0
#include "Vtb_de_fp4_b_guarded_mask_k_reduce_zlib_a4_top.h"
#include "af4s.hpp"
#include "tcu_layout/mxfp4_b_layout.hpp"
#include "tcu_v2_golden_ref.h"

#include <algorithm>
#include <array>
#include <bit>
#include <cstdint>
#include <iostream>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

namespace {
using namespace aigpu::quant::af4s;
constexpr unsigned N = 16, K = 128, KB = 4, Columns = 8, Groups = 4, Lanes = 2;
constexpr unsigned BeatBytes = 64, Beats = 96, Chunk = 16, Meta = 32, Count = 4, NT = 0, Mask = 0x08;
constexpr unsigned Source = 0x043e, BBase = 0x0900, RawBase = 0x0d00, MXBase = 0x0d40;
constexpr unsigned ABase = 0x1600, ErrorA = 0x1680, BadA = 0x1700, AWindowEnd = 0x1800;
constexpr unsigned ZSource = 0x0239, ZPadSource = 0x0339, FrameBytes = 729, ZBytes = 139, ZReads = 20;
constexpr unsigned BBytes = 1024, RawBytes = 64, MXBytes = 256, ABytes = 128, CycleLimit = 30000;
constexpr unsigned BPort = 5, APort = 6, ZPort = 7, WPort = 8, Ports = 9;
constexpr unsigned Act = 0, Pre = 1, Rd = 2, Wr = 3, Ref = 4;
constexpr unsigned ReduceTag = 0x96;
constexpr std::array<unsigned,1> Chosen{3};
constexpr std::array<unsigned,Ports> PortCounts{94,64,64,8,8,36,4,60,4};

using Beat = std::array<uint8_t,BeatBytes>;
using Code = std::array<uint32_t,18>;
using Image = std::array<Beat,Beats>;
using Block = std::array<uint8_t,Chunk>;
using TileB = std::array<uint8_t,Columns*Chunk>;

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

struct Fp {
    uint32_t d;
    unsigned flags;
    bool operator==(const Fp&) const = default;
};

using DVector = std::array<Fp, Columns>;
constexpr std::array<uint32_t, Columns> Seeds{
    0x3f000000, 0x42000000, 0xc2800000, 0x00000000, 0x7f800001, 0x7fc00001, 0x7f800001, 0x3e800000,
};

// All selected scale codes are 0x7f. In each eight-lane group the first
// nibble is the only nonzero lane; the four native A records use +1,+2,+4,-1
// against real published B +1. Each prior *accepted* result is the new C.
using ARecord = std::array<Beat,2>;
constexpr std::array<uint8_t,Count> a_code{2,4,6,10};
constexpr std::array<std::array<uint32_t,Groups>,Count> trajectory{{
    {0x3f800000,0x40000000,0x40400000,0x40800000},
    {0x40c00000,0x41000000,0x41200000,0x41400000},
    {0x41800000,0x41a00000,0x41c00000,0x41e00000},
    {0x41d80000,0x41d00000,0x41c80000,0x41c00000},
}};

constexpr unsigned block(unsigned k, unsigned col) { return (NT*Columns + col)*KB + k; }
uint32_t seed(unsigned col, unsigned k) { return k == 0 ? Seeds.at(col) : trajectory.at(k-1).back(); }
Fp k_result(unsigned, unsigned k) { return {trajectory.at(k).back(),0}; }
Fp final(unsigned col) { return k_result(col,Count-1); }

struct Fixture {
    Planes planes;
    Bytes b_frame, mx, zlib, pad_zlib;
    ARecord a{};
    Block a_packed(unsigned k) const {
        Block out{};
        std::copy_n(a.at(k/2).begin()+32*(k%2),Chunk,out.begin());
        return out;
    }
    uint8_t a_scale(unsigned k) const { return a.at(k/2).at(32*(k%2)+Chunk); }
    TileB tile(unsigned k) const {
        TileB out{};
        for (unsigned j = 0; j < Columns; ++j)
            std::copy_n(planes.weights.begin()+Chunk*block(k,j),Chunk,out.begin()+Chunk*j);
        return out;
    }
    uint64_t scales(unsigned k) const {
        uint64_t out = 0;
        for (unsigned j = 0; j < Columns; ++j) out |= uint64_t(planes.scales.at(block(k,j))) << (8*j);
        return out;
    }
};

Bytes member(const ARecord& data, bool bad_padding) {
    Bytes out{0x78,0x01,0x01,0x80,0x00,0x7f,0xff};
    for (const auto& beat : data) out.insert(out.end(),beat.begin(),beat.end());
    // The invalid pad is itself covered by a *valid* Adler; it must not be
    // categorized as a compression or media failure.
    if (bad_padding) out.back() = 0x6e;
    uint32_t a = 1, b = 0;
    for (auto it = out.begin()+7; it != out.end(); ++it) {
        a = (a+*it)%65521;
        b = (b+a)%65521;
    }
    if (((b<<16)|a) != (bad_padding ? 0x92de02c3u : 0x92700255u))
        throw std::runtime_error("independent A4 zlib fixture changed");
    out.insert(out.end(),{uint8_t(b>>8),uint8_t(b),uint8_t(a>>8),uint8_t(a)});
    return out;
}
Fixture make_fixture() {
    Fixture f;
    f.planes.weights.resize(BBytes);
    f.planes.scales.resize(RawBytes);
    constexpr unsigned pattern = 71;
    for (unsigned col = 0; col < N; ++col)
        for (unsigned k = 0; k < KB; ++k) {
            const unsigned i = col*KB+k;
            f.planes.scales[i] = uint8_t(pattern+29*col+113*k);
            for (unsigned j = 0; j < Chunk; ++j)
                if (i%4 > 1 || (i%4 == 1 && (j == 1 || j == 12)))
                    f.planes.weights[Chunk*i+j] = uint8_t(pattern+17*i+57*j);
        }
    f.planes.scales[1] = 0xff;
    f.planes.scales.back() = uint8_t(pattern^0x8c);
    f.planes.weights[45] = 0x80;
    for (unsigned k = 0; k < Count; ++k) {
        const unsigned b = block(k,Chosen.front());
        auto first = f.planes.weights.begin()+Chunk*b;
        std::fill_n(first,Chunk,uint8_t{0});
        f.planes.scales[b] = 0x7f;
        auto& row_beat = f.a[k/2];
        const unsigned row = 32*(k%2);
        for (unsigned g = 0; g < Groups; ++g) {
            first[4*g] = 2;
            row_beat[row+4*g] = a_code[k];
        }
        row_beat[row+Chunk] = 0x7f;
    }
    f.b_frame = encode(f.planes).bytes;
    f.mx.resize(MXBytes,0);
    for (unsigned col = 0; col < N; ++col)
        for (unsigned k = 0; k < KB; ++k)
            f.mx[(col/Columns*KB+k)*Meta+col%Columns] = f.planes.scales[col*KB+k];
    if (f.b_frame.size() != FrameBytes ||
        tcu_layout::metadata_to_le_bytes(tcu_layout::pack_mxfp4_b_metadata(f.planes,{N,K})) != f.mx)
        throw std::runtime_error("published AF4S encoder or independent MX byte map changed");
    f.zlib = member(f.a,false);
    f.pad_zlib = member(f.a,true);
    if (f.zlib.size() != ZBytes || f.pad_zlib.size() != ZBytes)
        throw std::runtime_error("fixed guarded compressed source lengths changed");
    return f;
}
struct Operand {
    std::vector<uint8_t> a,b;
    uint64_t wide_a = 0, wide_b = 0;
    uint8_t sa, sb;
};
Operand operand(const Fixture& f, unsigned col, unsigned k, unsigned group) {
    const unsigned i = block(k,col);
    Operand out{{},{},0,0,f.a_scale(k),f.planes.scales.at(i)};
    const auto ap = f.a_packed(k);
    for (unsigned lane = 0; lane < 8; ++lane) {
        const unsigned j = group*8+lane, shift = (j&1)*4;
        const uint8_t av = (ap.at(j/2) >> shift) & 15u;
        const uint8_t bv = (f.planes.weights.at(Chunk*i+j/2) >> shift) & 15u;
        out.a.push_back(av); out.b.push_back(bv);
        out.wide_a |= uint64_t(av) << (8*lane);
        out.wide_b |= uint64_t(bv) << (8*lane);
    }
    return out;
}
using Oracle = std::array<std::array<std::array<Fp,Groups>,Count>,Columns>;
Oracle check_golden(const Fixture& f) {
    using namespace tcu_v2_ref;
    Oracle reference{};
    for (unsigned col : Chosen) {
        uint32_t c = Seeds[col];
        for (unsigned k = 0; k < Count; ++k)
            for (unsigned g = 0; g < Groups; ++g) {
                const auto op = operand(f,col,k,g);
                const auto result = ref_fp4_fp6_fedp(FMT_MXFP4_E2M1,FMT_MXFP4_E2M1,SCALE_UE8M0,RM_RNE,
                                                     op.a,op.b,op.sa,op.sb,c,true);
                reference[col][k][g] = {result.d_bits,result.flags.pack()};
                if (reference[col][k][g] != Fp{trajectory[k][g],0})
                    throw std::runtime_error("fixed finite trajectory disagrees with independent architecture arithmetic");
                c = result.d_bits;
            }
    }
    return reference;
}


enum Mode { BadPadding, SecondWriteError, Good };
struct Job {
    Mode mode;
    unsigned tag, source, window, destination, status;
    unsigned writes() const { return mode == BadPadding ? 0 : 2; }
    unsigned committed() const { return mode == Good ? 128 : mode == SecondWriteError ? 64 : 0; }
};
constexpr std::array<Job,3> jobs{{
    {BadPadding,       0x31,ZPadSource,0x300,BadA,5},
    {SecondWriteError, 0x49,ZSource,0x200,ErrorA,3},
    {Good,             0x62,ZSource,0x200,ABase,0},
}};

struct Work {
    unsigned beat, tag;
    bool write, fail;
    uint64_t strobe;
    Beat data;
    enum { NEED_READ, NEED_WRITE, PAID } phase;
    bool native_live = false;
    std::optional<unsigned> first_native;
};
struct Native { unsigned port, beat; bool write, fail, issued = false, ack = false; Beat data; };
struct Physical { unsigned tag, token, due; Code code; };
struct Stats {
    unsigned commands = 0, source_commands = 0, source_results = 0, bytes = 0, lasts = 0;
    unsigned prep = 0, prep_hold = 0, padding = 0, bad_write = 0, good = 0, a_acknowledged = 0;
    unsigned launches = 0, pubs = 0, pub_hold = 0, releases = 0, release_hold = 0;
    unsigned a_pull = 0, a_result = 0, b_tiles = 0, b_results = 0, vector_in = 0, vector_out = 0;
    unsigned pushes = 0, pops = 0, serial_in = 0, serial_out = 0, issues = 0, returns = 0;
    unsigned reduce_in = 0, reduce_out = 0, vector_hold = 0, tail_hold = 0, lower_write_hold = 0, error_hold = 0, final_write_hold = 0;
    unsigned native_in = 0, native_out = 0, phy = 0, phy_ack = 0, media_error = 0, writes = 0;
    std::array<unsigned,Ports> req{}, rsp{};
    std::array<unsigned,2> lane{};
};
struct Current {
    const Job* job;
    unsigned z_out = 0, z_req = 0, z_ret = 0;
    unsigned wr_accepted = 0, wr_retired = 0, wr_ok = 0;
    bool source_started = false, source_retired = false, launched = false;
    bool prep_taken = false, pub_taken = false, reduce_taken = false, final_taken = false;
};
struct Reduction {
    unsigned a_started = 0, a_paid = 0, b_started = 0, b_paid = 0, child_in = 0, child_out = 0;
    unsigned pf_push = 0, pf_pop = 0, serial_in = 0, serial_out = 0, group = 0, pay_group = 0;
    bool owing_arithmetic = false;
};
unsigned local_col(unsigned issue) { return Chosen.at(issue % Chosen.size()); }
unsigned aligned_slice(unsigned base, unsigned size, unsigned ordinal) {
    const unsigned end = base + size;
    for (unsigned i = 0; base < end; ++i) {
        unsigned amount = 8;
        while (base % amount || base + amount > end) amount >>= 1;
        if (i == ordinal) return base;
        base += amount;
    }
    throw std::runtime_error("unplanned extra byte-feeder read");
}

class Bench {
public:
    Bench(const Fixture& fixture, const Oracle& oracle) : f(fixture), golden(oracle) {
        for (unsigned beat = 0; beat < Beats; ++beat)
            for (unsigned b = 0; b < BeatBytes; ++b)
                image[beat][b] = uint8_t(0x93+37*beat+19*b);
        overlay(image,Source,f.b_frame);
        overlay(image,ZSource,f.zlib);
        overlay(image,ZPadSource,f.pad_zlib);
        for (unsigned beat = 0; beat < Beats; ++beat) backing[beat] = encoded(image[beat]);
        for (unsigned i = 0; i < f.a.size(); ++i) {
            require(backing[ABase/BeatBytes+i] != encoded(f.a[i]),
                    "successful A4 destination did not begin with independent sentinels");
            require(backing[ErrorA/BeatBytes+i] != encoded(f.a[i]),
                    "second-write error destination was seeded with staged data");
        }
        dut.clk = 0; dut.reset = 1;
        dut.cmd_valid = dut.cmd_tag = dut.prep_rsp_ready = 0;
        dut.cmd_source_base = dut.cmd_source_window_base = dut.cmd_source_window_end = 0;
        dut.cmd_input_bytes = dut.cmd_dst_addr = dut.cmd_dst_window_base = dut.cmd_dst_window_end = 0;
        dut.pub_forward = dut.reduce_valid = dut.reduce_tag = dut.reduce_tile_n = dut.reduce_col_mask = 0;
        dut.reduce_first_k_block = dut.reduce_k_block_count = 0;
        for (unsigned c = 0; c < Columns; ++c) dut.reduce_c_fp32[c] = 0;
        dut.rsp_ready = dut.release_valid = dut.release_tag = 0;
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < Lanes; ++lane) {
            dut.phy_cpl_token[lane] = 0;
            for (unsigned w = 0; w < 18; ++w) dut.phy_cpl_rcode[lane][w] = 0;
        }
        for (unsigned n = 0; n < 4; ++n) {
            dut.clk = 0; dut.eval(); dut.clk = 1; dut.eval();
        }
        dut.clk = 0; dut.reset = 0; dut.eval();
    }

    void run() {
        start(jobs[0]);
        take_prep();
        require(!active && !dut.lease_valid && !dut.reduce_ready && !dut.release_ready,
                "valid-Adler bad native padding left a downstream lease");

        start(jobs[1]);
        wait([&] { return holding(1,WPort,ErrorA/BeatBytes+1); },
             "true upper encoded A4 WRITE error token not pending");
        hold(10);
        require(holding(1,WPort,ErrorA/BeatBytes+1) && active->wr_ok == 1 && active->wr_retired == 1 &&
                backing[ErrorA/BeatBytes] == encoded(f.a[0]) && !dut.prep_rsp_valid && !dut.launch_valid,
                "known lower WRITE prefix was not real, or upper error debt settled before actual ACK");
        pending[1]->due = cycles+2;
        take_prep();
        require(!active && !dut.lease_valid && !dut.reduce_ready && !dut.release_ready,
                "matched upper WRITE error left a downstream lease");

        start(jobs[2]);
        dut.reduce_valid = 1; dut.reduce_tag = ReduceTag; dut.reduce_tile_n = NT;
        dut.reduce_col_mask = Mask; dut.reduce_first_k_block = 0; dut.reduce_k_block_count = Count;
        for (unsigned c = 0; c < Columns; ++c) dut.reduce_c_fp32[c] = Seeds[c];
        constexpr unsigned ztail = (ZSource+ZBytes-4)/BeatBytes;
        wait([&] { return active->z_out == ABytes && holding(ztail&1u,ZPort,ztail); },
             "final Adler-only real PHY token was not held after all 128 provisional A4 bytes");
        hold(12);
        require(holding(ztail&1u,ZPort,ztail) && !active->source_retired && !dut.prep_rsp_valid &&
                !active->wr_accepted && !bit(dut.guard_offer,WPort) && !dut.launch_valid && !dut.reduce_ready,
                "genuine held checksum debt did not block both record writes and joined launch");
        pending[ztail&1u]->due = cycles+2;

        wait([&] { return holding(0,WPort,ABase/BeatBytes); }, "lower clean A4 WRITE not pending");
        hold(11);
        require(holding(0,WPort,ABase/BeatBytes) && active->wr_retired == 0 &&
                !bit(dut.guard_offer,WPort) && backing[ABase/BeatBytes] != encoded(f.a[0]),
                "upper WRITE offer or model update bypassed the genuinely held lower ACK");
        pending[0]->due = cycles+2;

        wait([&] { return holding(1,WPort,ABase/BeatBytes+1); }, "second genuine successful A4 WRITE not pending");
        hold(14);
        require(holding(1,WPort,ABase/BeatBytes+1) && active->wr_ok == 1 && active->wr_retired == 1 &&
                backing[ABase/BeatBytes] == encoded(f.a[0]) &&
                backing[ABase/BeatBytes+1] != encoded(f.a[1]) &&
                !dut.prep_rsp_valid && !dut.launch_valid && !dut.reduce_ready,
                "held upper WRITE ACK let a preparation, publication, or computation escape");
        pending[1]->due = cycles+2;

        take_prep();
        require(active && active->prep_taken && active->launched &&
                backing[ABase/BeatBytes] == encoded(f.a[0]) &&
                backing[ABase/BeatBytes+1] == encoded(f.a[1]),
                "clean 128-byte receipt did not follow both actually persisted WRITE codewords");
        wait([&] { return bool(dut.pub_valid); }, "real AF4S B publication receipt did not appear");
        hold(8);
        require(!dut.pub_ready && !dut.lease_valid && !dut.reduce_ready,"unaccepted B publication enabled a real read");
        dut.pub_forward = 1; tick(); dut.pub_forward = 0;
        wait([&] { return active->reduce_taken; }, "joined imported A4/B lease did not admit queued reduction");
        dut.release_tag = jobs.back().tag; dut.release_valid = 1;
        wait([&] { return bool(dut.rsp_valid); }, "real four-K recurrence result never appeared");
        hold(8);
        require(!dut.release_ready && !dut.release_fire,"release bypassed a held result");
        dut.rsp_ready = 1; tick(); dut.rsp_ready = 0;
        wait([&] { return !active; }, "real tagged joined release did not retire the lease");
        dut.release_valid = 0; hold(4);
        verify_totals();
    }
    void print() const {
        std::cout << "PASS de_fp4_b_guarded_mask_k_reduce_zlib_a4 checks=" << checks << " cycles=" << cycles
                  << " af4s_bytes=" << f.b_frame.size() << " commands=" << total.commands
                  << " source_commands=" << total.source_commands << " source_results=" << total.source_results
                  << " staged_bytes=" << total.bytes << " staged_lasts=" << total.lasts
                  << " prep_receipts=" << total.prep << " prep_hold=" << total.prep_hold
                  << " bad_padding=" << total.padding << " second_write_error=" << total.bad_write << " good=" << total.good
                  << " a_acked_writes=" << total.a_acknowledged
                  << " launches=" << total.launches << " publications=" << total.pubs
                  << " publication_hold=" << total.pub_hold << " releases=" << total.releases
                  << " release_hold=" << total.release_hold << " tail_hold=" << total.tail_hold
                  << " lower_ack_hold=" << total.lower_write_hold
                  << " error_ack_hold=" << total.error_hold << " final_ack_hold=" << total.final_write_hold
                  << " a_pulls=" << total.a_pull << " a_results=" << total.a_result
                  << " b_tiles=" << total.b_tiles << " b_results=" << total.b_results
                  << " masked_commands=" << total.vector_in << " masked_results=" << total.vector_out
                  << " prefetch_push=" << total.pushes << " prefetch_pop=" << total.pops
                  << " serial_issues=" << total.serial_in << " serial_results=" << total.serial_out
                  << " fedp_issues=" << total.issues << " fedp_returns=" << total.returns
                  << " reduce_in=" << total.reduce_in << " reduce_out=" << total.reduce_out
                  << " vector_hold=" << total.vector_hold;
        for (unsigned p = 0; p < Ports; ++p) std::cout << " p" << p << "=" << total.req[p];
        std::cout << " native_requests=" << total.native_in << " native_returns=" << total.native_out
                  << " phy=" << total.phy << " phy_returns=" << total.phy_ack << " phy_errors=" << total.media_error
                  << " phy_writes=" << total.writes << " lane0=" << total.lane[0] << " lane1=" << total.lane[1] << '\n';
    }

private:
    Vtb_de_fp4_b_guarded_mask_k_reduce_zlib_a4_top dut;
    const Fixture& f;
    const Oracle& golden;
    Image image{}; // Independently expected decoded writes and merge preserves.
    std::array<Code,Beats> backing{}; // Genuine accepted transmit codeword, stored only on matching clean PHY ACK.
    std::array<std::optional<Work>,Ports> work{};
    std::array<std::optional<Native>,256> native{};
    std::array<std::optional<Physical>,Lanes> pending{};
    std::array<std::array<std::optional<unsigned>,8>,Lanes> bank_rows{};
    std::optional<Current> active;
    const Job* queued = nullptr;
    Reduction arithmetic{};
    Stats total{};
    unsigned checks = 0, cycles = 0;
    bool prep_held = false, pub_held = false, vector_held = false;
    void require(bool ok, const char* why) {
        ++checks;
        if (!ok) throw std::runtime_error(std::string(why)+" at cycle "+std::to_string(cycles)+
            " / prep, native, PHY "+std::to_string(total.prep)+"/"+
            std::to_string(total.native_out)+"/"+std::to_string(total.phy_ack));
    }
    template <typename Ready> void wait(Ready ready, const char* why) {
        for (unsigned n = 0; n < 12000 && !ready(); ++n) tick();
        require(ready(),why);
    }
    void hold(unsigned n) { while (n--) tick(); }
    bool holding(unsigned lane, unsigned port, unsigned beat) const {
        if (!pending[lane] || pending[lane]->due) return false;
        const auto& n = native[pending[lane]->tag];
        return n && n->port == port && n->beat == beat;
    }
    void start(const Job& job) {
        require(!active && !queued && !dut.cmd_valid,"replacement A4 command while owner was still active");
        queued = &job;
        dut.cmd_valid = 1; dut.cmd_tag = job.tag;
        dut.cmd_source_base = job.source;
        dut.cmd_source_window_base = job.window; dut.cmd_source_window_end = job.window+0x100;
        dut.cmd_input_bytes = ZBytes; dut.cmd_dst_addr = job.destination;
        dut.cmd_dst_window_base = ABase; dut.cmd_dst_window_end = AWindowEnd;
        wait([&] { return active && active->job == &job; }, "true A4 materialization command not accepted");
    }
    void take_prep() {
        wait([&] { return bool(dut.prep_rsp_valid); }, "real typed A4 preparation did not appear");
        hold(6);
        require(!dut.launch_valid && !dut.launch_fire && !dut.release_ready,
                "unaccepted A4 preparation escaped downstream join");
        dut.prep_rsp_ready = 1;
        wait([&] { return !active || active->prep_taken; }, "actual A4 receipt did not retire through join");
        dut.prep_rsp_ready = 0;
        dut.eval();
    }

    void observe_application() {
        if (!active || !active->launched)
            require(!(dut.guard_offer & 0x7fu) && !dut.reduce_ready && !dut.pub_valid,
                    "an actual B publisher/reader or A consumer was offered before joined A4 success");
        if (prep_held) require(dut.prep_rsp_valid,"held A4 receipt withdrew VALID");
        if (pub_held) require(dut.pub_valid,"held real B publication withdrew VALID");
        if (vector_held) require(dut.rsp_valid,"held final vector withdrew VALID");
        prep_held = dut.prep_rsp_valid && !dut.prep_rsp_fire;
        pub_held = dut.pub_valid && !dut.pub_ready;
        vector_held = dut.rsp_valid && !dut.rsp_ready;
        if (!active) return;
        auto& j = *active;
        const auto& p = *j.job;
        if (p.mode == Good && holding(0,WPort,ABase/BeatBytes))
            require(!bit(dut.guard_offer,WPort),"upper A4 WRITE offered before genuine matching lower WRITE ACK");
        if (j.wr_retired < p.writes()) {
            require(!dut.prep_rsp_valid && !dut.prep_rsp_publish && !dut.prep_rsp_a_base &&
                    !dut.prep_rsp_logical_k && !dut.prep_rsp_committed_bytes,
                    "raw A4 receipt/descriptor presented before the last genuine required WRITE ACK");
        }
        if (!j.source_retired)
            require(!bit(dut.guard_offer,WPort),"A4 WRITE before a genuine clean source terminal");
        if (dut.record_cmd_fire) {
            require(!j.source_started,"duplicate real zlib source launch");
            j.source_started = true;
            ++total.source_commands;
        }
        if (dut.record_out_fire) {
            const unsigned i = j.z_out;
            const uint8_t expected = p.mode == BadPadding && i == ABytes-1
                                   ? uint8_t{0x6e} : f.a.at(i/BeatBytes).at(i%BeatBytes);
            require(j.source_started && !j.source_retired && i < ABytes &&
                    dut.record_staged_bytes == i && dut.record_out_data == expected &&
                    bool(dut.record_out_last) == (i+1 == ABytes),
                    "true zlib output changed native record/scale/padding/terminal marker");
            ++j.z_out; ++total.bytes;
            total.lasts += unsigned(dut.record_out_last);
        }
        if (dut.record_source_retire_fire) {
            require(j.source_started && !j.source_retired && j.z_req == ZReads && j.z_ret == ZReads &&
                    j.z_out == ABytes && dut.record_staged_bytes == ABytes && !dut.record_source_retire_status,
                    "actual zlib source did not transfer the complete verified 128-byte member");
            j.source_retired = true;
            ++total.source_results;
        }
        if (dut.launch_valid)
            require(p.mode == Good && j.source_retired && j.wr_retired == 2 && j.wr_ok == 2 && !j.launched &&
                    dut.launch_tag == p.tag && dut.launch_a_base == ABase &&
                    dut.launch_n_columns == N && dut.launch_logical_k == K,
                    "joined consumer launch before both genuine qualified WRITE acknowledgments");
        if (dut.prep_rsp_valid) {
            const bool success = p.mode == Good;
            require(!j.prep_taken && j.source_retired && j.wr_retired == p.writes() &&
                    j.wr_ok*BeatBytes == p.committed() && dut.prep_rsp_tag == p.tag &&
                    dut.prep_rsp_status == p.status && bool(dut.prep_rsp_publish) == success &&
                    dut.prep_rsp_a_base == (success ? ABase : 0) && dut.prep_rsp_logical_k == (success ? K : 0) &&
                    dut.prep_rsp_source_valid && !dut.prep_rsp_source_status && !dut.prep_rsp_zlib_status &&
                    !dut.prep_rsp_raw_error && !dut.prep_rsp_source_corrected &&
                    dut.prep_rsp_source_transferred_bytes == ABytes && dut.prep_rsp_committed_bytes == p.committed(),
                    "held A4 receipt did not preserve honest prefix, source diagnostics and publication");
            if (dut.prep_rsp_fire) {
                require(dut.prep_rsp_ready && bool(dut.launch_fire) == success,
                        "true A4 result and all successful launch members were not joined atomically");
                j.prep_taken = true; ++total.prep;
                total.padding += unsigned(p.mode == BadPadding);
                total.bad_write += unsigned(p.mode == SecondWriteError);
                total.good += unsigned(success);
            } else ++total.prep_hold;
        }
        if (dut.launch_fire) {
            require(dut.launch_valid && dut.prep_rsp_fire,"joined launch bypassed real A4 ownership");
            j.launched = true; ++total.launches;
        }

        if (dut.pub_valid) {
            require(j.launched && !j.pub_taken && dut.pub_tag == p.tag && dut.pub_publish && !dut.pub_error &&
                    !dut.pub_corrected && dut.pub_version == 1 && dut.pub_b_base == BBase && dut.pub_b_bytes == BBytes &&
                    dut.pub_mx_base == MXBase && dut.pub_mx_bytes == MXBytes,
                    "real held AF4S publication did not echo the actual imported lease, bounds and exact layout");
            if (dut.pub_ready) {
                for (unsigned c = 0; c < BPort; ++c)
                    require(total.req[c] == PortCounts[c] && total.rsp[c] == total.req[c],
                            "AF4S publication preceded complete true guard stores/readback");
                check_plane(BBase,f.planes.weights);
                check_plane(RawBase,f.planes.scales);
                check_plane(MXBase,f.mx);
                j.pub_taken = true; ++total.pubs;
            } else ++total.pub_hold;
        }
        if (dut.lease_valid)
            require(j.pub_taken && dut.lease_status == 0,"B lease not acquired from accepted actual publication");
        if (dut.reduce_ready)
            require(j.pub_taken && j.launched && p.mode == Good && dut.lease_valid,
                    "live vector readiness bypassed imported A or accepted B descriptor");
        if (dut.reduce_valid && dut.reduce_ready) {
            require(!j.reduce_taken && dut.reduce_tag == ReduceTag && dut.reduce_tile_n == NT &&
                    dut.reduce_col_mask == Mask && dut.reduce_first_k_block == 0 && dut.reduce_k_block_count == Count,
                    "actual reduction accepted drifted fixture or repeated owner");
            for (unsigned c = 0; c < Columns; ++c)
                require(dut.reduce_c_fp32[c] == Seeds[c],"actual reduction seed changed before acceptance");
            j.reduce_taken = true; ++total.reduce_in;
        }

        if (dut.rsp_valid) {
            require(j.reduce_taken && !j.final_taken && arithmetic.child_out == Count &&
                    arithmetic.pay_group == Count*Chosen.size()*Groups &&
                    dut.rsp_job_tag == p.tag && dut.rsp_reduce_tag == ReduceTag && dut.rsp_tile_n == NT &&
                    dut.rsp_col_mask == Mask && dut.rsp_first_k_block == 0 && dut.rsp_k_block_count == Count &&
                    dut.rsp_completed_count == Count && !dut.rsp_failed_k_block && !dut.rsp_status &&
                    !dut.rsp_a_status && !dut.rsp_a_corrected && !dut.rsp_b_corrected,
                    "final vector identity/count/status escaped actual imported A and B arithmetic");
            for (unsigned col = 0; col < Columns; ++col)
                require(Fp{dut.rsp_d_fp32[col],flags(dut.rsp_flags,col)} == (bit(Mask,col) ? final(col) : Fp{}),
                        "actual final C24/flags changed or unselected payload leaked");
            if (dut.rsp_ready) { j.final_taken = true; ++total.reduce_out; }
            else ++total.vector_hold;
        }
        if (dut.release_valid && !dut.release_ready) ++total.release_hold;
        if (dut.release_fire) {
            require(dut.release_valid && dut.release_ready && dut.release_tag == p.tag && p.mode == Good &&
                    j.prep_taken && j.final_taken && !dut.rsp_valid,
                    "actual joint release bypassed tagged prep/terminal ownership");
            ++total.releases;
        }
    }
    static unsigned flags(uint64_t packed, unsigned col) { return unsigned((packed >> (5*col)) & 31u); }
    void check_plane(unsigned addr, const Bytes& want) {
        for (unsigned i = 0; i < want.size(); ++i)
            require(image[(addr+i)/BeatBytes][(addr+i)%BeatBytes] == want[i],
                    "independent physical media plane differs after genuine publisher writes");
    }

    void observe_arithmetic() {
        if (!active || !active->reduce_taken)
            require(!dut.a_req_valid && !dut.rd_tile_valid && !dut.pf_push && !dut.serial_issue && !dut.fedp_issue,
                    "real arithmetic or A/B request escaped before actual authorized reduce command");
        if (dut.a_req_valid && dut.a_req_ready) {
            const unsigned k = arithmetic.a_started;
            require(active && active->reduce_taken && k < Count && k == arithmetic.child_out &&
                    dut.a_req_job_tag == active->job->tag && dut.a_req_reduce_tag == ReduceTag &&
                    dut.a_req_k_block == k, "real A demand was speculative, duplicated or had wrong import owner/K");
            ++arithmetic.a_started; ++total.a_pull;
        }
        const bool a_taken = dut.a_rsp_valid && dut.a_rsp_ready;
        if (a_taken) {
            const unsigned k = arithmetic.a_paid;
            require(k < arithmetic.a_started && k < Count && total.rsp[APort] == k+1 &&
                    dut.a_rsp_job_tag == active->job->tag && dut.a_rsp_reduce_tag == ReduceTag &&
                    dut.a_rsp_k_block == k && !dut.a_rsp_error && !dut.a_rsp_status && !dut.a_rsp_corrected &&
                    unpack<Chunk>(dut.a_rsp_packed) == f.a_packed(k) && dut.a_rsp_scale == f.a_scale(k),
                    "A consumer did not read the imported selected 32-byte half via its own acknowledged READ");
            ++arithmetic.a_paid; ++total.a_result;
        }
        const bool b_taken = dut.rd_tile_valid && dut.rd_tile_ready;
        require(bool(dut.exec_cmd_fire) == a_taken && b_taken == a_taken,
                "masked dispatch did not share exact real A and B tile acceptance");
        if (b_taken) {
            const unsigned k = arithmetic.child_in;
            require(k < Count && arithmetic.a_paid == k+1 && arithmetic.child_out == k &&
                    dut.rd_tile_tag == ReduceTag && dut.rd_tile_n == NT && dut.rd_tile_k_block == k &&
                    dut.exec_cmd_mask == Mask && unpack<Chunk>(dut.exec_cmd_a) == f.a_packed(k) &&
                    dut.exec_cmd_scale == f.a_scale(k),
                    "masked child was not bound to the genuinely read A half and matching B coordinates");
            for (unsigned c : Chosen)
                require(dut.exec_cmd_c[c] == seed(c,k),"accepted masked C did not carry selected previous rounded output");
            ++arithmetic.child_in; ++arithmetic.b_started; ++total.vector_in; ++total.b_tiles;
        }
        const bool b_result = dut.rd_rsp_valid && dut.rd_rsp_ready;
        require(bool(dut.pf_push) == b_result,"only actual complete B result may push real prefetch");
        if (b_result) {
            const unsigned k = arithmetic.b_paid;
            require(k < Count && k < arithmetic.b_started && total.rsp[BPort] == 9*(k+1) &&
                    dut.rd_rsp_job_tag == active->job->tag && dut.rd_rsp_tile_tag == ReduceTag &&
                    dut.rd_rsp_tile_n == NT && dut.rd_rsp_k_block == k && !dut.rd_rsp_status &&
                    !dut.rd_rsp_corrected && unpack<Columns*Chunk>(dut.rd_rsp_b_tile) == f.tile(k) &&
                    dut.rd_rsp_scale_b == f.scales(k),
                    "actual B guard reader terminal differed from independent tile bytes/scales or ownership");
            ++arithmetic.b_paid; ++arithmetic.pf_push;
            ++total.b_results; ++total.pushes;
        }
        if (dut.pf_head_valid) {
            require(arithmetic.pf_push == arithmetic.pf_pop+1 && dut.pf_occupancy == 1,
                    "prefetch head was not exactly the current owned same-K tile");
            const unsigned k = arithmetic.pf_pop;
            require(k < Count && unpack<Chunk>(dut.pf_head_a) == f.a_packed(k) &&
                    dut.pf_head_scale_a == f.a_scale(k) &&
                    unpack<Columns*Chunk>(dut.pf_head_b) == f.tile(k) && dut.pf_head_scale_b == f.scales(k),
                    "actual held prefetch data did not preserve imported A and separately published B");
        }
        if (dut.serial_issue) {
            const unsigned ordinal = arithmetic.serial_in;
            const unsigned k = ordinal / Chosen.size(), col = local_col(ordinal);
            const bool last = ordinal % Chosen.size() == Chosen.size()-1;
            require(k < Count && arithmetic.serial_out == ordinal && k < arithmetic.b_paid && dut.pf_head_valid &&
                    dut.serial_in_job == active->job->tag && dut.serial_in_tile == ReduceTag &&
                    dut.serial_in_n == NT && dut.serial_in_k == k && dut.serial_in_col == col &&
                    dut.serial_in_c == seed(col,k) && bool(dut.pf_pop) == last,
                    "actual serialized column/rounding seed or last-slot PF pop changed");
            ++arithmetic.serial_in; ++total.serial_in;
            if (last) { ++arithmetic.pf_pop; ++total.pops; }
        } else require(!dut.pf_pop,"prefetch pop had no actual last selected issue");
        require(bool(dut.group_issue) == bool(dut.fedp_issue) && !(dut.fedp_issue && dut.fedp_return),
                "actual operand group and true FEDP issue or return were not atomic");
        if (dut.fedp_issue) {
            const unsigned i = arithmetic.group, k = i/(Groups*Chosen.size()), g = i%Groups;
            const unsigned col = local_col(i/Groups);
            require(k < Count && !arithmetic.owing_arithmetic && arithmetic.group == arithmetic.pay_group &&
                    arithmetic.serial_in == i/Groups+1 && arithmetic.serial_out == i/Groups,
                    "FEDP offered before real selected serial owner or borrowed unaccepted result");
            const auto op = operand(f,col,k,g);
            const uint32_t c = g ? golden[col][k][g-1].d : seed(col,k);
            require(dut.fedp_controls_ok && dut.issue_group == g && bool(dut.issue_last) == (g == Groups-1) &&
                    dut.issue_a == op.wide_a && dut.issue_b == op.wide_b && dut.issue_scale_a == op.sa &&
                    dut.issue_scale_b == op.sb && dut.issue_c == c,
                    "actual raw group/scale/rounded-C input disagreed with imported A and encoded B");
            arithmetic.owing_arithmetic = true; ++arithmetic.group; ++total.issues;
        }
        if (dut.fedp_return) {
            const unsigned i = arithmetic.pay_group, k = i/(Groups*Chosen.size()), g = i%Groups;
            const unsigned col = local_col(i/Groups);
            require(k < Count && arithmetic.owing_arithmetic &&
                    Fp{dut.returned_d,dut.returned_flags} == golden[col][k][g],
                    "actual physical FEDP result disagreed with independent exact architecture and literal golden");
            arithmetic.owing_arithmetic = false; ++arithmetic.pay_group; ++total.returns;
        }
        if (dut.serial_out_valid) {
            const unsigned ordinal = arithmetic.serial_out;
            const unsigned k = ordinal/Chosen.size(), col = local_col(ordinal);
            require(k < Count && arithmetic.serial_in == ordinal+1 && !arithmetic.owing_arithmetic &&
                    arithmetic.pay_group == Groups*(ordinal+1) &&
                    dut.serial_out_job == active->job->tag && dut.serial_out_tile == ReduceTag &&
                    dut.serial_out_n == NT && dut.serial_out_k == k && dut.serial_out_col == col &&
                    Fp{dut.serial_d,dut.serial_flags} == k_result(col,k),
                    "actual serial result escaped four true arithmetic returns or changed exact FP32/flags");
            if (dut.serial_result) { ++arithmetic.serial_out; ++total.serial_out; }
        }
        if (dut.exec_rsp_valid) {
            const unsigned k = arithmetic.child_out;
            require(k < Count && arithmetic.serial_out == Chosen.size()*(k+1) &&
                    dut.exec_rsp_job == active->job->tag && dut.exec_rsp_tile == ReduceTag &&
                    dut.exec_rsp_n == NT && dut.exec_rsp_k == k && dut.exec_rsp_mask == Mask &&
                    !dut.exec_rsp_status && !dut.exec_rsp_corrected,
                    "actual masked child published before its selected serial returned");
            for (unsigned col = 0; col < Columns; ++col)
                require(Fp{dut.exec_rsp_d[col],flags(dut.exec_rsp_flags,col)} ==
                        (bit(Mask,col) ? k_result(col,k) : Fp{}),"per-K vector packed FP32/flags differed");
            if (dut.exec_rsp_fire) { ++arithmetic.child_out; ++total.vector_out; }
        }
    }

    Work plan(unsigned port) {
        require(active.has_value() && total.req[port] < PortCounts[port],"unowned or extra client guard offer");
        auto& j = *active;
        const auto& p = *j.job;
        const unsigned ordinal = total.req[port];
        unsigned addr = 0, bytes = 0;
        const uint8_t* source = nullptr;
        if (port < BPort) {
            require(p.mode == Good && j.launched && !j.pub_taken,"AF4S physical work escaped actual joined launch");
            switch(port) {
                case 0: addr = aligned_slice(Source,FrameBytes,ordinal); break;
                case 1: addr = BBase + Chunk*ordinal; bytes = Chunk; source = f.planes.weights.data()+Chunk*ordinal; break;
                case 2: addr = RawBase + ordinal; bytes = 1; source = f.planes.scales.data()+ordinal; break;
                case 3: addr = RawBase + 8*ordinal; break;
                case 4: addr = MXBase + Meta*ordinal; bytes = Meta; source = f.mx.data()+Meta*ordinal; break;
                default: throw std::runtime_error("unknown real publisher client");
            }
        } else if (port == BPort) {
            require(j.reduce_taken && arithmetic.b_started > ordinal/9 &&
                    dut.req_tag[port] == ordinal%9, "B reader did not own the requested K/tile ordinal");
            const unsigned k = ordinal/9, c = ordinal%9;
            addr = c < Columns ? BBase+Chunk*block(k,c) : MXBase+Meta*(NT*KB+k);
        } else if (port == APort) {
            require(j.reduce_taken && j.wr_ok == 2 && arithmetic.a_started == ordinal+1 &&
                    dut.req_tag[port] == ordinal, "A read was speculative, before real WRITE ACK, or lost its rotated local tag");
            addr = ABase + 32*ordinal;
        } else if (port == ZPort) {
            require(j.source_started && !j.source_retired && j.z_req < ZReads && dut.req_tag[port] == 0x50,
                    "guarded zlib offered excess/not-owned source traffic or wrong READ tag");
            addr = aligned_slice(p.source,ZBytes,j.z_req);
        } else {
            require(j.source_retired && j.z_out == ABytes && j.wr_accepted < p.writes() &&
                    j.wr_accepted == j.wr_retired && j.wr_ok == j.wr_accepted && dut.req_tag[port] == ordinal,
                    "upper or unverified A4 WRITE offer lacked a clean lower ACK/source or exact tag");
            addr = p.destination + BeatBytes*j.wr_accepted;
            bytes = BeatBytes;
            source = f.a.at(j.wr_accepted).data();
        }
        Work out{addr/BeatBytes,dut.req_tag[port],bytes != 0,port == WPort && p.mode == SecondWriteError && j.wr_accepted == 1,
                 0,{},bytes == BeatBytes ? Work::NEED_WRITE : Work::NEED_READ,false,{}};
        for (unsigned i = 0; i < bytes; ++i) {
            const unsigned at = addr%BeatBytes+i;
            out.strobe |= uint64_t{1} << at;
            out.data[at] = source[i];
        }
        require(dut.req_op[port] == unsigned(out.write) && dut.req_beat[port] == out.beat &&
                dut.req_strobe[port] == out.strobe, "actual guard beat/op/byte strobes differ from independent plan");
        const auto raw = unpack<BeatBytes>(dut.req_data[port]);
        if (!out.write) require(raw == Beat{},"READ did not have canonical unused data");
        for (unsigned i = 0; i < BeatBytes; ++i)
            if ((out.strobe >> i) & 1u)
                require(raw[i] == out.data[i],"actual guard WRITE changed selected source byte");
        return out;
    }
    void observe_guard() {
        for (unsigned c = 0; c < Ports; ++c) {
            if (!bit(dut.guard_retire,c)) continue;
            require(work[c] && work[c]->phase == Work::PAID && !work[c]->native_live,
                    "logical guard response escaped actual matching native/PHY debt");
            const auto& w = *work[c];
            require(dut.rsp_guard_op[c] == unsigned(w.write) && dut.rsp_guard_tag[c] == w.tag &&
                    bit(dut.guard_errors,c) == w.fail && !bit(dut.guard_corrected,c),
                    "logical guard return changed actual captured direction, tag or media status");
            const Beat wanted = w.write || w.fail ? Beat{} : image[w.beat];
            require(unpack<BeatBytes>(dut.rsp_guard_data[c]) == wanted,
                    "actual guarded whole-beat read response differed from independent media or fail zero");
            if (c == ZPort) ++active->z_ret;
            if (c == WPort) {
                ++active->wr_retired;
                active->wr_ok += unsigned(!w.fail);
                total.a_acknowledged += unsigned(!w.fail);
            }
            work[c].reset();
            ++total.rsp[c];
        }
        for (unsigned c = 0; c < Ports; ++c) {
            if (!bit(dut.guard_offer,c)) continue;
            require(!work[c],"client offered another request before its matching actual logical terminal");
            const auto p = plan(c);
            if (!bit(dut.guard_accept,c)) continue;
            work[c] = p;
            ++total.req[c];
            if (c == ZPort) ++active->z_req;
            if (c == WPort) ++active->wr_accepted;
        }
    }
    void observe_native() {
        if (dut.native_rsp_valid && dut.native_rsp_ready) {
            const unsigned tag = dut.native_rsp_tag;
            require(native[tag] && native[tag]->ack,"native return had no true physically accepted/completed transaction");
            const auto& q = *native[tag];
            require(bool(dut.native_rsp_write) == q.write && bool(dut.native_rsp_error) == q.fail &&
                    !dut.native_rsp_corrected && unpack<BeatBytes>(dut.native_rsp_data) == (q.write || q.fail ? Beat{} : q.data),
                    "actual PHY/native matching status, data or RMW direction changed");
            require(work[q.port] && work[q.port]->native_live,"native response lost its real shared guard owner");
            auto& w = *work[q.port];
            w.native_live = false;
            w.phase = w.write && !q.write ? Work::NEED_WRITE : Work::PAID;
            native[tag].reset();
            ++total.native_out;
        }
        if (!dut.native_req_valid) return;
        const unsigned tag = dut.native_req_tag, beat = dut.native_req_beat;
        const bool write = dut.native_req_write;
        unsigned selected = Ports;
        for (unsigned c = 0; c < Ports; ++c)
            if (work[c] && !work[c]->native_live && work[c]->beat == beat &&
                work[c]->phase == (write ? Work::NEED_WRITE : Work::NEED_READ)) {
                require(selected == Ports,"ambiguous native owner on one real beat");
                selected = c;
            }
        require(selected < Ports && !native[tag],"native offer lacked one true guard owner or reused a live tag");
        auto& w = *work[selected];
        Beat bytes = image.at(beat);
        if (write) {
            for (unsigned i = 0; i < BeatBytes; ++i)
                if ((w.strobe >> i) & 1u) bytes[i] = w.data[i];
            if (w.first_native) require(tag == (*w.first_native ^ 8u),
                                       "actual RMW changed slot/generation between READ and WRITE");
        }
        require(unpack<BeatBytes>(dut.native_req_data) == (write ? bytes : Beat{}),
                "actual native WRITE merge changed complete independently checked beat");
        if (dut.native_req_ready) {
            if (!write && w.write) w.first_native = tag;
            w.native_live = true;
            native[tag] = Native{selected,beat,write,w.fail,false,false,bytes};
            ++total.native_in;
        }
    }

    void drive_phy() {
        dut.phy_cmd_ready = dut.phy_cpl_valid = dut.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < Lanes; ++lane) {
            if (!pending[lane] && (cycles + lane*2) % 7 != 1)
                dut.phy_cmd_ready |= 1u << lane;
            if (!pending[lane] || !pending[lane]->due || pending[lane]->due > cycles) continue;
            const auto& q = *native[pending[lane]->tag];
            const auto data = q.write ? Code{} : pending[lane]->code;
            dut.phy_cpl_valid |= 1u << lane;
            if (q.fail) dut.phy_cpl_error |= 1u << lane;
            dut.phy_cpl_token[lane] = pending[lane]->token;
            for (unsigned w = 0; w < data.size(); ++w) dut.phy_cpl_rcode[lane][w] = data[w];
        }
    }
    void observe_media() {
        for (unsigned lane = 0; lane < Lanes; ++lane) {
            if (pending[lane] && !pending[lane]->due) {
                const auto& q = *native[pending[lane]->tag];
                require(active && !dut.prep_rsp_valid && !dut.launch_valid && !dut.reduce_ready &&
                        !(dut.guard_offer & 0x7fu),"record or downstream work presented while true held PHY token remained owed");
                if (q.port == ZPort) {
                    require(active->job->mode == Good && !active->source_retired && !active->wr_accepted &&
                            !bit(dut.guard_offer,WPort),"true WRITE offered before withheld Adler read paid real debt");
                    if (active->z_out == ABytes) ++total.tail_hold;
                } else {
                    require(q.port == WPort && active->source_retired,"held WRITE lacked verified source");
                    if (q.beat == active->job->destination/BeatBytes) {
                        require(active->job->mode == Good && active->wr_accepted == 1 &&
                                active->wr_retired == 0 && active->wr_ok == 0,
                                "genuine lower WRITE was incorrectly settled");
                        ++total.lower_write_hold;
                    } else {
                        require(active->wr_accepted == 2 && active->wr_retired == 1 && active->wr_ok == 1,
                                "while upper WRITE was unacknowledged the proven prefix was not exactly 64 bytes");
                        if (q.fail) ++total.error_hold;
                        else ++total.final_write_hold;
                    }
                }
            }
            if (bit(dut.phy_cpl_valid & dut.phy_cpl_ready,lane)) {
                require(pending[lane] && native[pending[lane]->tag] &&
                        dut.phy_cpl_token[lane] == pending[lane]->token,
                        "actual PHY ACK was not for accepted channel-local token");
                auto& q = *native[pending[lane]->tag];
                require(q.issued && !q.ack && bit(dut.phy_cpl_error,lane) == q.fail,
                        "physical matched ACK changed media error or already paid token");
                q.ack = true;
                if (q.write && !q.fail) {
                    // Capture the *transmitted* codeword only on the
                    // matching clean ACK. Later p6 uses this backing,
                    // never freshly encoded constructor fixture data.
                    backing[q.beat] = pending[lane]->code;
                    image[q.beat] = q.data;
                } else if (!q.write)
                    require(pending[lane]->code == backing[q.beat],
                            "accepted PHY READ did not return its still-stored codeword");
                ++total.phy_ack;
                total.media_error += unsigned(q.fail);
                pending[lane].reset();
            }
            if (!bit(dut.phy_cmd_valid,lane)) continue;
            const unsigned op = dut.phy_cmd_op[lane];
            const unsigned bank = dut.phy_cmd_bank[lane], row = dut.phy_cmd_row[lane];
            if (op == Act || op == Pre || op == Ref) {
                if (bit(dut.phy_cmd_ready,lane)) {
                    auto& opened = bank_rows[lane][bank];
                    if (op == Act) {
                        require(!opened,"PHY ACT over an open bank");
                        opened = row;
                    } else if (op == Pre) {
                        require(opened.has_value(),"PHY PRE without an open bank");
                        opened.reset();
                    } else require(!opened,"PHY refresh over an open bank");
                }
                continue;
            }
            const bool write = op == Wr;
            require(write || op == Rd,"reserved actual PHY command");
            const unsigned beat = (((row*8+bank)*64 + dut.phy_cmd_col[lane])*Lanes) + lane;
            unsigned tag = 256;
            for (unsigned t = 0; t < 256; ++t)
                if (native[t] && !native[t]->issued && native[t]->beat == beat && native[t]->write == write) {
                    require(tag == 256,"ambiguous true PHY CAS for pending native operations");
                    tag = t;
                }
            require(tag < 256,"real PHY offer lacked a matching accepted native beat/direction");
            const auto& q = *native[tag];
            require(bank_rows[lane][bank] == row,"actual physical CAS did not match open bank row");
            Code wire_code = backing[q.beat];
            if (write) {
                for (unsigned w = 0; w < wire_code.size(); ++w) wire_code[w] = dut.phy_cmd_wcode[lane][w];
                require(wire_code == encoded(q.data),"actual SECDED encoded store differs from exact independent data");
            }
            if (bit(dut.phy_cmd_ready,lane)) {
                require(!pending[lane],"test PHY admitted another CAS while one token was still held");
                const bool last_source = active->job->mode == Good && q.port == ZPort &&
                    q.beat == (ZSource+ZBytes-4)/BeatBytes;
                const bool upper_write = q.port == WPort &&
                    q.beat == active->job->destination/BeatBytes+1;
                const bool lower_clean_write = active->job->mode == Good && q.port == WPort &&
                    q.beat == ABase/BeatBytes;
                const bool withhold = last_source || upper_write || lower_clean_write;
                pending[lane] = Physical{tag,dut.phy_cmd_token[lane],withhold ? 0u : cycles+4+lane,wire_code};
                native[tag]->issued = true;
                ++total.phy; ++total.lane[lane]; total.writes += unsigned(write);
            }
        }
    }

    void tick() {
        require(cycles < CycleLimit,"fixed A4 native-composition watchdog expired");
        dut.clk = 0; drive_phy(); dut.eval();
        require(!dut.record_source_fault && !dut.record_store_fault &&
                !dut.a_source_fault && !dut.reduce_fault && !dut.reader_fault && !dut.exec_fault &&
                !dut.guard_protocol_fault && !dut.phy_protocol_fault && !dut.refresh_overdue,
                "matched media error or a semantic pad failure raised an unrelated protocol/refresh fault");
        const bool accept = dut.cmd_valid && dut.cmd_ready;
        require(bool(dut.cmd_fire) == accept && bool(dut.cmd_valid) == (queued != nullptr) &&
                (!active || !dut.cmd_ready),"incoming preparation replaced a live joined owner");
        if (queued)
            require(dut.cmd_tag == queued->tag && dut.cmd_source_base == queued->source &&
                    dut.cmd_source_window_base == queued->window && dut.cmd_source_window_end == queued->window+256 &&
                    dut.cmd_input_bytes == ZBytes && dut.cmd_dst_addr == queued->destination &&
                    dut.cmd_dst_window_base == ABase && dut.cmd_dst_window_end == AWindowEnd,
                    "actual guarded source or destination descriptor changed before command acceptance");
        const bool consume_reduce = dut.reduce_valid && dut.reduce_ready;
        const bool close = dut.release_fire || (active && active->job->mode != Good && dut.prep_rsp_fire);
        observe_application(); observe_arithmetic(); observe_guard(); observe_native(); observe_media();
        dut.clk = 1; dut.eval(); ++cycles;
        if (consume_reduce) dut.reduce_valid = 0;
        if (close) active.reset();
        if (accept) {
            require(!active && queued,"new preparation admitted before older lease was closed");
            active = Current{queued}; queued = nullptr; dut.cmd_valid = 0;
            ++total.commands;
        }
    }
    void verify_totals() {
        require(!active && !queued && !pending[0] && !pending[1] &&
                std::none_of(work.begin(),work.end(),[](const auto& x) { return x.has_value(); }) &&
                std::none_of(native.begin(),native.end(),[](const auto& x) { return x.has_value(); }),
                "shared guard/native or joined lease debt did not drain");
        require(total.commands == 3 && total.source_commands == 3 && total.source_results == 3 &&
                total.bytes == 384 && total.lasts == 3 && total.prep == 3 && total.a_acknowledged == 3 &&
                total.padding == 1 && total.bad_write == 1 && total.good == 1 &&
                total.launches == 1 && total.pubs == 1 && total.releases == 1 && total.prep_hold >= 18 &&
                total.pub_hold >= 8 && total.tail_hold >= 12 && total.lower_write_hold >= 11 &&
                total.error_hold >= 10 && total.final_write_hold >= 14,
                "typed A4 outcomes, honest media-issued prefix or actual blocked launch evidence changed");
        require(total.req == PortCounts && total.rsp == PortCounts && total.native_in == 478 && total.native_out == 478 &&
                total.phy == 478 && total.phy_ack == 478 && total.media_error == 1 && total.writes == 140 &&
                total.lane == std::array<unsigned,2>{309,169}, "shared nine-client/native PHY workload departed the fixed fixture");
        require(total.a_pull == 4 && total.a_result == 4 && total.b_tiles == 4 && total.b_results == 4 &&
                total.vector_in == 4 && total.vector_out == 4 && total.pushes == 4 && total.pops == 4 &&
                total.serial_in == 4 && total.serial_out == 4 && total.issues == 16 && total.returns == 16 &&
                total.reduce_in == 1 && total.reduce_out == 1 && total.vector_hold >= 8 && total.release_hold >= 8,
                "quad real A/B data and selected serial/FEDP recurrence or release coverage changed");
    }
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc,argv);
    try {
        const auto fixture = make_fixture();
        const auto golden = check_golden(fixture);
        Bench bench(fixture,golden);
        bench.run();
        bench.print();
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "test_de_fp4_b_guarded_mask_k_reduce_zlib_a4: " << e.what() << '\n';
        return 1;
    }
}

// SPDX-License-Identifier: Apache-2.0
#include "Vtb_de_fp4_b_guarded_mask_k_reduce_zlib_a_top.h"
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
constexpr unsigned N = 16, K = 64, KB = 2, Blocks = 32, Columns = 8, Groups = 4, Lanes = 2;
constexpr unsigned BeatBytes = 64, Beats = 96, Chunk = 16, Meta = 32, Count = 2, NT = 1, Mask = 0x49;
constexpr unsigned Source = 0x043e, BBase = 0x0800, RawBase = 0x0a00, MXBase = 0x0a80;
constexpr unsigned BArena = 0x0400, BArenaEnd = 0x1000, ABase = 0x1600, ErrorA = 0x1640, BadA = 0x1680;
constexpr unsigned ZSource = 0x0239, ZBadSource = 0x0339, FrameBytes = 365, ZBytes = 75;
constexpr unsigned BBytes = 512, RawBytes = 32, MXBytes = 128, ABytes = 64, CycleLimit = 30000;
constexpr unsigned BPort = 5, APort = 6, ZPort = 7, WPort = 8, Ports = 9;
constexpr unsigned Act = 0, Pre = 1, Rd = 2, Wr = 3, Ref = 4;
constexpr unsigned ReduceTag = 0x96;
constexpr std::array<unsigned,3> Chosen{0,3,6};
constexpr std::array<unsigned,Ports> PortCounts{48,32,32,4,4,18,2,36,2};
constexpr std::array<unsigned,9> BBeats{36,36,37,37,38,38,39,39,43};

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
}};

// Indexed by local columns 0/3/6, then K=0/1 (same checked operands as earlier K=1/2 deck).
// Raw NV occurs only at the first column6 group. Across K the held vector
// preserves NV for column6 and NX for column3, without mixing columns.
constexpr std::array<std::array<BVector, Count>, Chosen.size()> BVectors{{
    {{
        {from_hex("0200000040000000000a000001000000"), 0x80,
         {{{0x3fc00000,0}, {0x40600000,0}, {0x40200000,0}, {0x40400000,0}}}},
        {from_hex("00200000000000000000000000000000"), 0x7e,
         {{{0x3f800000,0}, {0x3f800000,0}, {0x3f800000,0}, {0x3f800000,0}}}},
    }},
    {{
        {from_hex("02000000200000000002000002000000"), 0x80,
         {{{0x4b800002,1}, {0x4b800002,1}, {0x4b800002,1}, {0x4b800002,1}}}},
        {from_hex("00200000000000000000000000000000"), 0x95,
         {{{0x40800000,0}, {0x40800000,0}, {0x40800000,0}, {0x40800000,0}}}},
    }},
    {{
        {from_hex("04000000200000000005000007000000"), 0x7f,
         {{{0x7fc00000,16}, {0x7fc00000,0}, {0x7fc00000,0}, {0x7fc00000,0}}}},
        {from_hex("00200000000000000000000000000000"), 0x7f,
         {{{0x7fc00000,0}, {0x7fc00000,0}, {0x7fc00000,0}, {0x7fc00000,0}}}},
    }},
}};

constexpr unsigned block(unsigned k, unsigned col) { return (NT*Columns + col)*KB + k; }
const BVector& literal(unsigned col, unsigned k) {
    const auto found = std::find(Chosen.begin(), Chosen.end(), col);
    if (found == Chosen.end()) throw std::runtime_error("no checked arithmetic for the unselected column");
    return BVectors.at(found - Chosen.begin()).at(k);
}
uint32_t seed(unsigned col, unsigned k) {
    return k == 0 ? Seeds.at(col) : literal(col,k-1).fp.back().d;
}
Fp k_result(unsigned col, unsigned k) {
    Fp f = literal(col,k).fp.back();
    for (const auto v : literal(col,k).fp) f.flags |= v.flags;
    return f;
}
Fp final(unsigned col) {
    Fp f = k_result(col,1);
    f.flags |= k_result(col,0).flags;
    return f;
}
struct Fixture {
    Planes planes;
    Bytes b_frame, mx, zlib, bad_zlib;
    Beat a{};
    Block a_packed(unsigned k) const {
        Block out{};
        std::copy_n(a.begin() + 32*k,Chunk,out.begin());
        return out;
    }
    uint8_t a_scale(unsigned k) const { return a[32*k + Chunk]; }
    TileB tile(unsigned k) const {
        TileB out{};
        for (unsigned j = 0; j < Columns; ++j)
            std::copy_n(planes.weights.begin() + Chunk*block(k,j),Chunk,out.begin()+Chunk*j);
        return out;
    }
    uint64_t scales(unsigned k) const {
        uint64_t out = 0;
        for (unsigned j = 0; j < Columns; ++j) out |= uint64_t(planes.scales.at(block(k,j))) << (8*j);
        return out;
    }
};
Fixture make_fixture() {
    Fixture f;
    f.planes.weights.resize(BBytes);
    f.planes.scales.resize(RawBytes);
    constexpr unsigned pattern = 71;
    for (unsigned col = 0; col < N; ++col)
        for (unsigned k = 0; k < KB; ++k) {
            const unsigned i = col*KB+k;
            f.planes.scales[i] = uint8_t(pattern + 29*col + 113*k);
            for (unsigned b = 0; b < Chunk; ++b)
                if (i % 4 > 1 || (i % 4 == 1 && (b == 1 || b == 12)))
                    f.planes.weights[Chunk*i+b] = uint8_t(pattern + 17*i + 57*b);
        }
    f.planes.scales[1] = 0xff;
    f.planes.scales.back() = uint8_t(pattern ^ 0x8c);
    f.planes.weights[45] = 0x80;
    for (unsigned col : Chosen)
        for (unsigned k = 0; k < Count; ++k) {
            const auto& v = literal(col,k);
            const auto i = block(k,col);
            std::copy(v.bytes.begin(),v.bytes.end(),f.planes.weights.begin()+Chunk*i);
            f.planes.scales[i] = v.scale;
        }
    f.b_frame = encode(f.planes).bytes;
    f.mx.resize(MXBytes,0);
    for (unsigned col = 0; col < N; ++col)
        for (unsigned k = 0; k < KB; ++k)
            f.mx[(col/Columns*KB+k)*Meta+col%Columns] = f.planes.scales[col*KB+k];
    if (f.b_frame.size() != FrameBytes ||
        tcu_layout::metadata_to_le_bytes(tcu_layout::pack_mxfp4_b_metadata(f.planes,{N,K})) != f.mx)
        throw std::runtime_error("actual AF4S host encoder or independently laid out MX bytes changed");

    f.zlib = {0x78,0x01,0x01,0x40,0x00,0xbf,0xff};
    for (unsigned k = 0; k < Count; ++k) {
        std::copy(AVectors[k].bytes.begin(),AVectors[k].bytes.end(),f.a.begin()+32*k);
        f.a[32*k+Chunk] = AVectors[k].scale;
    }
    f.zlib.insert(f.zlib.end(),f.a.begin(),f.a.end());
    unsigned a = 1, b = 0;
    for (const auto value : f.a) {
        a = (a+value)%65521;
        b = (b+a)%65521;
    }
    if (a != 0x01c6 || b != 0x3c26) throw std::runtime_error("independent A record checksum changed");
    f.zlib.insert(f.zlib.end(),{uint8_t(b>>8),uint8_t(b),uint8_t(a>>8),uint8_t(a)});
    f.bad_zlib = f.zlib;
    f.bad_zlib.back() ^= 1;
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
                if (reference[col][k][g] != literal(col,k).fp[g])
                    throw std::runtime_error("new exact A/B fixture disagrees with known group transfer or architecture golden");
                c = result.d_bits;
            }
    }
    if (final(0) != Fp{0x3f800000,0} || final(3) != Fp{0x40800000,1} || final(6) != Fp{0x7fc00000,16})
        throw std::runtime_error("exact three selected final FP32/flags changed");
    return reference;
}

enum Mode { Overlap, BadAdler, ErrorWrite, Good };
struct Job {
    Mode mode;
    unsigned tag, source, window, destination, status, record, source_status, zlib_status;
    bool has_record() const { return mode != Overlap; }
    bool write() const { return mode == Good || mode == ErrorWrite; }
};
constexpr std::array<Job,4> jobs{{
    {Overlap,0x18,ZSource,0x200,RawBase,1,0,0,0},
    {BadAdler,0x31,ZBadSource,0x300,BadA,3,2,5,5},
    {ErrorWrite,0x49,ZSource,0x200,ErrorA,4,3,0,0},
    {Good,0x62,ZSource,0x200,ABase,0,0,0,0},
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
    unsigned commands = 0, record_commands = 0, record_results = 0, source_results = 0, bytes = 0, lasts = 0;
    unsigned prep = 0, prep_hold = 0, invalid = 0, bad_adler = 0, bad_write = 0, good = 0;
    unsigned launches = 0, pubs = 0, pub_hold = 0, releases = 0, release_hold = 0;
    unsigned a_pull = 0, a_result = 0, b_tiles = 0, b_results = 0, vector_in = 0, vector_out = 0;
    unsigned pushes = 0, pops = 0, serial_in = 0, serial_out = 0, issues = 0, returns = 0;
    unsigned reduce_in = 0, reduce_out = 0, vector_hold = 0, tail_hold = 0, write_hold = 0;
    unsigned native_in = 0, native_out = 0, phy = 0, phy_ack = 0, media_error = 0, writes = 0;
    std::array<unsigned,Ports> req{}, rsp{};
    std::array<unsigned,2> lane{};
};
struct Current {
    const Job* job;
    unsigned z_out = 0, z_req = 0, z_ret = 0;
    bool record = false, source_retired = false, record_retired = false, wr_owned = false, wr_ret = false, launched = false;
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
                image[beat][b] = uint8_t(0x93 + 37*beat + 19*b);
        overlay(image,Source,f.b_frame);
        overlay(image,ZSource,f.zlib);
        overlay(image,ZBadSource,f.bad_zlib);
        for (unsigned beat = 0; beat < Beats; ++beat) backing[beat] = encoded(image[beat]);
        require(backing[ABase/BeatBytes] != encoded(f.a),"A destination was illegally preseeded with the result");
        for (unsigned i = 0; i < BytesForA; ++i)
            if (image[ABase/BeatBytes][i] != f.a[i]) ++initial_a_difference;
        require(initial_a_difference > 50,"A destination did not have independent visible sentinels");
        dut.clk = 0; dut.reset = 1;
        dut.cmd_valid = dut.cmd_tag = dut.prep_rsp_ready = 0;
        dut.cmd_a_source_base = dut.cmd_a_source_window_base = dut.cmd_a_source_window_end = 0;
        dut.cmd_a_input_bytes = dut.cmd_a_dst_addr = 0;
        dut.cmd_b_window_base = dut.cmd_b_window_end = dut.cmd_b_source_base = dut.cmd_b_input_bytes = 0;
        dut.cmd_b_weight_base = dut.cmd_b_raw_scale_base = dut.cmd_b_mx_base = 0;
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
        for (unsigned i = 0; i < jobs.size(); ++i) {
            start(jobs[i]);
            if (jobs[i].mode == Good) break;
            take_prep();
            require(!active && !dut.lease_valid && !dut.reduce_ready && !dut.release_ready,
                    "failed import left a B/A execution lease");
        }

        dut.reduce_valid = 1;
        dut.reduce_tag = ReduceTag;
        dut.reduce_tile_n = NT;
        dut.reduce_col_mask = Mask;
        dut.reduce_first_k_block = 0;
        dut.reduce_k_block_count = Count;
        for (unsigned c = 0; c < Columns; ++c) dut.reduce_c_fp32[c] = Seeds[c];
        const unsigned good_z_tail = (ZSource + ZBytes - 4)/BeatBytes;
        wait([&] { return active->z_out == ABytes && holding(0,ZPort,good_z_tail); },
             "actual Adler-only READ not owed after exact 64 staged A bytes");
        hold(10);
        require(holding(0,ZPort,good_z_tail) && !active->source_retired &&
                !active->wr_owned && !dut.launch_valid && !dut.reduce_ready,
                "late good checksum witness did not actually block record write and joined launch");
        pending[0]->due = cycles + 2;
        wait([&] { return holding(0,WPort,ABase/BeatBytes); }, "actual accepted encoded A WRITE not pending");
        hold(14);
        require(holding(0,WPort,ABase/BeatBytes) && !active->wr_ret &&
                image[ABase/BeatBytes] != f.a && !dut.launch_valid && !dut.reduce_ready,
                "real held write ACK let dependent publisher/consumer or persisted bytes escape");
        pending[0]->due = cycles + 2;

        take_prep();
        require(active && active->prep_taken && backing[ABase/BeatBytes] == encoded(f.a) && image[ABase/BeatBytes] == f.a,
                "successful import prep did not follow genuinely committed selected record and joined lease");
        wait([&] { return bool(dut.pub_valid); }, "actual AF4S B publication receipt did not appear");
        hold(8);
        require(!dut.pub_ready && !dut.lease_valid && !dut.reduce_ready, "unaccepted publication enabled a real read");
        dut.pub_forward = 1; tick(); dut.pub_forward = 0;
        wait([&] { return active->reduce_taken; }, "imported A/B lease never admitted its queued real vector");

        dut.release_tag = jobs.back().tag;
        dut.release_valid = 1;
        wait([&] { return bool(dut.rsp_valid); }, "real vector result never appeared");
        hold(8);
        require(!dut.release_ready && !dut.release_fire, "release bypassed a held exact vector result");
        dut.rsp_ready = 1; tick(); dut.rsp_ready = 0;
        wait([&] { return !active; }, "actual matching joined release did not close owner");
        dut.release_valid = 0;
        hold(4);
        verify_totals();
    }
    void print() const {
        std::cout << "PASS de_fp4_b_guarded_mask_k_reduce_zlib_a checks=" << checks << " cycles=" << cycles
                  << " af4s_bytes=" << f.b_frame.size() << " imports=" << total.commands
                  << " record_commands=" << total.record_commands << " record_results=" << total.record_results
                  << " source_results=" << total.source_results << " staged_bytes=" << total.bytes
                  << " staged_lasts=" << total.lasts << " prep_receipts=" << total.prep << " prep_hold=" << total.prep_hold
                  << " overlap=" << total.invalid << " bad_adler=" << total.bad_adler << " write_error=" << total.bad_write
                  << " good=" << total.good << " launches=" << total.launches << " publications=" << total.pubs
                  << " publication_hold=" << total.pub_hold << " releases=" << total.releases << " release_hold=" << total.release_hold
                  << " a_pulls=" << total.a_pull << " a_results=" << total.a_result
                  << " b_tiles=" << total.b_tiles << " b_results=" << total.b_results
                  << " masked_commands=" << total.vector_in << " masked_results=" << total.vector_out
                  << " prefetch_push=" << total.pushes << " prefetch_pop=" << total.pops
                  << " serial_issues=" << total.serial_in << " serial_results=" << total.serial_out
                  << " fedp_issues=" << total.issues << " fedp_returns=" << total.returns
                  << " reduce_in=" << total.reduce_in << " reduce_out=" << total.reduce_out
                  << " vector_hold=" << total.vector_hold << " tail_hold=" << total.tail_hold << " write_hold=" << total.write_hold;
        for (unsigned p = 0; p < Ports; ++p) std::cout << " p" << p << "=" << total.req[p];
        std::cout << " native_requests=" << total.native_in << " native_returns=" << total.native_out
                  << " phy=" << total.phy << " phy_returns=" << total.phy_ack << " phy_errors=" << total.media_error
                  << " phy_writes=" << total.writes << " lane0=" << total.lane[0] << " lane1=" << total.lane[1] << '\n';
    }

private:
    static constexpr unsigned BytesForA = 64;
    Vtb_de_fp4_b_guarded_mask_k_reduce_zlib_a_top dut;
    const Fixture& f;
    const Oracle& golden;
    Image image{}; // Independent decoded oracle updated after an exact observed store.
    std::array<Code,Beats> backing{}; // Actual modeled wire storage used for all later READs.
    std::array<std::optional<Work>,Ports> work{};
    std::array<std::optional<Native>,256> native{};
    std::array<std::optional<Physical>,Lanes> pending{};
    std::array<std::array<std::optional<unsigned>,8>,Lanes> bank_rows{};
    std::optional<Current> active;
    const Job* queued = nullptr;
    Reduction arithmetic{};
    Stats total{};
    unsigned checks = 0, cycles = 0, initial_a_difference = 0;
    bool prep_held = false, pub_held = false, vector_held = false;
    void require(bool ok, const char* why) {
        ++checks;
        if (!ok) throw std::runtime_error(std::string(why) + " at cycle " + std::to_string(cycles) +
            " / stage, native, PHY " + std::to_string(total.prep) + "/" +
            std::to_string(total.native_out) + "/" + std::to_string(total.phy_ack));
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
        require(!active && !queued && !dut.cmd_valid, "new import replaced real active owner");
        queued = &job;
        dut.cmd_valid = 1;
        dut.cmd_tag = job.tag;
        dut.cmd_a_source_base = job.source;
        dut.cmd_a_source_window_base = job.window;
        dut.cmd_a_source_window_end = job.window + 0x100;
        dut.cmd_a_input_bytes = ZBytes;
        dut.cmd_a_dst_addr = job.destination;
        dut.cmd_b_window_base = BArena;
        dut.cmd_b_window_end = BArenaEnd;
        dut.cmd_b_source_base = Source;
        dut.cmd_b_input_bytes = FrameBytes;
        dut.cmd_b_weight_base = BBase;
        dut.cmd_b_raw_scale_base = RawBase;
        dut.cmd_b_mx_base = MXBase;
        wait([&] { return active && active->job == &job; }, "true import command not accepted");
    }
    void take_prep() {
        wait([&] { return bool(dut.prep_rsp_valid); }, "real import prep receipt not offered");
        hold(6);
        require(!dut.release_ready, "trusted release bypassed the held prep receipt");
        dut.prep_rsp_ready = 1; tick(); dut.prep_rsp_ready = 0;
    }

    void observe_application() {
        if (!active || !active->wr_ret || !active->record_retired)
            require(!(dut.guard_offer & 0x7fu) && !dut.launch_valid && !dut.reduce_ready,
                    "an actual publisher/A/B consumer was offered before the committed A record ACK");
        if (prep_held) require(dut.prep_rsp_valid,"held import prep withdrew VALID");
        if (pub_held) require(dut.pub_valid,"held real B publication withdrew VALID");
        if (vector_held) require(dut.rsp_valid,"held final vector withdrew VALID");
        prep_held = dut.prep_rsp_valid && !dut.prep_rsp_ready;
        pub_held = dut.pub_valid && !dut.pub_ready;
        vector_held = dut.rsp_valid && !dut.rsp_ready;
        if (!active) return;
        auto& j = *active;
        const auto& p = *j.job;
        if (dut.record_cmd_fire) {
            require(p.has_record() && !j.record,"layout failure/duplicate launched real zlib record");
            j.record = true;
            ++total.record_commands;
        }
        if (dut.record_out_fire) {
            require(j.record && !j.source_retired && j.z_out < ABytes && dut.record_staged_bytes == j.z_out &&
                    dut.record_out_data == f.a[j.z_out] && bool(dut.record_out_last) == (j.z_out + 1 == ABytes),
                    "actual native zlib staging changed packed A, scales, padding or final byte");
            ++j.z_out; ++total.bytes;
            total.lasts += unsigned(dut.record_out_last);
        }
        if (dut.record_source_retire_fire) {
            require(j.record && !j.source_retired && j.z_req == 12 && j.z_ret == 12 && j.z_out == ABytes &&
                    dut.record_staged_bytes == ABytes && dut.record_source_retire_status == p.source_status,
                    "real zlib terminal changed identity/status or preceded all accepted input/output");
            j.source_retired = true; ++total.source_results;
        }
        if (dut.record_rsp_fire) {
            require(j.record && j.source_retired && !j.record_retired && j.wr_ret == p.write(),
                    "actual record stage terminal escaped full source and selected write debt");
            j.record_retired = true; ++total.record_results;
        }
        if (dut.launch_valid)
            require(p.mode == Good && j.record_retired && j.wr_ret && !j.launched &&
                    image[ABase/BeatBytes] == f.a && dut.launch_tag == p.tag && dut.launch_a_base == ABase &&
                    dut.launch_n_columns == N && dut.launch_logical_k == K,
                    "joined B/reader/vector launch exposed stale captured A or lacked verified matching WRITE ACK");
        if (dut.launch_fire) {
            require(dut.launch_valid,"synthetic joined launch event");
            j.launched = true; ++total.launches;
        }

        if (dut.prep_rsp_valid) {
            require(!j.prep_taken && j.record_retired == p.has_record() && j.launched == (p.mode == Good) &&
                    dut.prep_rsp_tag == p.tag && dut.prep_rsp_status == p.status &&
                    bool(dut.prep_rsp_record_valid) == p.has_record() && dut.prep_rsp_record_status == p.record &&
                    bool(dut.prep_rsp_source_valid) == p.has_record() && dut.prep_rsp_source_status == p.source_status &&
                    dut.prep_rsp_zlib_status == p.zlib_status && !dut.prep_rsp_raw_error &&
                    !dut.prep_rsp_source_corrected && dut.prep_rsp_source_transferred_bytes == (p.has_record() ? ABytes : 0) &&
                    dut.prep_rsp_committed_bytes == (p.mode == Good ? ABytes : 0),
                    "held prep did not preserve exact layered type/owner and acknowledged bytes");
            if (dut.prep_rsp_ready) {
                j.prep_taken = true; ++total.prep;
                total.invalid += unsigned(p.mode == Overlap);
                total.bad_adler += unsigned(p.mode == BadAdler);
                total.bad_write += unsigned(p.mode == ErrorWrite);
                total.good += unsigned(p.mode == Good);
            } else ++total.prep_hold;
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
            require(j.pub_taken && j.launched && (p.mode == Good) && dut.lease_valid,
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
                        "final live selected FP32/flags changed or unselected payload leaked");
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
        static_assert(Count == 2);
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
                    "actual masked child published before all three selected serials accepted");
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
            addr = BBeats.at(ordinal%9)*BeatBytes;
        } else if (port == APort) {
            require(j.reduce_taken && j.wr_ret && arithmetic.a_started == ordinal+1 &&
                    dut.req_tag[port] == ordinal, "A read was speculative, before real WRITE ACK, or lost its rotated local tag");
            addr = ABase + 32*ordinal;
        } else if (port == ZPort) {
            require(j.record && !j.source_retired && j.z_req < 12 && dut.req_tag[port] == 0x50,
                    "guarded zlib offered excess/not-owned source traffic or wrong READ tag");
            addr = aligned_slice(p.source,ZBytes,j.z_req);
        } else {
            require(p.write() && j.source_retired && !j.wr_owned && dut.req_tag[port] == ordinal &&
                    j.z_out == ABytes, "record offered physical WRITE before accepted verified zlib source or reused its tag");
            addr = p.destination; bytes = ABytes; source = f.a.data();
        }
        Work out{addr/BeatBytes,dut.req_tag[port],bytes != 0,port == WPort && p.mode == ErrorWrite,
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
            if (c == WPort) active->wr_ret = true;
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
            if (c == WPort) active->wr_owned = true;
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
                require(active && active->job->mode == Good && !dut.launch_valid && !dut.reduce_ready,
                        "joint publisher or computation exposed while held true source/WRITE token was unpaid");
                if (q.port == ZPort) {
                    require(!active->source_retired && !active->wr_owned && !bit(dut.guard_offer,WPort),
                            "real destination WRITE offered before held genuine Adler source terminal");
                    if (active->z_out == ABytes) ++total.tail_hold;
                } else {
                    require(q.port == WPort && !active->wr_ret && backing[ABase/BeatBytes] != encoded(f.a),
                            "real published A record or consumer escaped unpaid physical WRITE token");
                    ++total.write_hold;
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
                    // Store the actual captured PHY WRITE, not a fresh
                    // encoding of fixture data. Later p6 READs use this
                    // exact backing. An errored WRITE has no model commit.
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
                const bool withhold = active->job->mode == Good &&
                    (q.port == WPort || (q.port == ZPort && q.beat == (ZSource+ZBytes-4)/BeatBytes));
                pending[lane] = Physical{tag,dut.phy_cmd_token[lane],withhold ? 0u : cycles+4+lane,wire_code};
                native[tag]->issued = true;
                ++total.phy; ++total.lane[lane]; total.writes += unsigned(write);
            }
        }
    }

    void tick() {
        require(cycles < CycleLimit,"fixed native composition exceeded watchdog");
        dut.clk = 0;
        drive_phy();
        dut.eval();
        require(!dut.import_fault && !dut.record_source_fault && !dut.record_store_fault &&
                !dut.a_source_fault && !dut.reduce_fault && !dut.reader_fault && !dut.exec_fault &&
                !dut.guard_protocol_fault && !dut.phy_protocol_fault && !dut.refresh_overdue,
                "ordinary layout/Adler/real matched WRITE error caused unrelated protocol or refresh fault");
        const bool accept = dut.cmd_valid && dut.cmd_ready;
        require(bool(dut.cmd_valid) == (queued != nullptr) && (!active || !dut.cmd_ready),
                "combined owner accepted replacement before trusted closure");
        if (queued)
            require(dut.cmd_tag == queued->tag && dut.cmd_a_source_base == queued->source &&
                    dut.cmd_a_source_window_base == queued->window && dut.cmd_a_source_window_end == queued->window+256 &&
                    dut.cmd_a_input_bytes == ZBytes && dut.cmd_a_dst_addr == queued->destination &&
                    dut.cmd_b_window_base == BArena && dut.cmd_b_window_end == BArenaEnd &&
                    dut.cmd_b_source_base == Source && dut.cmd_b_input_bytes == FrameBytes &&
                    dut.cmd_b_weight_base == BBase && dut.cmd_b_raw_scale_base == RawBase && dut.cmd_b_mx_base == MXBase,
                    "actual queued immutable A/B descriptor changed");
        const bool consume_reduce = dut.reduce_valid && dut.reduce_ready;
        const bool close = dut.release_fire || (active && active->job->mode != Good && dut.prep_rsp_valid && dut.prep_rsp_ready);
        observe_application();
        observe_arithmetic();
        observe_guard();
        observe_native();
        observe_media();
        dut.clk = 1;
        dut.eval();
        ++cycles;
        if (consume_reduce) dut.reduce_valid = 0;
        if (close) active.reset();
        if (accept) {
            require(!active && queued,"new import overlapped older owner");
            active = Current{queued};
            queued = nullptr;
            dut.cmd_valid = 0;
            ++total.commands;
        }
    }
    void verify_totals() {
        require(!active && !queued && !pending[0] && !pending[1] &&
                std::none_of(work.begin(),work.end(),[](const auto& x) { return x.has_value(); }) &&
                std::none_of(native.begin(),native.end(),[](const auto& x) { return x.has_value(); }),
                "native/guard/lease debt did not drain");
        require(total.commands == 4 && total.record_commands == 3 && total.record_results == 3 &&
                total.source_results == 3 && total.bytes == 192 && total.lasts == 3 && total.prep == 4 &&
                total.invalid == 1 && total.bad_adler == 1 && total.bad_write == 1 && total.good == 1 &&
                total.launches == 1 && total.pubs == 1 && total.releases == 1 && total.prep_hold >= 24 &&
                total.pub_hold >= 8 && total.tail_hold >= 10 && total.write_hold >= 14,
                "owned import outcomes or held true physical completion coverage differ from fixed fixture");
        require(total.req == PortCounts && total.rsp == PortCounts && total.native_in == 246 && total.native_out == 246 &&
                total.phy == 246 && total.phy_ack == 246 && total.media_error == 1 && total.writes == 70 &&
                total.lane == std::array<unsigned,2>{151,95}, "actual nine-client/shared physical workload differs");
        require(total.a_pull == 2 && total.a_result == 2 && total.b_tiles == 2 && total.b_results == 2 &&
                total.vector_in == 2 && total.vector_out == 2 && total.pushes == 2 && total.pops == 2 &&
                total.serial_in == 6 && total.serial_out == 6 && total.issues == 24 && total.returns == 24 &&
                total.reduce_in == 1 && total.reduce_out == 1 && total.vector_hold >= 8 && total.release_hold >= 8,
                "actual staged A/B/PF/serial groups, vector or authoritative release coverage differs");
    }
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc,argv);
    try {
        const auto f = make_fixture();
        const auto golden = check_golden(f);
        Bench bench(f,golden);
        bench.run();
        bench.print();
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "test_de_fp4_b_guarded_mask_k_reduce_zlib_a: " << e.what() << '\n';
        return 1;
    }
}

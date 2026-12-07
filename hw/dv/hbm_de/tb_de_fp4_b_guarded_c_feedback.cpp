// SPDX-License-Identifier: Apache-2.0
#include "Vtb_de_fp4_b_guarded_c_feedback_top.h"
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
constexpr unsigned N = 16, K = 64, KB = 2, Columns = 8, Groups = 4, Lanes = 2;
constexpr unsigned BeatBytes = 64, Beats = 96, Chunk = 16, Meta = 32, NT = 1;
constexpr unsigned Source = 0x043e, BBase = 0x0800, RawBase = 0x0a00, MXBase = 0x0a80;
constexpr unsigned ABase = 0x1600, ResultBase = 0x1700, FrameBytes = 372, ResultBeat = ResultBase/BeatBytes;
constexpr unsigned BBytes = 512, RawBytes = 32, MXBytes = 128, CycleLimit = 30000;
constexpr unsigned BPort = 5, APort = 6, StorePort = 7, FeedbackPort = 8, Ports = 9;
constexpr unsigned Act = 0, Pre = 1, Rd = 2, Wr = 3, Ref = 4;
constexpr unsigned JobTag = 0x62, FirstMask = 0x49, SecondMask = 0x41;
constexpr std::array<unsigned,Ports> PortCounts{48,32,32,4,4,36,4,4,2};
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
struct Target {
    unsigned k, col;
    uint8_t code, scale;
    std::array<Fp,Groups> fp;
};
constexpr std::array<Target,5> Targets{{
    {0,0, 2,0x96, {{{0x3fc00000,0},{0x40400000,0},{0x40900000,0},{0x40c00000,0}}}},
    {0,3,11,0x96, {{{0xc0100000,0},{0xc0900000,0},{0xc0d80000,0},{0xc1100000,0}}}},
    {0,6, 2,0x01, {{{0x00000002,3},{0x00000004,3},{0x00000006,3},{0x00000008,3}}}},
    {1,0, 9,0x7e, {{{0x40a00000,0},{0x40800000,0},{0x40400000,0},{0x40000000,0}}}},
    {1,6, 0,0x7d, {{{0x00000008,0},{0x00000008,0},{0x00000008,0},{0x00000008,0}}}},
}};
constexpr unsigned block(unsigned k, unsigned col) { return (NT*Columns+col)*KB+k; }
constexpr unsigned mask(unsigned k) { return k == 0 ? FirstMask : SecondMask; }
const Target& literal(unsigned col, unsigned k) {
    const auto it = std::find_if(Targets.begin(),Targets.end(),[&](auto t){ return t.k == k && t.col == col; });
    if (it == Targets.end()) throw std::runtime_error("unselected column lacks an exact arithmetic oracle");
    return *it;
}
Fp result(unsigned col, unsigned k) {
    if (!bit(mask(k),col)) return {};
    const auto& p = literal(col,k).fp;
    Fp r = p.back();
    for (const auto x : p) r.flags |= x.flags;
    return r;
}
uint32_t seed(unsigned col, unsigned k) {
    return k && bit(SecondMask,col) ? result(col,0).d : 0;
}
unsigned selected(unsigned k, unsigned ordinal) {
    for (unsigned c = 0; c < Columns; ++c)
        if (bit(mask(k),c) && ordinal-- == 0) return c;
    throw std::runtime_error("extra serial issue for selected column mask");
}

struct Fixture {
    Planes planes;
    Bytes b_frame, mx;
    Beat a{};
    Block a_packed(unsigned k) const {
        Block out{};
        std::copy_n(a.begin()+32*k,Chunk,out.begin());
        return out;
    }
    uint8_t a_scale(unsigned k) const { return a.at(32*k+Chunk); }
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
    for (const auto& t : Targets) {
        const unsigned i = block(t.k,t.col);
        auto first = f.planes.weights.begin()+Chunk*i;
        std::fill_n(first,Chunk,uint8_t{0});
        for (unsigned g = 0; g < Groups; ++g) first[4*g] = t.code;
        f.planes.scales[i] = t.scale;
    }
    for (unsigned g = 0; g < Groups; ++g) { f.a[4*g] = 3; f.a[32+4*g] = 4; }
    f.a[Chunk] = 0x68; f.a[32+Chunk] = 0x80;
    f.b_frame = encode(f.planes).bytes;
    f.mx.resize(MXBytes,0);
    for (unsigned col = 0; col < N; ++col)
        for (unsigned k = 0; k < KB; ++k)
            f.mx[(col/Columns*KB+k)*Meta+col%Columns] = f.planes.scales[col*KB+k];
    if (f.b_frame.size() != FrameBytes ||
        tcu_layout::metadata_to_le_bytes(tcu_layout::pack_mxfp4_b_metadata(f.planes,{N,K})) != f.mx)
        throw std::runtime_error("real AF4S frame or independently laid out metadata changed");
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
void check_golden(const Fixture& f) {
    using namespace tcu_v2_ref;
    for (const auto& t : Targets) {
        uint32_t c = seed(t.col,t.k), no_feedback = 0;
        for (unsigned g = 0; g < Groups; ++g) {
            const auto op = operand(f,t.col,t.k,g);
            const auto ref = [&](uint32_t old) {
                return ref_fp4_fp6_fedp(FMT_MXFP4_E2M1,FMT_MXFP4_E2M1,SCALE_UE8M0,RM_RNE,
                                       op.a,op.b,op.sa,op.sb,old,true);
            };
            const auto expected = ref(c);
            if (Fp{expected.d_bits,expected.flags.pack()} != t.fp[g])
                throw std::runtime_error("independent arithmetic reference disagrees with locked finite/subnormal literals");
            c = expected.d_bits;
            no_feedback = ref(no_feedback).d_bits;
        }
        if (t.k && (no_feedback == c || no_feedback != (t.col == 0 ? 0xc0800000u : 0u)))
            throw std::runtime_error("counterfactual zero-C arithmetic no longer distinguishes real feedback");
    }
}
constexpr uint64_t byte_mask(unsigned slots) {
    uint64_t out = 0;
    for (unsigned c = 0; c < Columns; ++c)
        if ((slots >> c)&1u) out |= uint64_t{0xf} << (4*c);
    return out;
}
uint32_t load_word(const Beat& bytes, unsigned col) {
    uint32_t out = 0;
    for (unsigned i = 0; i < 4; ++i) out |= uint32_t(bytes[4*col+i]) << (8*i);
    return out;
}
Beat write_word(Beat bytes, unsigned k) {
    for (unsigned c = 0; c < Columns; ++c) if (bit(mask(k),c)) {
        const uint32_t n = result(c,k).d;
        for (unsigned i = 0; i < 4; ++i) bytes[4*c+i] = uint8_t(n >> (8*i));
    }
    return bytes;
}
enum Mode { BadMask, Good, ReadFail, WriteFail };
struct Job {
    Mode mode;
    unsigned first, second, second_mask, status;
    unsigned reductions() const { return mode == BadMask ? 0 : mode == Good ? 2 : 1; }
    unsigned reads() const { return mode == Good || mode == ReadFail; }
    bool writes_first() const { return mode == Good || mode == ReadFail; }
    unsigned tag(unsigned k) const { return k ? second : first; }
};
constexpr std::array<Job,4> jobs{{
    {BadMask,   0x20,0x21,0x42,1},
    {Good,      0x31,0x32,0x41,0},
    {ReadFail,  0x41,0x42,0x41,3},
    {WriteFail, 0x51,0x52,0x41,2},
}};
struct Phase {
    bool a_started = false, a_paid = false, b_started = false, b_paid = false;
    bool vec_taken = false, store_retired = false, store_paid = false;
    unsigned b_requests = 0, b_returns = 0, serial_in = 0, serial_out = 0, groups = 0, returns = 0;
    bool pf_owned = false, fedp_owed = false;
    std::optional<Code> committed_wire;
};
struct Current {
    const Job* job;
    unsigned reductions = 0, stores = 0;
    bool c_requested = false, c_retired = false;
    std::array<Phase,KB> phase{};
};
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

struct Stats {
    unsigned lease = 0, pub = 0, pub_hold = 0, commands = 0, outcomes = 0, release = 0;
    unsigned invalid = 0, good = 0, read_error = 0, write_error = 0, result_hold = 0, release_hold = 0;
    unsigned first = 0, second = 0, a_pulls = 0, a_results = 0, b_tiles = 0, b_results = 0, vectors = 0;
    unsigned pushes = 0, pops = 0, serial_issues = 0, serial_returns = 0, groups = 0, returns = 0;
    unsigned stores = 0, store_ok = 0, c_ok = 0, first_write_hold = 0, second_write_hold = 0;
    unsigned failed_write_hold = 0, c_read_hold = 0, failed_c_hold = 0, verified_codeword_loads = 0;
    unsigned native_in = 0, native_out = 0, phy = 0, phy_ack = 0, media_error = 0, writes = 0;
    std::array<unsigned,Ports> req{}, rsp{};
    std::array<unsigned,2> lane{};
};
class Bench {
public:
    explicit Bench(const Fixture& fixture) : f(fixture) {
        for (unsigned beat = 0; beat < Beats; ++beat)
            for (unsigned b = 0; b < BeatBytes; ++b)
                image[beat][b] = uint8_t(0x93+37*beat+19*b);
        initial_result = image[ResultBeat];
        overlay(image,Source,f.b_frame);
        image[ABase/BeatBytes] = f.a;
        for (unsigned beat = 0; beat < Beats; ++beat) backing[beat] = encoded(image[beat]);
        require(initial_result != write_word(initial_result,0),"result media accidentally held the first answer before a real store");

        dut.clk = 0; dut.reset = 1;
        dut.pub_cmd_valid = dut.pub_forward = dut.cmd_valid = dut.rsp_ready = dut.release_valid = 0;
        dut.pub_cmd_tag = dut.release_tag = JobTag;
        dut.cmd_job_tag = dut.cmd_first_reduce_tag = dut.cmd_second_reduce_tag = 0;
        dut.cmd_first_col_mask = dut.cmd_second_col_mask = dut.cmd_tile_n = 0;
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
        dut.pub_cmd_valid = 1;
        wait([&]{ return total.lease == 1; },"actual common publisher lease was not accepted");
        dut.pub_cmd_valid = 0;
        wait([&]{ return bool(dut.pub_valid); },"actual AF4S publisher did not produce a held terminal");
        hold(8);
        require(!dut.pub_ready && !dut.lease_valid && !dut.cmd_ready,"unaccepted AF4S publication exposed a feedback plan");
        dut.pub_forward = 1; tick(); dut.pub_forward = 0;

        start(jobs[0]); take_result();
        start(jobs[1]);
        release_media(StorePort,true,12,"first actual physical result WRITE was not held");
        release_media(FeedbackPort,false,12,"actual matched p8 feedback READ was not held");
        release_media(StorePort,true,10,"second actual physical result WRITE was not held");
        take_result();
        const Beat expected = write_word(write_word(initial_result,0),1);
        require(image[ResultBeat] == expected && backing[ResultBeat] == encoded(expected) &&
                load_word(expected,0) == 0x40000000u && load_word(expected,3) == 0xc1100000u &&
                load_word(expected,6) == 0x00000008u,
                "second acknowledged result did not preserve full merged sentinel/first-only bytes");

        start(jobs[2]);
        release_media(FeedbackPort,false,9,"true matching failed feedback READ was not held");
        take_result();
        start(jobs[3]);
        release_media(StorePort,true,9,"first real matching WRITE error was not held");
        // Offer a true common release while the failed typed result remains
        // held. It cannot refill or clear any active child debt.
        dut.release_valid = 1;
        take_result();
        wait([&]{ return total.release == 1; },"actual matching joined lease release did not complete");
        dut.release_valid = 0;
        hold(4);
        verify_totals();
    }
    void print() const {
        std::cout << "PASS de_fp4_b_guarded_c_feedback checks=" << checks << " cycles=" << cycles
                  << " af4s_bytes=" << f.b_frame.size() << " launches=" << total.lease << " publications=" << total.pub
                  << " publication_hold=" << total.pub_hold << " commands=" << total.commands
                  << " outcomes=" << total.outcomes << " bad_mask=" << total.invalid << " good=" << total.good
                  << " c_read_error=" << total.read_error << " first_write_error=" << total.write_error
                  << " result_hold=" << total.result_hold << " releases=" << total.release << " release_hold=" << total.release_hold
                  << " first_reductions=" << total.first << " second_reductions=" << total.second
                  << " a_pulls=" << total.a_pulls << " a_results=" << total.a_results
                  << " b_tiles=" << total.b_tiles << " b_results=" << total.b_results
                  << " prefetch_push=" << total.pushes << " prefetch_pop=" << total.pops
                  << " serial_issues=" << total.serial_issues << " serial_returns=" << total.serial_returns
                  << " fedp_issues=" << total.groups << " fedp_returns=" << total.returns
                  << " vector_consumes=" << total.vectors << " store_results=" << total.stores
                  << " store_success=" << total.store_ok << " c_read_success=" << total.c_ok
                  << " first_write_hold=" << total.first_write_hold << " second_write_hold=" << total.second_write_hold
                  << " failed_write_hold=" << total.failed_write_hold << " c_read_hold=" << total.c_read_hold
                  << " failed_c_hold=" << total.failed_c_hold << " feedback_codewords=" << total.verified_codeword_loads;
        for (unsigned p = 0; p < Ports; ++p) std::cout << " p" << p << "=" << total.req[p];
        std::cout << " native_requests=" << total.native_in << " native_returns=" << total.native_out
                  << " phy=" << total.phy << " phy_returns=" << total.phy_ack << " phy_errors=" << total.media_error
                  << " phy_writes=" << total.writes << " lane0=" << total.lane[0] << " lane1=" << total.lane[1] << '\n';
    }

private:
    Vtb_de_fp4_b_guarded_c_feedback_top dut;
    const Fixture& f;
    Image image{};
    Beat initial_result{};
    std::array<Code,Beats> backing{}; // Persisted accepted wire codewords used by later actual p8 READ.
    std::array<std::optional<Work>,Ports> work{};
    std::array<std::optional<Native>,256> native{};
    std::array<std::optional<Physical>,Lanes> pending{};
    std::array<std::array<std::optional<unsigned>,8>,Lanes> bank_rows{};
    Stats total{};
    std::optional<Current> active;
    const Job* queued = nullptr;
    bool pub_held = false, result_held = false, published = false;
    unsigned checks = 0, cycles = 0;

    void require(bool ok, const char* why) {
        ++checks;
        if (!ok) throw std::runtime_error(std::string(why)+" at cycle "+std::to_string(cycles)+
            " / plans, native, PHY "+std::to_string(total.outcomes)+"/"+
            std::to_string(total.native_out)+"/"+std::to_string(total.phy_ack));
    }
    template<class Ready> void wait(Ready ready, const char* why) {
        for (unsigned n = 0; n < 12000 && !ready(); ++n) tick();
        require(ready(),why);
    }
    void hold(unsigned n) { while (n--) tick(); }
    bool holding(unsigned port, bool write) const {
        if (!pending[0] || pending[0]->due) return false;
        const auto& n = native[pending[0]->tag];
        return n && n->port == port && n->write == write && n->beat == ResultBeat;
    }
    void release_media(unsigned port, bool write, unsigned cycles_to_hold, const char* why) {
        wait([&] { return holding(port,write); },why);
        hold(cycles_to_hold);
        require(holding(port,write),"exact original PHY token disappeared before modeled ACK");
        pending[0]->due = cycles+2;
    }
    void start(const Job& job) {
        require(published && !active && !queued && !dut.cmd_valid,"plan overlapped earlier owner or bypassed exact publication");
        queued = &job;
        dut.cmd_valid = 1; dut.cmd_job_tag = JobTag; dut.cmd_tile_n = NT;
        dut.cmd_first_reduce_tag = job.first; dut.cmd_second_reduce_tag = job.second;
        dut.cmd_first_col_mask = FirstMask; dut.cmd_second_col_mask = job.second_mask;
        wait([&] { return active && active->job == &job; },"actual feedback plan not accepted");
    }
    void take_result() {
        wait([&] { return bool(dut.rsp_valid); },"real feedback owner did not return typed receipt");
        hold(7);
        require(!dut.release_ready && !dut.release_fire,"successful or failed held transaction lost lease ownership");
        dut.rsp_ready = 1; tick(); dut.rsp_ready = 0;
        require(!active,"one actual terminal did not retire exactly once");
    }
    static unsigned flags(uint64_t bits, unsigned col) { return unsigned((bits>>(5*col))&31u); }
    void check_plane(unsigned addr, const Bytes& want) {
        for (unsigned i = 0; i < want.size(); ++i)
            require(image[(addr+i)/BeatBytes][(addr+i)%BeatBytes] == want[i],
                    "actual physical media plane does not match independent layout");
    }

    void observe_control() {
        if (dut.lease_launch_fire) {
            require(dut.pub_cmd_valid && dut.pub_cmd_ready && !total.lease && dut.pub_cmd_tag == JobTag,
                    "common lease did not exactly follow one actual shared launch");
            ++total.lease;
        }
        if (pub_held) require(dut.pub_valid,"held AF4S publication withdrew");
        pub_held = dut.pub_valid && !dut.pub_ready;
        if (dut.pub_valid) {
            require(total.lease == 1 && !published && dut.pub_tag == JobTag && dut.pub_publish &&
                    !dut.pub_error && !dut.pub_corrected && dut.pub_version == 1 &&
                    dut.pub_b_base == BBase && dut.pub_b_bytes == BBytes &&
                    dut.pub_mx_base == MXBase && dut.pub_mx_bytes == MXBytes,
                    "actual published B layout/identity did not match fixture");
            if (dut.pub_ready) {
                for (unsigned p = 0; p < BPort; ++p)
                    require(total.req[p] == PortCounts[p] && total.rsp[p] == total.req[p],
                            "real publisher retired before all true guards closed");
                check_plane(BBase,f.planes.weights);
                check_plane(RawBase,f.planes.scales);
                check_plane(MXBase,f.mx);
                published = true; ++total.pub;
            } else ++total.pub_hold;
        }
        if (dut.lease_valid) require(published && !dut.lease_status,"live B descriptor escaped actual successful publication");
        if (dut.cmd_ready) require(published && dut.lease_valid && !active,"feedback owner bypassed the held plan or actual B lease");
        if (dut.release_valid && !dut.release_ready) ++total.release_hold;
        if (dut.release_fire) {
            require(!active && dut.release_valid && dut.release_ready && dut.release_tag == JobTag &&
                    total.outcomes == jobs.size() && total.release == 0,
                    "common release did not honor all true retirements and exact live tag");
            ++total.release;
        }
        if (result_held) require(dut.rsp_valid,"held typed feedback receipt withdrew");
        result_held = dut.rsp_valid && !dut.rsp_ready;
        if (!active) {
            require(!dut.reduce_valid && !dut.store_rsp_valid && !dut.rsp_valid && !(dut.guard_offer & 0x1e0u),
                    "unowned plan offered reducer/store/physical feedback work");
            return;
        }
        auto& j = *active;
        const Job& job = *j.job;
        if (bit(dut.guard_offer,FeedbackPort))
            require(j.phase[0].store_paid,"a p8 READ offer preceded genuine accepted first store ACK");
        if (dut.reduce_valid) {
            const unsigned k = j.reductions;
            require(k < job.reductions() && k == j.stores && dut.reduce_job_tag == JobTag &&
                    dut.reduce_tag == job.tag(k) && dut.reduce_tile_n == NT && dut.reduce_col_mask == mask(k) &&
                    dut.reduce_first_k_block == k && dut.reduce_k_block_count == 1 && dut.reduce_dst_base == ResultBase,
                    "reducer offer had wrong ownership or was attempted for rejected/failed work");
            if (k)
                require(j.c_retired && j.phase[0].store_paid && job.mode == Good,
                        "K1 offer escaped the genuinely accepted shared p8 READ");
            for (unsigned c = 0; c < Columns; ++c) {
                require(dut.reduce_c_fp32[c] == seed(c,k),"actual K1 accepted C did not select exact stored prior FP32 bytes");
                if (k && bit(SecondMask,c))
                    require(dut.reduce_c_fp32[c] == load_word(image[ResultBeat],c),
                            "K1 accepted C did not equal independently observed writable backing");
            }
        }
        require(bool(dut.reduce_fire) == bool(dut.reduce_valid && dut.reduce_ready),"true reducer handshake mismatch");
        if (dut.reduce_fire) {
            if (j.reductions == 0) ++total.first;
            else ++total.second;
            ++j.reductions;
        }
        if (dut.store_rsp_valid) {
            const unsigned k = j.stores;
            const bool failure = job.mode == WriteFail;
            require(k < j.reductions && k < KB && j.phase[k].vec_taken && j.phase[k].store_retired &&
                    dut.store_rsp_job_tag == JobTag && dut.store_rsp_reduce_tag == job.tag(k) &&
                    dut.store_rsp_tile_n == NT && dut.store_rsp_col_mask == mask(k) &&
                    dut.store_rsp_first_k_block == k && dut.store_rsp_k_block_count == 1 &&
                    dut.store_rsp_dst_base == ResultBase && dut.store_rsp_status == (failure ? 3 : 0) &&
                    !dut.store_rsp_vec_status && !dut.store_rsp_vec_a_status &&
                    !dut.store_rsp_vec_failed_k_block && dut.store_rsp_vec_completed_count == 1 &&
                    !dut.store_rsp_vec_a_corrected && !dut.store_rsp_vec_b_corrected,
                    "existing true P7 typed receipt changed vector identity, media status or ACK order");
            if (dut.store_rsp_ready) {
                j.phase[k].store_paid = !failure;
                ++j.stores; ++total.stores; total.store_ok += unsigned(!failure);
            }
        }
        if (dut.rsp_valid) {
            require(j.reductions == job.reductions() && j.stores == job.reductions() &&
                    j.c_requested == bool(job.reads()) && j.c_retired == bool(job.reads()) &&
                    dut.rsp_job_tag == JobTag && dut.rsp_first_reduce_tag == job.first &&
                    dut.rsp_second_reduce_tag == job.second && dut.rsp_status == job.status &&
                    bool(dut.rsp_first_acked) == job.writes_first() && bool(dut.rsp_second_acked) == (job.mode == Good) &&
                    !dut.rsp_c_corrected && dut.rsp_failed_store_status == (job.mode == WriteFail ? 3 : 0),
                    "held receipt changed accepted ACKs, media typed identity or leaked success early");
            if (dut.rsp_ready) {
                ++total.outcomes;
                total.invalid += unsigned(job.mode == BadMask); total.good += unsigned(job.mode == Good);
                total.read_error += unsigned(job.mode == ReadFail);
                total.write_error += unsigned(job.mode == WriteFail);
            } else ++total.result_hold;
        }
    }

    void observe_math() {
        if (!active || active->reductions == active->stores) {
            require(!dut.a_req_valid && !dut.rd_tile_valid && !dut.pf_push &&
                    !dut.serial_issue && !dut.fedp_issue && !dut.fedp_return && !dut.vec_rsp_valid,
                    "A/B/FEDP work escaped accepted reduce/ACK dependency or ran after failure");
            return;
        }
        auto& j = *active;
        const unsigned k = j.reductions-1, tag = j.job->tag(k);
        Phase& p = j.phase.at(k);
        const unsigned col_count = std::popcount(mask(k));
        if (dut.a_req_valid && dut.a_req_ready) {
            require(!p.a_started && dut.a_req_job_tag == JobTag && dut.a_req_reduce_tag == tag &&
                    dut.a_req_k_block == k,"true A request changed snapped tag or K");
            p.a_started = true; ++total.a_pulls;
        }
        const bool a_taken = dut.a_rsp_valid && dut.a_rsp_ready;
        const bool b_taken = dut.rd_tile_valid && dut.rd_tile_ready;
        require(b_taken == a_taken && bool(dut.exec_cmd_fire) == a_taken,
                "accepted A result, B tile request and masked reducer did not share a handshake");
        if (a_taken) {
            require(p.a_started && !p.a_paid && total.rsp[APort] == total.a_results+1 &&
                    dut.a_rsp_job_tag == JobTag && dut.a_rsp_reduce_tag == tag && dut.a_rsp_k_block == k &&
                    !dut.a_rsp_error && !dut.a_rsp_status && !dut.a_rsp_corrected &&
                    unpack<Chunk>(dut.a_rsp_packed) == f.a_packed(k) && dut.a_rsp_scale == f.a_scale(k),
                    "actual native A slice or its physical preload was not observed");
            require(!p.b_started && dut.rd_tile_tag == tag && dut.rd_tile_n == NT && dut.rd_tile_k_block == k &&
                    dut.exec_cmd_mask == mask(k) && unpack<Chunk>(dut.exec_cmd_a) == f.a_packed(k) &&
                    dut.exec_cmd_scale == f.a_scale(k),"actual masked admission did not share matching A and B descriptor");
            for (unsigned col = 0; col < Columns; ++col)
                if (bit(mask(k),col)) require(dut.exec_cmd_c[col] == seed(col,k),"C bits were replaced inside reducer");
            p.a_paid = p.b_started = true;
            ++total.b_tiles; ++total.a_results;
        }
        const bool b_return = dut.rd_rsp_valid && dut.rd_rsp_ready;
        require(bool(dut.pf_push) == b_return,"prefetch push preceded actual owned complete B result");
        if (b_return) {
            require(p.b_started && !p.b_paid && p.b_requests == 9 && p.b_returns == 9 &&
                    dut.rd_rsp_job_tag == JobTag && dut.rd_rsp_tile_tag == tag &&
                    dut.rd_rsp_tile_n == NT && dut.rd_rsp_k_block == k && !dut.rd_rsp_status &&
                    !dut.rd_rsp_corrected && unpack<Columns*Chunk>(dut.rd_rsp_b_tile) == f.tile(k) &&
                    dut.rd_rsp_scale_b == f.scales(k),"real B-read terminal differed from independent tile/scales");
            p.b_paid = p.pf_owned = true;
            ++total.b_results; ++total.pushes;
        }
        if (dut.pf_head_valid)
            require(p.pf_owned && dut.pf_occupancy == 1 && unpack<Chunk>(dut.pf_head_a) == f.a_packed(k) &&
                    dut.pf_head_scale_a == f.a_scale(k) &&
                    unpack<Columns*Chunk>(dut.pf_head_b) == f.tile(k) && dut.pf_head_scale_b == f.scales(k),
                    "actual held prefetch did not preserve accepted packed A/B");
        if (dut.serial_issue) {
            const unsigned col = selected(k,p.serial_in);
            const bool last = p.serial_in+1 == col_count;
            require(p.serial_in == p.serial_out && p.pf_owned && dut.pf_head_valid &&
                    dut.serial_in_job == JobTag && dut.serial_in_tile == tag && dut.serial_in_n == NT &&
                    dut.serial_in_k == k && dut.serial_in_col == col && dut.serial_in_c == seed(col,k) &&
                    bool(dut.pf_pop) == last,"serial owner changed selected C/column or borrowed prefetch data");
            ++p.serial_in; ++total.serial_issues;
            if (last) { p.pf_owned = false; ++total.pops; }
        } else require(!dut.pf_pop,"prefetch pop not paired to last live serial issue");
        require(bool(dut.group_issue) == bool(dut.fedp_issue) && !(dut.fedp_issue && dut.fedp_return),
                "real group and arithmetic ownership fell out of lockstep");
        if (dut.fedp_issue) {
            const unsigned col = selected(k,p.groups/Groups), g = p.groups%Groups;
            const auto op = operand(f,col,k,g);
            const uint32_t c = g ? literal(col,k).fp[g-1].d : seed(col,k);
            require(!p.fedp_owed && p.groups == p.returns && p.serial_in == (p.groups/Groups)+1 &&
                    dut.fedp_controls_ok && dut.issue_group == g && bool(dut.issue_last) == (g+1 == Groups) &&
                    dut.issue_a == op.wide_a && dut.issue_b == op.wide_b &&
                    dut.issue_scale_a == op.sa && dut.issue_scale_b == op.sb && dut.issue_c == c,
                    "actual FEDP input/C did not exactly follow real operand bytes and prior accepted rounded result");
            p.fedp_owed = true; ++p.groups; ++total.groups;
        }
        if (dut.fedp_return) {
            const unsigned col = selected(k,p.returns/Groups), g = p.returns%Groups;
            require(p.fedp_owed && Fp{dut.returned_d,dut.returned_flags} == literal(col,k).fp[g],
                    "actual FEDP result/flags differed from independent normal/subnormal RNE oracle");
            p.fedp_owed = false; ++p.returns; ++total.returns;
        }
        if (dut.serial_out_valid) {
            const unsigned col = selected(k,p.serial_out);
            require(!p.fedp_owed && p.serial_in == p.serial_out+1 && p.returns == Groups*(p.serial_out+1) &&
                    dut.serial_out_job == JobTag && dut.serial_out_tile == tag && dut.serial_out_n == NT &&
                    dut.serial_out_k == k && dut.serial_out_col == col &&
                    Fp{dut.serial_d,dut.serial_flags} == result(col,k),
                    "selected serial output had wrong round history or restored previous FP flags");
            if (dut.serial_result) { ++p.serial_out; ++total.serial_returns; }
        }
        if (dut.exec_rsp_valid) {
            require(p.serial_out == col_count && dut.exec_rsp_job == JobTag && dut.exec_rsp_tile == tag &&
                    dut.exec_rsp_n == NT && dut.exec_rsp_k == k && dut.exec_rsp_mask == mask(k) &&
                    !dut.exec_rsp_status && !dut.exec_rsp_corrected,"real child vector escaped all selected serial returns");
            for (unsigned col = 0; col < Columns; ++col)
                require(Fp{dut.exec_rsp_d[col],flags(dut.exec_rsp_flags,col)} == result(col,k),
                        "per-K child changed selected FP32 bits or flags");
        }
        const bool vec_take = dut.vec_rsp_valid && dut.vec_rsp_ready;
        require(vec_take == bit(dut.guard_accept,StorePort),
                "P7 accepted vector and guard WRITE were not atomic");
        if (dut.vec_rsp_valid) {
            require(!p.vec_taken && p.serial_out == col_count && p.returns == Groups*col_count &&
                    dut.vec_rsp_job_tag == JobTag && dut.vec_rsp_reduce_tag == tag && dut.vec_rsp_tile_n == NT &&
                    dut.vec_rsp_col_mask == mask(k) && dut.vec_rsp_first_k_block == k &&
                    dut.vec_rsp_k_block_count == 1 && dut.vec_rsp_completed_count == 1 &&
                    !dut.vec_rsp_failed_k_block && !dut.vec_rsp_status && !dut.vec_rsp_a_status &&
                    !dut.vec_rsp_a_corrected && !dut.vec_rsp_b_corrected,
                    "typed genuine vector offered before verified child terminal or with wrong ownership");
            for (unsigned col = 0; col < Columns; ++col)
                require(Fp{dut.vec_rsp_d_fp32[col],flags(dut.vec_rsp_flags,col)} == result(col,k),
                        "parent result changed exact numeric bits, restored flags, or leaked an unselected column");
            if (vec_take) { p.vec_taken = true; ++total.vectors; }
        }
    }

    Work plan(unsigned port) {
        require(total.req[port] < PortCounts[port],"unowned or extra guard offer");
        const unsigned ordinal = total.req[port];
        unsigned addr = 0, bytes = 0;
        const uint8_t* source = nullptr;
        if (port < BPort) {
            require(total.lease == 1 && !published,"AF4S traffic escaped sole actual ownership");
            switch (port) {
                case 0: addr = aligned_slice(Source,FrameBytes,ordinal); break;
                case 1: addr = BBase+Chunk*ordinal; bytes = Chunk; source = f.planes.weights.data()+Chunk*ordinal; break;
                case 2: addr = RawBase+ordinal; bytes = 1; source = f.planes.scales.data()+ordinal; break;
                case 3: addr = RawBase+8*ordinal; break;
                case 4: addr = MXBase+Meta*ordinal; bytes = Meta; source = f.mx.data()+Meta*ordinal; break;
                default: throw std::runtime_error("invalid publisher port");
            }
        } else {
            require(active && active->job->mode != BadMask,"wrong mask offered a real A/B/store/feedback transaction");
            auto& j = *active;
            if (port == FeedbackPort) {
                require(j.job->reads() && j.stores == 1 && j.phase[0].store_paid && !j.c_requested &&
                        dut.req_tag[port] == ordinal,"feedback read lacked exact first typed ACK or reused local token");
                addr = ResultBase;
            } else {
                require(j.reductions == j.stores+1 && j.stores < KB,"consumer guard offer lacked one genuine K owner");
                const unsigned k = j.stores;
                const auto& p = j.phase[k];
                if (port == BPort) {
                    require(p.b_started && p.b_requests < 9 && dut.req_tag[port] == p.b_requests,
                            "B tile read spoke outside its real ordinal");
                    addr = BBeats.at(p.b_requests)*BeatBytes;
                } else if (port == APort) {
                    require(p.a_started && !p.a_paid && dut.req_tag[port] == ordinal,
                            "A read escaped the accepted K or reused a tag");
                    addr = ABase+32*k;
                } else {
                    require(port == StorePort && dut.vec_rsp_valid && dut.req_tag[port] == ordinal,
                            "P7 WRITE was not the held true matching numeric receipt");
                    const uint64_t expected_strobe = byte_mask(mask(k));
                    const Beat expected_data = write_word({},k);
                    require(dut.req_op[port] == 1 && dut.req_beat[port] == ResultBeat &&
                            dut.req_strobe[port] == expected_strobe &&
                            unpack<BeatBytes>(dut.req_data[port]) == expected_data,
                            "P7 changed selected FP32 words, unselected payload or exact sparse write strobe");
                    return Work{ResultBeat,dut.req_tag[port],true,j.job->mode == WriteFail,
                                expected_strobe,expected_data,Work::NEED_READ,false,{}};
                }
            }
        }
        const bool fail = port == FeedbackPort && active->job->mode == ReadFail;
        Work out{addr/BeatBytes,dut.req_tag[port],bytes != 0,fail,
                 0,{},bytes == BeatBytes ? Work::NEED_WRITE : Work::NEED_READ,false,{}};
        for (unsigned i = 0; i < bytes; ++i) {
            const unsigned off = addr%BeatBytes+i;
            out.strobe |= uint64_t{1}<<off;
            out.data[off] = source[i];
        }
        require(dut.req_op[port] == unsigned(out.write) && dut.req_beat[port] == out.beat &&
                dut.req_strobe[port] == out.strobe,"real guard request beat/direction/strobes departed independent plan");
        const auto wire = unpack<BeatBytes>(dut.req_data[port]);
        if (!out.write) require(wire == Beat{},"guard READ had unexpected WDATA");
        for (unsigned i = 0; i < BeatBytes; ++i)
            if (bit(out.strobe,i)) require(wire[i] == out.data[i],"real publisher scattered wrong selected byte");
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
                    "logical guard terminal changed accepted tag/direction/media error");
            const Beat want = w.write || w.fail ? Beat{} : image[w.beat];
            require(unpack<BeatBytes>(dut.rsp_guard_data[c]) == want,
                    "actual guard response was not the independent expected full backing or fails-closed zero");
            if (c == BPort) ++active->phase[active->stores].b_returns;
            if (c == StorePort) active->phase[active->stores].store_retired = true;
            if (c == FeedbackPort) {
                require(active->c_requested && !active->c_retired,"p8 terminal had no prior genuine read debt");
                active->c_retired = true;
                total.c_ok += unsigned(!w.fail);
            }
            work[c].reset(); ++total.rsp[c];
        }
        for (unsigned c = 0; c < Ports; ++c) {
            if (!bit(dut.guard_offer,c)) continue;
            require(!work[c],"another offer bypassed existing guard debt");
            const auto p = plan(c);
            if (!bit(dut.guard_accept,c)) continue;
            work[c] = p; ++total.req[c];
            if (c == BPort) ++active->phase[active->stores].b_requests;
            if (c == FeedbackPort) active->c_requested = true;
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
            w.phase = w.write && !q.write && !q.fail ? Work::NEED_WRITE : Work::PAID;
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
            native[tag] = Native{selected,beat,write,w.fail && (write || !w.write),false,false,bytes};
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
                require(active && !dut.rsp_valid && !dut.reduce_valid && !dut.a_req_valid &&
                        !dut.rd_tile_valid && !dut.fedp_issue && !(dut.guard_offer & 0x1e0u),
                        "new A/B/reducer/store work or final receipt escaped unpaid actual PHY token");
                if (q.port == StorePort) {
                    require(q.write && !active->phase[active->stores].store_retired,
                            "held real p7 WRITE was spuriously reported as complete");
                    if (q.fail) ++total.failed_write_hold;
                    else if (active->stores == 0) ++total.first_write_hold;
                    else ++total.second_write_hold;
                } else {
                    require(q.port == FeedbackPort && active->stores == 1 && active->reductions == 1 &&
                            active->phase[0].store_paid && !active->c_retired,
                            "K1 escaped the held genuine p8 feedback token or p8 had no prior store");
                    if (q.fail) ++total.failed_c_hold;
                    else ++total.c_read_hold;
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
                    // Store the exact PHY command payload observed when
                    // the request was accepted, and only on its real ACK.
                    backing[q.beat] = pending[lane]->code;
                    image[q.beat] = q.data;
                    if (q.port == StorePort)
                        active->phase[active->stores].committed_wire = pending[lane]->code;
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
                if (q.port == FeedbackPort) {
                    const auto& first_wire = active->phase[0].committed_wire;
                    require(first_wire && wire_code == *first_wire && wire_code == backing[ResultBeat] &&
                            active->phase[0].store_paid && !active->c_retired,
                            "actual p8 PHY READ did not use the prior truly transmitted and acknowledged p7 codeword");
                    ++total.verified_codeword_loads;
                }
                const bool withhold = q.port == FeedbackPort || (q.port == StorePort && q.write &&
                    (active->job->mode == Good || active->job->mode == WriteFail));
                pending[lane] = Physical{tag,dut.phy_cmd_token[lane],withhold ? 0u : cycles+4+lane,wire_code};
                native[tag]->issued = true;
                ++total.phy; ++total.lane[lane]; total.writes += unsigned(write);
            }
        }
    }

    void tick() {
        require(cycles < CycleLimit,"fixed physical feedback watchdog expired");
        dut.clk = 0; drive_phy(); dut.eval();
        require(!dut.feedback_fault && !dut.store_fault && !dut.reduce_fault &&
                !dut.reader_fault && !dut.a_source_fault && !dut.exec_fault &&
                !dut.guard_protocol_fault && !dut.phy_protocol_fault && !dut.refresh_overdue,
                "real matched media fault or rejected plan triggered unrelated diagnostics");
        const bool admit = dut.cmd_valid && dut.cmd_ready;
        const bool finish = dut.rsp_valid && dut.rsp_ready;
        require(bool(dut.cmd_valid) == (queued != nullptr),"test lost admitted valid owner");
        if (queued)
            require(dut.cmd_job_tag == JobTag && dut.cmd_tile_n == NT && dut.cmd_first_col_mask == FirstMask &&
                    dut.cmd_second_col_mask == queued->second_mask && dut.cmd_first_reduce_tag == queued->first &&
                    dut.cmd_second_reduce_tag == queued->second,"held real plan changed before acceptance");
        observe_control(); observe_math(); observe_guard(); observe_native(); observe_media();
        dut.clk = 1; dut.eval(); ++cycles;
        if (finish) active.reset();
        if (admit) {
            require(!active && queued,"new descriptor stole live result");
            active = Current{queued}; queued = nullptr; dut.cmd_valid = 0;
            ++total.commands;
        }
    }
    void verify_totals() {
        require(!active && !queued && !pending[0] && !pending[1] && !dut.lease_valid &&
                std::none_of(work.begin(),work.end(),[](const auto& x){return x.has_value();}) &&
                std::none_of(native.begin(),native.end(),[](const auto& x){return x.has_value();}),
                "guard/native/lease debt remained after actual release");
        require(total.lease == 1 && total.pub == 1 && total.pub_hold >= 8 &&
                total.commands == 4 && total.outcomes == 4 && total.invalid == 1 && total.good == 1 &&
                total.read_error == 1 && total.write_error == 1 && total.result_hold >= 28 &&
                total.release == 1 && total.release_hold >= 7,
                "typed result, genuine local rejection, hold or real common release changed");
        require(total.first == 3 && total.second == 1 && total.a_pulls == 4 && total.a_results == 4 &&
                total.b_tiles == 4 && total.b_results == 4 && total.vectors == 4 &&
                total.pushes == 4 && total.pops == 4 && total.serial_issues == 11 && total.serial_returns == 11 &&
                total.groups == 44 && total.returns == 44 && total.c_ok == 1 && total.stores == 4 && total.store_ok == 3 &&
                total.verified_codeword_loads == 2, "actual chain, selected arithmetic or correspondence changed");
        require(total.first_write_hold >= 12 && total.second_write_hold >= 10 && total.c_read_hold >= 12 &&
                total.failed_write_hold >= 9 && total.failed_c_hold >= 9, "genuine media debt holds were not exercised");
        require(total.req == PortCounts && total.rsp == PortCounts &&
                total.native_in == 238 && total.native_out == 238 && total.phy == 238 && total.phy_ack == 238 &&
                total.media_error == 2 && total.writes == 72 && total.lane == std::array<unsigned,2>{158,80},
                "measured nine-client shared guard/true physical workload changed");
    }
};

} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc,argv);
    try {
        const auto fixture = make_fixture();
        check_golden(fixture);
        Bench bench(fixture);
        bench.run();
        bench.print();
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "test_de_fp4_b_guarded_c_feedback: " << e.what() << '\n';
        return 1;
    }
}

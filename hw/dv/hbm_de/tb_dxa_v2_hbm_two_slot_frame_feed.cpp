// SPDX-License-Identifier: Apache-2.0
//
// Exact byte/fragment oracle for a real two-slot frame feeder. All errors and
// corrections originate at matching actual SECDED PHY READ completions.
#include "Vtb_dxa_v2_hbm_two_slot_frame_feed_top.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <iostream>
#include <limits>
#include <stdexcept>
#include <string>

namespace {
using Byte = std::uint8_t;
using Word = std::uint32_t;
using Quad = std::uint64_t;
using Beat = std::array<Byte, 64>;
using Code = std::array<Byte, 72>;
constexpr Word a_base = 0x5123b280, b_base = 0x5123b2c0, after_b = 0x5123b300;
constexpr unsigned a_beat = a_base / 64, b_beat = b_base / 64;
constexpr unsigned read_tag = 0xd0, phy_read = 2, phy_write = 3;
constexpr unsigned ok = 0, bad_span = 1, read_error = 2;
constexpr unsigned forever = std::numeric_limits<unsigned>::max();
constexpr unsigned cap = 4096, wait_cap = 450, hold_depth = 10;
static_assert(a_beat == 0x1448eca && b_beat == 0x1448ecb && a_base + 64 == b_base && b_base + 64 == after_b);

// Independently generated, preprovisioned full beats and SECDED codewords.
// Test-only matched single-bit flips affect selected data bits, not parity.
constexpr char a_hex[] =
    "317ac30c559ee73079c20b549de62f78c10a539ce52e77c009529be42d76bf08519ae32c"
    "75be075099e22b74bd064f98e12a73bc054e97e02972bb044d96df28";
constexpr char b_hex[] =
    "a9c6e3001a3d50739fa0c5e610372a49658aafccce2904674b54b192e4c33e1d715ebb98"
    "82e5c82b77082dcee88f92b14d620724d6f19cbf637c593a1cfbc6a5";
constexpr char a_code_hex[] =
    "8fa36f984395e73998cfa7780155a7f90b3c05ac618a67b9cb1de0c4a06a13798bddaf04"
    "0fa5739c4b9def012844297c855dafc1934c072e650e6f81d3a570cf226e174193e53794";
constexpr char b_code_hex[] =
    "4c6a789c80460f54397c89b45839c48d4aa4af26f115b3730a41b3df442a5624f9b0cf0e"
    "04e76b17a66039f2153507a1c533faa3e4d86524ec8089753c67df17462f4b0ec7bef152";
constexpr char stream_hex[] = "df28a9c6e3001a3d50739fa0c5e610372a";
constexpr char prefix_hex[] = "e12a73bc054e97e0";

enum JobId { Good, Early, Late, Coissue, Empty, Bad, Recovery, JobCount };
enum FragmentId {
    GoodA, GoodB, Good4, Good2, Good1, EarlyA, EarlyB, LateA, LateErr, LateB, CoA, CoErr, ReuseB, FragmentCount
};
struct Job {
    const char* name;
    Word addr;
    unsigned length, tag, status, output, first, fragments;
    bool corrected;
};
constexpr std::array<Job, JobCount> jobs{{
    {"good exact greedy", a_base+62, 17, 0x28, ok,        17, GoodA,    5, true},
    {"first-read media",  a_base+62, 17, 0x74, read_error, 0, EarlyA,   2, false},
    {"prefix-then-media", a_base+48, 24, 0x19, read_error, 8, LateA,    3, true},
    {"same-edge veto",   a_base+62, 17, 0x5e, read_error, 2, CoA,      2, false},
    {"zero at grant end", after_b,    0, 0xd1, ok,         0, ReuseB,   0, false},
    {"outside grant",    after_b-1,  2, 0x86, bad_span,   0, ReuseB,   0, false},
    {"no-reset reuse",    b_base+14,  1, 0x47, ok,         1, ReuseB,   1, false},
}};
struct Fragment {
    Word addr;
    unsigned bytes, flip;
    Quad value;
    bool error;
    unsigned beat() const { return addr / 64; }
    bool corrected() const { return flip != forever; }
};
constexpr std::array<Fragment, FragmentCount> fragments{{
    {a_base+62, 2, forever, 0x28dfULL, false},
    {b_base,    8,      12, 0x73503d1a00e3c6a9ULL, false}, // B byte1 bit0
    {b_base+8,  4, forever, 0xe6c5a09fULL, false},
    {b_base+12, 2, forever, 0x3710ULL, false},
    {b_base+14, 1, forever, 0x2aULL, false},
    {a_base+62, 2, forever, 0, true},
    {b_base,    8,      12, 0x73503d1a00e3c6a9ULL, false}, // corrected, but discarded
    {a_base+48, 8,     434, 0xe0974e05bc732ae1ULL, false}, // A byte48 bit0
    {a_base+56, 8, forever, 0, true},
    {b_base,    8, forever, 0x73503d1a00e3c6a9ULL, false},
    {a_base+62, 2, forever, 0x28dfULL, false},
    {b_base,    8, forever, 0, true},
    {b_base+14, 1, forever, 0x2aULL, false},
}};
struct Flight {
    bool narrow = false, guard = false, native = false, phy = false, phy_return = false;
    bool native_return = false, guard_return = false, narrow_return = false, loaded = false;
    unsigned slot = 2, tag = 0, guard_seq = 0, native_tag = 0, token = 0, due = forever;
};
unsigned hex(char c) {
    if ('0' <= c && c <= '9') return unsigned(c - '0');
    if ('a' <= c && c <= 'f') return unsigned(c - 'a' + 10);
    throw std::runtime_error("bad literal backing");
}
template <std::size_t N, std::size_t M>
std::array<Byte, N> bytes(const char (&s)[M]) {
    static_assert(N * 2 + 1 == M);
    std::array<Byte, N> a{};
    for (unsigned i = 0; i < N; ++i) a[i] = Byte(16 * hex(s[2*i]) + hex(s[2*i+1]));
    return a;
}
template <std::size_t N, typename Wide>
std::array<Byte, N> unpack(const Wide& words) {
    std::array<Byte, N> a{};
    for (unsigned i = 0; i < N; ++i) a[i] = Byte(words[i/4] >> (8*(i%4)));
    return a;
}
template <std::size_t N, typename Wide>
void pack(Wide& words, const std::array<Byte, N>& a) {
    static_assert(N % 4 == 0);
    for (unsigned i = 0; i < N; i += 4) {
        words[i/4] = Word(a[i]) | Word(a[i+1]) << 8 | Word(a[i+2]) << 16 | Word(a[i+3]) << 24;
    }
}
bool bit(unsigned x, unsigned b) { return (x >> b) & 1u; }

class Sim {
    Vtb_dxa_v2_hbm_two_slot_frame_feed_top d;
    const Beat a = bytes<64>(a_hex), b = bytes<64>(b_hex);
    const Code a_code = bytes<72>(a_code_hex), b_code = bytes<72>(b_code_hex);
    const std::array<Byte, 17> good_bytes = bytes<17>(stream_hex);
    const std::array<Byte, 8> prefix_bytes = bytes<8>(prefix_hex);
    std::array<Flight, FragmentCount> f{};
    std::array<int, 2> owner{{-1,-1}}, phy{{-1,-1}};
    std::array<unsigned, 2> lane_reads{}, lane_returns{};
    std::array<bool, 2> held_child{};
    unsigned checks = 0, cycles = 0, admitted = 0, retired = 0;
    int active = -1;
    unsigned issued = 0, returned = 0, staged = 0, emitted = 0;
    bool failed = false, credited = false, held_byte = false, held_result = false;
    unsigned narrow_reads = 0, narrow_returns = 0, guard_reads = 0, guard_returns = 0;
    unsigned native_reads = 0, native_returns = 0, phy_writes = 0, media_errors = 0;
    unsigned corrections = 0, guard_corrections = 0, narrow_corrections = 0;
    unsigned loads = 0, discards = 0, failures = 0, out_bytes = 0, out_lasts = 0;
    unsigned typed_errors = 0, prefix_corrected = 0, prefix_on_error = 0;
    unsigned peak_owed = 0, prefetch_hold = 0, early_drain_hold = 0, late_younger_ahead = 0;
    unsigned late_fail_held = 0, late_discard_held = 0, late_prefix_hold = 0;
    unsigned first_hold = 0, last_hold = 0, result_hold = 0, next_cmd_hold = 0;
    unsigned coissue_younger_available = 0, coissue_error_veto = 0;

    void need(bool good, const char* why) {
        ++checks;
        if (!good) throw std::runtime_error(std::string(why) + " at cycle " + std::to_string(cycles)
            + " (job " + std::to_string(active) + ", narrow " + std::to_string(issued)
            + "/" + std::to_string(returned) + ", byte " + std::to_string(emitted) + ")");
    }
    template <typename Predicate>
    unsigned pick(Predicate&& p, const char* absent) {
        unsigned at = unsigned(FragmentCount);
        for (unsigned i = 0; i < unsigned(FragmentCount); ++i) {
            if (!p(i)) continue;
            need(at == unsigned(FragmentCount), "ambiguous actual media ledger");
            at = i;
        }
        need(at < unsigned(FragmentCount), absent);
        return at;
    }
    template <typename Predicate>
    void until(Predicate&& p, const char* timeout) {
        for (unsigned t = 0; t < wait_cap && !p(); ++t) tick();
        need(p(), timeout);
    }
    const Beat& backing(unsigned beat) const { return beat == a_beat ? a : b; }
    const Job& job() const { return jobs[unsigned(active)]; }
    bool physical_owed(unsigned i) const { return f[i].phy && !f[i].phy_return; }
    Byte expected_byte(unsigned i) const {
        if (active == Good || active == Coissue) return good_bytes.at(i);
        if (active == Late) return prefix_bytes.at(i);
        return Byte{0x2a};
    }
    void verify_fixture() {
        for (const auto& j : jobs) {
            Word cursor = j.addr;
            for (unsigned k = 0; k < j.fragments; ++k) {
                const auto& q = fragments[j.first+k];
                need(q.addr == cursor && q.bytes <= 8 && (q.addr & (q.bytes-1)) == 0
                    && q.beat() == (q.addr+q.bytes-1)/64
                    && Quad(q.addr)+q.bytes <= Quad(j.addr)+j.length && q.beat() >= a_beat && q.beat() <= b_beat,
                    "invalid software exact-fragment fixture");
                Quad v = 0;
                for (unsigned off = 0; off < q.bytes; ++off)
                    v |= Quad(backing(q.beat())[(q.addr+off)%64]) << (8*off);
                need(q.value == (q.error ? 0 : v), "independent narrow literal mismatch");
                cursor += q.bytes;
            }
            if (j.status == ok) need(cursor == j.addr + j.length, "good frame footprint is incomplete");
        }
        for (unsigned i = 0; i < good_bytes.size(); ++i)
            need(good_bytes[i] == backing((a_base+62+i)/64)[(a_base+62+i)%64], "good exact output fixture mismatch");
        for (unsigned i = 0; i < prefix_bytes.size(); ++i)
            need(prefix_bytes[i] == a[48+i], "held prefix literal mismatch");
    }
    void respond_phy() {
        d.phy_cpl_valid = 0;
        d.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < 2; ++lane) {
            d.phy_cpl_token[lane] = 0;
            Code code{};
            if (phy[lane] >= 0) {
                const unsigned i = unsigned(phy[lane]);
                if (cycles >= f[i].due) {
                    const auto& q = fragments[i];
                    d.phy_cpl_valid |= 1u << lane;
                    d.phy_cpl_token[lane] = f[i].token;
                    d.phy_cpl_error |= unsigned(q.error) << lane;
                    code = q.beat() == a_beat ? a_code : b_code;
                    if (q.corrected()) code[q.flip/8] ^= Byte(1u << (q.flip%8));
                }
            }
            pack(d.phy_cpl_rcode[lane], code);
        }
    }
    void check_guard() {
        for (unsigned slot = 0; slot < 2; ++slot) {
            if (bit(d.guard_req_valid, slot)) {
                need(owner[slot] >= 0, "raw full-beat READ offered outside an already accepted true fragment");
                const unsigned i = unsigned(owner[slot]);
                const auto& q = fragments[i];
                need(!f[i].guard && d.guard_req_beat[slot] == q.beat()
                    && d.guard_req_op[slot] == 0 && d.guard_req_tag[slot] == read_tag
                    && d.guard_req_strobe[slot] == 0 && unpack<64>(d.guard_req_data[slot]) == Beat{},
                    "raw guard READ shape, count or authorized beat changed");
                if (bit(d.guard_req_ready, slot)) {
                    f[i].guard = true;
                    f[i].guard_seq = ++guard_reads;
                }
            }
            if (bit(d.guard_rsp_valid, slot)) {
                need(owner[slot] >= 0, "raw guard response without its actual original fragment slot");
                const unsigned i = unsigned(owner[slot]);
                const auto& q = fragments[i];
                need(f[i].guard && f[i].native_return && !f[i].guard_return,
                    "raw guard response before physical native completion or duplicated");
                need(d.guard_rsp_op[slot] == 0 && d.guard_rsp_tag[slot] == read_tag
                    && bit(d.guard_rsp_error, slot) == q.error
                    && bit(d.guard_rsp_corrected, slot) == q.corrected()
                    && unpack<64>(d.guard_rsp_data[slot]) == (q.error ? Beat{} : backing(q.beat())),
                    "actual full guard data/correction/media error disagree");
                if (bit(d.guard_rsp_ready, slot)) {
                    f[i].guard_return = true;
                    ++guard_returns;
                    guard_corrections += unsigned(q.corrected());
                }
            }
        }
    }
    void check_native() {
        if (d.native_req_valid) {
            // Same-beat accepted guard entries may coexist. The unchanged
            // physical guard dispatches only the earlier actual admission.
            unsigned i = unsigned(FragmentCount);
            unsigned first = forever;
            for (unsigned k = 0; k < unsigned(FragmentCount); ++k)
                if (f[k].guard && !f[k].native && fragments[k].beat() == d.native_req_beat
                    && f[k].guard_seq < first) { i = k; first = f[k].guard_seq; }
            need(i != unsigned(FragmentCount), "real native READ offer not associated with any admitted raw fragment");
            for (unsigned k = 0; k < unsigned(FragmentCount); ++k)
                if (f[k].native && fragments[k].beat() == d.native_req_beat)
                    need(f[k].native_return, "later same-beat real native offer passed an earlier outstanding result");
            need(!d.native_req_write && unpack<64>(d.native_req_data) == Beat{}, "read feeder unexpectedly offered a native WRITE");
            if (d.native_req_ready) {
                for (const auto& x : f)
                    need(!x.native || x.native_return || x.native_tag != d.native_req_tag, "aliased live native tags");
                f[i].native = true;
                f[i].native_tag = d.native_req_tag;
                ++native_reads;
            }
        }
        if (d.native_rsp_valid) {
            const unsigned i = pick([&](unsigned k) {
                return f[k].native && !f[k].native_return && f[k].native_tag == d.native_rsp_tag;
            }, "real native reply did not match a paid-by-PHY fragment tag");
            const auto& q = fragments[i];
            need(f[i].phy_return && !d.native_rsp_write, "native response before matching physical completion");
            need(bool(d.native_rsp_error) == q.error && bool(d.native_rsp_corrected) == q.corrected()
                && unpack<64>(d.native_rsp_data) == (q.error ? Beat{} : backing(q.beat())),
                "native correction/media/read data mismatch");
            if (d.native_rsp_ready) {
                f[i].native_return = true;
                ++native_returns;
                corrections += unsigned(q.corrected());
            }
        }
    }
    void check_phy() {
        for (unsigned lane = 0; lane < 2; ++lane) {
            if (bit(d.phy_cmd_valid, lane)) {
                if (d.phy_cmd_op[lane] == phy_write && bit(d.phy_cmd_ready, lane)) ++phy_writes;
                need(d.phy_cmd_op[lane] != phy_write, "read feeder offered a physical WRITE");
                if (d.phy_cmd_op[lane] == phy_read) {
                    const unsigned beat = (((unsigned(d.phy_cmd_row[lane])*8
                        + d.phy_cmd_bank[lane])*64 + d.phy_cmd_col[lane])*2) + lane;
                    const unsigned i = pick([&](unsigned k) {
                        return f[k].native && !f[k].phy && fragments[k].beat() == beat;
                    }, "physical READ offer not associated with accepted native address");
                    need(d.phy_cmd_bank[lane] == 5 && d.phy_cmd_row[lane] == 0x5123
                        && d.phy_cmd_col[lane] == 37 && unpack<72>(d.phy_cmd_wcode[lane]) == Code{},
                        "physical READ lane/address/code shape mismatch");
                    if (bit(d.phy_cmd_ready, lane)) {
                        need(phy[lane] < 0, "unexpected overlapping same-beat PHY command");
                        f[i].phy = true;
                        f[i].token = d.phy_cmd_token[lane];
                        f[i].due = i == GoodA || i == EarlyA || i == EarlyB || i == LateErr || i == CoA
                            ? forever : cycles + 4;
                        phy[lane] = int(i);
                        ++lane_reads[lane];
                    }
                }
            }
            if (bit(d.phy_cpl_valid & d.phy_cpl_ready, lane)) {
                need(phy[lane] >= 0, "physical completion accepted without original actual token");
                const unsigned i = unsigned(phy[lane]);
                need(f[i].phy && !f[i].phy_return && f[i].token == d.phy_cpl_token[lane]
                    && bit(d.phy_cpl_error, lane) == fragments[i].error,
                    "physical error was not the intended actual matching READ completion");
                f[i].phy_return = true;
                phy[lane] = -1;
                ++lane_returns[lane];
                media_errors += unsigned(fragments[i].error);
            }
        }
    }
    void check_stream() {
        need(d.serializer_bytes == staged - emitted, "serializer reservation diverged from accepted real fragments/bytes");
        if (active >= 0) need(d.accepted_bytes == emitted, "byte credit changed without actual public byte transfer");
        if (held_byte) need(d.out_valid, "held actual public byte withdrew VALID");
        if (active == Early && failed && physical_owed(EarlyB)) {
            need(!d.out_valid && !d.rsp_valid, "frame retired before its actual younger PHY debt drained");
            ++early_drain_hold;
        }
        if (d.out_valid) {
            need(active >= 0 && emitted < job().output && emitted < staged,
                "unowned, failed, or discarded younger bytes escaped the frame serializer");
            const Word addr = job().addr + emitted;
            const unsigned i = pick([&](unsigned k) {
                return k >= job().first && k < job().first + job().fragments
                    && addr >= fragments[k].addr && addr < fragments[k].addr + fragments[k].bytes;
            }, "offered public byte outside the independently authorized frame/prefix");
            const auto& q = fragments[i];
            need(f[i].narrow_return && f[i].loaded && !q.error, "public byte not derived from a genuinely accepted good child fragment");
            const bool last = job().status == ok && emitted+1 == job().length;
            need(d.out_data == expected_byte(emitted) && bool(d.out_last) == last,
                "public little-endian byte or LAST changed under exact stream/prefix oracle");
            if (!d.out_ready) {
                if (active == Good && emitted == 0) ++first_hold;
                if (active == Good && d.out_last) ++last_hold;
                if (active == Late && failed && emitted == 0) ++late_prefix_hold;
            } else {
                credited = credited || q.corrected();
                ++emitted;
                ++out_bytes;
                out_lasts += unsigned(d.out_last);
            }
        } else {
            need(!d.out_last, "LAST advertised without an actual byte offer");
        }
        held_byte = d.out_valid && !d.out_ready;
    }
    void check_readers() {
        const unsigned busy = unsigned(owner[0] >= 0) | (unsigned(owner[1] >= 0) << 1);
        const unsigned in = d.child_req_valid & d.child_req_ready;
        const unsigned out = d.child_rsp_valid & d.child_rsp_ready;
        const bool push = d.read_req_valid && d.read_req_ready;
        const bool pop = d.read_rsp_valid && d.read_rsp_ready;
        const bool earlier_error = pop && d.read_rsp_error && !failed;
        need(d.reader_slot_busy == busy && d.desc_count == issued-returned
            && issued-returned <= 2, "real P46 slots do not match outstanding narrowed descriptors");
        need((in != 0) == push && in != 3 && (out != 0) == pop && out != 3,
            "real P46 handshakes did not match one actual frozen child");
        if (failed || earlier_error)
            need(!d.read_req_valid && !d.child_req_valid, "new narrowed request offered on/after the observed ordered failure");
        if (d.read_req_valid)
            need(d.read_req_ready && active >= 0 && issued < job().fragments,
                "unexpected/parked narrowed read on known source span or slot boundary");
        for (unsigned slot = 0; slot < 2; ++slot) {
            if (held_child[slot])
                need(bit(d.child_rsp_valid, slot), "held actual private child withdrew VALID");
            if (bit(d.child_rsp_valid, slot)) {
                need(owner[slot] >= 0, "actual frozen narrow result had no independently earned owner");
                const unsigned i = unsigned(owner[slot]);
                const auto& q = fragments[i];
                need(f[i].guard_return && d.child_rsp_data[slot] == q.value
                    && bit(d.child_rsp_corrected, slot) == q.corrected()
                    && bit(d.child_rsp_error, slot) == q.error,
                    "actual frozen narrow child data, correction, or media failure was wrong");
                if (i == GoodB && physical_owed(GoodA)) {
                    need(f[i].phy_return && !bit(d.child_rsp_ready, slot)
                        && !d.read_rsp_valid && !d.out_valid && !d.rsp_valid,
                        "later real good fragment bypassed earlier held physical source");
                    ++prefetch_hold;
                }
                if (i == CoErr && physical_owed(CoA)) {
                    need(f[i].phy_return && !bit(d.child_rsp_ready, slot)
                        && !d.read_rsp_valid && !d.out_valid,
                        "later real error did not wait at its private frozen child");
                    ++coissue_younger_available;
                }
                if (i == LateB && physical_owed(LateErr)) {
                    need(f[i].phy_return && !bit(d.child_rsp_ready, slot),
                        "later actual fragment retired before earlier true media failure");
                    ++late_younger_ahead;
                }
            }
            held_child[slot] = bit(d.child_rsp_valid, slot) && !bit(d.child_rsp_ready, slot);
        }
        const bool expected_load = pop && !failed && !d.read_rsp_error;
        const bool expected_drop = pop && failed;
        need(bool(d.fail_fire) == earlier_error && bool(d.load_fire) == expected_load
            && bool(d.discard_fire) == expected_drop, "actual private return was misclassified as load/fail/discard");
        if (d.read_rsp_valid) {
            need(active >= 0 && returned < issued, "private P46 response offered with no accepted descriptor");
            const unsigned i = job().first + returned;
            const auto& q = fragments[i];
            const unsigned slot = f[i].slot;
            need(f[i].narrow && f[i].guard_return && !f[i].narrow_return && slot < 2
                && owner[slot] == int(i) && bit(d.child_rsp_valid, slot)
                && d.read_rsp_data == q.value && d.read_rsp_tag == f[i].tag
                && bool(d.read_rsp_corrected) == q.corrected() && bool(d.read_rsp_error) == q.error,
                "private P46 result reordered or did not equal real frozen-child data/status");
            if (pop) {
                need(out == (1u << slot), "later private P46 child retired before the real earlier descriptor");
                if (expected_load) {
                    // check_stream already accounted for this edge's old byte.
                    need(staged == emitted, "clean actual reply replaced an older unaccepted serializer byte");
                    f[i].loaded = true;
                    staged += q.bytes;
                    ++loads;
                } else if (expected_drop) {
                    need(i == EarlyB || i == LateB, "wrong descriptor discarded after real earlier failure");
                    ++discards;
                    if (i == LateB && d.out_valid && !d.out_ready && emitted == 0)
                        ++late_discard_held;
                } else {
                    need(earlier_error && q.error && issued == job().fragments,
                        "earlier media error did not have the intended already accepted younger debt");
                    if (i == EarlyA)
                        need(f[EarlyB].narrow && physical_owed(EarlyB) && !d.out_valid,
                            "earlier failure did not witness actual younger physical token still outstanding");
                    if (i == LateErr) {
                        need(f[LateB].narrow && f[LateB].guard_return && !f[LateB].narrow_return
                            && d.out_valid && !d.out_ready && emitted == 0 && staged == 8,
                            "later real failure did not preserve already offered older eight-byte serializer");
                        ++late_fail_held;
                    }
                    if (i == CoErr) {
                        need(d.desc_count == 1 && d.read_req_ready && d.read_req_addr == b_base+8
                            && !d.read_req_valid && d.out_valid && !d.out_ready
                            && emitted == 0 && staged == 2,
                            "same-edge error did not genuinely veto a ready third request with live remaining span");
                        ++coissue_error_veto;
                    }
                    failed = true;
                    ++failures;
                }
                owner[slot] = -1;
                f[i].narrow_return = true;
                ++returned;
                ++narrow_returns;
                narrow_corrections += unsigned(q.corrected());
            }
        }
        if (push) {
            const unsigned i = job().first + issued;
            const auto& q = fragments[i];
            const unsigned slot = in == 1 ? 0 : 1;
            need(!bit(busy, slot) && !f[i].narrow && d.read_req_addr == q.addr
                && (1u << d.read_req_size) == q.bytes && d.read_req_tag == slot
                && d.child_req_addr[slot] == q.addr && (1u << d.child_req_size[slot]) == q.bytes
                && Quad(q.addr) + q.bytes <= Quad(job().addr) + job().length,
                "actual greedy fragment/stride/slot exceeded its exact software plan");
            f[i].narrow = true;
            f[i].slot = slot;
            f[i].tag = d.read_req_tag;
            owner[slot] = int(i);
            ++issued;
            ++narrow_reads;
        }
        if (issued-returned > peak_owed) peak_owed = issued-returned;
    }
    void check_host() {
        if (held_result) need(d.rsp_valid, "typed result withdrew while held");
        if (active >= 0) need(!d.cmd_ready, "new frame accepted before current true typed result release");
        if (d.rsp_valid) {
            need(active >= 0 && issued == job().fragments && returned == issued
                && !d.read_rsp_valid && !d.out_valid && staged == emitted && emitted == job().output,
                "typed result appeared before all earlier output and actual younger read debt drained");
            need(d.rsp_tag == job().tag && d.rsp_status == job().status && d.rsp_bytes == emitted
                && bool(d.rsp_prefix_corrected) == job().corrected && credited == job().corrected,
                "held typed status, accepted byte prefix or correction accounting mismatch");
            if (d.rsp_ready) {
                typed_errors += unsigned(d.rsp_status != ok);
                prefix_corrected += unsigned(d.rsp_prefix_corrected);
                if (d.rsp_status == read_error) prefix_on_error += emitted;
                ++retired;
                active = -1;
            } else {
                ++result_hold;
                if (d.cmd_valid) ++next_cmd_hold;
            }
        }
        held_result = d.rsp_valid && !d.rsp_ready;
        if (d.cmd_valid && d.cmd_ready) {
            need(active < 0 && admitted == retired && admitted < unsigned(JobCount),
                "new frame accepted with an old owned result");
            const auto& j = jobs[admitted];
            need(d.cmd_tag == j.tag && d.cmd_base == j.addr && d.cmd_bytes == j.length
                && d.cmd_window_base == a_base && d.cmd_window_end == after_b,
                "unexpected change of accepted trusted frame/whole-beat window");
            active = int(admitted++);
            issued = returned = staged = emitted = 0;
            failed = credited = false;
        }
    }
    void tick() {
        need(cycles < cap, "global cycle watchdog");
        d.clk = 0;
        respond_phy();
        d.eval();
        if (!d.reset) {
            need(!d.protocol_fault && !d.guard_protocol_fault && !d.backend_guard_protocol_fault
                && !d.phy_protocol_fault && !d.refresh_overdue, "spurious independent protocol/refresh diagnostic");
            check_guard();
            check_native();
            check_phy();
            check_stream();
            check_readers();
            check_host();
        }
        d.clk = 1;
        d.eval();
        ++cycles;
    }
    void drive(JobId id) {
        const auto& j = jobs[id];
        d.cmd_valid = 1;
        d.cmd_tag = j.tag;
        d.cmd_base = j.addr;
        d.cmd_bytes = j.length;
        d.cmd_window_base = a_base;
        d.cmd_window_end = after_b;
    }
    void start(JobId id) {
        need(admitted == unsigned(id), "wrong frame command order");
        drive(id);
        until([&] { return admitted == unsigned(id) + 1; }, "frame command did not accept");
        d.cmd_valid = 0;
    }
    void take(JobId id) {
        need(active == int(id) && !d.rsp_ready, "wrong expected held frame result");
        until([&] { return bool(d.rsp_valid); }, jobs[id].name);
        for (unsigned i = 0; i < hold_depth; ++i) {
            need(d.rsp_valid && !d.rsp_ready && retired == unsigned(id), "frame terminal not held");
            tick();
        }
        d.rsp_ready = 1;
        tick();
        need(retired == unsigned(id)+1 && active < 0, "actual frame terminal response not accepted");
        d.rsp_ready = 0;
    }
    void release_read(unsigned i) {
        need(physical_owed(i) && f[i].due == forever, "test did not hold the original actual PHY token");
        f[i].due = cycles;
    }

public:
    void run() {
        verify_fixture();
        d.reset = 1;
        d.cmd_valid = 0;
        d.cmd_tag = 0;
        d.cmd_base = 0;
        d.cmd_bytes = 0;
        d.cmd_window_base = 0;
        d.cmd_window_end = 0;
        d.out_ready = 0;
        d.rsp_ready = 0;
        d.phy_cmd_ready = 3;
        for (unsigned i = 0; i < 4; ++i) tick();
        d.reset = 0;

        d.out_ready = 1;
        start(Good);
        until([&] { return prefetch_hold == hold_depth; }, "later real good fragment did not finish while old PHY was held");
        need(issued == 2 && !d.out_valid && physical_owed(GoodA), "missing true two-slot prefetch concurrency");
        d.out_ready = 0;
        release_read(GoodA);
        until([&] { return bool(d.out_valid); }, "first exact byte never offered");
        for (unsigned i = 0; i < hold_depth; ++i) tick();
        d.out_ready = 1;
        until([&] { return emitted == 16; }, "exact good stream did not reach its last byte");
        d.out_ready = 0;
        until([&] { return bool(d.out_valid && d.out_last); }, "true accepted-length LAST was not offered");
        for (unsigned i = 0; i < hold_depth; ++i) tick();
        d.out_ready = 1;
        until([&] { return emitted == 17; }, "held true LAST did not transfer");
        drive(Early); // Stable future job until the old typed result really accepts.
        take(Good);
        need(admitted == 1, "new frame recycled the actual old terminal edge");
        until([&] { return admitted == 2; }, "queued next frame did not start");
        d.cmd_valid = 0;

        until([&] { return physical_owed(EarlyA) && physical_owed(EarlyB); },
            "early case did not own independent actual A/B PHY READ tokens");
        release_read(EarlyA);
        until([&] { return early_drain_hold == hold_depth; },
            "earlier real error failed to hold the frame for younger PHY drain");
        release_read(EarlyB);
        take(Early);

        d.out_ready = 0;
        start(Late);
        until([&] { return bool(d.out_valid); }, "real older prefix did not reach serializer");
        until([&] { return late_younger_ahead != 0; },
            "later real B narrow data not available before held failed A");
        release_read(LateErr);
        until([&] { return late_discard_held == 1 && late_prefix_hold >= hold_depth; },
            "true later fragment did not discard while older real prefix stayed held");
        need(emitted == 0 && d.out_valid && !d.rsp_valid && returned == 3,
            "prefix bytes counted or retired before their true acceptance");
        d.out_ready = 1;
        until([&] { return emitted == 8; }, "genuine earlier prefix did not drain after the real failure");
        take(Late);

        d.out_ready = 0;
        start(Coissue);
        until([&] { return coissue_younger_available > 0; },
            "real younger B failure was not available privately before older A");
        release_read(CoA);
        until([&] { return coissue_error_veto == 1; },
            "ordered failure did not test a real same-edge free-slot admission veto");
        for (unsigned i = 0; i < hold_depth; ++i) tick();
        d.out_ready = 1;
        until([&] { return emitted == 2; }, "same-edge-veto frame lost its genuine accepted A prefix");
        take(Coissue);

        start(Empty);
        take(Empty);
        start(Bad);
        take(Bad);
        start(Recovery);
        until([&] { return emitted == 1; }, "same allocation clean reuse failed without reset");
        take(Recovery);
        for (unsigned i = 0; i < 5; ++i) tick();

        for (const auto& x : f)
            need(x.narrow && x.guard && x.native && x.phy && x.phy_return && x.native_return
                && x.guard_return && x.narrow_return, "an actual physical fragment ledger remained unpaid");
        need(admitted == JobCount && retired == JobCount && active < 0 && !d.rsp_valid && !d.out_valid
            && !d.reader_slot_busy && !d.desc_count && !d.serializer_bytes, "frame source not quiescent after exact case set");
        need(narrow_reads == 13 && narrow_returns == 13 && guard_reads == 13 && guard_returns == 13
            && native_reads == 13 && native_returns == 13 && lane_reads == std::array<unsigned,2>{5,8}
            && lane_returns == lane_reads && phy_writes == 0, "actual read-only two-lane totals mismatch");
        need(loads == 8 && failures == 3 && discards == 2 && media_errors == 3 && corrections == 3
            && guard_corrections == 3 && narrow_corrections == 3 && typed_errors == 4
            && out_bytes == 28 && out_lasts == 2 && prefix_on_error == 10 && prefix_corrected == 2,
            "real error/prefix/accepted byte/correction diagnostic totals mismatch");
        need(peak_owed == 2 && prefetch_hold == hold_depth && early_drain_hold == hold_depth
            && late_younger_ahead > 0 && late_fail_held == 1 && late_discard_held == 1
            && late_prefix_hold >= hold_depth && coissue_younger_available > 0 && coissue_error_veto == 1
            && first_hold == hold_depth && last_hold == hold_depth
            && result_hold >= unsigned(JobCount)*hold_depth && next_cmd_hold == hold_depth,
            "required independently held early-read, debt drain, byte/LAST, or receipt witness missing");
        d.final();
        std::cout << "PASS dxa_v2_hbm_two_slot_frame_feed checks=" << checks << " cycles=" << cycles
            << " frames=" << admitted << " receipts=" << retired
            << " narrow_reads=" << narrow_reads << " narrow_returns=" << narrow_returns
            << " guard_reads=" << guard_reads << " guard_returns=" << guard_returns
            << " native_reads=" << native_reads << " native_returns=" << native_returns
            << " phy_reads=" << lane_reads[0]+lane_reads[1] << " phy_returns=" << lane_returns[0]+lane_returns[1]
            << " lane0=" << lane_reads[0] << " lane1=" << lane_reads[1] << " phy_writes=" << phy_writes
            << " media_errors=" << media_errors << " native_corrected=" << corrections
            << " guard_corrected=" << guard_corrections << " narrow_corrected=" << narrow_corrections
            << " loads=" << loads << " discards=" << discards << " ordered_failures=" << failures
            << " bytes=" << out_bytes << " lasts=" << out_lasts << " typed_errors=" << typed_errors
            << " corrected_prefixes=" << prefix_corrected << " bytes_on_error=" << prefix_on_error
            << " peak_owed=" << peak_owed << " prefetch_hold=" << prefetch_hold
            << " early_drain_hold=" << early_drain_hold << " late_younger_ahead=" << late_younger_ahead
            << " late_fail_held=" << late_fail_held << " late_discard_held=" << late_discard_held
            << " late_prefix_hold=" << late_prefix_hold << " first_byte_hold=" << first_hold
            << " last_hold=" << last_hold << " receipt_hold=" << result_hold
            << " next_cmd_hold=" << next_cmd_hold
            << " coissue_younger_available=" << coissue_younger_available
            << " coissue_error_veto=" << coissue_error_veto << '\n';
    }
};
} // namespace

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    try {
        Sim sim;
        sim.run();
        return 0;
    } catch (const std::exception& e) {
        std::cerr << "test_dxa_v2_hbm_two_slot_frame_feed: " << e.what() << '\n';
        return 1;
    }
}

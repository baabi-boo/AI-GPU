// SPDX-License-Identifier: Apache-2.0
//
// An independent FIFO oracle over two real DXA narrow readers, one shared
// guard, and two independently timed SECDED PHY channels.
#include "Vtb_dxa_v2_hbm_two_slot_read_top.h"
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
constexpr Word a_base = 0x5123b280, b_base = 0x5123b2c0;
constexpr unsigned a_beat = a_base / 64, b_beat = b_base / 64;
constexpr unsigned read_tag = 0xd0, phy_read = 2, phy_write = 3;
constexpr unsigned forever = std::numeric_limits<unsigned>::max();
constexpr unsigned cap = 4096, wait_cap = 450, hold_depth = 10;
static_assert(a_beat == 0x1448eca && b_beat == 0x1448ecb && a_base + 64 == b_base);
static_assert(Quad{0x7ffffffd} + 4 - 1 == Quad{0x80000000});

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

enum JobId { Older, Younger, Aperture, FirstError, SecondError, JobCount };
enum LegId { OlderFirst, YoungerOnly, OlderSecond, FirstFailed, SecondFirst, SecondFailed, LegCount };
struct Job {
    const char* name;
    Word address;
    unsigned size, tag;
    Quad value;
    bool corrected, error;
    unsigned count;
};
constexpr std::array<Job, JobCount> jobs{{
    {"older clean split", a_base + 61, 3, 0xa4, 0x1a00e3c6a928df96ULL, false, false, 2},
    {"younger corrected", b_base + 41, 2, 0xd7, 0x00000000e8ce2d08ULL, true, false, 1},
    {"last byte outside aperture", 0x7ffffffd, 2, 0x53, 0, false, true, 0},
    {"first half media error", a_base + 61, 3, 0x82, 0, false, true, 1},
    {"second half media error", a_base + 61, 3, 0x19, 0, false, true, 2},
}};
struct Leg {
    JobId job;
    unsigned beat, flip;
    bool error;
};
constexpr std::array<Leg, LegCount> legs{{
    {Older,       a_beat, forever, false},
    {Younger,     b_beat,     372, false}, // selected B byte 41 bit 0
    {Older,       b_beat, forever, false},
    {FirstError,  a_beat, forever, true},
    {SecondError, a_beat,     558, false}, // selected A byte 62 bit 0
    {SecondError, b_beat, forever, true},
}};
struct Flight {
    bool guard = false, native = false, phy = false, phy_return = false;
    bool native_return = false, guard_return = false;
    unsigned slot = 2, native_tag = 0, token = 0, due = forever;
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
    Vtb_dxa_v2_hbm_two_slot_read_top d;
    const Beat a = bytes<64>(a_hex), b = bytes<64>(b_hex);
    const Code a_code = bytes<72>(a_code_hex), b_code = bytes<72>(b_code_hex);
    std::array<Flight, LegCount> f{};
    std::array<int, 2> owner{{-1, -1}}, phy{{-1, -1}};
    std::array<bool, 2> held_child{};
    std::array<unsigned, 2> lane_reads{}, lane_returns{};
    // Host order derives solely from the external accepted requests/results;
    // owner[] comes from actual independent child request acceptances.
    unsigned cycles = 0, checks = 0, admitted = 0, retired = 0;
    unsigned child_admitted = 0, child_retired = 0, guard_admitted = 0, guard_retired = 0;
    unsigned native_reads = 0, native_returns = 0, corrected_native = 0, media_errors = 0;
    unsigned corrected_guards = 0, guard_errors = 0, host_corrected = 0, host_errors = 0, phy_writes = 0;
    unsigned full_hold = 0, no_refill = 0, younger_valid_before_old = 0, old_phy_held = 0;
    unsigned aperture_behind_younger = 0, accepted_aperture_under_hold = 0;
    unsigned settled_error_tail_quiet = 0, host_hold = 0, crossed = 0, aperture = 0;
    bool held_host = false;

    void need(bool good, const char* message) {
        ++checks;
        if (!good) throw std::runtime_error(std::string(message) + " at cycle " + std::to_string(cycles)
            + " (host " + std::to_string(admitted) + "/" + std::to_string(retired)
            + ", raw " + std::to_string(guard_admitted) + "/" + std::to_string(guard_retired)
            + ", native " + std::to_string(native_reads) + "/" + std::to_string(native_returns) + ")");
    }
    template <typename Predicate>
    unsigned pick(Predicate&& p, const char* absent) {
        unsigned chosen = unsigned(LegCount);
        for (unsigned i = 0; i < unsigned(LegCount); ++i) {
            if (!p(i)) continue;
            need(chosen == unsigned(LegCount), "ambiguous independent read ledger");
            chosen = i;
        }
        need(chosen < unsigned(LegCount), absent);
        return chosen;
    }
    template <typename Predicate>
    void until(Predicate&& p, const char* timeout) {
        for (unsigned t = 0; t < wait_cap && !p(); ++t) tick();
        need(p(), timeout);
    }
    const Beat& backing(unsigned beat) const { return beat == a_beat ? a : b; }
    Quad narrow(Word address, unsigned size) const {
        Quad v = 0;
        for (unsigned byte = 0; byte < (1u << size); ++byte) {
            const Word cur = address + byte;
            v |= Quad(backing(cur / 64)[cur % 64]) << (8*byte);
        }
        return v;
    }
    bool actual_old_owed() const {
        return f[OlderFirst].phy && !f[OlderFirst].phy_return;
    }
    void check_narrow(int j, Quad data, bool corrected, bool error, const char* why) {
        need(j >= 0 && unsigned(j) < unsigned(JobCount), "result without an accepted narrow owner");
        const auto& e = jobs[unsigned(j)];
        unsigned paid = 0;
        for (unsigned i = 0; i < unsigned(LegCount); ++i)
            if (unsigned(legs[i].job) == unsigned(j) && f[i].guard_return) ++paid;
        need(paid == e.count, "narrow result appeared before its actual guard debts retired");
        need(data == e.value && corrected == e.corrected && error == e.error, why);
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
                    const auto& l = legs[i];
                    d.phy_cpl_valid |= 1u << lane;
                    d.phy_cpl_token[lane] = f[i].token;
                    d.phy_cpl_error |= unsigned(l.error) << lane;
                    code = l.beat == a_beat ? a_code : b_code;
                    if (l.flip != forever) code[l.flip/8] ^= Byte(1u << (l.flip%8));
                }
            }
            pack(d.phy_cpl_rcode[lane], code);
        }
    }
    void check_guard() {
        for (unsigned slot = 0; slot < 2; ++slot) {
            if (bit(d.guard_req_valid, slot)) {
                need(owner[slot] >= 0, "actual guard READ offered without a child owner");
                const unsigned j = unsigned(owner[slot]);
                need(j != Aperture, "out-of-aperture request offered a real guard READ");
                unsigned i = unsigned(LegCount);
                for (unsigned k = 0; k < unsigned(LegCount); ++k) {
                    if (unsigned(legs[k].job) != j) continue;
                    if (!f[k].guard) { i = k; break; }
                    need(f[k].guard_return, "split next READ offered before its previous actual guard reply");
                }
                need(i != unsigned(LegCount), "unexpected real guard READ offer after the job's last media leg");
                need(d.guard_req_beat[slot] == legs[i].beat && d.guard_req_op[slot] == 0
                    && d.guard_req_tag[slot] == read_tag && d.guard_req_strobe[slot] == 0
                    && unpack<64>(d.guard_req_data[slot]) == Beat{},
                    "actual guard READ identity, op, footprint, or payload");
                if (bit(d.guard_req_ready, slot)) {
                    f[i].guard = true;
                    f[i].slot = slot;
                    ++guard_admitted;
                }
            }
            if (bit(d.guard_rsp_valid, slot)) {
                const unsigned i = pick([&](unsigned k) {
                    return f[k].guard && !f[k].guard_return && f[k].slot == slot;
                }, "real guard result without original lane debt");
                const auto& l = legs[i];
                need(f[i].native_return, "real guard response before matched native return");
                need(d.guard_rsp_op[slot] == 0 && d.guard_rsp_tag[slot] == read_tag
                    && bit(d.guard_rsp_error, slot) == l.error
                    && bit(d.guard_rsp_corrected, slot) == (l.flip != forever)
                    && unpack<64>(d.guard_rsp_data[slot]) == (l.error ? Beat{} : backing(l.beat)),
                    "actual guard data, correction, or error not canonical");
                if (bit(d.guard_rsp_ready, slot)) {
                    f[i].guard_return = true;
                    ++guard_retired;
                    corrected_guards += unsigned(l.flip != forever);
                    guard_errors += unsigned(l.error);
                }
            }
        }
    }
    void check_native() {
        if (d.native_req_valid) {
            const unsigned i = pick([&](unsigned k) {
                return f[k].guard && !f[k].native && legs[k].beat == d.native_req_beat;
            }, "real native READ offer without matching actual guard acceptance");
            need(!d.native_req_write && unpack<64>(d.native_req_data) == Beat{},
                "a READ offered nonzero payload or a native WRITE");
            if (d.native_req_ready) {
                for (const auto& x : f)
                    need(!x.native || x.native_return || x.native_tag != d.native_req_tag,
                        "live native tags alias across real guard slots");
                f[i].native = true;
                f[i].native_tag = d.native_req_tag;
                ++native_reads;
            }
        }
        if (d.native_rsp_valid) {
            const unsigned i = pick([&](unsigned k) {
                return f[k].native && !f[k].native_return && f[k].native_tag == d.native_rsp_tag;
            }, "real native response did not match its accepted tag");
            const auto& l = legs[i];
            need(f[i].phy_return && !d.native_rsp_write,
                "native result appeared before actual matching physical READ completion");
            need(bool(d.native_rsp_error) == l.error
                && bool(d.native_rsp_corrected) == (l.flip != forever)
                && unpack<64>(d.native_rsp_data) == (l.error ? Beat{} : backing(l.beat)),
                "actual native result disagrees with independent SECDED/matched-media oracle");
            if (d.native_rsp_ready) {
                f[i].native_return = true;
                ++native_returns;
                corrected_native += unsigned(l.flip != forever);
            }
        }
    }
    void check_phy() {
        for (unsigned lane = 0; lane < 2; ++lane) {
            if (bit(d.phy_cmd_valid, lane)) {
                if (d.phy_cmd_op[lane] == phy_write && bit(d.phy_cmd_ready, lane)) ++phy_writes;
                need(d.phy_cmd_op[lane] != phy_write, "unexpected real physical WRITE offer");
                if (d.phy_cmd_op[lane] == phy_read) {
                    const unsigned reconstructed = (((unsigned(d.phy_cmd_row[lane])*8
                        + d.phy_cmd_bank[lane])*64 + d.phy_cmd_col[lane])*2) + lane;
                    const unsigned i = pick([&](unsigned k) {
                        return f[k].native && !f[k].phy && legs[k].beat == reconstructed;
                    }, "physical READ offer did not bind an admitted native beat/lane");
                    need(d.phy_cmd_row[lane] == 0x5123 && d.phy_cmd_bank[lane] == 5
                        && d.phy_cmd_col[lane] == 37
                        && unpack<72>(d.phy_cmd_wcode[lane]) == Code{},
                        "physical row, bank, column or READ command payload mismatch");
                    if (bit(d.phy_cmd_ready, lane)) {
                        need(phy[lane] < 0, "unexpected overlapping CAS on one fixture lane");
                        f[i].phy = true;
                        f[i].token = d.phy_cmd_token[lane];
                        f[i].due = i == OlderFirst ? forever : cycles + 4;
                        phy[lane] = int(i);
                        ++lane_reads[lane];
                    }
                }
            }
            if (bit(d.phy_cpl_valid & d.phy_cpl_ready, lane)) {
                need(phy[lane] >= 0, "physical completion accepted without a real lane token");
                const unsigned i = unsigned(phy[lane]);
                need(f[i].phy && !f[i].phy_return && f[i].token == d.phy_cpl_token[lane]
                    && bit(d.phy_cpl_error, lane) == legs[i].error,
                    "physical completion was not the intended specific real READ/echo");
                f[i].phy_return = true;
                phy[lane] = -1;
                ++lane_returns[lane];
                media_errors += unsigned(legs[i].error);
            }
        }
    }
    void check_host() {
        const unsigned busy = unsigned(owner[0] >= 0) | (unsigned(owner[1] >= 0) << 1);
        const unsigned inmask = d.child_req_valid & d.child_req_ready;
        const unsigned outmask = d.child_rsp_valid & d.child_rsp_ready;
        const bool push = d.req_valid && d.req_ready;
        const bool pop = d.rsp_valid && d.rsp_ready;
        need(d.slot_busy == busy && admitted - retired <= 2, "registered slots do not match independently owned debt");
        need((inmask != 0) == push && inmask != 3, "host acceptance is not one actual frozen-reader request");
        const bool full = admitted - retired == 2;
        if (full) {
            need(!d.req_ready && !d.child_req_valid, "request offer escaped while both real slots were occupied");
            if (d.req_valid) {
                ++full_hold;
                if (pop) ++no_refill;
            }
        }
        if (held_host) need(d.rsp_valid, "held host result withdrew VALID");
        if (actual_old_owed()) {
            ++old_phy_held;
            need(!d.rsp_valid, "later true narrow result escaped ahead of the held older physical READ");
        }
        for (unsigned slot = 0; slot < 2; ++slot) {
            if (held_child[slot])
                need(bit(d.child_rsp_valid, slot), "real child withdrew a held narrow result");
            if (bit(d.child_rsp_valid, slot)) {
                const int j = owner[slot];
                check_narrow(j, d.child_rsp_data[slot], bit(d.child_rsp_corrected, slot),
                    bit(d.child_rsp_error, slot), "actual child narrow payload or sidebands mismatch");
                if (j == Younger && actual_old_owed() && d.rsp_ready) {
                    need(!bit(d.child_rsp_ready, slot) && !d.rsp_valid
                        && f[YoungerOnly].phy_return && f[YoungerOnly].guard_return,
                        "younger real result was not held privately behind older media debt");
                    ++younger_valid_before_old;
                }
                if (j == Aperture && retired == Younger) {
                    need(!bit(d.child_rsp_ready, slot), "local aperture error passed younger owned head");
                    ++aperture_behind_younger;
                }
            }
            held_child[slot] = bit(d.child_rsp_valid, slot) && !bit(d.child_rsp_ready, slot);
        }
        if (d.rsp_valid) {
            need(retired < admitted && retired < unsigned(JobCount), "unexpected public narrow result");
            const int slot = owner[0] == int(retired) ? 0 : owner[1] == int(retired) ? 1 : -1;
            need(slot >= 0 && bit(d.child_rsp_valid, unsigned(slot)), "host result did not come from real FIFO head");
            need(d.rsp_tag == jobs[retired].tag, "host reordered or changed an opaque request tag");
            check_narrow(int(retired), d.rsp_data, d.rsp_corrected, d.rsp_error,
                "host narrow byte assembly, correction suppression, or typed media error mismatch");
            need(outmask == (pop ? 1u << unsigned(slot) : 0u),
                "frozen reader retired independently of its own accepted host result");
            if (pop) {
                host_corrected += unsigned(d.rsp_corrected);
                host_errors += unsigned(d.rsp_error);
                crossed += unsigned(retired == Older);
                aperture += unsigned(retired == Aperture);
                owner[unsigned(slot)] = -1;
                ++retired;
                ++child_retired;
            } else ++host_hold;
        } else {
            need(outmask == 0, "private reader retired without public ownership handoff");
        }
        if (push) {
            need(admitted < unsigned(JobCount), "unexpected host acceptance");
            const unsigned slot = inmask == 1 ? 0 : 1;
            // If those occur concurrently they cannot reuse the old live slot.
            need(!bit(busy, slot), "accepted a request into a slot not genuinely free");
            const auto& j = jobs[admitted];
            need(d.req_tag == j.tag && d.req_addr == j.address && d.req_size == j.size
                && d.child_req_addr[slot] == j.address && d.child_req_size[slot] == j.size,
                "accepted host/real child request differ");
            if (admitted == Aperture && retired == Younger && d.rsp_valid && !d.rsp_ready)
                ++accepted_aperture_under_hold;
            owner[slot] = int(admitted++);
            ++child_admitted;
        }
        held_host = d.rsp_valid && !d.rsp_ready;
    }
    void tick() {
        need(cycles < cap, "global cycle watchdog");
        d.clk = 0;
        respond_phy();
        d.eval();
        if (!d.reset) {
            need(!d.guard_protocol_fault && !d.backend_guard_protocol_fault
                && !d.phy_protocol_fault && !d.refresh_overdue, "unexpected independent diagnostic fault");
            check_guard();
            check_native();
            check_phy();
            check_host();
        }
        d.clk = 1;
        d.eval();
        ++cycles;
    }
    void drive(JobId id) {
        const auto& j = jobs[id];
        d.req_valid = 1;
        d.req_tag = j.tag;
        d.req_addr = j.address;
        d.req_size = j.size;
    }
    void issue(JobId id) {
        need(admitted == unsigned(id), "broken host issue sequence");
        drive(id);
        until([&] { return admitted == unsigned(id) + 1; }, "host request did not accept");
        d.req_valid = 0;
    }
    void take(JobId id) {
        need(retired == unsigned(id) && !d.rsp_ready, "broken host result sequence");
        until([&] { return bool(d.rsp_valid); }, jobs[id].name);
        for (unsigned t = 0; t < hold_depth; ++t) {
            need(d.rsp_valid && !d.rsp_ready && retired == unsigned(id), "host result not held");
            tick();
        }
        d.rsp_ready = 1;
        tick();
        need(retired == unsigned(id) + 1, "expected actual accepted host response");
        d.rsp_ready = 0;
    }

public:
    void run() {
        // The cross-beat/narrow literals are checked against separate source
        // words before use; no data is learned from the DUT or its guard.
        need(narrow(jobs[Older].address, jobs[Older].size) == jobs[Older].value
            && narrow(jobs[Younger].address, jobs[Younger].size) == jobs[Younger].value,
            "independent little-endian fixture contradicts expected literals");
        d.reset = 1;
        d.req_valid = 0;
        d.req_tag = 0;
        d.req_addr = 0;
        d.req_size = 0;
        d.rsp_ready = 0;
        d.phy_cmd_ready = 3;
        for (unsigned i = 0; i < 4; ++i) tick();
        d.reset = 0;

        d.rsp_ready = 1; // Ready is high while the early younger child is available.
        issue(Older);
        until([&] { return f[OlderFirst].phy; }, "older real physical READ did not issue");
        need(actual_old_owed() && phy[0] == OlderFirst && f[OlderFirst].due == forever,
            "did not retain a real older even-lane READ token");
        issue(Younger);
        drive(Aperture); // Maintain the third offer until its actual acceptance.
        until([&] { return younger_valid_before_old >= hold_depth; },
            "younger narrow result did not become available behind genuine held older PHY debt");
        need(admitted == 2 && retired == 0 && actual_old_owed() && f[YoungerOnly].phy_return,
            "did not witness distinct frozen readers live with independent physical completion");

        d.rsp_ready = 0;
        f[OlderFirst].due = cycles;
        take(Older); // Third offer still held; no full-edge pop/refill.
        need(admitted == 2 && no_refill == 1, "third input was accepted on full-head transfer edge");
        until([&] { return admitted == 3; }, "freed slot did not admit the third request while younger was held");
        d.req_valid = 0;
        take(Younger);
        take(Aperture);

        issue(FirstError);
        take(FirstError);
        for (unsigned i = 0; i < 5; ++i) {
            tick();
            need(!d.guard_req_valid && !d.native_req_valid, "first-half actual error leaked a split tail offer");
            ++settled_error_tail_quiet;
        }
        issue(SecondError);
        take(SecondError);
        for (unsigned i = 0; i < 5; ++i) tick();

        for (const auto& x : f)
            need(x.guard && x.native && x.phy && x.phy_return && x.native_return && x.guard_return,
                "an expected real guard/native/PHY ledger did not close");
        need(admitted == 5 && retired == 5 && child_admitted == 5 && child_retired == 5
            && owner[0] < 0 && owner[1] < 0 && !d.slot_busy && !d.rsp_valid,
            "host/actual child total or final empty state incorrect");
        need(guard_admitted == 6 && guard_retired == 6 && native_reads == 6 && native_returns == 6
            && lane_reads == std::array<unsigned,2>{3,3} && lane_returns == lane_reads && phy_writes == 0,
            "real two-lane transport count mismatch");
        need(host_corrected == 1 && host_errors == 3 && corrected_native == 2 && corrected_guards == 2
            && media_errors == 2 && guard_errors == 2 && crossed == 1 && aperture == 1,
            "exact raw media, correction, aperture or successful split counters");
        need(full_hold >= 2 * hold_depth && younger_valid_before_old == hold_depth
            && old_phy_held > younger_valid_before_old && no_refill == 1
            && aperture_behind_younger > 0 && accepted_aperture_under_hold == 1
            && host_hold >= unsigned(JobCount) * hold_depth && settled_error_tail_quiet == 5,
            "required old-debt / capacity / result backpressure witnesses absent");
        d.final();
        std::cout << "PASS dxa_v2_hbm_two_slot_read checks=" << checks << " cycles=" << cycles
            << " host_requests=" << admitted << " host_responses=" << retired
            << " child_requests=" << child_admitted << " child_responses=" << child_retired
            << " guard_reads=" << guard_admitted << " guard_returns=" << guard_retired
            << " native_reads=" << native_reads << " native_returns=" << native_returns
            << " phy_reads=" << lane_reads[0] + lane_reads[1]
            << " phy_returns=" << lane_returns[0] + lane_returns[1]
            << " lane0=" << lane_reads[0] << " lane1=" << lane_reads[1]
            << " phy_writes=" << phy_writes
            << " corrected_native=" << corrected_native << " corrected_guard=" << corrected_guards
            << " media_errors=" << media_errors << " guard_errors=" << guard_errors
            << " host_corrected=" << host_corrected << " host_errors=" << host_errors
            << " split_ok=" << crossed << " aperture_rejected=" << aperture
            << " full_offer_hold=" << full_hold << " no_same_edge_refill=" << no_refill
            << " younger_child_valid_before_old=" << younger_valid_before_old
            << " old_phy_held=" << old_phy_held << " aperture_behind_younger=" << aperture_behind_younger
            << " aperture_admitted_under_hold=" << accepted_aperture_under_hold
            << " first_error_tail_quiet=" << settled_error_tail_quiet
            << " host_hold=" << host_hold << '\n';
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
        std::cerr << "test_dxa_v2_hbm_two_slot_read: " << e.what() << '\n';
        return 1;
    }
}

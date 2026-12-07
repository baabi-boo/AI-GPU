// SPDX-License-Identifier: Apache-2.0
//
// A control-only coordinator over two actual full-width guarded AXI ports.
// Mirrored and physically effective grants are checked independently every
// sample. All data transfers reach the actual shared guard and modeled PHY.
#include "Vtb_hbm3e_axi_window_pair_cfg_top.h"
#include <verilated.h>

#include <array>
#include <cstdint>
#include <iostream>
#include <limits>
#include <optional>
#include <stdexcept>
#include <string>

namespace {
using Byte = std::uint8_t;
using Word = std::uint32_t;
using Beat = std::array<Byte,64>;
using Code = std::array<Byte,72>;
constexpr Word addr_a = 0x5123b280, addr_b = 0x5123b2c0, after_b = 0x5123b300;
constexpr unsigned beat_a = addr_a/64, beat_b = addr_b/64;
constexpr unsigned installed = 0, revoked = 1, conflict = 4, inp_rd = 0, inp_wr = 1, phy_rd = 2, phy_wr = 3;
constexpr unsigned hold_edges = 8, cap = 6000, wait_cap = 950;
constexpr unsigned withheld = std::numeric_limits<unsigned>::max();
constexpr unsigned write_id = 0xc5;
constexpr std::uint64_t write_mask = 0x8000020000020004ULL;
static_assert(addr_a+64 == addr_b && addr_b+64 == after_b && beat_a == 0x1448eca && beat_b == 0x1448ecb);

constexpr char a_hex[] =
    "317ac30c559ee73079c20b549de62f78c10a539ce52e77c009529be42d76bf08519ae32c"
    "75be075099e22b74bd064f98e12a73bc054e97e02972bb044d96df28";
constexpr char aCode_hex[] =
    "8fa36f984395e73998cfa7780155a7f90b3c05ac618a67b9cb1de0c4a06a13798bddaf04"
    "0fa5739c4b9def012844297c855dafc1934c072e650e6f81d3a570cf226e174193e53794";
constexpr char b_hex[] =
    "a9c6e3001a3d50739fa0c5e610372a49658aafccce2904674b54b192e4c33e1d715ebb98"
    "82e5c82b77082dcee88f92b14d620724d6f19cbf637c593a1cfbc6a5";
constexpr char bCode_hex[] =
    "4c6a789c80460f54397c89b45839c48d4aa4af26f115b3730a41b3df442a5624f9b0cf0e"
    "04e76b17a66039f2153507a1c533faa3e4d86524ec8089753c67df17462f4b0ec7bef152";
constexpr char patch_hex[] =
    "f3cea9845f3a15f0cba6815c3712edc8a37e59340feac5a07b56310ce7c29d78532e09e4"
    "bf9a75502b06e1bc97724d2803deb9946f4a2500dbb6916c4722fdd8";
constexpr char merged_hex[] =
    "a9c6a9001a3d50739fa0c5e610372a49657eafccce2904674b54b192e4c33e1d715ebb98"
    "82e5c82b77062dcee88f92b14d620724d6f19cbf637c593a1cfbc6d8";
constexpr char mergedCode_hex[] =
    "4eea389580460f54b97c89b45839c48d4aa42466ef15b3730a4133df442a5624f9b0cf0e"
    "04e76b17a66039f21535e7a0c533faa3e4d86524ec8089753c67df96c62fcb0ec7be31ec";

struct Config {
    unsigned target, tag, status;
    bool enable, read, write;
    Word base, end;
    const char* label;
};
constexpr std::array<Config,7> configs{{
    {0,0x21,installed,true,true,true,addr_a,addr_b,"A-rw"},
    {1,0x35,installed,true,true,false,addr_b,after_b,"B-touch-ro"},
    {1,0x43,conflict,true,true,false,addr_a,after_b,"existing-writer-conflict"},
    {0,0x58,installed,true,true,false,addr_a,after_b,"A-overlap-ro"},
    {1,0x6f,conflict,true,true,true,addr_b,after_b,"proposed-writer-conflict"},
    {0,0x7b,revoked,false,false,false,addr_a,after_b,"A-real-revoke"},
    {1,0x92,installed,true,true,true,addr_b,after_b,"B-fresh-rw"},
}};
struct Grant { bool live = false, read = false, write = false; Word base = 0, end = 0; };
bool intersects(Word lo, Word hi, const Grant& g) { return g.live && lo < g.end && g.base < hi; }

struct Read { Word address; unsigned id; bool current; };
constexpr std::array<Read,2> a_reads{{{addr_a,0x81,false},{addr_b,0x82,false}}};
constexpr std::array<Read,3> b_reads{{{addr_b,0xa1,false},{addr_b,0xa2,false},{addr_b,0xa3,true}}};
const Read& read_case(unsigned port, unsigned ordinal) {
    return port ? b_reads.at(ordinal) : a_reads.at(ordinal);
}
unsigned digit(char c) {
    if (c >= '0' && c <= '9') return unsigned(c-'0');
    if (c >= 'a' && c <= 'f') return unsigned(c-'a'+10);
    throw std::runtime_error("invalid literal fixture");
}
template <std::size_t N, std::size_t M>
std::array<Byte,N> bytes(const char (&hex)[M]) {
    static_assert(M == 2*N+1);
    std::array<Byte,N> b{};
    for (unsigned i = 0; i < N; ++i) b[i] = Byte(16*digit(hex[2*i])+digit(hex[2*i+1]));
    return b;
}
template <std::size_t N, typename Wide>
std::array<Byte,N> unpack(const Wide& value) {
    std::array<Byte,N> b{};
    for (unsigned i = 0; i < N; ++i) b[i] = Byte(value[i/4] >> (8*(i%4)));
    return b;
}
template <std::size_t N, typename Wide>
void pack(Wide& value, const std::array<Byte,N>& b) {
    static_assert(N%4 == 0);
    for (unsigned w = 0; w < N/4; ++w) {
        Word u = 0;
        for (unsigned i = 0; i < 4; ++i) u |= Word(b[4*w+i]) << (8*i);
        value[w] = u;
    }
}
Code independent_code(const Beat& data) {
    Code result{};
    for (unsigned w = 0; w < 8; ++w) {
        std::array<unsigned,73> b{};
        unsigned i = 0;
        for (unsigned pos = 1; pos <= 71; ++pos)
            if (pos & (pos-1)) {
                b[pos] = (data[8*w+(i/8)] >> (i%8)) & 1;
                ++i;
            }
        for (unsigned mask = 1; mask <= 64; mask <<= 1)
            for (unsigned pos = 1; pos <= 71; ++pos)
                if ((pos & mask) && pos != mask) b[mask] ^= b[pos];
        for (unsigned pos = 1; pos <= 71; ++pos) b[72] ^= b[pos];
        for (unsigned j = 0; j < 72; ++j) result[9*w+j/8] |= Byte(b[j+1] << (j%8));
    }
    return result;
}
struct Guard {
    unsigned beat, tag, order, ordinal;
    bool write;
    unsigned accepted = 0, finished = 0;
};
struct Native {
    unsigned beat, tag;
    bool write, cas = false, paid = false;
};
struct Phy {
    unsigned port, token, due;
    Code code;
};
struct Counts {
    unsigned config = 0, cfg_rsp = 0, conflicts = 0, native_req = 0, native_rsp = 0;
    unsigned physical_read = 0, physical_write = 0, physical_rsp = 0, commits = 0;
    unsigned blocked_queue = 0, revoke_read_hold = 0, revoke_receipt_hold = 0, old_write_hold = 0;
    unsigned conflict_hold = 0, cfg_hold = 0, ro_dual_ar = 0, conflict_reads = 0, r_hold = 0;
    std::array<unsigned,2> port_cfg{}, port_rsp{}, p31_cfg{}, p31_rsp{}, guard_req{}, guard_rsp{}, win_results{};
    std::array<unsigned,2> ar{}, r{}, aw{}, w{}, b{}, lane{};
};

class Bench {
    VerilatedContext ctx;
    Vtb_hbm3e_axi_window_pair_cfg_top d{&ctx};
    const Beat old_a = bytes<64>(a_hex), old_b = bytes<64>(b_hex), patch = bytes<64>(patch_hex);
    const Beat new_b = bytes<64>(merged_hex);
    const Code code_a = bytes<72>(aCode_hex), code_b = bytes<72>(bCode_hex);
    const Code code_merged = bytes<72>(mergedCode_hex);
    Code backing = code_b;
    Counts n{};
    std::array<Grant,2> expected{};
    std::array<std::optional<Guard>,2> guard;
    std::array<std::optional<Native>,2> native;
    std::array<std::optional<Phy>,2> PHY;
    std::array<bool,2> held_read{}, held_b{};
    std::array<unsigned,2> ar_edge{};
    unsigned cycles = 0, checks = 0, accepted_guard = 0;
    unsigned accepted_revoke_edge = withheld;
    bool cfg_held = false, queued = false;

    void expect(bool test, const char* msg) {
        ++checks;
        if (!test) throw std::runtime_error(std::string(msg) + " at cycle " + std::to_string(cycles));
    }
    static bool bit(unsigned mask, unsigned index) { return (mask >> index) & 1; }
    bool busy() const { return n.config > n.cfg_rsp; }
    const Config& current() const { return configs.at(n.cfg_rsp); }
    const Beat& expected_read(unsigned port, unsigned ord) const {
        const auto& r = read_case(port,ord);
        return r.address == addr_a ? old_a : r.current ? new_b : old_b;
    }
    bool r_owed(unsigned port) const { return n.ar[port] > n.r[port]; }
    bool w_owed(unsigned port) const { return n.aw[port] > n.b[port]; }
    void qualify_literals() {
        for (unsigned i = 0; i < 64; ++i) {
            expect(old_a[i] == Byte(0x31+73*i) && old_b[i] == Byte((0xa9+29*i)^((i>>2)*7)) &&
                   patch[i] == Byte(0xf3-37*i), "independently fixed payload literals");
            expect(new_b[i] == (((write_mask >> i) & 1) ? patch[i] : old_b[i]),
                   "exact unselected bytes preserved in independent encoded merge reference");
        }
        expect(independent_code(old_a) == code_a && independent_code(old_b) == code_b &&
               independent_code(new_b) == code_merged && code_b != code_merged,
               "independent full codeword literals");
    }
    void cfg(const Config& c) {
        d.cfg_valid = 1; d.cfg_target = c.target; d.cfg_enable = c.enable;
        d.cfg_allow_read = c.read; d.cfg_allow_write = c.write;
        d.cfg_window_base = c.base; d.cfg_window_end = c.end; d.cfg_tag = c.tag;
    }
    void remove_cfg() {
        d.cfg_valid = d.cfg_enable = d.cfg_allow_read = d.cfg_allow_write = 0;
        d.cfg_target = 0; d.cfg_tag = 0x0a; d.cfg_window_base = 0xffffffc0u; d.cfg_window_end = 0;
    }
    void observe_control() {
        expect(!d.coordinator_fault && !d.axi_protocol_fault && !d.window_protocol_fault &&
               !d.drain_protocol_fault && !d.guard_protocol_fault && !d.phy_protocol_fault && !d.refresh_overdue,
               "unexpected guard/AXI/config/PHY fault on honest control");
        expect(bool(d.cfg_busy) == busy() && bool(d.cfg_ready) == !busy(), "scalar control lost its only owner");
        for (unsigned p = 0; p < 2; ++p) {
            const auto& g = expected[p];
            expect(bit(d.grant_active,p) == g.live && bit(d.grant_read,p) == g.read &&
                   bit(d.grant_write,p) == g.write && d.grant_base[p] == g.base && d.grant_end[p] == g.end &&
                   bit(d.effective_active,p) == g.live && bit(d.effective_read,p) == g.read &&
                   bit(d.effective_write,p) == g.write && d.effective_base[p] == g.base && d.effective_end[p] == g.end,
                   "mirrored or actual P31 installed grant mutated before its accepted own result");
            expect(bit(d.axi_read_pending,p) == r_owed(p) && bit(d.axi_write_pending,p) == w_owed(p),
                   "real P42 old host read/B debt dropped");
            const bool port_pending = n.port_cfg[p] > n.port_rsp[p];
            expect(bit(d.port_busy,p) == port_pending &&
                   bit(d.window_open,p) == (g.live && !port_pending && !bit(d.port_cfg_valid,p)),
                   "wrong actual P42 new-address admission during this control lease");
        }
        expect(!(intersects(expected[0].base, expected[0].end, expected[1]) &&
               expected[0].live && (expected[0].write || expected[1].write)),
               "movements yielded simultaneously installed overlapping write permissions");
        if (queued && n.cfg_rsp == 5) {
            expect(d.cfg_valid && d.cfg_target == 1 && d.cfg_tag == configs[6].tag &&
                   d.cfg_window_base == addr_b && d.cfg_window_end == after_b &&
                   d.cfg_enable && d.cfg_allow_read && d.cfg_allow_write && !d.cfg_ready &&
                   !(d.port_cfg_valid & 2), "overlapping fresh writer admitted during true held A revoke");
            ++n.blocked_queue;
        }

        const unsigned sent = d.port_cfg_valid & d.port_cfg_ready;
        const unsigned accepted_p31 = d.p31_cfg_valid & d.p31_cfg_ready;
        const unsigned child_rsp = d.port_rsp_valid & d.port_rsp_ready;
        const unsigned p31_rsp = d.p31_rsp_valid & d.p31_rsp_ready;
        expect(child_rsp == p31_rsp, "selected P42 result did not retire with actual P31 grant change");
        if (d.port_cfg_valid || d.p31_cfg_valid || d.port_rsp_valid || child_rsp || p31_rsp) {
            expect(busy() && current().status != conflict,
                   "local conflict escaped into a real selected P42/P31 configuration");
            const auto& c = current();
            const unsigned m = 1u << c.target;
            expect(!(d.port_cfg_valid & ~m) && !(d.p31_cfg_valid & ~m) && !(d.port_rsp_valid & ~m) &&
                   !(d.port_rsp_ready & ~m) && !(d.p31_rsp_valid & ~m) &&
                   !(d.p31_rsp_ready & ~m), "untargeted port observed or consumed a configuration");
            if (d.port_cfg_valid)
                expect(d.port_cfg_base[c.target] == c.base && d.port_cfg_end[c.target] == c.end &&
                       d.port_cfg_tag[c.target] == c.tag && bit(d.port_cfg_enable,c.target) == c.enable &&
                       bit(d.port_cfg_allow_read,c.target) == c.read &&
                       bit(d.port_cfg_allow_write,c.target) == c.write,
                       "actual chosen P42 configuration descriptor changed through external live pin drift");
            if (sent) ++n.port_cfg[c.target];
            if (d.p31_cfg_valid) {
                expect(!r_owed(c.target) && !w_owed(c.target) && n.port_cfg[c.target] > n.port_rsp[c.target],
                       "private P31 config offered before actual targeted host debt drained");
                if (accepted_p31) ++n.p31_cfg[c.target];
            }
            if (d.port_rsp_valid)
                expect(d.cfg_rsp_valid && d.p31_rsp_valid == m && d.port_rsp_tag[c.target] == c.tag &&
                       d.port_rsp_status[c.target] == c.status, "accepted real child result not exact exposed status/tag");
        }

        if (cfg_held) expect(d.cfg_rsp_valid, "held scalar configuration receipt withdrew");
        if (d.cfg_rsp_valid) {
            expect(busy(), "unexpected scalar cfg response");
            const auto& c = current();
            const auto m = 1u << c.target;
            expect(d.cfg_rsp_target == c.target && d.cfg_rsp_tag == c.tag && d.cfg_rsp_status == c.status,
                   "scalar configuration returned wrong target/tag/status");
            expect(child_rsp == (d.cfg_rsp_ready && c.status != conflict ? m : 0u) &&
                   (c.status != conflict || !d.port_cfg_valid) &&
                   (c.status == conflict || d.port_rsp_valid == m),
                   "scalar cfg and actual child receipt did not accept together, or local STOP paid a child");
            cfg_held = !d.cfg_rsp_ready;
            if (cfg_held) {
                ++n.cfg_hold;
                if (c.status == conflict) ++n.conflict_hold;
            } else {
                if (c.status == conflict) {
                    ++n.conflicts;
                } else {
                    ++n.port_rsp[c.target];
                    ++n.p31_rsp[c.target];
                    expected[c.target] = c.status == installed ? Grant{true,c.read,c.write,c.base,c.end} : Grant{};
                    if (c.status == revoked) accepted_revoke_edge = cycles;
                }
                ++n.cfg_rsp;
            }
        }
        if (d.cfg_valid && d.cfg_ready) {
            expect(n.config == n.cfg_rsp && n.config < configs.size() && !d.cfg_rsp_valid,
                   "new scalar cfg accepted on older result edge");
            const auto& c = configs.at(n.config);
            const auto& other = expected[c.target ^ 1];
            const bool mathematical_conflict = c.enable && intersects(c.base,c.end,other) &&
                                               (c.write || other.write);
            expect(d.cfg_target == c.target && d.cfg_tag == c.tag && d.cfg_window_base == c.base &&
                   d.cfg_window_end == c.end && bool(d.cfg_enable) == c.enable &&
                   bool(d.cfg_allow_read) == c.read && bool(d.cfg_allow_write) == c.write &&
                   mathematical_conflict == (c.status == conflict),
                   "accepted control/independent half-open write overlap does not match immutable plan");
            if (n.config == 6)
                expect(accepted_revoke_edge < cycles && !expected[0].live,
                       "queued RW command acquired before the earlier true revoke acceptance");
            ++n.config;
        }
    }

    void observe_axi() {
        for (unsigned p = 0; p < 2; ++p) {
            const auto& g = expected[p];
            if (bit(d.s_arvalid & d.s_arready,p)) {
                const auto& rr = read_case(p,n.ar[p]);
                expect(!r_owed(p) && bit(d.window_open,p) && g.live && g.read &&
                       d.s_araddr[p] == rr.address && d.s_arid[p] == rr.id && rr.address >= g.base &&
                       rr.address+64 <= g.end && d.s_arlen[p] == 0 && d.s_arsize[p] == 6 &&
                       d.s_arburst[p] == 1 && !bit(d.s_arlock,p), "actual AXI AR lost old/new granted identity");
                ar_edge[p] = cycles;
                ++n.ar[p];
            }
            if (held_read[p]) expect(bit(d.s_rvalid,p), "real held AXI R withdrew across selected config");
            if (bit(d.s_rvalid,p)) {
                expect(r_owed(p) && n.win_results[p] > n.r[p] + (p ? n.b[p] : 0),
                       "true AXI R before actual P42 window terminal");
                const auto& rr = read_case(p,n.r[p]);
                expect(d.s_rid[p] == rr.id && bit(d.s_rlast,p) && d.s_rresp[p] == 0 &&
                       unpack<64>(d.s_rdata[p]) == expected_read(p,n.r[p]),
                       "guarded AXI read recipient, data, RESP or LAST differs");
                held_read[p] = !bit(d.s_rready,p);
                if (!held_read[p]) {
                    ++n.r[p];
                    if (busy() && current().status == conflict) ++n.conflict_reads;
                } else ++n.r_hold;
            }
            if (bit(d.s_awvalid & d.s_awready,p)) {
                expect(p == 1 && !n.aw[p] && g.live && g.write && !expected[0].live && n.cfg_rsp == 7 &&
                       d.s_awaddr[p] == addr_b && d.s_awid[p] == write_id && d.s_awlen[p] == 0 &&
                       d.s_awsize[p] == 6 && d.s_awburst[p] == 1 && !bit(d.s_awlock,p),
                       "actual write accepted without fresh verified writer lease");
                ++n.aw[p];
            }
            if (bit(d.s_wvalid & d.s_wready,p)) {
                expect(p == 1 && w_owed(p) && !n.w[p] && d.s_wstrb[p] == write_mask &&
                       unpack<64>(d.s_wdata[p]) == patch && bit(d.s_wlast,p), "actual full-width write mask/data");
                ++n.w[p];
            }
            if (held_b[p]) expect(bit(d.s_bvalid,p), "actual B withdrew");
            if (bit(d.s_bvalid,p)) {
                expect(p == 1 && w_owed(p) && n.w[p] == 1 && n.guard_rsp[p] == 3 &&
                       n.win_results[p] == 3 && n.commits == 1 && d.s_bid[p] == write_id &&
                       d.s_bresp[p] == 0, "actual B before genuine physical WRITE ACK/native/window terminal");
                held_b[p] = !bit(d.s_bready,p);
                if (!held_b[p]) ++n.b[p];
            }
            if (bit(d.window_result_valid,p)) {
                const bool wr = p && n.win_results[p] == 2;
                expect(n.guard_rsp[p] == n.win_results[p]+1 && !guard[p] &&
                       d.window_result_op[p] == unsigned(wr) && d.window_result_tag[p] == unsigned(wr) &&
                       d.window_result_status[p] == 0 && !bit(d.window_result_corrected,p),
                       "wrong real P42 accepted P31 window result");
                ++n.win_results[p];
            }
        }
    }

    void guard_offers() {
        const unsigned accepted = d.guard_req_valid & d.guard_req_ready;
        expect(!(accepted & (accepted-1)), "more than one guard request admitted in this actual arbitration");
        for (unsigned p = 0; p < 2; ++p) {
            if (!bit(d.guard_req_valid,p)) continue;
            const unsigned ord = n.guard_req[p];
            const bool wr = p && ord == 2;
            const unsigned b = p == 0 && ord == 0 ? beat_a : beat_b;
            expect(!guard[p] && ord < (p ? 4u : 2u) && d.guard_req_beat[p] == b &&
                   d.guard_req_op[p] == unsigned(wr) && d.guard_req_tag[p] == ord &&
                   d.guard_req_strobe[p] == (wr ? write_mask : 0u) &&
                   unpack<64>(d.guard_req_data[p]) == (wr ? patch : Beat{}),
                   "unexpected actual guard offer, physical alias, or lost byte enables");
            expect(wr ? w_owed(p) && n.w[p] == 1 && n.cfg_rsp == 7 : r_owed(p),
                   "guard work not causally owned by actual AXI request");
            if (bit(accepted,p)) {
                guard[p] = Guard{b,ord,accepted_guard++,ord,wr};
                ++n.guard_req[p];
            }
        }
    }
    Beat expected_guard_data(unsigned p, const Guard& g) const {
        if (g.write) return {};
        if (!p && !g.ordinal) return old_a;
        return p && g.ordinal == 3 ? new_b : old_b;
    }
    void guard_returns() {
        for (unsigned p = 0; p < 2; ++p) {
            if (!bit(d.guard_rsp_valid,p)) continue;
            expect(guard[p] && !native[p], "guard returned before matching real native debt retired");
            const auto& g = *guard[p];
            expect(g.finished == (g.write ? 2u : 1u) && g.finished == g.accepted &&
                   d.guard_rsp_tag[p] == g.tag && d.guard_rsp_op[p] == unsigned(g.write) &&
                   !bit(d.guard_rsp_corrected | d.guard_rsp_error,p) &&
                   unpack<64>(d.guard_rsp_data[p]) == expected_guard_data(p,g),
                   "shared guard result wrong original address/tag, data or native sequence");
            if (bit(d.guard_rsp_ready,p)) { guard[p].reset(); ++n.guard_rsp[p]; }
        }
    }
    void native_request() {
        if (!d.native_req_valid) return;
        unsigned candidate = 2;
        // One shared physical beat may have two clients. Use the earlier
        // actually accepted matching owner whose native work is still owed,
        // not channel number or the normalized config target.
        for (unsigned p = 0; p < 2; ++p) {
            if (!guard[p] || guard[p]->beat != d.native_req_beat ||
                guard[p]->finished == (guard[p]->write ? 2u : 1u)) continue;
            if (candidate == 2 || guard[p]->order < guard[candidate]->order) candidate = p;
        }
        expect(candidate != 2 && !native[candidate],
               "unowned native offer or younger same-beat request passed an unfinished older operation");
        auto& g = *guard[candidate];
        const bool wr = g.write && g.accepted == 1;
        expect(g.accepted == g.finished && bool(d.native_req_write) == wr &&
               unpack<64>(d.native_req_data) == (wr ? new_b : Beat{}),
               "native phase lost initial RMW or exact selected write merge");
        if (d.native_req_ready) {
            native[candidate] = Native{g.beat,d.native_req_tag,wr};
            ++g.accepted; ++n.native_req;
        }
    }
    void native_result() {
        if (!d.native_rsp_valid) return;
        unsigned candidate = 2, matches = 0;
        for (unsigned p = 0; p < 2; ++p)
            if (native[p] && native[p]->tag == d.native_rsp_tag) { candidate = p; ++matches; }
        expect(matches == 1 && native[candidate]->paid && guard[candidate],
               "actual native result before matching physical completion or foreign tag");
        const auto& nt = *native[candidate];
        const auto& gd = *guard[candidate];
        const auto data = nt.write ? Beat{} : gd.write ? old_b : expected_guard_data(candidate,gd);
        expect(bool(d.native_rsp_write) == nt.write && !d.native_rsp_error && !d.native_rsp_corrected &&
               unpack<64>(d.native_rsp_data) == data, "real native decoded response type or bytes");
        if (d.native_rsp_ready) {
            ++guard[candidate]->finished;
            native[candidate].reset();
            ++n.native_rsp;
        }
    }
    void drive_phy() {
        d.phy_cmd_ready = 3;
        d.phy_cpl_valid = d.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < 2; ++lane) {
            d.phy_cpl_token[lane] = 0; pack(d.phy_cpl_rcode[lane],Code{});
            if (!PHY[lane] || PHY[lane]->due > cycles) continue;
            const auto& phy = *PHY[lane];
            d.phy_cpl_valid |= 1u << lane;
            d.phy_cpl_token[lane] = phy.token;
            if (!native[phy.port]->write) pack(d.phy_cpl_rcode[lane],phy.code);
        }
    }
    void phy_commands() {
        for (unsigned lane = 0; lane < 2; ++lane) {
            if (!bit(d.phy_cmd_valid,lane)) continue;
            const unsigned op = d.phy_cmd_op[lane];
            if (op != phy_rd && op != phy_wr) continue;
            const unsigned b = (((unsigned(d.phy_cmd_row[lane])*8 + d.phy_cmd_bank[lane])*64 +
                                d.phy_cmd_col[lane])*2) + lane;
            unsigned p = 2, matches = 0;
            for (unsigned i = 0; i < 2; ++i)
                if (native[i] && native[i]->beat == b && !native[i]->cas &&
                    native[i]->write == (op == phy_wr)) { p = i; ++matches; }
            expect(matches == 1 && !PHY[lane], "physical CAS-offer address/direction lacked an actual accepted native owner");
            if (!bit(d.phy_cmd_ready,lane)) continue;
            auto& nt = *native[p];
            nt.cas = true;
            Code value{};
            if (nt.write) {
                value = unpack<72>(d.phy_cmd_wcode[lane]);
                expect(p == 1 && b == beat_b && n.cfg_rsp == 7 && value == code_merged,
                       "actual transmitted full 72-byte masked merged backing");
                ++n.physical_write;
            } else {
                value = b == beat_a ? code_a : backing;
                if (p == 1 && guard[p]->ordinal == 3)
                    expect(n.commits == 1 && value == code_merged && n.b[1] == 1,
                           "new true READ did not use actual earlier accepted stored WCODE");
                ++n.physical_read;
            }
            PHY[lane] = Phy{p,d.phy_cmd_token[lane],nt.write ? withheld : cycles+2,value};
            ++n.lane[lane];
        }
    }
    void phy_completions() {
        const unsigned fired = d.phy_cpl_valid & d.phy_cpl_ready;
        for (unsigned lane = 0; lane < 2; ++lane) {
            if (!bit(fired,lane)) continue;
            expect(PHY[lane] && native[PHY[lane]->port] && !d.phy_cpl_error &&
                   d.phy_cpl_token[lane] == PHY[lane]->token, "foreign/early physical result token");
            auto& nt = *native[PHY[lane]->port];
            expect(nt.cas && !nt.paid && (nt.beat & 1) == lane, "duplicate or directionless actual PHY response");
            if (nt.write) {
                expect(n.commits == 0 && backing == code_b && n.b[1] == 0,
                       "write backing advanced before actual matching PHY acknowledgment");
                backing = PHY[lane]->code;
                ++n.commits;
            }
            nt.paid = true;
            ++n.physical_rsp;
            PHY[lane].reset();
        }
    }
    void tick() {
        expect(cycles < cap, "fixed workload watchdog");
        d.clk = 0; drive_phy(); d.eval();
        observe_control(); observe_axi();
        guard_returns(); native_result(); phy_completions();
        guard_offers(); native_request(); phy_commands();
        d.clk = 1; d.eval(); ++cycles;
    }
    template <typename T>
    void wait(T until, const char* error) {
        for (unsigned i = 0; i < wait_cap && !until(); ++i) tick();
        expect(until(),error);
    }
    void hold(unsigned count) { for (unsigned i = 0; i < count; ++i) tick(); }
    void start_cfg(unsigned i, bool already_queued = false) {
        if (already_queued)
            expect(d.cfg_valid && d.cfg_target == configs[i].target && d.cfg_tag == configs[i].tag &&
                   d.cfg_window_base == configs[i].base && d.cfg_window_end == configs[i].end,
                   "fresh overlapping writer's stable held proposal changed");
        cfg(configs[i]);
        wait([&] { return n.config == i+1; }, "configuration command not truly accepted");
        remove_cfg();
    }
    void take_cfg(unsigned i) {
        wait([&] { return d.cfg_rsp_valid; }, "actual typed cfg result not offered");
        hold(hold_edges);
        d.cfg_rsp_ready = 1;
        wait([&] { return n.cfg_rsp == i+1; }, "actual typed cfg result did not transfer");
        d.cfg_rsp_ready = 0;
    }
    void set_ar(unsigned p) {
        const auto& r = read_case(p,n.ar[p]);
        d.s_araddr[p] = r.address; d.s_arid[p] = r.id;
        d.s_arlen[p] = 0; d.s_arsize[p] = 6; d.s_arburst[p] = 1;
        d.s_arvalid |= 1u << p;
    }
    void both_ar(bool overlap) {
        const auto a = n.ar[0], b = n.ar[1];
        set_ar(0); set_ar(1);
        tick();
        expect(n.ar[0] == a+1 && n.ar[1] == b+1 && ar_edge[0] == ar_edge[1],
               "two independently granted actual AXI ARs were not concurrently accepted");
        d.s_arvalid = 0;
        if (overlap) ++n.ro_dual_ar;
    }
    void take_reads(unsigned mask) {
        const unsigned a = n.r[0] + bit(mask,0), b = n.r[1] + bit(mask,1);
        d.s_rready = mask;
        wait([&] { return n.r[0] == a && n.r[1] == b; }, "genuine held AXI response not accepted");
        d.s_rready = 0;
    }
    void conflict_existing() {
        start_cfg(2);
        wait([&] { return d.cfg_rsp_valid; }, "expected existing-writer conflict not offered");
        expect(d.effective_active == 3 && d.effective_write == 1 && d.grant_end[0] == d.grant_base[1],
               "adjacent installed grants not preserved at true existing-writer conflict");
        both_ar(false);
        wait([&] { return d.s_rvalid == 3; }, "real prior target/sibling reads not serviced during local conflict");
        take_reads(3);
        take_cfg(2);
    }
    void conflict_proposed_and_start_revoke() {
        start_cfg(4);
        wait([&] { return d.cfg_rsp_valid; }, "expected proposed-writer conflict not offered");
        expect(d.effective_active == 3 && !d.effective_write &&
               d.grant_base[0] <= d.grant_base[1] && d.grant_end[0] == d.grant_end[1],
               "both actual overlapping read-only grants not preserved");
        both_ar(true);
        wait([&] { return d.s_rvalid == 3; }, "simultaneous RO shared-beat reads did not both reach real R");
        take_reads(2); // Keep original A/R actual held across selected P42 drain.
        expect(bit(d.s_rvalid,0) && r_owed(0) && !r_owed(1), "original held A read debt not distinguished from peer");
        take_cfg(4);
        start_cfg(5);
        wait([&] { return n.port_cfg[0] == 3; }, "actual selected P42 did not accept revoke request");
        cfg(configs[6]);
        queued = true;
        for (unsigned i = 0; i < hold_edges; ++i) {
            tick();
            expect(r_owed(0) && bit(d.s_rvalid,0) && bit(d.s_rlast,0) && n.p31_cfg[0] == 2 &&
                   !bit(d.p31_cfg_valid,0) && d.port_busy == 1 && !d.cfg_rsp_valid && d.effective_active == 3,
                   "P42 revoke consumed while genuine old A final R remained held");
            ++n.revoke_read_hold;
        }
        take_reads(1);
        wait([&] { return d.cfg_rsp_valid; }, "real selected P31 revoke did not propagate on P42");
        for (unsigned i = 0; i < hold_edges; ++i) {
            tick();
            expect(d.port_rsp_valid == 1 && d.p31_rsp_valid == 1 && d.cfg_rsp_status == revoked &&
                   d.cfg_rsp_target == 0 && !d.p31_rsp_ready && !d.port_rsp_ready &&
                   d.effective_active == 3 && d.grant_active == 3 && n.config == 6,
                   "held actual revoke receipt released the overlapping queued writer/mirrors early");
            ++n.revoke_receipt_hold;
        }
        take_cfg(5);
        start_cfg(6,true);
        queued = false;
        take_cfg(6);
    }
    void new_writer() {
        d.s_awaddr[1] = addr_b; d.s_awid[1] = write_id;
        d.s_awlen[1] = 0; d.s_awsize[1] = 6; d.s_awburst[1] = 1;
        d.s_awvalid = 2;
        wait([&] { return n.aw[1] == 1; }, "newly granted writer's real AW did not accept");
        d.s_awvalid = 0;
        pack(d.s_wdata[1],patch); d.s_wstrb[1] = write_mask; d.s_wlast = 2; d.s_wvalid = 2;
        wait([&] { return n.w[1] == 1; }, "newly granted writer's real W did not accept");
        d.s_wvalid = 0;
        wait([&] { return PHY[1] && PHY[1]->due == withheld; }, "actual masked physical WRITE token was not accepted");
        for (unsigned i = 0; i < hold_edges; ++i) {
            tick();
            expect(PHY[1] && PHY[1]->due == withheld && !d.s_bvalid && !n.commits && backing == code_b,
                   "new B/write published before matching true physical ACK");
            ++n.old_write_hold;
        }
        PHY[1]->due = cycles;
        d.s_bready = 2;
        wait([&] { return n.b[1] == 1; }, "true new B did not retire");
        d.s_bready = 0;
        set_ar(1);
        wait([&] { return n.ar[1] == 3; }, "actual granted B readback request not accepted");
        d.s_arvalid = 0;
        wait([&] { return bit(d.s_rvalid,1); }, "actual B readback result not offered");
        hold(2);
        take_reads(2);
    }

public:
    Bench(int argc, char** argv) {
        ctx.commandArgs(argc,argv);
        qualify_literals();
        d.reset = 1;
        remove_cfg(); d.cfg_rsp_ready = 0;
        d.s_awvalid = d.s_awlock = d.s_wvalid = d.s_wlast = d.s_bready = 0;
        d.s_arvalid = d.s_arlock = d.s_rready = 0;
        d.phy_cmd_ready = d.phy_cpl_valid = d.phy_cpl_error = 0;
        for (unsigned p = 0; p < 2; ++p) {
            d.s_awaddr[p] = d.s_awid[p] = d.s_awlen[p] = d.s_awsize[p] = d.s_awburst[p] = 0;
            d.s_araddr[p] = d.s_arid[p] = d.s_arlen[p] = d.s_arsize[p] = d.s_arburst[p] = 0;
            d.s_wstrb[p] = 0; pack(d.s_wdata[p],Beat{});
            d.phy_cpl_token[p] = 0; pack(d.phy_cpl_rcode[p],Code{});
        }
        for (unsigned i = 0; i < 4; ++i) { d.clk = 0; d.eval(); d.clk = 1; d.eval(); }
        d.reset = 0;
    }
    void all() {
        start_cfg(0); take_cfg(0);
        start_cfg(1); take_cfg(1);
        conflict_existing();
        start_cfg(3); take_cfg(3);
        conflict_proposed_and_start_revoke();
        new_writer();
        hold(3);

        expect(n.config == 7 && n.cfg_rsp == 7 && n.conflicts == 2 &&
               n.port_cfg == std::array<unsigned,2>{3,2} && n.port_rsp == n.port_cfg &&
               n.p31_cfg == n.port_cfg && n.p31_rsp == n.port_cfg &&
               n.ar == std::array<unsigned,2>{2,3} && n.r == n.ar &&
               n.aw == std::array<unsigned,2>{0,1} && n.w == n.aw && n.b == n.aw &&
               n.guard_req == std::array<unsigned,2>{2,4} && n.guard_rsp == n.guard_req &&
               n.win_results == n.guard_req && n.native_req == 7 && n.native_rsp == 7 &&
               n.physical_read == 6 && n.physical_write == 1 && n.physical_rsp == 7 &&
               n.lane == std::array<unsigned,2>{1,6} && n.commits == 1 && n.ro_dual_ar == 1 &&
               n.conflict_reads == 3 && n.revoke_read_hold == hold_edges &&
               n.revoke_receipt_hold == hold_edges && n.old_write_hold == hold_edges &&
               n.blocked_queue >= 2*hold_edges && n.cfg_hold >= 7*hold_edges &&
               !d.cfg_busy && !d.port_busy && d.grant_active == 2 && d.grant_write == 2 &&
               !guard[0] && !guard[1] && !native[0] && !native[1] && !PHY[0] && !PHY[1],
               "fixed control/real-data ledger or distinct receipt-stall witnesses incomplete");

        std::cout << "PASS hbm3e_axi_window_pair_cfg checks=" << checks << " cycles=" << cycles
                  << " configs=" << n.config << " cfg_results=" << n.cfg_rsp << " conflicts=" << n.conflicts
                  << " port0_cfg=" << n.port_cfg[0] << " port1_cfg=" << n.port_cfg[1]
                  << " p31_0_cfg=" << n.p31_cfg[0] << " p31_1_cfg=" << n.p31_cfg[1]
                  << " ar0=" << n.ar[0] << " ar1=" << n.ar[1] << " r0=" << n.r[0] << " r1=" << n.r[1]
                  << " aw1=" << n.aw[1] << " w1=" << n.w[1] << " b1=" << n.b[1]
                  << " g0_req=" << n.guard_req[0] << " g1_req=" << n.guard_req[1]
                  << " g0_rsp=" << n.guard_rsp[0] << " g1_rsp=" << n.guard_rsp[1]
                  << " native_req=" << n.native_req << " native_rsp=" << n.native_rsp
                  << " phy_rd=" << n.physical_read << " phy_wr=" << n.physical_write << " phy_rsp=" << n.physical_rsp
                  << " lane0=" << n.lane[0] << " lane1=" << n.lane[1] << " model_commits=" << n.commits
                  << " ro_dual_ar=" << n.ro_dual_ar << " conflict_reads=" << n.conflict_reads
                  << " revoke_read_hold=" << n.revoke_read_hold << " revoke_receipt_hold=" << n.revoke_receipt_hold
                  << " queued_writer_fence=" << n.blocked_queue << " conflict_hold=" << n.conflict_hold
                  << " cfg_hold=" << n.cfg_hold << " write_ack_hold=" << n.old_write_hold << " r_hold=" << n.r_hold << '\n';
        d.final();
    }
};
}  // namespace

int main(int argc, char** argv) {
    try {
        Bench(argc,argv).all();
    } catch (const std::exception& e) {
        std::cerr << "tb_hbm3e_axi_window_pair_cfg: " << e.what() << '\n';
        return 1;
    }
}

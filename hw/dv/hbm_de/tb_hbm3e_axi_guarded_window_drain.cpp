// SPDX-License-Identifier: Apache-2.0
//
// One real old write, one differently classified old local read burst. Neither
// the window/native terminal nor a nonfinal R settles the outer AXI debt.
#include "Vtb_hbm3e_axi_guarded_window_drain_top.h"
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
constexpr Word old_lo = 0x5123b240, old_hi = 0x5123b300;
constexpr Word address_a = 0x5123b280, address_c = 0x5123b340;
constexpr unsigned beat_a = address_a/64, beat_c = address_c/64;
constexpr unsigned ok = 0, slverr = 2, permission = 3, read_op = 0, write_op = 1;
constexpr unsigned phy_read = 2, phy_write = 3, cap = 6000, watchdog = 900, hold_edges = 8;
constexpr unsigned withheld = std::numeric_limits<unsigned>::max();
constexpr unsigned old_aw_id = 0x31, old_ar_id = 0x46, new_aw_id = 0x77, new_ar_id = 0x92, peer_id = 0xb5;
constexpr unsigned old_cfg_tag = 0xa1, new_cfg_tag = 0xd3;
constexpr std::uint64_t patch_mask = 0x8000800000080001ULL;
constexpr std::uint64_t full_mask = ~std::uint64_t{0};
static_assert(beat_a == 0x1448eca && beat_c == 0x1448ecd);

// Independently fixed bytes, including the entire non-selected backing.
constexpr char src_hex[] =
    "317ac30c559ee73079c20b549de62f78c10a539ce52e77c009529be42d76bf08519ae32c"
    "75be075099e22b74bd064f98e12a73bc054e97e02972bb044d96df28";
constexpr char write_hex[] =
    "f3cea9845f3a15f0cba6815c3712edc8a37e59340feac5a07b56310ce7c29d78532e09e4"
    "bf9a75502b06e1bc97724d2803deb9946f4a2500dbb6916c4722fdd8";
constexpr char peer_hex[] =
    "a9c6e3001a3d50739fa0c5e610372a49658aafccce2904674b54b192e4c33e1d715ebb98"
    "82e5c82b77082dcee88f92b14d620724d6f19cbf637c593a1cfbc6a5";
constexpr char merge_hex[] =
    "f37ac30c559ee73079c20b549de62f78c10a5334e52e77c009529be42d76bf08519ae32c"
    "75be075099e22b74bd064f28e12a73bc054e97e02972bb044d96dfd8";
constexpr char srcCode_hex[] =
    "8fa36f984395e73998cfa7780155a7f90b3c05ac618a67b9cb1de0c4a06a13798bddaf04"
    "0fa5739c4b9def012844297c855dafc1934c072e650e6f81d3a570cf226e174193e53794";
constexpr char peerCode_hex[] =
    "4c6a789c80460f54397c89b45839c48d4aa4af26f115b3730a41b3df442a5624f9b0cf0e"
    "04e76b17a66039f2153507a1c533faa3e4d86524ec8089753c67df17462f4b0ec7bef152";
constexpr char mergeCode_hex[] =
    "9daf6f984395e73998cfa7780155a7f90b3c05ac610a4db9cb1de0c4a06a13798bddaf04"
    "0fa5739c4b9def01284e297c855dafc11314072e650e6f81d3a570cf226e174193e537ec";

unsigned digit(char c) {
    if (c >= '0' && c <= '9') return unsigned(c-'0');
    if (c >= 'a' && c <= 'f') return unsigned(c-'a'+10);
    throw std::runtime_error("invalid literal fixture hex");
}
template <std::size_t N, std::size_t M>
std::array<Byte,N> bytes(const char (&hex)[M]) {
    static_assert(M == 2*N+1);
    std::array<Byte,N> result{};
    for (unsigned i = 0; i < N; ++i)
        result[i] = Byte(16*digit(hex[2*i]) + digit(hex[2*i+1]));
    return result;
}
template <std::size_t N, typename Wide>
std::array<Byte,N> unpack(const Wide& data) {
    std::array<Byte,N> result{};
    for (unsigned i = 0; i < N; ++i) result[i] = Byte(data[i/4] >> (8*(i%4)));
    return result;
}
template <std::size_t N, typename Wide>
void pack(Wide& data, const std::array<Byte,N>& bytes_in) {
    static_assert(N%4 == 0);
    for (unsigned w = 0; w < N/4; ++w) {
        Word word = 0;
        for (unsigned b = 0; b < 4; ++b) word |= Word(bytes_in[4*w+b]) << (8*b);
        data[w] = word;
    }
}
Code independent_code(const Beat& bytes_in) {
    Code result{};
    for (unsigned w = 0; w < 8; ++w) {
        std::array<unsigned,73> bits{};
        unsigned j = 0;
        for (unsigned pos = 1; pos <= 71; ++pos)
            if (pos & (pos-1)) {
                bits[pos] = (bytes_in[8*w+j/8] >> (j%8)) & 1;
                ++j;
            }
        for (unsigned mask = 1; mask <= 64; mask <<= 1)
            for (unsigned pos = 1; pos <= 71; ++pos)
                if ((pos & mask) && pos != mask) bits[mask] ^= bits[pos];
        for (unsigned pos = 1; pos <= 71; ++pos) bits[72] ^= bits[pos];
        for (unsigned i = 0; i < 72; ++i) result[9*w+i/8] |= Byte(bits[i+1] << (i%8));
    }
    return result;
}

enum class Work { OldWrite, NewRead, DeniedWrite, PeerRead };
struct Guard {
    Work work;
    unsigned beat, tag, native_accept = 0, native_return = 0;
};
struct Native {
    unsigned beat, tag, port;
    bool write_bit, cas = false, ack = false;
};
struct Physical {
    unsigned port, token, due;
    Code actual_code;
};
struct Count {
    unsigned cfg = 0, p31_cfg = 0, cfg_rsp = 0;
    unsigned aw = 0, w = 0, b = 0, ar = 0, r = 0, final = 0;
    unsigned old_local = 0, nonfinal = 0, old_w_drain = 0, peer_ar = 0, peer_r = 0;
    unsigned front_req = 0, front_rsp = 0, local_deny = 0;
    unsigned native_req = 0, native_rsp = 0, phy_rd = 0, phy_wr = 0, phy_rsp = 0, commits = 0;
    unsigned write_hold = 0, local_r_hold = 0, old_b_hold = 0, final_r_hold = 0, cfg_hold = 0;
    unsigned idle_window_old_debt = 0, queued_fence = 0, peer_before_write_ack = 0;
    std::array<unsigned,2> guard_req{}, guard_rsp{}, lane{};
};
struct BusHold {
    bool b = false, r = false, cfg = false, peer = false;
};

class Bench {
    VerilatedContext ctx;
    Vtb_hbm3e_axi_guarded_window_drain_top d{&ctx};
    const Beat original = bytes<64>(src_hex), patch = bytes<64>(write_hex);
    const Beat merged = bytes<64>(merge_hex), peer_data = bytes<64>(peer_hex);
    const Code original_code = bytes<72>(srcCode_hex), merged_code = bytes<72>(mergeCode_hex);
    const Code peer_code = bytes<72>(peerCode_hex);
    Code backing = original_code;
    std::array<std::optional<Guard>,2> guard_debt;
    std::array<std::optional<Native>,2> native_debt;
    std::array<std::optional<Physical>,2> phy;
    std::optional<Work> front;
    Count n{};
    BusHold held{};
    unsigned cycles = 0, checks = 0;
    unsigned old_b_edge = withheld, last_old_r_edge = withheld;
    bool win_write_paid = false, win_read_paid = false, win_deny_paid = false;
    bool queued = false;

    void check(bool test, const char* message) {
        ++checks;
        if (!test) throw std::runtime_error(std::string(message) + " at cycle " + std::to_string(cycles));
    }
    void exact_fixture() {
        for (unsigned i = 0; i < 64; ++i) {
            check(original[i] == Byte(0x31+73*i) && patch[i] == Byte(0xf3-37*i) &&
                  peer_data[i] == Byte((0xa9+29*i)^((i>>2)*7)), "independent physical payload literals");
            check(merged[i] == ((patch_mask >> i) & 1 ? patch[i] : original[i]),
                  "exact four lanes and all unselected backing bytes");
        }
        check(independent_code(original) == original_code && independent_code(merged) == merged_code &&
              independent_code(peer_data) == peer_code && merged_code != original_code,
              "independent full 72-byte SECDED codewords");
    }
    void set_config(bool new_config) {
        d.cfg_enable = d.cfg_allow_read = 1;
        d.cfg_allow_write = !new_config;
        d.cfg_window_base = new_config ? address_a : old_lo;
        d.cfg_window_end = new_config ? address_a+64 : old_hi;
        d.cfg_tag = new_config ? new_cfg_tag : old_cfg_tag;
        d.cfg_valid = 1;
    }
    void discard_live_cfg_pins() {
        d.cfg_valid = d.cfg_enable = d.cfg_allow_read = d.cfg_allow_write = 0;
        d.cfg_tag = 0x4c;
        d.cfg_window_base = 0xffffffe0u;
        d.cfg_window_end = 0;
    }
    void set_addresses(bool new_offer) {
        d.s_awvalid = d.s_arvalid = 1;
        d.s_awaddr = address_a;
        d.s_awid = new_offer ? new_aw_id : old_aw_id;
        d.s_awlen = 0;
        d.s_awsize = 6;
        d.s_awburst = 1;
        d.s_awlock = 0;
        d.s_araddr = new_offer ? address_a : old_lo;
        d.s_arid = new_offer ? new_ar_id : old_ar_id;
        d.s_arlen = new_offer ? 0 : 2;
        d.s_arsize = new_offer ? 6 : 3; // Deliberate full-AXI local reject, not a media error.
        d.s_arburst = 1;
        d.s_arlock = 0;
    }
    void set_w(bool new_write) {
        pack(d.s_wdata,new_write ? peer_data : patch);
        d.s_wlast = 1;
        d.s_wstrb = new_write ? full_mask : patch_mask;
        d.s_wvalid = 1;
    }
    bool write_pending() const { return n.aw > n.b; }
    bool read_pending() const { return n.ar > n.final; }
    bool busy() const { return n.cfg > n.cfg_rsp; }

    void observe_config() {
        check(!d.axi_protocol_fault && !d.window_protocol_fault && !d.drain_protocol_fault &&
              !d.peer_protocol_fault && !d.guard_protocol_fault && !d.phy_protocol_fault && !d.refresh_overdue,
              "ordinary bounded traffic or local denies raised a sticky fault");
        check(bool(d.axi_write_pending) == write_pending() && bool(d.axi_read_pending) == read_pending(),
              "AXI owner pending lost original accepted AW or AR debt");
        check(bool(d.cfg_busy) == busy(), "configuration lost its captured owner");
        const bool allowed = n.cfg_rsp > 0 && !busy() && !d.cfg_valid;
        check(bool(d.window_open) == allowed, "new address window admission while awaiting a real cfg receipt");
        if (!allowed) {
            check(!d.s_awready && !d.s_arready && !d.inner_awvalid && !d.inner_arvalid,
                  "new AW/AR reached the real AXI child before accepted configuration receipt");
            if (queued && d.s_awvalid && d.s_arvalid) ++n.queued_fence;
        }
        check(bool(d.grant_active) == (n.cfg_rsp > 0) && bool(d.grant_read) == (n.cfg_rsp > 0) &&
              bool(d.grant_write) == (n.cfg_rsp == 1) &&
              d.grant_base == (n.cfg_rsp == 2 ? address_a : n.cfg_rsp == 1 ? old_lo : 0u) &&
              d.grant_end == (n.cfg_rsp == 2 ? address_a+64 : n.cfg_rsp == 1 ? old_hi : 0u),
              "P31 altered the committed grant before actual configuration receipt acceptance");

        check(bool(d.p31_cfg_fire) == (d.p31_cfg_valid && d.p31_cfg_ready), "actual P31 config request edge");
        if (d.p31_cfg_valid) {
            check(busy() && n.p31_cfg + 1 == n.cfg && !write_pending() && !read_pending(),
                  "P31 configuration offered before true old B and final R acceptance");
            const bool regrant = n.p31_cfg == 1;
            check(!regrant || (old_b_edge < cycles && last_old_r_edge < cycles),
                  "P31 config consumed on the same edge as an old host debt");
            check(d.p31_cfg_enable && d.p31_cfg_allow_read && bool(d.p31_cfg_allow_write) == !regrant &&
                  d.p31_cfg_tag == (regrant ? new_cfg_tag : old_cfg_tag) &&
                  d.p31_cfg_base == (regrant ? address_a : old_lo) &&
                  d.p31_cfg_end == (regrant ? address_a+64 : old_hi),
                  "actual P31 cfg did not use original frozen submitted window");
            if (d.p31_cfg_fire) ++n.p31_cfg;
        }
        if (busy() && n.cfg == 2 && !write_pending() && read_pending() && d.p31_cfg_ready)
            ++n.idle_window_old_debt;
        if (held.cfg) check(d.cfg_rsp_valid && d.p31_cfg_rsp_valid, "held true P31/host cfg receipt withdrew");
        check(bool(d.cfg_rsp_valid) == bool(d.p31_cfg_rsp_valid), "host config response not sourced by actual P31 result");
        if (d.cfg_rsp_valid) {
            const unsigned expected = n.cfg_rsp ? new_cfg_tag : old_cfg_tag;
            check(busy() && n.p31_cfg == n.cfg && !write_pending() && !read_pending() &&
                  d.cfg_rsp_tag == expected && d.p31_cfg_rsp_tag == expected &&
                  d.cfg_rsp_status == 0 && d.p31_cfg_rsp_status == 0 &&
                  bool(d.p31_cfg_rsp_ready) == bool(d.cfg_rsp_ready),
                  "wrong held cfg owner/actual window receipt or detached acceptance");
            held.cfg = !d.cfg_rsp_ready;
            if (held.cfg) ++n.cfg_hold;
            else ++n.cfg_rsp;
        }
        if (d.cfg_valid && d.cfg_ready) {
            check(!busy() && n.cfg < 2 && d.cfg_tag == (n.cfg ? new_cfg_tag : old_cfg_tag),
                  "overlapping management acceptance");
            ++n.cfg;
        }
    }
    void observe_axi() {
        check(bool(d.s_awvalid && d.s_awready) == bool(d.inner_awvalid && d.inner_awready) &&
              bool(d.s_wvalid && d.s_wready) == bool(d.inner_wvalid && d.inner_wready) &&
              bool(d.s_arvalid && d.s_arready) == bool(d.inner_arvalid && d.inner_arready),
              "actual inner AXI beats did not share their visible external handshake");
        if (queued && !d.window_open) {
            check(d.s_awvalid && d.s_arvalid && d.s_awaddr == address_a && d.s_araddr == address_a &&
                  d.s_awid == new_aw_id && d.s_arid == new_ar_id && d.s_awsize == 6 &&
                  d.s_arsize == 6 && d.s_awlen == 0 && d.s_arlen == 0 &&
                  d.s_awburst == 1 && d.s_arburst == 1 && !d.s_awlock && !d.s_arlock,
                  "held new queued AW/AR owner/address lost while old configuration drains");
        }
        if (d.s_awvalid && d.s_awready) {
            check(d.window_open && !write_pending() && n.aw < 2 && d.s_awaddr == address_a &&
                  d.s_awid == (n.aw ? new_aw_id : old_aw_id) &&
                  n.cfg_rsp == n.aw+1 && d.s_awsize == 6 && d.s_awlen == 0 &&
                  d.s_awburst == 1 && !d.s_awlock, "old or newly regranted AW accepted incorrectly");
            ++n.aw;
        }
        if (d.s_arvalid && d.s_arready) {
            check(d.window_open && !read_pending() && n.ar < 2 && n.cfg_rsp == n.ar+1 &&
                  d.s_arid == (n.ar ? new_ar_id : old_ar_id) && d.s_araddr == (n.ar ? address_a : old_lo) &&
                  d.s_arlen == (n.ar ? 0u : 2u) && d.s_arsize == (n.ar ? 6u : 3u) &&
                  d.s_arburst == 1 && !d.s_arlock, "old local burst/new real AR geometry or admission");
            ++n.ar;
        }
        if (d.s_wvalid && !n.w && n.cfg == 2 && n.cfg_rsp == 1)
            check(d.s_wready && d.inner_wvalid && d.inner_wready,
                  "already owed old W was blocked after the real management request accepted");
        if (d.s_wvalid && d.s_wready) {
            check(n.w+1 == n.aw && n.w < 2 && d.s_wlast &&
                  d.s_wstrb == (n.w ? full_mask : patch_mask) &&
                  unpack<64>(d.s_wdata) == (n.w ? peer_data : patch), "W did not belong to genuine old/new AW");
            if (!n.w) {
                check(busy() && n.cfg == 2 && n.cfg_rsp == 1 && n.p31_cfg == 1,
                      "old W was not actually accepted during the fenced drain");
                ++n.old_w_drain;
            }
            ++n.w;
        }
        if (held.b) check(d.s_bvalid, "held old/new B withdrew");
        if (d.s_bvalid) {
            const bool is_new = n.b != 0;
            check(write_pending() && n.w == n.b+1 && d.s_bid == (is_new ? new_aw_id : old_aw_id) &&
                  d.s_bresp == (is_new ? slverr : ok) && (is_new ? win_deny_paid : win_write_paid),
                  "actual AXI B confused owner, p1 permission, or matched WRITE ACK");
            held.b = !d.s_bready;
            if (d.s_bready) {
                if (!is_new) old_b_edge = cycles;
                ++n.b;
            } else if (!is_new) ++n.old_b_hold;
        }
        if (held.r) check(d.s_rvalid, "held old/new R withdrew");
        if (d.s_rvalid) {
            check(read_pending(), "unowned AXI read result");
            const bool old = n.final == 0;
            const bool last = !old || n.old_local == 2;
            check(bool(d.s_rlast) == last && d.s_rid == (old ? old_ar_id : new_ar_id) &&
                  d.s_rresp == (old ? slverr : ok) &&
                  unpack<64>(d.s_rdata) == (old ? Beat{} : merged) &&
                  (old || win_read_paid), "local no-media old burst or actual new read differed in RDATA/ID/RESP/LAST");
            held.r = !d.s_rready;
            if (d.s_rready) {
                ++n.r;
                if (old) {
                    ++n.old_local;
                    if (last) last_old_r_edge = cycles;
                    else ++n.nonfinal;
                }
                if (last) ++n.final;
            } else if (old) {
                ++n.local_r_hold;
                if (last) ++n.final_r_hold;
            }
        }
    }
    void observe_peer_axi() {
        if (d.peer_arvalid && d.peer_arready) {
            check(!n.peer_ar && d.peer_araddr == address_c && d.peer_arid == peer_id && busy() &&
                  phy[0] && phy[0]->due == withheld, "ordinary independent peer was not launched during held A ACK");
            ++n.peer_ar;
        }
        if (held.peer) check(d.peer_rvalid, "independent true peer result withdrew");
        if (!d.peer_rvalid) return;
        check(n.peer_ar == 1 && !n.peer_r && n.guard_rsp[1] == 1 && d.peer_rid == peer_id &&
              d.peer_rlast && d.peer_rresp == ok && unpack<64>(d.peer_rdata) == peer_data,
              "real sibling full-width AXI result data or routing");
        held.peer = !d.peer_rready;
        if (!held.peer) {
            check(phy[0] && phy[0]->due == withheld && !n.b && !n.commits,
                  "peer result did not retire before genuine old WRITE ACK");
            ++n.peer_before_write_ack;
            ++n.peer_r;
        }
    }
    void observe_front_response() {
        check(bool(d.window_result_valid) == bool(d.front_rsp_valid && d.front_rsp_ready),
              "outer window result not exact accepted native client receipt");
        if (!d.front_rsp_valid) return;
        check(front.has_value(), "unexpected accepted P31 client receipt");
        const bool wr = *front != Work::NewRead;
        const bool deny = *front == Work::DeniedWrite;
        check(d.front_rsp_op == unsigned(wr) && d.front_rsp_tag == unsigned(wr) &&
              bool(d.front_rsp_error) == deny && !d.front_rsp_corrected &&
              d.front_rsp_status == (deny ? permission : ok) &&
              unpack<64>(d.front_rsp_data) == (wr ? Beat{} : merged),
              "P31 original tagged typed result before actual native/permission classification");
        if (!d.front_rsp_ready) return;
        check(d.window_result_op == unsigned(wr) && d.window_result_tag == unsigned(wr) &&
              d.window_result_status == (deny ? permission : ok) && !d.window_result_corrected,
              "window_result did not observe real accepted P31 detail");
        if (*front == Work::OldWrite) {
            check(n.guard_rsp[0] == 1 && n.commits == 1 && !n.b, "old P31 result not after genuine old WRITE ACK");
            win_write_paid = true;
        } else if (*front == Work::NewRead) {
            check(n.guard_rsp[0] == 2 && n.cfg_rsp == 2, "new READ bypassed genuine raw read/receipt");
            win_read_paid = true;
        } else {
            check(!guard_debt[0] && n.cfg_rsp == 2, "authorized a denied write after read-only install");
            win_deny_paid = true;
            ++n.local_deny;
        }
        ++n.front_rsp;
        front.reset();
    }
    void observe_front_request() {
        if (!d.front_req_valid) return;
        check(d.front_req_beat == beat_a && (!front || !d.front_req_ready),
              "overlapping accepted AXI -> P31 beat or false local-burst media");
        check(d.front_req_op == read_op || d.front_req_op == write_op, "unexpected internal guard request operation");
        const bool wr = d.front_req_op == write_op;
        const Work work = !wr ? Work::NewRead : n.cfg_rsp == 2 ? Work::DeniedWrite : Work::OldWrite;
        check(d.front_req_tag == unsigned(wr), "P31 request original AXI-side local tag");
        if (work == Work::OldWrite)
            check(n.w == 1 && !n.b && busy() && d.grant_write && d.front_req_strobe == patch_mask &&
                  unpack<64>(d.front_req_data) == patch, "old real byte-enable write did not reach the granted P31 window");
        else if (work == Work::NewRead)
            check(n.ar == 2 && n.cfg_rsp == 2 && !d.front_req_strobe && unpack<64>(d.front_req_data) == Beat{},
                  "old local invalid read escaped or new read presented before installed grant");
        else
            check(n.w == 2 && n.cfg_rsp == 2 && !d.grant_write && d.front_req_strobe == full_mask &&
                  unpack<64>(d.front_req_data) == peer_data, "new RO deny was not a genuine nonzero in-window write request");
        if (d.front_req_ready) { front = work; ++n.front_req; }
    }
    void observe_guard_request() {
        for (unsigned p = 0; p < 2; ++p) {
            const unsigned bit = 1u << p;
            if (!(d.guard_req_valid & bit)) continue;
            check(!guard_debt[p], "new outstanding raw guard offer replaced older ownership");
            const Work work = p ? Work::PeerRead : front.value_or(Work::DeniedWrite);
            const bool wr = work == Work::OldWrite;
            const unsigned beat = p ? beat_c : beat_a;
            check(work != Work::DeniedWrite && (!p || n.peer_ar == 1) &&
                  d.guard_req_op[p] == unsigned(wr) && d.guard_req_beat[p] == beat &&
                  d.guard_req_tag[p] == (p ? 0u : n.guard_req[0]) &&
                  d.guard_req_strobe[p] == (wr ? patch_mask : 0u) &&
                  unpack<64>(d.guard_req_data[p]) == (wr ? patch : Beat{}),
                  "wrong raw guard offer, local deny leakage, or retag drift");
            if (d.guard_req_ready & bit) { guard_debt[p] = Guard{work,beat,d.guard_req_tag[p]}; ++n.guard_req[p]; }
        }
    }
    void observe_guard_return() {
        for (unsigned p = 0; p < 2; ++p) {
            const unsigned bit = 1u << p;
            if (!(d.guard_rsp_valid & bit)) continue;
            check(guard_debt[p] && !native_debt[p], "raw guard result before genuine native ACK or foreign result");
            const auto& g = *guard_debt[p];
            const bool wr = g.work == Work::OldWrite;
            check(g.native_accept == (wr ? 2u : 1u) && g.native_return == g.native_accept &&
                  d.guard_rsp_op[p] == unsigned(wr) && d.guard_rsp_tag[p] == g.tag &&
                  !(d.guard_rsp_error & bit) && !(d.guard_rsp_corrected & bit) &&
                  unpack<64>(d.guard_rsp_data[p]) == (wr ? Beat{} : p ? peer_data : merged),
                  "actual P42 two-phase RMW/guard reply payload or identity");
            if (d.guard_rsp_ready & bit) { ++n.guard_rsp[p]; guard_debt[p].reset(); }
        }
    }
    void observe_native_request() {
        if (!d.native_req_valid) return;
        check(d.native_req_beat == beat_a || d.native_req_beat == beat_c, "unexpected native address or local no-media access");
        const unsigned p = d.native_req_beat == beat_c ? 1 : 0;
        check(guard_debt[p] && !native_debt[p], "native request before true guard or duplicate");
        auto& g = *guard_debt[p];
        const bool wr = g.work == Work::OldWrite && g.native_accept == 1;
        check(g.native_accept == g.native_return && g.native_accept < (g.work == Work::OldWrite ? 2u : 1u) &&
              bool(d.native_req_write) == wr && unpack<64>(d.native_req_data) == (wr ? merged : Beat{}),
              "missing first RMW read, wrong selected merge, or extra native operation");
        if (d.native_req_ready) {
            native_debt[p] = Native{g.beat,d.native_req_tag,p,wr};
            ++g.native_accept;
            ++n.native_req;
        }
    }
    void observe_native_return() {
        if (!d.native_rsp_valid) return;
        unsigned p = 2, q = 0;
        for (unsigned i = 0; i < 2; ++i)
            if (native_debt[i] && native_debt[i]->tag == d.native_rsp_tag) { p = i; ++q; }
        check(q == 1 && guard_debt[p] && native_debt[p]->ack, "native reply before real token ACK or foreign ID");
        const auto& nt = *native_debt[p];
        const auto& gd = *guard_debt[p];
        const Beat expected = nt.write_bit ? Beat{} :
                              gd.work == Work::OldWrite ? original : p ? peer_data : merged;
        check(bool(d.native_rsp_write) == nt.write_bit && !d.native_rsp_error && !d.native_rsp_corrected &&
              unpack<64>(d.native_rsp_data) == expected, "actual native decoded data, direction or response");
        if (d.native_rsp_ready) {
            ++guard_debt[p]->native_return;
            native_debt[p].reset();
            ++n.native_rsp;
        }
    }
    void drive_phy() {
        d.phy_cmd_ready = 3;
        d.phy_cpl_valid = d.phy_cpl_error = 0;
        for (unsigned lane = 0; lane < 2; ++lane) {
            d.phy_cpl_token[lane] = 0;
            pack(d.phy_cpl_rcode[lane],Code{});
            if (!phy[lane] || phy[lane]->due > cycles) continue;
            const auto& p = *phy[lane];
            d.phy_cpl_valid |= 1u << lane;
            d.phy_cpl_token[lane] = p.token;
            if (!native_debt[p.port]->write_bit) pack(d.phy_cpl_rcode[lane],p.actual_code);
        }
    }
    void observe_physical_return() {
        const unsigned ready = d.phy_cpl_ready & d.phy_cpl_valid;
        for (unsigned lane = 0; lane < 2; ++lane) {
            if (!(ready & (1u << lane))) continue;
            check(phy[lane] && native_debt[phy[lane]->port] && !d.phy_cpl_error &&
                  d.phy_cpl_token[lane] == phy[lane]->token, "physical return was not old actual accepted CAS token");
            auto& nt = *native_debt[phy[lane]->port];
            check(nt.cas && !nt.ack && (nt.beat & 1) == lane, "native physical token debt absent or paid twice");
            if (nt.write_bit) {
                check(n.peer_r == 1 && !n.commits && n.cfg_rsp == 1 && busy() && backing == original_code &&
                      phy[lane]->actual_code == merged_code, "true held old WRITE ACK missing peer/same physical backing");
                backing = phy[lane]->actual_code; // Only this actual encoded WRITE may change modeled A.
                ++n.commits;
            }
            nt.ack = true;
            ++n.phy_rsp;
            phy[lane].reset();
        }
    }
    void observe_physical_command() {
        for (unsigned lane = 0; lane < 2; ++lane) {
            const unsigned bit = 1u << lane;
            if (!(d.phy_cmd_valid & bit)) continue;
            const unsigned op = d.phy_cmd_op[lane];
            if (op != phy_read && op != phy_write) continue;
            const unsigned beat = (((unsigned(d.phy_cmd_row[lane])*8 + d.phy_cmd_bank[lane])*64 +
                                   d.phy_cmd_col[lane])*2) + lane;
            const unsigned p = lane == 0 ? 0 : 1;
            check(native_debt[p] && !native_debt[p]->cas && !phy[lane] &&
                  native_debt[p]->beat == beat && (op == phy_write) == native_debt[p]->write_bit,
                  "actual PHY offer unowned/early/repeated or RMW/final address mismatch");
            if (!(d.phy_cmd_ready & bit)) continue;
            auto& nt = *native_debt[p];
            nt.cas = true;
            Code value{};
            if (nt.write_bit) {
                value = unpack<72>(d.phy_cmd_wcode[lane]);
                check(!p && value == merged_code && n.cfg_rsp == 1,
                      "exact full merged SECDED WRITE with sentinel bytes at actual physical admission");
                ++n.phy_wr;
            } else {
                value = p ? peer_code : backing;
                if (!p && guard_debt[p]->work == Work::NewRead)
                    check(n.cfg_rsp == 2 && n.commits == 1 && value == merged_code,
                          "new accepted grant's actual media read did not use transmitted backing");
                ++n.phy_rd;
            }
            ++n.lane[lane];
            phy[lane] = Physical{p,d.phy_cmd_token[lane],nt.write_bit ? withheld : cycles+2,value};
        }
    }
    void tick() {
        check(cycles < cap, "global watchdog");
        d.clk = 0;
        drive_phy();
        d.eval();
        observe_config();
        observe_axi();
        observe_peer_axi();
        observe_front_response();
        observe_guard_return();
        observe_native_return();
        observe_physical_return();
        observe_front_request();
        observe_guard_request();
        observe_native_request();
        observe_physical_command();
        d.clk = 1;
        d.eval();
        ++cycles;
    }
    template <typename P>
    void wait(P p, const char* reason) {
        for (unsigned i = 0; i < watchdog && !p(); ++i) tick();
        check(p(),reason);
    }
    void hold(unsigned edges) { for (unsigned i = 0; i < edges; ++i) tick(); }
    void take_cfg(unsigned index) {
        wait([&] { return d.cfg_rsp_valid; }, "real config response not presented");
        hold(hold_edges);
        d.cfg_rsp_ready = 1;
        wait([&] { return n.cfg_rsp == index; }, "true held cfg receipt did not accept");
        d.cfg_rsp_ready = 0;
    }
    void peer_during_write() {
        d.peer_araddr = address_c; d.peer_arid = peer_id; d.peer_arvalid = 1;
        wait([&] { return n.peer_ar == 1; }, "true peer AR did not accept");
        d.peer_arvalid = 0;
        wait([&] { return d.peer_rvalid; }, "true peer READ did not progress under old held A physical debt");
        hold(3);
        d.peer_rready = 1;
        wait([&] { return n.peer_r == 1; }, "true peer response not accepted");
        d.peer_rready = 0;
    }
    void old_read_beat(unsigned num) {
        d.s_rready = 1;
        wait([&] { return n.old_local == num; }, "actual declared local R beat didn't absorb");
        d.s_rready = 0;
    }

public:
    Bench(int argc, char** argv) {
        ctx.commandArgs(argc,argv);
        exact_fixture();
        d.reset = 1;
        set_config(false); discard_live_cfg_pins();
        set_addresses(false); d.s_awvalid = d.s_arvalid = 0;
        d.s_wvalid = d.s_wlast = d.s_wstrb = d.s_bready = d.s_rready = d.cfg_rsp_ready = 0;
        pack(d.s_wdata,Beat{});
        d.peer_arvalid = d.peer_rready = d.peer_araddr = d.peer_arid = 0;
        d.phy_cmd_ready = d.phy_cpl_valid = d.phy_cpl_error = 0;
        for (unsigned i = 0; i < 2; ++i) { d.phy_cpl_token[i] = 0; pack(d.phy_cpl_rcode[i],Code{}); }
        for (unsigned i = 0; i < 4; ++i) { d.clk = 0; d.eval(); d.clk = 1; d.eval(); }
        d.reset = 0;
    }
    void all() {
        set_config(false);
        wait([&] { return n.cfg == 1; }, "bootstrap config not accepted");
        discard_live_cfg_pins();
        take_cfg(1);

        set_addresses(false);
        wait([&] { return n.aw == 1 && n.ar == 1; }, "true old AW and local-declared AR not accepted");
        check(n.w == 0 && n.r == 0 && write_pending() && read_pending(), "old requests lacked genuine unretired debt");
        set_config(true);
        set_addresses(true);
        queued = true;
        wait([&] { return n.cfg == 2; }, "real management change couldn't be captured while AXI still owed");
        discard_live_cfg_pins();
        check(n.w == 0 && n.p31_cfg == 1 && n.cfg_rsp == 1 && d.cfg_busy,
              "configuration reached P31 before the actual split old AW was paid");
        set_w(false);
        wait([&] { return n.w == 1; }, "old W did not traverse genuinely admitted drain");
        d.s_wvalid = 0;
        wait([&] { return phy[0] && phy[0]->due == withheld; }, "physical old full-width RMW write not accepted");
        for (unsigned i = 0; i < hold_edges; ++i) {
            tick();
            check(phy[0] && phy[0]->due == withheld && !d.s_bvalid && !n.commits && n.p31_cfg == 1,
                  "old B or new P31 grant leaked before the original matched WRITE ACK");
            ++n.write_hold;
        }
        peer_during_write();
        phy[0]->due = cycles;
        wait([&] { return d.s_bvalid && n.commits == 1 && win_write_paid; }, "old B not after true ACK");
        hold(3);
        old_read_beat(1);
        hold(3);
        check(d.s_bvalid && n.p31_cfg == 1 && n.cfg_rsp == 1 && n.old_local == 1 && !d.s_rlast,
              "nonfinal local R incorrectly settled actual read or write debt");
        d.s_bready = 1;
        wait([&] { return n.b == 1; }, "true accepted old B absent");
        d.s_bready = 0;
        old_read_beat(2);
        wait([&] { return d.s_rvalid && d.s_rlast; }, "actual final local R not offered");
        for (unsigned i = 0; i < hold_edges; ++i) {
            tick();
            check(n.b == 1 && !write_pending() && read_pending() && n.p31_cfg == 1 &&
                  d.p31_cfg_ready && !d.p31_cfg_valid && !d.cfg_rsp_valid && d.s_rvalid && d.s_rlast,
                  "P31 physical idle was mistaken for acceptance of the old held final R");
        }
        old_read_beat(3);
        take_cfg(2);
        wait([&] { return n.aw == 2 && n.ar == 2; }, "queued new addresses not admitted under actual new installed grant");
        d.s_awvalid = d.s_arvalid = 0; queued = false;
        set_w(true);
        wait([&] { return n.w == 2; }, "true denied write data not accepted at AXI");
        d.s_wvalid = 0;
        d.s_bready = d.s_rready = 1;
        wait([&] { return n.b == 2 && n.final == 2; }, "new RO write denial/real readback not accepted");
        d.s_bready = d.s_rready = 0;
        hold(4);

        check(n.cfg == 2 && n.p31_cfg == 2 && n.cfg_rsp == 2 && n.aw == 2 && n.w == 2 && n.b == 2 &&
              n.ar == 2 && n.r == 4 && n.final == 2 && n.old_local == 3 && n.nonfinal == 2 &&
              n.old_w_drain == 1 && n.peer_ar == 1 && n.peer_r == 1 && n.peer_before_write_ack == 1 &&
              n.front_req == 3 && n.front_rsp == 3 && n.local_deny == 1 &&
              n.guard_req == std::array<unsigned,2>{2,1} && n.guard_rsp == n.guard_req &&
              n.native_req == 4 && n.native_rsp == 4 && n.phy_rd == 3 && n.phy_wr == 1 &&
              n.phy_rsp == 4 && n.lane == std::array<unsigned,2>{3,1} && n.commits == 1 &&
              n.write_hold == hold_edges && n.final_r_hold >= hold_edges && n.cfg_hold >= 2*hold_edges &&
              n.old_b_hold >= 3 && n.idle_window_old_debt >= hold_edges && n.queued_fence >= 4*hold_edges &&
              !front && !guard_debt[0] && !guard_debt[1] && !native_debt[0] && !native_debt[1] &&
              !phy[0] && !phy[1] && !d.axi_write_pending && !d.axi_read_pending && d.window_open,
              "exact observed AXI debts, native/physical model work, and independent holds");
        std::cout << "PASS hbm3e_axi_guarded_window_drain checks=" << checks << " cycles=" << cycles
                  << " cfg_commands=" << n.cfg << " p31_configs=" << n.p31_cfg << " cfg_results=" << n.cfg_rsp
                  << " aw=" << n.aw << " w=" << n.w << " b=" << n.b << " ar=" << n.ar
                  << " r=" << n.r << " rlast=" << n.final << " old_local_r=" << n.old_local
                  << " old_nonfinal_r=" << n.nonfinal << " old_w_during_drain=" << n.old_w_drain
                  << " peer_ar=" << n.peer_ar << " peer_r=" << n.peer_r
                  << " peer_before_write_ack=" << n.peer_before_write_ack
                  << " front_req=" << n.front_req << " front_rsp=" << n.front_rsp << " local_deny=" << n.local_deny
                  << " p0_req=" << n.guard_req[0] << " p0_rsp=" << n.guard_rsp[0]
                  << " p1_req=" << n.guard_req[1] << " p1_rsp=" << n.guard_rsp[1]
                  << " native_req=" << n.native_req << " native_rsp=" << n.native_rsp
                  << " phy_rd=" << n.phy_rd << " phy_wr=" << n.phy_wr << " phy_rsp=" << n.phy_rsp
                  << " lane0=" << n.lane[0] << " lane1=" << n.lane[1] << " commits=" << n.commits
                  << " write_hold=" << n.write_hold << " local_r_hold=" << n.local_r_hold
                  << " old_b_hold=" << n.old_b_hold << " final_r_hold=" << n.final_r_hold
                  << " cfg_hold=" << n.cfg_hold << " idle_window_old_debt=" << n.idle_window_old_debt
                  << " queued_fence=" << n.queued_fence << '\n';
        d.final();
    }
};
}  // namespace

int main(int argc, char** argv) {
    try {
        Bench(argc,argv).all();
    } catch (const std::exception& e) {
        std::cerr << "tb_hbm3e_axi_guarded_window_drain: " << e.what() << '\n';
        return 1;
    }
}
